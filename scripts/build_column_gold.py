# -*- coding: utf-8 -*-
"""scripts/build_column_gold.py —— 生成列级检索的金标（eval/column_gold.json）

做法：只收有 `reference_sql` 的题（无 SQL 的澄清/缺字段题没有「该用哪些列」可言），
用 sqlglot 解析，抽出所有列引用，再过滤出「确实存在于该题金标表里的列」
（`eval/table_gold.json` 已给出 gold_tables）——这样自然排除了别名（gmv / month / rn）
和聚合别名，剩下的就是写这条 SQL 真正需要的底层列。

跨表同名（order_status 在多个视图/表里都有）按「同名列」去重，评测只看列名集合，
不看具体哪张表的哪一列——因为 join 之后两列同源，业务上没有区别。

跑法：
    python scripts/build_column_gold.py
"""

import json
import sqlite3
import sys
from pathlib import Path

import sqlglot
from sqlglot import exp

ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("D:/工作区/03_代码项目/sqlaudit/eval")
TABLE_GOLD = ROOT / "eval" / "table_gold.json"
OUT = ROOT / "eval" / "column_gold.json"

DOMAINS = [
    ("olist", "questions.json", ROOT / "olist.db"),
    ("olist", "questions_gen.json", ROOT / "olist.db"),
    ("jaffle", "questions_jaffle.json", ROOT / "demo/jaffle_shop.db"),
]


def columns_of(db_path: Path, tables: list[str]) -> set[str]:
    conn = sqlite3.connect(str(db_path))
    try:
        out = set()
        for t in tables:
            out |= {r[1].lower() for r in conn.execute(f"PRAGMA table_info({t})")}
        return out
    finally:
        conn.close()


def columns_in_sql(sql: str) -> set[str]:
    tree = sqlglot.parse_one(sql, read="sqlite")
    return {c.name.lower() for c in tree.find_all(exp.Column) if c.name}


def main() -> None:
    table_gold = json.loads(TABLE_GOLD.read_text(encoding="utf-8"))["items"]
    by_id = {g["id"]: g for g in table_gold}

    out, skipped = [], []
    for domain, qfile, db in DOMAINS:
        qs = json.loads((EVAL_DIR / qfile).read_text(encoding="utf-8"))["questions"]
        for q in qs:
            sql = q.get("reference_sql")
            if not sql or q["id"] not in by_id:
                skipped.append(q["id"])
                continue
            gold_tables = by_id[q["id"]]["gold_tables"]
            known = columns_of(db, gold_tables)
            cols = sorted(columns_in_sql(sql) & known)
            if not cols:
                skipped.append(q["id"])
                continue
            out.append({
                "id": q["id"],
                "domain": domain,
                "question": q["question"],
                "gold_tables": gold_tables,
                "gold_columns": cols,
            })

    payload = {
        "meta": {
            "note": "列级检索金标。只收有 reference_sql 的题；列 = sqlglot 抽出的列引用 ∩ 金标表的真实列（排除别名）。",
            "skipped": sorted(skipped),
            "skipped_reason": "无 reference_sql（澄清/缺字段/写操作题），没有客观的「该用哪些列」",
            "count": len(out),
        },
        "items": out,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"写出 {OUT}：{len(out)} 题；跳过 {len(skipped)} 题")


if __name__ == "__main__":
    main()
