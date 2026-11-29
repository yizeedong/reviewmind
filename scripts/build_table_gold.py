# -*- coding: utf-8 -*-
"""scripts/build_table_gold.py —— 生成表级检索的金标（eval/table_gold.json）

金标来源两条，逐题标注来源，评测报告里分开统计：
1) auto：题目有 reference_sql，从 FROM/JOIN 里抽出真实用到的表（排除 CTE 名）。
2) manual：题目没有标准 SQL（判分口径是 manual/clarify），但问题本身明确需要哪张表，
   由人按题面 + judge_note 标注。

不收录的题：写操作/元数据/纯澄清题（E1-E4、J15、JF15）和「字段根本不存在、表也无法
唯一确定」的题（H1 渠道、H2 会员等级、H3 年龄）——这些题考的是拒绝与澄清，不是选表，
放进来只会污染 recall。

跑法：
    python scripts/build_table_gold.py
"""

import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("D:/工作区/03_代码项目/sqlaudit/eval")
OUT = ROOT / "eval" / "table_gold.json"

# 无标准 SQL、但选表明确的人工标注（按题面语义）
MANUAL = {
    "olist": {
        "C3": ["order_metrics"],   # 去年 GMV
        "C4": ["order_metrics"],   # 高价值订单（客单价）
        "G1": ["order_metrics"],   # 最近一年 GMV
        "G2": ["order_item_metrics"],  # 评分最高的商品（商品/类目维度）
        "G3": ["order_metrics"],   # 去年比前年增长（GMV）
        "G4": ["order_item_metrics"],  # 哪些类目卖得最好
        "J11": ["order_metrics"],  # 今年上半年 GMV 同比
        "J12": ["order_metrics"],  # 哪个州表现最好（州在 order_metrics.customer_state）
        "J14": ["products"],       # 商品平均重量（product_weight_g 在 products）
    },
    "jaffle": {
        "JF11": ["orders"],            # 今年上半年销售额同比
        "JF12": ["orders", "stores"],  # 哪个门店表现最好
        "JF13": ["products"],          # 商品平均重量（jaffle 无重量字段，但表是 products）
        "JF14": ["orders"],            # 各退货原因占比（status='returned' 在 orders）
    },
}

DROP = {"E1", "E2", "E3", "E4", "J15", "JF15", "H1", "H2", "H3"}

_TABLE_REF = re.compile(r"\b(?:from|join)\s+([A-Za-z_][A-Za-z0-9_]*)", re.I)
_CTE = re.compile(r"\b(?:with|,)\s*([A-Za-z_][A-Za-z0-9_]*)\s+as\s*\(", re.I)


def objects(db_path: Path) -> set[str]:
    conn = sqlite3.connect(str(db_path))
    try:
        return {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    finally:
        conn.close()


def tables_in_sql(sql: str, known: set[str]) -> list[str]:
    ctes = {c.lower() for c in _CTE.findall(sql)}
    refs = {t.lower() for t in _TABLE_REF.findall(sql)}
    return sorted((refs - ctes) & {k.lower() for k in known})


def main() -> None:
    domains = [
        ("olist", EVAL_DIR / "questions.json", ROOT / "olist.db"),
        ("olist", EVAL_DIR / "questions_gen.json", ROOT / "olist.db"),
        ("jaffle", EVAL_DIR / "questions_jaffle.json", ROOT / "demo/jaffle_shop.db"),
    ]

    out, skipped = [], []
    for domain, qfile, db in domains:
        known = objects(db)
        for q in json.loads(qfile.read_text(encoding="utf-8"))["questions"]:
            qid = q["id"]
            if qid in DROP:
                skipped.append(qid)
                continue
            sql = q.get("reference_sql")
            if sql:
                gold, source = tables_in_sql(sql, known), "auto"
            else:
                gold, source = MANUAL.get(domain, {}).get(qid, []), "manual"
            if not gold:
                raise SystemExit(f"{qid} 没有金标：既无 reference_sql 也不在 MANUAL 里")
            out.append({
                "id": qid,
                "domain": domain,
                "question": q["question"],
                "gold_tables": gold,
                "source": source,
            })

    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "meta": {
            "note": "表级检索金标。auto=从 reference_sql 的 FROM/JOIN 抽取；manual=无标准 SQL 时按题面人工标注。",
            "excluded": sorted(skipped),
            "excluded_reason": "写操作/元数据/纯澄清题，以及字段不存在且表无法唯一确定的题（考拒绝与澄清，不考选表）",
            "count": len(out),
        },
        "items": out,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"写出 {OUT}：{len(out)} 题（auto={sum(1 for x in out if x['source']=='auto')}，"
          f"manual={sum(1 for x in out if x['source']=='manual')}），排除 {sorted(skipped)}")


if __name__ == "__main__":
    main()
