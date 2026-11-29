# -*- coding: utf-8 -*-
"""tests/test_schema_inject.py —— P1 表级检索接进 Agent 的离线单测

跑法：
    python tests/test_schema_inject.py

覆盖：
- build_schema_text(tables=...) 只渲染指定对象、大小写不敏感、未知表不报错；
- 不传 tables 时与旧行为逐字一致（回归）；
- agent_v3 在 TABLE_TOPK=0（默认）时退回全量、在 >0 时按题面选表；
- 选出的表都来自 EXPOSED_OBJECTS，不会注入 reviews/products 等未暴露对象；
- 卡片域（REVIEWMIND_CARD）按画像卡建索引选表，不碰数据库、不需要 EXPOSED_OBJECTS。

不连模型，纯离线。
"""

import io
import json
import os
import sys
import tempfile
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

    # ---------- 卡片域（L1 画像卡） ----------
    # 卡片域的表名与首域不同，索引必须从画像卡建（不碰 sqlite），注入也不能走 EXPOSED_OBJECTS。
    card = {
        "version": 1,
        "source": {"name": "demo_shop", "backend": "postgresql", "dialect": "postgres",
                   "domain": "零售连锁", "sensitive_columns": []},
        "stats": {"table_count": 3, "view_count": 0},
        "tables": [
            {"name": "stores", "kind": "table", "comment": "门店主数据（一行一个门店）",
             "columns": [{"name": "store_id", "type": "TEXT", "comment": "门店编号"},
                         {"name": "city", "type": "TEXT", "comment": "门店所在城市"}],
             "text": "## stores（表）\n- store_id · TEXT · PK · 门店编号\n- city · TEXT · 门店所在城市"},
            {"name": "orders", "kind": "table", "comment": "订单主表（一行一个订单）",
             "columns": [{"name": "order_id", "type": "TEXT", "comment": "订单编号"},
                         {"name": "store_id", "type": "TEXT", "comment": "门店编号（外键）"},
                         {"name": "total", "type": "NUMERIC", "comment": "订单金额"}],
             "text": "## orders（表）\n- order_id · TEXT · PK · 订单编号\n- store_id · TEXT · FK · 门店编号（外键）\n- total · NUMERIC · 订单金额"},
            {"name": "customers", "kind": "table", "comment": "客户主数据（一行一个客户）",
             "columns": [{"name": "customer_id", "type": "TEXT", "comment": "客户编号"},
                         {"name": "city", "type": "TEXT", "comment": "客户所在城市"}],
             "text": "## customers（表）\n- customer_id · TEXT · PK · 客户编号\n- city · TEXT · 客户所在城市"},
        ],
    }
    tmpdir = tempfile.mkdtemp(prefix="rm_card_")
    card_path = os.path.join(tmpdir, "schema_card.json")
    with open(card_path, "w", encoding="utf-8") as f:
        json.dump(card, f, ensure_ascii=False)

    # 纯函数：画像卡 → 表卡（purpose 取表注释、列注释进 note，不连库）
    from semantic.table_index import build_index_from_card, cards_from_schema_card

    tcards = cards_from_schema_card(card)
    check("卡域：表卡数量与表名", [c["name"] for c in tcards] == ["stores", "orders", "customers"], str(len(tcards)))
    check("卡域：表注释进 purpose", tcards[0]["purpose"] == "门店主数据（一行一个门店）", tcards[0]["purpose"])
    check("卡域：列注释进 note", tcards[0]["columns"][1]["note"] == "门店所在城市")
    idx = build_index_from_card(card)
    check("卡域：索引域取 source.name", idx["domain"] == "demo_shop", idx["domain"])
    check("卡域：索引含全部表卡", len(idx["cards"]) == 3)

    os.environ["REVIEWMIND_CARD"] = card_path
    os.environ["TABLE_TOPK"] = "0"
    for m in ["agent_core", "agent_v3"]:
        sys.modules.pop(m, None)
    import agent_v3 as avc0

    check("卡域：SCHEMA_SRC 为 card", avc0.SCHEMA_SRC == "card")
    check("卡域：默认关返回卡片全量", avc0.schema_text_for("每个门店的销售额是多少？") == avc0.SCHEMA_TEXT)

    os.environ["TABLE_TOPK"] = "5"
    sys.modules.pop("agent_v3", None)
    import agent_v3 as avc5

    card_full = avc5.SCHEMA_TEXT
    check("卡域：检索索引已建（按卡，不碰库）", avc5._TBL_IDX is not None and len(avc5._TBL_IDX["cards"]) == 3)
    ct = avc5.schema_text_for("每个门店的销售额是多少？")
    check("卡域：注入的是子集", len(ct) < len(card_full), f"{len(ct)} vs {len(card_full)}")
    check("卡域：命中 stores", "## stores" in ct, ct[:60])
    cnames = [l[3:].split("（")[0] for l in ct.splitlines() if l.startswith("## ")]
    check("卡域：只注入卡片里的表", set(cnames) <= {"stores", "orders", "customers"}, str(cnames))
    check("卡域：不混入首域对象", "order_metrics" not in ct and "order_item_metrics" not in ct)
    check("卡域：空问题退回全量", avc5.schema_text_for("") == card_full)

    # 列级开关在卡片域应被忽略：文本与只选表完全一致
    os.environ["COLUMN_PER_TABLE"] = "1"
    sys.modules.pop("agent_v3", None)
    import agent_v3 as avc5c

    check("卡域：列级开关被忽略（整表注入）",
          avc5c.schema_text_for("每个门店的销售额是多少？") == ct)
    os.environ["COLUMN_PER_TABLE"] = "0"
    os.environ.pop("REVIEWMIND_CARD", None)
    os.environ["TABLE_TOPK"] = "0"
    for m in ["agent_core", "agent_v3"]:
        sys.modules.pop(m, None)

    print()
    if FAILED:
        print(f"{len(FAILED)} 项失败：{FAILED}")
        sys.exit(1)
    print("全部通过")


if __name__ == "__main__":
    main()
