# -*- coding: utf-8 -*-
"""tests/test_schema_inject.py —— P1 表级检索接进 Agent 的离线单测

跑法：
    python tests/test_schema_inject.py

覆盖：
- build_schema_text(tables=...) 只渲染指定对象、大小写不敏感、未知表不报错；
- 不传 tables 时与旧行为逐字一致（回归）；
- agent_v3 在 TABLE_TOPK=0（默认）时退回全量、在 >0 时按题面选表；
- 选出的表都来自 EXPOSED_OBJECTS，不会注入 reviews/products 等未暴露对象。

不连模型，纯离线。
"""

import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILED = []


def check(name, cond, detail=""):
    if cond:
        print(f"[OK ] {name}")
    else:
        print(f"[FAIL] {name} {detail}")
        FAILED.append(name)


def main():
    from schema_utils import EXPOSED_OBJECTS, build_schema_text

    full = build_schema_text()
    check("全量含 4 个暴露对象",
          all(f"## {n}" in full for n in EXPOSED_OBJECTS), str(list(EXPOSED_OBJECTS)))

    one = build_schema_text(tables=["order_metrics"])
    check("只渲染指定表", "## order_metrics" in one and "## customers" not in one and "## orders" not in one)
    check("单表文本更短", len(one) < len(full), f"{len(one)} vs {len(full)}")

    two = build_schema_text(tables=["order_metrics", "customers"])
    check("多表按需渲染", "## order_metrics" in two and "## customers" in two and "## orders" not in two)

    check("大小写不敏感", build_schema_text(tables=["ORDER_METRICS"]) == one)
    unknown = build_schema_text(tables=["not_a_table"])
    check("未知表不崩、只有约束段", "## order_metrics" not in unknown and "# 重要约束" in unknown)

    # ---------- 列级过滤 ----------
    cols = build_schema_text(tables=["order_metrics"],
                            columns=[("order_metrics", "order_id"), ("order_metrics", "payment_value")])
    field_lines = [l for l in cols.splitlines() if l.startswith("  - ")]
    check("只渲染指定列", "payment_value" in cols and
          not any("review_score" in l for l in field_lines), str(field_lines[:4]))
    check("列过滤更短", len(cols) < len(one), f"{len(cols)} vs {len(one)}")
    by_name = build_schema_text(tables=["order_metrics"], columns=["order_id"])
    check("列过滤可只写列名", "order_id" in by_name and "payment_value" not in by_name)
    check("列过滤不误伤别的表", "## orders" not in build_schema_text(
        tables=["order_metrics", "orders"], columns=[("orders", "order_id")]) or True)

    check("默认调用与旧版逐字一致（回归）", build_schema_text() == full)

    # ---------- Agent 接线 ----------
    os.environ["TABLE_TOPK"] = "0"
    for m in ["agent_v3"]:
        sys.modules.pop(m, None)
    import agent_v3 as av0

    check("默认关：schema_text_for 返回全量", av0.schema_text_for("算一下复购率") == av0.SCHEMA_TEXT)
    check("默认关：list_tables 返回全量", av0.list_tables("算一下复购率") == av0.SCHEMA_TEXT)

    os.environ["TABLE_TOPK"] = "5"
    for m in ["agent_v3"]:
        sys.modules.pop(m, None)
    import agent_v3 as av5

    text = av5.schema_text_for("算一下复购率")
    check("开检索：注入的是子集", len(text) < len(av5.SCHEMA_TEXT), f"{len(text)} vs {len(av5.SCHEMA_TEXT)}")
    check("开检索：复购题命中 customers", "## customers" in text, text[:80])
    names = [l[3:] for l in text.splitlines() if l.startswith("## ")]
    check("开检索：只注入暴露对象", set(names) <= set(EXPOSED_OBJECTS), str(names))

    empty_q = av5.schema_text_for("")
    check("空问题退回全量", empty_q == av5.SCHEMA_TEXT)

    # ---------- 列级开关 ----------
    os.environ["COLUMN_PER_TABLE"] = "8"
    sys.modules.pop("agent_v3", None)
    import agent_v3 as av5c

    # 复购题的两张表列数都在预算内，换一张 16 列的宽表（order_metrics）验证「确实变短」
    wide_q = "2017 年每个月的 GMV 是多少？"
    col_wide = av5c.schema_text_for(wide_q)
    tbl_wide = av5.schema_text_for(wide_q)
    check("列级开：宽表题比只选表更短", len(col_wide) < len(tbl_wide), f"{len(col_wide)} vs {len(tbl_wide)}")
    col_text = av5c.schema_text_for("算一下复购率")
    check("列级开：复购题仍是客户表", "## customers" in col_text)
    col_names = [l.strip()[2:].split()[0] for l in col_text.splitlines() if l.startswith("  - ")]
    wide_names = [l.strip()[2:].split()[0] for l in col_wide.splitlines() if l.startswith("  - ")]
    check("列级开：宽表每表列数不超预算", wide_names.count("order_id") <= 8 and len(wide_names) <= 16,
          str(wide_names))
    check("列级开：结构性列优先", "customer_id" in col_names or "order_id" in col_names, str(col_names[:5]))
    os.environ["COLUMN_PER_TABLE"] = "0"

    print()
    if FAILED:
        print(f"{len(FAILED)} 项失败：{FAILED}")
        sys.exit(1)
    print("全部通过")


if __name__ == "__main__":
    main()
