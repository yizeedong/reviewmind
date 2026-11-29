# -*- coding: utf-8 -*-
"""语义资产冷启动：把画像结果变成「候选指标 / 候选维度 / 候选口径」。

原则：机器只提议，人只做「确认/改」，不从零写 17 条。
每个条目都带 evidence（来自哪张表、哪一列、哪些枚举值）和 source 标记，
确认前 status 一律是 candidate，防泄漏纪律沿用 v3.4（source 区分 common/test/llm）。

三条来源：
1. profile:heuristic —— 列名、类型、枚举、空值率、主外键；
2. history_sql       —— 历史 SQL 里反复出现的过滤条件；
3. llm:<model>       —— 可选，把压缩后的画像交给模型提议（失败不影响前两条）。
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any

import sqlglot
from sqlglot import exp

_AMOUNT_HINT = re.compile(r"(amount|value|price|cost|revenue|sales|fee|tax|discount|gmv|total)", re.I)
_COUNT_HINT = re.compile(r"(qty|quantity|count|num|items?)", re.I)
_RATE_HINT = re.compile(r"(rate|ratio|pct|percent|score|days|delay|duration|margin)", re.I)
_AVG_HINT = re.compile(r"(size|weight|age|height|length|width|depth|price|salary)", re.I)
_STATUS_HINT = re.compile(r"(status|state|stage)", re.I)
_TIME_HINT = re.compile(r"(date|time|timestamp|_at$|_dt$)", re.I)
_COMPLETED_WORDS = ("completed", "complete", "delivered", "paid", "success", "closed", "finished")


def _slug(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]+", "_", text.strip().lower()).strip("_")
    return s or "item"


def _is_id(col: dict) -> bool:
    name = col["name"].lower()
    if col.get("primary_key"):
        return True
    return name == "id" or name.endswith("_id") or name.endswith("id") and len(name) > 2 and name[-2] == "_"


def _is_time(col: dict) -> bool:
    t = (col.get("type") or "").lower()
    if col.get("time"):
        return True
    return any(k in t for k in ("date", "time", "timestamp")) and col.get("min") is not None


def _is_boolean_like(col: dict) -> bool:
    name = col["name"].lower()
    if name.startswith("is_") or name.startswith("has_"):
        return True
    values = [str(v.get("value")) for v in col.get("top_values") or []]
    return bool(values) and set(values) <= {"0", "1", "true", "false", "True", "False"}


def _metric_agg(col: dict) -> str:
    name = col["name"]
    if _RATE_HINT.search(name) or _AVG_HINT.search(name):
        return "avg"
    if _AMOUNT_HINT.search(name) or _COUNT_HINT.search(name):
        return "sum"
    return "sum"


def _heuristic(card: dict) -> dict:
    metrics: list[dict] = []
    dimensions: list[dict] = []
    calibers: list[dict] = []
    src = card["source"]

    for table in card["tables"]:
        tname = table["name"]
        cols = [c for c in table["columns"] if not c.get("sensitive")]
        id_cols = [c for c in cols if _is_id(c)]
        pk_cols = [c for c in cols if c.get("primary_key")]
        fk_cols = [c for c in cols if c.get("foreign_key")]
        numeric = [c for c in cols if "mean" in c and not _is_id(c) and not _is_boolean_like(c)]
        time_cols = [c for c in cols if _is_time(c)]
        low_card = [
            c for c in cols
            if c.get("top_values") and c not in numeric and not _is_id(c) and not _is_time(c)
        ]
        has_amount = any(_AMOUNT_HINT.search(c["name"]) for c in numeric)

        # 粒度口径
        grain_rule = f"「{tname}」一行 = 一条 {tname} 记录"
        if table.get("comment"):
            grain_rule = f"「{tname}」{table['comment']}"
        elif pk_cols or id_cols:
            key_cols = pk_cols or id_cols
            grain_rule = f"「{tname}」一行 = 一个 {'/'.join(c['name'] for c in key_cols[:2])} 对应的记录"
        calibers.append({
            "id": f"cal.{_slug(tname)}.grain",
            "name": f"{tname} 的粒度",
            "rule": grain_rule,
            "table": tname,
            "evidence": {"rows": table.get("row_count"), "comment": table.get("comment") or ""},
            "source": "profile:heuristic",
            "status": "candidate",
            "needs_human": True,
            "confidence": "medium",
        })

        for col in numeric:
            agg = _metric_agg(col)
            metrics.append({
                "id": f"metric.{_slug(tname)}.{_slug(col['name'])}",
                "name": f"{tname}.{col['name']}",
                "table": tname,
                "column": col["name"],
                "agg": agg,
                "definition": f"{agg.upper()}({tname}.{col['name']})",
                "unit": "unknown",
                "evidence": {
                    "type": col.get("type"),
                    "min": col.get("min"), "max": col.get("max"), "mean": col.get("mean"),
                    "null_rate": col.get("null_rate"),
                },
                "source": "profile:heuristic",
                "status": "candidate",
                "needs_human": True,
                "confidence": "high" if agg == "sum" and _AMOUNT_HINT.search(col["name"]) else "low",
            })

        for col in low_card:
            dimensions.append({
                "id": f"dim.{_slug(tname)}.{_slug(col['name'])}",
                "name": f"{tname}.{col['name']}",
                "table": tname,
                "column": col["name"],
                "values": [v["value"] for v in col.get("top_values", [])][:20],
                "evidence": {"cardinality": col.get("cardinality"), "null_rate": col.get("null_rate")},
                "source": "profile:heuristic",
                "status": "candidate",
                "needs_human": True,
                "confidence": "high",
            })

        for col in time_cols:
            dimensions.append({
                "id": f"dim.{_slug(tname)}.{_slug(col['name'])}",
                "name": f"{tname}.{col['name']}",
                "table": tname,
                "column": col["name"],
                "kind": "time",
                "values": [],
                "time_range": [col.get("min"), col.get("max")],
                "evidence": {"type": col.get("type")},
                "source": "profile:heuristic",
                "status": "candidate",
                "needs_human": True,
                "confidence": "high",
            })
            calibers.append({
                "id": f"cal.{_slug(tname)}.{_slug(col['name'])}.time",
                "name": f"{tname}.{col['name']} 的时间口径",
                "rule": (
                    f"按 {col['name']} 分组前确认粒度（日/月/年）与时区；"
                    f"当前画像范围 {col.get('min')} ~ {col.get('max')}（按样本计算）"
                ),
                "table": tname,
                "evidence": {"type": col.get("type"), "min": col.get("min"), "max": col.get("max")},
                "source": "profile:heuristic",
                "status": "candidate",
                "needs_human": True,
                "confidence": "medium",
            })

        # 空值口径
        for col in cols:
            rate = col.get("null_rate")
            if rate is not None and 0.005 < rate:
                calibers.append({
                    "id": f"cal.{_slug(tname)}.{_slug(col['name'])}.null",
                    "name": f"{tname}.{col['name']} 的空值处理",
                    "rule": f"统计 {col['name']} 时是否排除 NULL？画像空值率 {rate * 100:.1f}%（样本）",
                    "table": tname,
                    "evidence": {"null_rate": rate, "null_count": col.get("null_count")},
                    "source": "profile:heuristic",
                    "status": "candidate",
                    "needs_human": True,
                    "confidence": "high",
                })

        # 状态枚举口径
        for col in cols:
            if _STATUS_HINT.search(col["name"]) and col.get("top_values"):
                values = [v["value"] for v in col["top_values"]]
                done = next((v for v in values if any(w in v.lower() for w in _COMPLETED_WORDS)), None)
                rule = f"「{tname}」按 {col['name']} 过滤/分组；枚举：{', '.join(values[:8])}"
                if done:
                    rule += f"。金额/订单类指标是否只统计 {col['name']} = '{done}'？（需人审）"
                calibers.append({
                    "id": f"cal.{_slug(tname)}.{_slug(col['name'])}.status",
                    "name": f"{tname}.{col['name']} 的状态口径",
                    "rule": rule,
                    "table": tname,
                    "evidence": {"top_values": col.get("top_values")},
                    "source": "profile:heuristic",
                    "status": "candidate",
                    "needs_human": True,
                    "confidence": "medium",
                })

        # 金额 + 多表：粒度陷阱
        if has_amount and fk_cols and len(card["tables"]) > 1:
            calibers.append({
                "id": f"cal.{_slug(tname)}.grain_join",
                "name": f"{tname} 金额聚合的粒度陷阱",
                "rule": (
                    f"{tname} 含金额列且带 {'/'.join(c['name'] for c in fk_cols[:3])} 外键；"
                    "与明细表 join 后再 SUM 金额前，先确认是否会被明细行重复累加"
                ),
                "table": tname,
                "evidence": {"numeric_columns": [c["name"] for c in numeric][:8]},
                "source": "profile:heuristic",
                "status": "candidate",
                "needs_human": True,
                "confidence": "medium",
            })

    return {"metrics": metrics, "dimensions": dimensions, "calibers": calibers}


def _history(sql_texts: list[str], dialect: str) -> tuple[list[dict], list[str]]:
    """从历史 SQL 里抽「反复出现的等值过滤」，作为候选口径。"""
    counts: dict[tuple[str, str], int] = {}
    tables: set[str] = set()
    warnings: list[str] = []
    for text in sql_texts:
        try:
            statements = [s for s in sqlglot.parse(text, read=dialect) if s is not None]
        except Exception as exc:
            warnings.append(f"历史 SQL 解析失败，已跳过：{exc}")
            continue
        for stmt in statements:
            for table in stmt.find_all(exp.Table):
                if table.name:
                    tables.add(table.name.lower())
            for eq in stmt.find_all(exp.EQ):
                left, right = eq.this, eq.expression
                if isinstance(left, exp.Column) and isinstance(right, exp.Literal):
                    key = (left.name, str(right.this))
                    counts[key] = counts.get(key, 0) + 1

    calibers: list[dict] = []
    for (col, val), n in sorted(counts.items(), key=lambda kv: -kv[1]):
        if n < 2:
            continue
        calibers.append({
            "id": f"cal.history.{_slug(col)}.{_slug(val)}",
            "name": f"历史 SQL 常按 {col} = '{val}' 过滤",
            "rule": f"{col} = '{val}' 在历史 SQL 中出现 {n} 次，是否作为默认过滤条件？",
            "table": None,
            "evidence": {"column": col, "value": val, "count": n, "tables": sorted(tables)},
            "source": "history_sql",
            "status": "candidate",
            "needs_human": True,
            "confidence": "medium",
        })
    return calibers, warnings


def _llm_candidates(card: dict, *, model: str = "deepseek-chat", timeout: float = 60.0) -> tuple[dict, list[str]]:
    """可选：让模型基于压缩画像提议口径。没有 key / 调用失败都只记 warning。"""
    warnings: list[str] = []
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        return {"metrics": [], "calibers": []}, ["未设置 DEEPSEEK_API_KEY，跳过 LLM 冷启动"]

    try:
        from openai import OpenAI

        client = OpenAI(api_key=api_key, base_url="https://api.deepseek.com", timeout=timeout)
        schema_text = card["text"][:8000]
        prompt = (
            "你在为一个问数 Agent 做语义冷启动。下面是一个数据库的自动画像。\n"
            "请只提出「能从画像里看出证据」的候选指标与候选口径，不要编业务规则；"
            "不确定的写进 rule 里并标注需确认。\n"
            "输出 JSON 对象：{\"metrics\":[{\"name\",\"table\",\"definition\",\"rule\"}],"
            "\"calibers\":[{\"name\",\"table\",\"rule\",\"evidence\"}]}，最多 12 条，中文。\n\n"
            + schema_text
        )
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
            response_format={"type": "json_object"},
        )
        payload = json.loads(resp.choices[0].message.content or "{}")
    except Exception as exc:
        return {"metrics": [], "calibers": []}, [f"LLM 冷启动失败：{type(exc).__name__}: {exc}"]

    out = {"metrics": [], "calibers": []}
    for i, item in enumerate(payload.get("metrics") or []):
        if not isinstance(item, dict) or not item.get("name"):
            continue
        out["metrics"].append({
            "id": f"metric.llm.{i:02d}",
            "name": str(item.get("name"))[:80],
            "table": item.get("table"),
            "definition": str(item.get("definition") or "")[:300],
            "rule": str(item.get("rule") or "")[:400],
            "source": f"llm:{model}",
            "status": "candidate",
            "needs_human": True,
            "confidence": "low",
        })
    for i, item in enumerate(payload.get("calibers") or []):
        if not isinstance(item, dict) or not item.get("rule") and not item.get("name"):
            continue
        out["calibers"].append({
            "id": f"cal.llm.{i:02d}",
            "name": str(item.get("name") or "LLM 候选口径")[:80],
            "table": item.get("table"),
            "rule": str(item.get("rule") or "")[:500],
            "evidence": item.get("evidence"),
            "source": f"llm:{model}",
            "status": "candidate",
            "needs_human": True,
            "confidence": "low",
        })
    return out, warnings


def cold_start(
    card: dict,
    *,
    history_sql: list[str] | None = None,
    use_llm: bool = False,
    model: str = "deepseek-chat",
) -> dict:
    base = _heuristic(card)
    warnings: list[str] = []
    calibers = list(base["calibers"])
    if history_sql:
        hist, warn = _history(history_sql, card["source"].get("dialect") or "sqlite")
        calibers.extend(hist)
        warnings.extend(warn)

    if use_llm:
        llm, warn = _llm_candidates(card, model=model)
        base["metrics"].extend(llm.get("metrics") or [])
        calibers.extend(llm.get("calibers") or [])
        warnings.extend(warn)

    result = {
        "version": 1,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": {
            "name": card["source"]["name"],
            "domain": card["source"].get("domain") or "",
            "backend": card["source"].get("backend"),
            "dialect": card["source"].get("dialect"),
        },
        "metrics": base["metrics"],
        "dimensions": base["dimensions"],
        "calibers": calibers,
        "warnings": warnings,
        "summary": {
            "metrics": len(base["metrics"]),
            "dimensions": len(base["dimensions"]),
            "calibers": len(calibers),
            "confirmed": 0,
            "needs_human": sum(1 for x in base["metrics"] + base["dimensions"] + calibers if x.get("needs_human")),
        },
    }
    return result


def confirm(candidates: dict, ids: list[str] | None = None, *, all_items: bool = False) -> dict:
    """人工确认：把指定 id（或全部）的 status 置为 confirmed。"""
    wanted = set(ids or [])
    for group in ("metrics", "dimensions", "calibers"):
        for item in candidates.get(group, []):
            if all_items or item.get("id") in wanted:
                item["status"] = "confirmed"
                item["needs_human"] = False
                item["confirmed_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    candidates["summary"]["confirmed"] = sum(
        1 for group in ("metrics", "dimensions", "calibers")
        for item in candidates.get(group, []) if item.get("status") == "confirmed"
    )
    return candidates


def to_glossary(candidates: dict, *, name: str, only_confirmed: bool = True) -> list[dict]:
    """导出成 v3.4 glossary 格式（id/metric/rule/pitfall/aliases/source）。"""
    out: list[dict] = []
    for item in candidates.get("calibers", []):
        if only_confirmed and item.get("status") != "confirmed":
            continue
        evidence = item.get("evidence")
        pitfall = ""
        if isinstance(evidence, dict):
            pitfall = json.dumps(evidence, ensure_ascii=False)[:300]
        out.append({
            "id": item.get("id", f"cal.{len(out)}"),
            "metric": item.get("name") or item.get("id"),
            "rule": item.get("rule") or "",
            "pitfall": pitfall,
            "aliases": [],
            "source": item.get("source") or "coldstart",
        })
    for item in candidates.get("metrics", []):
        if only_confirmed and item.get("status") != "confirmed":
            continue
        out.append({
            "id": item.get("id", f"metric.{len(out)}"),
            "metric": item.get("name") or item.get("id"),
            "rule": item.get("definition") or item.get("rule") or "",
            "pitfall": f"表 {item.get('table')}；聚合方式需业务确认",
            "aliases": [],
            "source": item.get("source") or "coldstart",
        })
    return out


_CONFIDENCE_NUM = {"high": 0.85, "medium": 0.70, "low": 0.50,
                   "高": 0.85, "中": 0.70, "低": 0.50}


def _v2_evidence(table: str, evidence: Any) -> list[dict]:
    """把冷启动的结构化证据拆成 v2 的证据项，不再塞进 pitfall 字符串。

    v1 把 evidence 用 json.dumps 压进 pitfall，提示词里分不清「坑」和「依据」；
    v2 让证据独立成列表，渲染时每轮最多带 3 条。
    """
    if not evidence:
        return []
    if not isinstance(evidence, dict):
        return [{"kind": "note", "ref": str(evidence)[:300]}]
    prefix = f"{table}：" if table else ""
    if "column" in evidence and "value" in evidence:
        ref = prefix + f"{evidence['column']} = {evidence['value']}"
        if evidence.get("count") is not None:
            ref += f"（历史 SQL 出现 {evidence['count']} 次）"
        return [{"kind": "query", "ref": ref}]
    if "rows" in evidence:
        ref = prefix + (f"共 {evidence['rows']} 行" if evidence.get("rows") is not None else "行数未知")
        if evidence.get("comment"):
            ref += f"；{evidence['comment']}"
        return [{"kind": "measure", "ref": ref}]
    labels = {
        "agg": "聚合", "cardinality": "基数", "null_rate": "空值率", "null_count": "空值数",
        "type": "类型", "min": "最小", "max": "最大", "top_values": "枚举",
        "numeric_columns": "数值列",
    }
    if isinstance(evidence.get("top_values"), list):
        vals = []
        for v in evidence["top_values"][:6]:
            if isinstance(v, dict):
                ratio = v.get("ratio")
                vals.append(f"{v.get('value')}（{ratio:.1%}）" if isinstance(ratio, (int, float)) else str(v.get("value")))
            else:
                vals.append(str(v))
        rest = [
            f"{labels.get(k, k)}={v}" for k, v in evidence.items()
            if k != "top_values" and v not in (None, "", [], {})
        ]
        ref = prefix + "枚举：" + "、".join(vals)
        if rest:
            ref += "；" + "，".join(rest)
        return [{"kind": "column", "ref": ref[:300]}]
    parts = [f"{labels.get(k, k)}={v}" for k, v in evidence.items() if v not in (None, "", [], {})]
    if not parts:
        return []
    kind = "measure" if any(k in evidence for k in ("agg", "min", "max", "null_rate", "cardinality")) else "column"
    return [{"kind": kind, "ref": (prefix + "，".join(parts))[:300]}]


def to_pack_glossary(candidates: dict, *, name: str, only_confirmed: bool = True) -> list[dict]:
    """导出 pack v2 口径：evidence 独立、带别名/置信/版本，供 pack 构建器直接吃。"""
    out: list[dict] = []

    def _entry(item: dict, *, rule: str, pitfall: str) -> dict:
        conf = item.get("confidence", "medium")
        if isinstance(conf, str):
            conf = _CONFIDENCE_NUM.get(conf.strip().lower(), 0.70)
        return {
            "id": item.get("id", f"cal.{len(out)}"),
            "metric": item.get("name") or item.get("id"),
            "rule": rule,
            "pitfall": pitfall,
            "aliases": list(item.get("aliases") or []),
            "evidence": _v2_evidence(item.get("table") or "", item.get("evidence")),
            "confidence": round(float(conf), 2),
            "version": "2.0",
            "source": item.get("source") or "coldstart",
        }

    for item in candidates.get("calibers", []):
        if only_confirmed and item.get("status") != "confirmed":
            continue
        out.append(_entry(item, rule=item.get("rule") or "", pitfall=""))
    for item in candidates.get("metrics", []):
        if only_confirmed and item.get("status") != "confirmed":
            continue
        table = item.get("table")
        out.append(_entry(
            item,
            rule=item.get("definition") or item.get("rule") or "",
            pitfall=f"表 {table}；聚合方式需业务确认" if table else "聚合方式需业务确认",
        ))
    return out


def _unused(payload: Any) -> None:  # pragma: no cover - 保留给后续扩展
    return None
