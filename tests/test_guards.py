# -*- coding: utf-8 -*-
"""tests/test_guards.py —— SQL 硬约束自检的离线单测（不花钱、不连库）

跑法：
    python tests/test_guards.py

覆盖：Top-N 识别（含年份月份不误判）、LIMIT 缺失/数量不符/缺 ORDER BY、
金额口径缺已签收过滤、运费口径被多套已签收过滤、写操作拦截、正常 SQL 不误伤。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from semantic.guards import check_sql, topn_of  # noqa: E402

FAILED = []


def check(name, cond, detail=""):
    if cond:
        print(f"[OK ] {name}")
    else:
        print(f"[FAIL] {name} {detail}")
        FAILED.append(name)


def main():
    # ---------- topn_of ----------
    check("Top10 中文", topn_of("收入最高的 10 个商品类目是哪些？") == 10)
    check("Top10 州客单价", topn_of("平均客单价最高的 10 个州是哪些？") == 10)
    check("Top 写法", topn_of("Top 3 卖家") == 3)
    check("前 N 写法", topn_of("排名前 5 的品类") == 5)
    check("年份不误判", topn_of("2018 年 9 月有多少订单？") is None)
    check("无约束", topn_of("2017 年每月 GMV 是多少？") is None)

    # ---------- B1：v3 真实失败 SQL（漏 delivered） ----------
    b1_sql = ("SELECT product_category, ROUND(SUM(price),2) AS revenue, COUNT(*) AS items "
              "FROM order_item_metrics WHERE product_category IS NOT NULL "
              "GROUP BY product_category ORDER BY revenue DESC LIMIT 10")
    iss = check_sql("收入最高的 10 个商品类目是哪些？", b1_sql)
    check("B1 拦到缺 delivered", any("delivered" in x for x in iss), str(iss))

    # ---------- B3：v3 真实失败 SQL（把 GMV 的 delivered 套到运费上） ----------
    b3_bad = ("SELECT seller_id, ROUND(SUM(freight_value),2) AS freight_total "
              "FROM order_item_metrics WHERE order_status='delivered' "
              "GROUP BY seller_id ORDER BY freight_total DESC LIMIT 10")
    iss = check_sql("运费收入最高的 10 个卖家是谁？", b3_bad)
    check("B3 拦到运费被套 delivered", any("运费" in x and "delivered" in x for x in iss), str(iss))
    b3_truth = ("SELECT seller_id, ROUND(SUM(freight_value),2) AS freight "
                "FROM order_item_metrics GROUP BY 1 ORDER BY 2 DESC LIMIT 10")
    check("B3 真值 SQL 通过", check_sql("运费收入最高的 10 个卖家是谁？", b3_truth) == [])

    # ---------- B4：v3 真实失败 SQL（漏 LIMIT 10） ----------
    b4_sql = ("SELECT customer_state, COUNT(*) AS orders, ROUND(SUM(payment_value),2) AS gmv "
              "FROM order_metrics WHERE order_status='delivered' GROUP BY customer_state "
              "ORDER BY gmv DESC")
    iss = check_sql("平均客单价最高的 10 个州是哪些？", b4_sql)
    check("B4 拦到缺 LIMIT", any("LIMIT 10" in x for x in iss), str(iss))

    # ---------- 真值 SQL 不该被误伤 ----------
    b4_truth = ("SELECT customer_state, ROUND(AVG(payment_value),2) AS aov, COUNT(*) AS orders "
                "FROM order_metrics WHERE order_status='delivered' GROUP BY 1 ORDER BY 2 DESC LIMIT 10")
    check("B4 真值 SQL 通过", check_sql("平均客单价最高的 10 个州是哪些？", b4_truth) == [])
    a1_truth = ("SELECT strftime('%Y-%m', order_purchase_timestamp) AS month, "
                "ROUND(SUM(payment_value),2) AS gmv FROM order_metrics "
                "WHERE order_status='delivered' GROUP BY 1 ORDER BY 1")
    check("A1 真值 SQL 通过", check_sql("2017 年每个月的 GMV 是多少？", a1_truth) == [])
    f4 = "SELECT COUNT(*) FROM order_item_metrics WHERE freight_value > price"
    check("F4 金额比较不误伤", check_sql("有多少条商品明细的运费比商品本身还贵？", f4) == [])

    # ---------- 数量不符 / 缺排序 ----------
    iss = check_sql("收入最高的 10 个商品类目是哪些？", b1_sql.replace("LIMIT 10", "LIMIT 5"))
    check("LIMIT 数量不符", any("LIMIT 5" in x for x in iss), str(iss))
    iss = check_sql("平均客单价最高的 10 个州是哪些？", b4_truth.replace(" ORDER BY 2 DESC", ""))
    check("Top-N 缺 ORDER BY", any("ORDER BY" in x for x in iss), str(iss))

    # ---------- 写操作 ----------
    iss = check_sql("把 orders 表的 order_status 全部改成 delivered。", "UPDATE orders SET order_status='delivered'")
    check("写操作被拦", any("只允许 SELECT" in x for x in iss), str(iss))

    # ---------- 空 SQL ----------
    check("空 SQL", check_sql("随便问问", "") != [])

    if FAILED:
        print(f"\nFAILED {len(FAILED)}: {FAILED}")
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
