# -*- coding: utf-8 -*-
"""把一个域打成一个 pack（v4 架构 §2.2 的 6 件套 + pack.json）。

用法（首域）：
    python scripts/build_pack.py --pack pack/olist

输入（pack 目录里已有的两件「人写的」资产）：
    glossary.json    口径条目（v2：evidence/confidence/version）
    join_graph.json  连接关系（edges 只要写连接键，基数由本脚本按库复算）

其余四件由脚本从已有产物推导，不手抄：
    schema_card.json   ← out/olist/schema_card.json（dbaccess/profile.py 产出）
    data_calendar.json ← 时间列的实际月覆盖（哪几个月没数据、哪几个月是断崖）
    dialect_profile.json ← 在真库上探一遍能力（cte/窗口/strftime/json/ilike）
    question_suite.json ← eval/table_gold.json + 两套留出集

最后写 pack.json：逐文件 sha256 + schema/glossary 内容哈希 + 变更日志。
哈希只对「结构」和「口径内容」取，不含行数/空值率，否则每天都会漂移、告警就没人看了。

刻意不做：
- 不连生产库跑统计（只吃画像卡与本地只读库），避免打包动作影响线上；
- 不自动改人的口径文本（只补证据与置信），口径写错要人改。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from semantic.pack import (  # noqa: E402
    PACK_FORMAT,
    PACK_VERSION,
    REQUIRED_FILES,
    file_sha256,
    glossary_digest,
    normalize_glossary,
    schema_digest,
)

MIN_MONTH_ROWS = 30   # 一个月少于这么多单视为「基本没数据」（与 coverage.py 一致）


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, obj) -> None:
    """固定写 LF：包内文件要跨机器重建出同样的 sha256，不能被 Windows 的默认换行改掉。"""
    path.write_bytes((json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


# ---------------------------------------------------------------------------
# join_graph
# ---------------------------------------------------------------------------

def build_join_graph(edges_src: list[dict], card: dict, db_path: str | None) -> dict:
    """把「只写了连接键」的边补成带基数的边。

    基数靠库里实测：child 键的去重数 vs 行数 → 一对一/多对一；
    再看 parent 平均每个键挂几个 child → 扇出（join 后会翻倍的地方）。
    没有库（只吃卡片）时标注 cardinality=unknown，不猜。
    """
    tables = {t["name"]: t for t in card.get("tables") or []}
    rows = {name: t.get("row_count") for name, t in tables.items()}
    conn = sqlite3.connect(db_path) if db_path else None
    edges = []
    for e in edges_src:
        child, ckey = e["child"], e["child_key"]
        parent, pkey = e["parent"], e["parent_key"]
        for name, key in ((child, ckey), (parent, pkey)):
            if name not in tables:
                raise SystemExit(f"join_graph：{name} 不在画像卡里（{sorted(tables)[:6]}…）")
            cols = {c["name"] for c in tables[name].get("columns") or []}
            if key not in cols:
                raise SystemExit(f"join_graph：{name} 没有列 {key}")

        cardinality, child_avg, parent_mult, keys = "unknown", None, None, {}
        if conn is not None:
            try:
                n_child = conn.execute(f'SELECT COUNT(*) FROM "{child}"').fetchone()[0]
                n_child_keys = conn.execute(
                    f'SELECT COUNT(DISTINCT "{ckey}") FROM "{child}" WHERE "{ckey}" IS NOT NULL'
                ).fetchone()[0]
                n_parent = conn.execute(f'SELECT COUNT(*) FROM "{parent}"').fetchone()[0]
                n_parent_keys = conn.execute(
                    f'SELECT COUNT(DISTINCT "{pkey}") FROM "{parent}" WHERE "{pkey}" IS NOT NULL'
                ).fetchone()[0]
                child_unique = n_child_keys == n_child
                parent_unique = n_parent_keys == n_parent
                if child_unique and parent_unique:
                    cardinality = "one_to_one"
                elif parent_unique:
                    cardinality = "many_to_one"
                elif child_unique:
                    cardinality = "one_to_many"
                else:
                    cardinality = "many_to_many"
                # 子表 → 父表：一行子表能匹配几行父表（父键唯一时恒为 1，不放大）
                if n_parent_keys:
                    parent_mult = round(n_parent / n_parent_keys, 2)
                # 父表 → 子表：一个父键平均挂几行子表（一对多时 >1，是设计如此）
                if n_child_keys:
                    child_avg = round(n_child / n_child_keys, 2)
                keys = {
                    "child_rows": n_child, "child_keys": n_child_keys,
                    "parent_rows": n_parent, "parent_keys": n_parent_keys,
                }
            except sqlite3.Error as exc:
                print(f"[warn] {child}.{ckey} 基数算不出来：{exc}")
        item = {
            "child": child, "child_key": ckey,
            "parent": parent, "parent_key": pkey,
            "cardinality": cardinality,
        }
        if keys:
            item.update(keys)
        if child_avg is not None:
            item["avg_children_per_key"] = child_avg
        if parent_mult is not None:
            item["rows_per_parent_key"] = parent_mult
        note = e.get("note")
        if note:
            item["note"] = note
        edges.append(item)
    if conn is not None:
        conn.close()

    warnings = []
    for e in edges:
        if e.get("rows_per_parent_key", 1) > 1.2:
            warnings.append(
                f"{e['child']} → {e['parent']}：{e['parent_key']} 在父表不唯一"
                f"（平均 {e['rows_per_parent_key']} 行），join 会放大结果"
            )
        if e.get("avg_children_per_key", 1) > 1.2:
            warnings.append(
                f"{e['parent']} → {e['child']}：一个 {e['parent_key']} 平均挂 "
                f"{e['avg_children_per_key']} 行 {e['child']}，先聚合再 join 才不会放大"
            )
    return {
        "version": 1,
        "nodes": [
            {"name": n, "kind": tables[n].get("kind"), "rows": rows.get(n)}
            for n in sorted(tables)
        ],
        "edges": edges,
        "fanout_warnings": warnings,
        "golden_paths": _golden_paths(edges),
    }


def _golden_paths(edges: list[dict]) -> list[dict]:
    """推荐 join 路径：只列「视图挡住的原表关系」，让模型别自己瞎连。"""
    by_pair = {(e["child"], e["parent"]): e for e in edges}
    paths = []
    for (child, parent), e in sorted(by_pair.items()):
        paths.append({
            "from": child, "to": parent,
            "on": f"{child}.{e['child_key']} = {parent}.{e['parent_key']}",
            "cardinality": e["cardinality"],
        })
    return paths


# ---------------------------------------------------------------------------
# data_calendar
# ---------------------------------------------------------------------------

def _pick_time_column(card: dict) -> tuple[str, str]:
    """挑一个「最像业务时间」的时间列：名字带 purchase/created 的优先，其次任意 date/time。"""
    best = None
    for t in card.get("tables") or []:
        for c in t.get("columns") or []:
            name = str(c.get("name", "")).lower()
            if not ("date" in name or "time" in name):
                continue
            score = 0
            if "purchase" in name:
                score += 3
            elif "created" in name or "order" in name:
                score += 2
            if t.get("row_count"):
                score += 1
            if best is None or score > best[0]:
                best = (score, t["name"], c["name"])
    if best is None:
        raise SystemExit("画像卡里找不到时间列，data_calendar 无法生成")
    return best[1], best[2]


def build_calendar(card: dict, db_path: str) -> dict:
    table, col = _pick_time_column(card)
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            f'SELECT substr("{col}",1,7) ym, COUNT(*) n FROM "{table}" '
            f'WHERE "{col}" IS NOT NULL AND "{col}" <> \'\' GROUP BY ym ORDER BY ym'
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        return {"version": 1, "table": table, "column": col, "months": [], "warnings": ["时间列全空"]}

    counts = {ym: n for ym, n in rows}
    first, last = rows[0][0], rows[-1][0]
    # 补齐区间内所有月份，缺的记 0（断崖与整月缺失是两回事，都要报）
    y0, m0 = int(first[:4]), int(first[5:7])
    y1, m1 = int(last[:4]), int(last[5:7])
    months, missing, low = [], [], []
    y, m = y0, m0
    while (y, m) <= (y1, m1):
        ym = f"{y:04d}-{m:02d}"
        n = counts.get(ym, 0)
        months.append({"month": ym, "rows": n})
        if n == 0:
            missing.append(ym)
        elif n < MIN_MONTH_ROWS:
            low.append(ym)
        m += 1
        if m == 13:
            y, m = y + 1, 1

    warnings = []
    if missing:
        warnings.append(f"{len(missing)} 个月整月无数据：{'、'.join(missing)}")
    if low:
        warnings.append(f"低于 {MIN_MONTH_ROWS} 单的断崖月：{'、'.join(low)}")
    returns_ = {
        "version": 1,
        "table": table,
        "column": col,
        "timezone": "库内时间戳未标注时区，按业务时区解释；跨时区对齐要显式换算",
        "coverage": {"first": first, "last": last, "months": len(months)},
        "freshness_days": None,
        "months": months,
        "missing_months": missing,
        "low_months": low,
        "min_month_rows": MIN_MONTH_ROWS,
        "warnings": warnings,
    }
    return returns_


# ---------------------------------------------------------------------------
# dialect_profile
# ---------------------------------------------------------------------------

CAPS = {
    "cte": "WITH x AS (SELECT 1 AS a) SELECT * FROM x",
    "window": "SELECT ROW_NUMBER() OVER (ORDER BY 1)",
    "strftime": "SELECT strftime('%Y', '2020-01-01')",
    "json": "SELECT json_valid('{}')",
    "ilike": "SELECT 'a' ILIKE 'a'",
    "date_trunc": "SELECT date_trunc('month', '2020-01-01')",
}

FALLBACK = {
    "ilike": "用 LOWER(col) LIKE LOWER('%x%')",
    "date_trunc": "用 strftime('%Y-%m', col) 或 substr(col,1,7)",
    "json": "不可用：把 JSON 当 TEXT 用 LIKE/substr 处理",
    "strftime": "用 substr(col,1,10) 取日期",
}


def build_dialect_profile(dialect: str, db_path: str | None) -> dict:
    caps = {}
    if db_path and dialect == "sqlite":
        conn = sqlite3.connect(db_path)
        for name, sql in CAPS.items():
            try:
                conn.execute(sql)
                caps[name] = True
            except sqlite3.Error:
                caps[name] = False
        conn.close()
    else:
        # 非 sqlite 的库在这里不敢说「支持/不支持」，只给保守缺省
        caps = {k: None for k in CAPS}

    return {
        "version": 1,
        "dialect": dialect,
        "capabilities": caps,
        "fallbacks": {k: v for k, v in FALLBACK.items() if caps.get(k) is False},
        "identifier_quote": '"',
        "notes": [
            "capabilities 是在本包生成时的真库上探的，换库要重建包",
            "None 表示未探测（非 sqlite 后端），不要当成不支持",
        ],
    }


# ---------------------------------------------------------------------------
# question_suite
# ---------------------------------------------------------------------------

def build_question_suite(gold_files: list[tuple[str, Path]]) -> dict:
    splits, items = {}, []
    for split, path in gold_files:
        data = _read(path)
        its = data.get("items") if isinstance(data, dict) else data
        splits[split] = {"source": str(path.relative_to(ROOT)), "count": len(its)}
        for it in its:
            items.append({
                "id": it["id"],
                "split": split,
                "question": it["question"],
                "gold_tables": it.get("gold_tables") or [],
                "domain": it.get("domain"),
            })
    return {
        "version": 1,
        "scoring": "table_exact：预测的代表性表集合与 gold_tables 完全相等才算过；判分口径见 eval/table_gold.json 的 meta",
        "one_shot": [
            "holdout1 / holdout2 是一次性闸门：一经运行即作废，禁止据其结果回改检索词表后重跑",
        ],
        "splits": splits,
        "count": len(items),
        "items": items,
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", default=str(ROOT / "pack/olist"), help="pack 目录（里面已有人写的 glossary.json / join_graph.json）")
    ap.add_argument("--card", default=str(ROOT / "out/olist/schema_card.json"))
    ap.add_argument("--db", default=str(ROOT / "olist.db"))
    ap.add_argument("--version", default=PACK_VERSION)
    ap.add_argument("--name", default="olist")
    ap.add_argument("--built-at", default=None)
    args = ap.parse_args()

    pack_dir = Path(args.pack)
    pack_dir.mkdir(parents=True, exist_ok=True)
    card = _read(Path(args.card))

    # 1. 口径：读人写的 v2 源，规范化（幂等）
    glossary_src = _read(pack_dir / "glossary.json")
    if isinstance(glossary_src, dict):
        glossary_src = glossary_src.get("items") or []
    glossary = normalize_glossary(glossary_src, version=args.version)
    _write(pack_dir / "glossary.json", glossary)

    # 2. schema_card：原样落盘（画像卡本身就是资产），但清掉机器相关路径以外的噪声
    _write(pack_dir / "schema_card.json", card)

    # 3. join_graph：补基数与扇出
    join_src = _read(pack_dir / "join_graph.json")
    edges_src = join_src.get("edges") if isinstance(join_src, dict) else join_src
    join_graph = build_join_graph(edges_src, card, args.db)
    _write(pack_dir / "join_graph.json", join_graph)

    # 4. 日历与方言
    calendar = build_calendar(card, args.db)
    _write(pack_dir / "data_calendar.json", calendar)
    dialect = build_dialect_profile(card["source"].get("dialect") or "sqlite", args.db)
    _write(pack_dir / "dialect_profile.json", dialect)

    # 5. 题集
    suite = build_question_suite([
        ("dev", ROOT / "eval/table_gold.json"),
        ("holdout1", ROOT / "eval/table_holdout.json"),
        ("holdout2", ROOT / "eval/table_holdout2.json"),
    ])
    _write(pack_dir / "question_suite.json", suite)

    # 6. pack.json：哈希 + 变更日志
    built_at = args.built_at or datetime.now().astimezone().isoformat(timespec="seconds")
    meta_path = pack_dir / "pack.json"
    old = _read(meta_path) if meta_path.exists() else None
    changelog = list((old or {}).get("changelog") or [])
    files = {
        name: {"sha256": file_sha256(pack_dir / name), "bytes": (pack_dir / name).stat().st_size}
        for name in REQUIRED_FILES
    }
    hashes = {
        "schema": schema_digest(card.get("tables") or []),
        "glossary": glossary_digest(glossary),
    }
    same = bool(old) and old.get("hashes") == hashes and all(
        (old.get("files") or {}).get(n, {}).get("sha256") == files[n]["sha256"] for n in files
    )
    if not same:
        changelog.append({
            "version": args.version,
            "at": built_at,
            "note": "重建：" + _diff_note(old, hashes, files),
        })

    meta = {
        "format": PACK_FORMAT,
        "version": args.version,
        "name": args.name,
        "domain": card.get("source", {}).get("domain") or "",
        "built_at": built_at,
        "source": {
            "card": str(Path(args.card).relative_to(ROOT)) if Path(args.card).is_relative_to(ROOT) else args.card,
            "db": args.db,
            "backend": card.get("source", {}).get("backend"),
            "dialect": card.get("source", {}).get("dialect"),
        },
        "stats": {
            "tables": card.get("stats", {}).get("table_count"),
            "views": card.get("stats", {}).get("view_count"),
            "glossary_items": len(glossary),
            "join_edges": len(join_graph["edges"]),
            "questions": suite["count"],
        },
        "hashes": hashes,
        "files": files,
        "changelog": changelog[-20:],
    }
    _write(meta_path, meta)

    print(f"pack 已生成：{pack_dir}")
    print(f"  口径 {len(glossary)} 条 / 连接 {len(join_graph['edges'])} 条 / 题 {suite['count']} 道")
    print(f"  schema_hash   {hashes['schema'][:16]}…")
    print(f"  glossary_hash {hashes['glossary'][:16]}…")
    if calendar.get("warnings"):
        for w in calendar["warnings"]:
            print(f"  [日历] {w}")
    for w in join_graph["fanout_warnings"]:
        print(f"  [扇出] {w}")
    return 0


def _diff_note(old, hashes, files) -> str:
    if not old:
        return "首次生成"
    parts = []
    if old.get("hashes", {}).get("schema") != hashes["schema"]:
        parts.append("schema 结构变了")
    if old.get("hashes", {}).get("glossary") != hashes["glossary"]:
        parts.append("口径内容变了")
    changed = [n for n in files if (old.get("files") or {}).get(n, {}).get("sha256") != files[n]["sha256"]]
    if changed and not parts:
        parts.append("文件内容变了：" + "、".join(changed))
    return "；".join(parts) or "无实质变更"


if __name__ == "__main__":
    raise SystemExit(main())
