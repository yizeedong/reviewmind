# -*- coding: utf-8 -*-
"""tests/test_column_index.py —— 列级检索的离线单测（不花钱、不连模型）

跑法：
    python tests/test_column_index.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from semantic.column_index import (  # noqa: E402
    build_index,
    is_structural,
    load_columns,
    retrieve_columns,
    select_columns,
)

FAILED = []


def check(name, cond, detail=""):
    if cond:
        print(f"[OK ] {name}")
    else:
        print(f"[FAIL] {name} {detail}")
        FAILED.append(name)


def names(hits):
    return [h["name"] for h in hits]


def main():
    oi = build_index(ROOT / "olist.db")
    ji = build_index(ROOT / "demo/jaffle_shop.db")

    # ---------- 索引 ----------
    check("olist 列数 75", len(oi["cards"]) == 75, str(len(oi["cards"])))
    check("jaffle 列数 44", len(ji["cards"]) == 44, str(len(ji["cards"])))
    check("列卡带表名", all(c["table"] and c["name"] for c in oi["cards"]))
    check("列卡带类型", all("type" in c for c in oi["cards"]))
    check("IDF 非空", len(oi["idf"]) > 50)
    check("只读结构：不扫数据行", len(load_columns(ROOT / "olist.db")) == len(oi["cards"]))

    # ---------- 检索 ----------
    hits = retrieve_columns("各州配送延迟最严重的 10 个州？", oi, k=5)
    check("配送题命中 delivery_delay_days", "delivery_delay_days" in names(hits), str(names(hits)))
    check("配送题命中 customer_state", "customer_state" in names(hits), str(names(hits)))
    check("分数在 0~1", all(0.0 <= h["score"] <= 1.0 for h in hits))

    cat = names(retrieve_columns("收入最高的 10 个商品类目？", oi, k=5))
    check("类目题命中 product_category", "product_category" in cat, str(cat))

    # 中文桥接：纯词面对不上英文列名，靠 BRIDGE
    off = names(retrieve_columns("各州配送延迟最严重的 10 个州？", oi, k=5, bridge=False))
    check("桥接关时命中变差", "customer_state" not in off or off.index("customer_state") >
          names(hits).index("customer_state"), f"on={names(hits)} off={off}")

    check("k=0 返回空", retrieve_columns("GMV", oi, k=0) == [])
    check("空查询返回空", retrieve_columns("", oi, k=5) == [])
    a = names(retrieve_columns("各支付方式的收入是多少？", oi, k=10))
    b = names(retrieve_columns("各支付方式的收入是多少？", oi, k=10))
    check("同输入同输出", a == b, f"{a} != {b}")

    # ---------- 结构性列 ----------
    check("主键列算结构性", is_structural("order_id"))
    check("状态列算结构性", is_structural("order_status"))
    check("普通列不算结构性", not is_structural("payment_value"))

    # ---------- 选列（预算口径） ----------
    sel = select_columns("各州配送延迟最严重的 10 个州？", oi, ["order_metrics"], per_table=8)
    check("选列：每表不超过预算", len(sel) <= 8, str(len(sel)))
    check("选列：结构性列排最前", sel[0]["structural"], str(sel[:3]))
    check("选列：只含指定表", {s["table"] for s in sel} == {"order_metrics"}, str({s["table"] for s in sel}))
    check("选列：题面命中的列在内", any(s["name"] == "delivery_delay_days" for s in sel))

    tiny = select_columns("各州配送延迟最严重的 10 个州？", oi, ["category_translation"], per_table=8)
    check("选列：窄表全给也不超预算", len(tiny) <= 8, str(tiny))

    empty = select_columns("", oi, ["order_metrics"], per_table=6)
    check("选列：空问题退化为 schema 顺序", len(empty) == 6 and empty[0]["name"] == "order_id", str(empty))

    print()
    if FAILED:
        print(f"{len(FAILED)} 项失败：{FAILED}")
        sys.exit(1)
    print("全部通过")


if __name__ == "__main__":
    main()
