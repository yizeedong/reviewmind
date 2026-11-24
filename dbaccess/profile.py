# -*- coding: utf-8 -*-
"""schema 画像：把「一个陌生的库」压成模型和人都能读的 schema_card。

产出两样东西：
- `schema_card.json`：完整结构（表、列、类型、主外键、空值率、基数、枚举 top-20、
  样例 3 行、时间范围、敏感列标记），供冷启动 / 审计 / 二次开发用；
- 每表 ≤40 行文本：给提示词按需注入，避免把整库 DDL 塞进上下文。

画像只做只读查询：每表一条 COUNT(*) + 一条 LIMIT 采样，统计量在 pandas 里算，
不逐列发 SQL（否则 100 列的表要发 100 条查询，接入直接超时）。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pandas as pd
import sqlalchemy as sa

from .connector import Connector

# 列名命中即按敏感列处理；用户显式给的清单会并进来
SENSITIVE_PATTERNS = [
    r"phone", r"mobile", r"tel(ephone)?", r"e[_-]?mail", r"address", r"addr",
    r"id[_-]?card", r"identity", r"passport", r"ssn", r"bank", r"card[_-]?no",
    r"credit[_-]?card", r"postal", r"zip", r"latitude", r"longitude", r"\blat\b", r"\blon\b",
    r"ip[_-]?addr", r"real[_-]?name", r"full[_-]?name",
    r"电话", r"手机", r"邮箱", r"地址", r"身份证", r"银行卡", r"姓名", r"真实姓名",
]
_SENSITIVE_RE = re.compile("|".join(SENSITIVE_PATTERNS), re.IGNORECASE)

_AGG_HINT = re.compile(r"(amount|value|price|cost|revenue|sales|qty|quantity|count|total|fee|tax|discount|gmv)", re.I)

MAX_TABLE_TEXT_LINES = 40


@dataclass
class ProfileOptions:
    sample: int = 5000
    row_cap: int = 200_000
    random_sample_max_rows: int = 200_000
    sensitive: list[str] | None = None
    # 误判豁免：显式列名不进卡片（优先于正则），也优先于 sensitive 清单之外的正则命中
    sensitive_exclude: list[str] | None = None

    def is_sensitive(self, column: str) -> bool:
        name = column.lower()
        for item in self.sensitive or []:
            if name == item.lower():
                return True
        for item in self.sensitive_exclude or []:
            if name == item.lower():
                return False
        return bool(_SENSITIVE_RE.search(column))


def _json_safe(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (datetime, date, pd.Timestamp)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (bytes, bytearray)):
        return f"<{len(value)} bytes>"
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    return value


def _quote(connector: Connector, name: str) -> str:
    return connector.engine.dialect.identifier_preparer.quote(name)


def _read_sample(connector: Connector, table: str, n: int, row_count: int | None, opts: ProfileOptions) -> tuple[pd.DataFrame, bool]:
    qt = _quote(connector, table)
    order = ""
    if row_count and row_count > n and row_count <= opts.random_sample_max_rows:
        order = " ORDER BY RANDOM()" if connector.backend == "sqlite" else " ORDER BY RAND()"
    sql = f"SELECT * FROM {qt}{order} LIMIT {int(n)}"
    try:
        with connector.engine.connect() as conn:
            result = conn.exec_driver_sql(sql)
            columns = [str(c) for c in result.keys()]
            rows = result.fetchmany(int(n))
            result.close()
        return pd.DataFrame(rows, columns=columns), True
    except Exception:
        return pd.DataFrame(), False


def _row_count(connector: Connector, table: str) -> int | None:
    try:
        with connector.engine.connect() as conn:
            return int(conn.exec_driver_sql(f"SELECT COUNT(*) FROM {_quote(connector, table)}").scalar())
    except Exception:
        return None


def _column_stats(series: pd.Series) -> dict:
    n = int(len(series))
    nulls = int(series.isna().sum())
    stats: dict[str, Any] = {
        "null_rate": round(nulls / n, 4) if n else None,
        "null_count": nulls,
        "cardinality": int(series.nunique(dropna=True)) if n else None,
    }
    non_null = series.dropna()
    if non_null.empty:
        return stats

    if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
        stats["min"] = _json_safe(non_null.min())
        stats["max"] = _json_safe(non_null.max())
        stats["mean"] = _json_safe(round(float(non_null.mean()), 4)) if len(non_null) else None
    elif pd.api.types.is_bool_dtype(series):
        pass  # 布尔列走枚举
    else:
        parsed = pd.to_datetime(non_null, errors="coerce", format="mixed")
        if parsed.notna().mean() >= 0.8:
            stats["min"] = _json_safe(parsed.min())
            stats["max"] = _json_safe(parsed.max())
            stats["time"] = True

    cardinality = stats.get("cardinality") or 0
    if 2 <= cardinality <= 50:
        counts = non_null.astype(str).value_counts().head(20)
        total = int(non_null.shape[0])
        stats["top_values"] = [
            {"value": k[:80], "count": int(v), "ratio": round(v / total, 4)}
            for k, v in counts.items()
        ]
    return stats


def _sample_rows(df: pd.DataFrame, opts: ProfileOptions, limit: int = 3) -> list[dict]:
    if df.empty:
        return []
    rows: list[dict] = []
    for rec in df.head(limit).to_dict("records"):
        clean: dict[str, Any] = {}
        for key, value in rec.items():
            if opts.is_sensitive(str(key)):
                continue  # 敏感列整列不进卡片，连键名也不出现
            clean[str(key)] = _json_safe(value)
        rows.append(clean)
    return rows


def _table_text(table: dict) -> str:
    """把一张表压成 ≤40 行文本。"""
    lines: list[str] = []
    kind = "视图" if table["kind"] == "view" else "表"
    row_count = table.get("row_count")
    count_str = f"{row_count:,} 行" if isinstance(row_count, int) else "行数未知"
    sample_str = f"采样 {table['sampled_rows']:,}" if table.get("sampled") else "全量"
    lines.append(f"## {table['name']}（{kind}，{count_str}，{sample_str}）")
    if table.get("comment"):
        lines.append(f"注释：{table['comment'][:160]}")

    cols = [c for c in table["columns"] if not c.get("sensitive")]
    hidden = len(table["columns"]) - len(cols)
    shown = cols
    # 行预算：表头 1 + 注释 0/1 + 时间/外键/样例最多 4 行
    max_cols = MAX_TABLE_TEXT_LINES - 6
    if len(cols) > max_cols:
        shown = cols[:max_cols]
    for col in shown:
        bits = [col["name"], col["type"] or "(无类型)"]
        if col.get("primary_key"):
            bits.append("PK")
        if col.get("foreign_key"):
            bits.append("FK")
        if col.get("null_rate") is not None:
            bits.append(f"空 {col['null_rate'] * 100:.1f}%")
        if col.get("cardinality") is not None:
            bits.append(f"基数 {col['cardinality']:,}")
        if col.get("top_values"):
            vals = "、".join(f"{v['value']} {v['ratio'] * 100:.1f}%" for v in col["top_values"][:8])
            bits.append(f"取值：{vals}")
        elif col.get("min") is not None and col.get("max") is not None:
            bits.append(f"范围 {col['min']} ~ {col['max']}")
        lines.append("- " + " · ".join(str(b) for b in bits))
    if len(cols) > len(shown):
        lines.append(f"- …另有 {len(cols) - len(shown)} 列未展示（见 schema_card.json）")
    if hidden:
        lines.append(f"- 已隐藏 {hidden} 个敏感列")

    time_cols = [c["name"] for c in table["columns"] if c.get("min") and c.get("max") and _looks_time(c.get("type", ""))]
    if time_cols:
        ranges = "；".join(
            f"{c['name']} {c['min']} ~ {c['max']}"
            for c in table["columns"]
            if c["name"] in time_cols
        )
        lines.append("时间范围：" + ranges[:200])
    if table.get("foreign_keys"):
        fk = "；".join(
            f"{'、'.join(f['columns'])} → {f['referred_table']}.{'、'.join(f['referred_columns'])}"
            for f in table["foreign_keys"][:5]
        )
        lines.append("外键：" + fk[:200])
    if table.get("sample_rows"):
        lines.append("样例行：" + str(table["sample_rows"][0])[:300])

    if len(lines) > MAX_TABLE_TEXT_LINES:
        lines = lines[: MAX_TABLE_TEXT_LINES - 1] + [f"- …（已截断，共 {len(lines)} 行）"]
    return "\n".join(lines)


def _looks_time(type_str: str) -> bool:
    t = (type_str or "").lower()
    return any(k in t for k in ("date", "time", "timestamp"))


def profile_database(connector: Connector, opts: ProfileOptions | None = None) -> dict:
    opts = opts or ProfileOptions()
    # 数据源上声明的敏感列/豁免列，默认就生效；显式传 opts 时以 opts 为准
    if opts.sensitive is None:
        opts.sensitive = list(connector.source.sensitive_columns or [])
    if opts.sensitive_exclude is None:
        opts.sensitive_exclude = list(connector.source.sensitive_exclude or [])
    inspector = sa.inspect(connector.engine)
    schema = inspector.default_schema_name

    table_names = [t for t in inspector.get_table_names(schema=schema) if not t.startswith("sqlite_")]
    view_names = [v for v in inspector.get_view_names(schema=schema) if not v.startswith("sqlite_")]
    names = [(n, "table") for n in table_names] + [(n, "view") for n in view_names]

    allow = {t.lower() for t in (connector.source.schema_allowlist or [])}
    if allow:
        names = [(n, k) for n, k in names if n.lower() in allow]
    names = names[:200]

    tables: list[dict] = []
    for name, kind in names:
        row_count = _row_count(connector, name)
        sample_n = min(opts.sample, row_count) if row_count else opts.sample
        df, sample_ok = _read_sample(connector, name, sample_n, row_count, opts)
        sampled = sample_ok and (row_count is None or row_count > len(df))

        try:
            cols_meta = inspector.get_columns(name, schema=schema)
        except Exception:
            cols_meta = []
        try:
            pk = set(inspector.get_pk_constraint(name, schema=schema).get("constrained_columns") or [])
        except Exception:
            pk = set()
        try:
            fks = inspector.get_foreign_keys(name, schema=schema)
        except Exception:
            fks = []
        fk_cols = {c for f in fks for c in (f.get("constrained_columns") or [])}
        try:
            indexes = inspector.get_indexes(name, schema=schema)
        except Exception:
            indexes = []
        try:
            comment = (inspector.get_table_comment(name, schema=schema) or {}).get("text") or ""
        except Exception:
            comment = ""

        fk_by_col: dict[str, str] = {}
        for f in fks:
            for local in f.get("constrained_columns") or []:
                fk_by_col[local] = f"{f.get('referred_table')}.{'、'.join(f.get('referred_columns') or [])}"

        columns: list[dict] = []
        for meta in cols_meta:
            cname = meta["name"]
            sensitive = opts.is_sensitive(cname)
            col = {
                "name": cname,
                "type": str(meta.get("type") or ""),
                "nullable": bool(meta.get("nullable", True)),
                "default": _json_safe(meta.get("default")),
                "comment": (meta.get("comment") or "")[:300],
                "primary_key": cname in pk,
                "foreign_key": fk_by_col.get(cname),
                "sensitive": sensitive,
            }
            if not sensitive and cname in df.columns:
                col.update(_column_stats(df[cname]))
            columns.append(col)

        tables.append({
            "name": name,
            "kind": kind,
            "comment": comment,
            "row_count": row_count,
            "sampled": sampled,
            "sampled_rows": int(len(df)),
            "columns": columns,
            "foreign_keys": [
                {
                    "columns": f.get("constrained_columns") or [],
                    "referred_table": f.get("referred_table"),
                    "referred_columns": f.get("referred_columns") or [],
                }
                for f in fks
            ],
            "indexes": [
                {"name": i.get("name"), "columns": i.get("column_names") or [], "unique": bool(i.get("unique"))}
                for i in indexes
            ],
            "sample_rows": _sample_rows(df, opts),
        })

    card = {
        "version": 1,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": {
            "name": connector.source.name,
            "backend": connector.backend,
            "dialect": connector.dialect,
            "server_version": connector._server_version,
            "domain": connector.source.domain,
            "url": _redacted(connector.source.url),
            "sensitive_columns": list(connector.source.sensitive_columns),
            "allowlist": list(connector.source.schema_allowlist),
        },
        "stats": {
            "table_count": len([t for t in tables if t["kind"] == "table"]),
            "view_count": len([t for t in tables if t["kind"] == "view"]),
            "profiled_tables": len(tables),
        },
        "tables": tables,
    }
    for table in tables:
        table["text"] = _table_text(table)
    card["text"] = _render_card_text(card)
    return card


def _redacted(url: str) -> str:
    from .config import redacted_url

    return redacted_url(url)


def _render_card_text(card: dict) -> str:
    src = card["source"]
    head = [
        f"# 数据库画像：{src['name']}（{src['backend']} {src['server_version']}）",
        f"业务域：{src['domain'] or '未填写'}",
        f"对象：{card['stats']['table_count']} 张表、{card['stats']['view_count']} 个视图；"
        f"画像时间 {card['generated_at']}",
        "说明：以下内容由程序自动画像，口径仍需人工确认（见 glossary_candidates.json）。",
    ]
    return "\n".join(head + [line for t in card["tables"] for line in ("", t["text"])])


def card_to_json(card: dict) -> str:
    import json

    return json.dumps(card, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    from .config import DataSource

    src = DataSource.from_inputs("sqlite:///olist.db", "巴西电商")
    with Connector(src) as c:
        card = profile_database(c, ProfileOptions(sample=3000))
        print(card["text"][:3000])
        print("...")
        print("tables:", [t["name"] for t in card["tables"]])
