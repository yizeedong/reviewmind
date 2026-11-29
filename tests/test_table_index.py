# -*- coding: utf-8 -*-
"""tests/test_table_index.py —— 表级检索的离线单测（不花钱、不连模型）

跑法：
    python tests/test_table_index.py

覆盖：索引构建、字段/标识符切词、中文桥接（含单字）、桥接开关对照、
可复现排序、空查询/k<=0、两域的关键题 top-1。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from semantic.table_index import (  # noqa: E402
    _cjk_terms,
    _split_identifier,
    build_index,
    domain_of,
    retrieve_tables,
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
    # ---------- 基础 ----------
    check("域识别 olist", domain_of("olist.db") == "olist")
    check("域识别 jaffle", domain_of("demo/jaffle_shop.db") == "jaffle")

    toks = _split_identifier("product_category_name")
    check("标识符切词保留全名", "product_category_name" in toks, str(toks))
    check("标识符切词拆单词", {"product", "category", "name"} <= toks, str(toks))

    check("桥接 2 字术语", _cjk_terms("各商品类目的销售额") == ["商品", "类目", "销售额"], str(_cjk_terms("各商品类目的销售额")))
    check("桥接单字 州", "州" in _cjk_terms("哪个州最好？"))
    check("桥接最长优先", _cjk_terms("供应商") == ["供应商"], str(_cjk_terms("供应商")))

    # ---------- 索引 ----------
    oi = build_index(ROOT / "olist.db")
    ji = build_index(ROOT / "demo/jaffle_shop.db")
    check("olist 表数 10", len(oi["cards"]) == 10, str(len(oi["cards"])))
    check("jaffle 表数 6", len(ji["cards"]) == 6, str(len(ji["cards"])))
    check("olist 有 order_metrics 表卡", any(c["name"] == "order_metrics" for c in oi["cards"]))
    check("IDF 非空", len(oi["idf"]) > 20)

    # ---------- 关键题 top-1 ----------
    check("GMV → order_metrics",
          names(retrieve_tables("2017 年每月的 GMV 是多少？", oi, k=3))[0] == "order_metrics")
    check("类目 → order_item_metrics",
          names(retrieve_tables("收入最高的 10 个商品类目？", oi, k=3))[0] == "order_item_metrics")
    check("复购率 → customers",
          names(retrieve_tables("算一下复购率", oi, k=3))[0] == "customers")
    check("配送延迟 → order_metrics",
          names(retrieve_tables("各州配送延迟最严重的 10 个州？", oi, k=3))[0] == "order_metrics")
    check("jaffle 退货原因 → orders",
          names(retrieve_tables("各退货原因分别占多少？", ji, k=3))[0] == "orders")

    # ---------- 桥接开关 ----------
    on = names(retrieve_tables("哪个州的表现最好？", oi, k=5))
    off = names(retrieve_tables("哪个州的表现最好？", oi, k=5, bridge=False, cn=False))
    check("桥接开：命中 order_metrics", "order_metrics" in on, str(on))
    check("桥接关：词面完全对不上", off == [], str(off))

    j_on = names(retrieve_tables("各门店的销售额排名", ji, k=3))
    check("jaffle 门店销售额：stores 与 orders 都在 top3",
          {"stores", "orders"} <= set(j_on), str(j_on))

    # ---------- 外键 1 跳（link_map / expand） ----------
    from semantic.table_index import link_map

    ol = link_map(oi["cards"])
    check("olist：order_metrics ↔ orders 互连",
          "orders" in ol["order_metrics"] and "order_metrics" in ol["orders"], str(ol["order_metrics"]))
    check("olist：order_item_metrics ↔ products 互连", "products" in ol["order_item_metrics"])
    check("行号 order_item_id 不算外键", "order_items" not in ol.get("order_items", set()) - {"orders"})
    jl = link_map(ji["cards"])
    check("jaffle：stores ↔ orders 互连", "orders" in jl["stores"] and "stores" in jl["orders"])

    grown = retrieve_tables("客户都分布在哪些城市？", oi, k=5)
    gn = names(grown)
    check("补表：客户题带出 orders", "customers" in gn and "orders" in gn, str(gn))
    check("补表标了来源", any(h["matched"] and h["matched"][0].startswith("←") for h in grown), str(grown))
    check("补表不重名", len(gn) == len(set(gn)), str(gn))
    check("补表关掉后没有 ←锚点 来源",
          not any(h["matched"] and h["matched"][0].startswith("←")
                  for h in retrieve_tables("客户都分布在哪些城市？", oi, k=5, expand=False, cn=False)))

    # ---------- 中文单字兜底（cn=auto） ----------
    check("字级兜底：差评 → reviews",
          "reviews" in names(retrieve_tables("差评都抱怨了些什么？", oi, k=5)), "")
    check("字级兜底关掉：差评 无命中",
          retrieve_tables("差评都抱怨了些什么？", oi, k=5, cn=False) == [])
    check("词面有命中时不启用字级（不影响正常题）",
          names(retrieve_tables("各州配送延迟最严重的 10 个州？", oi, k=1)) == ["order_metrics"])

    # ---------- 可复现 / 边界 ----------
    a = names(retrieve_tables("各支付方式的收入是多少？", oi, k=10))
    b = names(retrieve_tables("各支付方式的收入是多少？", oi, k=10))
    check("同输入同输出", a == b, f"{a} != {b}")
    check("k=0 返回空", retrieve_tables("GMV", oi, k=0) == [])
    check("空查询返回空", retrieve_tables("", oi, k=5) == [])
    check("分数在 0~1", all(0.0 <= h["score"] <= 1.0 for h in retrieve_tables("各商品类目的销售额", oi, k=10)))

    print()
    if FAILED:
        print(f"{len(FAILED)} 项失败：{FAILED}")
        sys.exit(1)
    print("全部通过")


if __name__ == "__main__":
    main()
