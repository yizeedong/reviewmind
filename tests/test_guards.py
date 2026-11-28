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

    # ---------- J1：环比题，明细 SQL 该被拦，LAG 版该过 ----------
    j1_q = "2017 年 2 月到 12 月，每个月的 GMV 相比上个月是涨是跌？涨跌幅分别是多少？"
    j1_bad = ("SELECT strftime('%Y-%m', order_purchase_timestamp) AS month, "
              "ROUND(SUM(payment_value),2) AS gmv FROM order_metrics "
              "WHERE order_status='delivered' AND strftime('%Y', order_purchase_timestamp)='2017' "
              "GROUP BY 1 ORDER BY 1")
    iss = check_sql(j1_q, j1_bad)
    check("J1 拦到缺环比列", any("LAG" in x for x in iss), str(iss))
    j1_ok = ("WITH m AS (SELECT strftime('%Y-%m', order_purchase_timestamp) AS month, "
             "ROUND(SUM(payment_value),2) AS gmv FROM order_metrics "
             "WHERE order_status='delivered' AND strftime('%Y', order_purchase_timestamp)='2017' "
             "GROUP BY 1) SELECT month, gmv, LAG(gmv) OVER (ORDER BY month) AS prev_gmv, "
             "ROUND((gmv - LAG(gmv) OVER (ORDER BY month)) * 100.0 "
             "/ LAG(gmv) OVER (ORDER BY month), 2) AS pct_change FROM m ORDER BY month")
    check("J1 LAG 版通过", check_sql(j1_q, j1_ok) == [], str(check_sql(j1_q, j1_ok)))

    # ---------- J2：日期字符串比较该被拦，date() 包裹该过 ----------
    j2_q = "2017 年每个月的准时交付率是多少？按实际签收日期不晚于预计签收日期计算。"
    j2_bad = ("SELECT strftime('%m', order_delivered_customer_date) AS m, "
              "ROUND(SUM(CASE WHEN order_delivered_customer_date <= order_estimated_delivery_date "
              "THEN 1 ELSE 0 END) * 100.0 / COUNT(*), 2) AS on_time_rate FROM order_metrics "
              "WHERE order_status='delivered' GROUP BY 1")
    iss = check_sql(j2_q, j2_bad)
    check("J2 拦到日期字符串比较", any("date(" in x for x in iss), str(iss))
    j2_ok = ("SELECT strftime('%m', order_delivered_customer_date) AS m, "
             "ROUND(SUM(CASE WHEN date(order_delivered_customer_date) "
             "<= date(order_estimated_delivery_date) THEN 1 ELSE 0 END) * 100.0 / COUNT(*), 2) AS rate "
             "FROM order_metrics WHERE order_status='delivered' GROUP BY 1")
    check("J2 date() 版通过", check_sql(j2_q, j2_ok) == [], str(check_sql(j2_q, j2_ok)))

    # ---------- J2（2026-11-28 改题面后）：题面已写明时间戳口径 → 原样比较就该放行 ----------
    j2_ts_q = ("2017 年每个月的准时交付率是多少？准时按时间戳口径判定：实际签收时间戳"
               "不晚于预计签收时间戳（预计签收日期都记在当天 00:00，所以当天签收算迟到），"
               "即视图里 delivery_delay_days ≤ 0。")
    j2_ts_raw = ("SELECT strftime('%Y-%m', order_purchase_timestamp) AS month, "
                 "ROUND(SUM(CASE WHEN order_delivered_customer_date <= order_estimated_delivery_date "
                 "THEN 1 ELSE 0 END) * 100.0 / COUNT(*), 2) AS on_time_pct FROM order_metrics "
                 "WHERE order_status='delivered' AND delivery_delay_days IS NOT NULL GROUP BY 1")
    check("J2 时间戳口径：原样比较放行", check_sql(j2_ts_q, j2_ts_raw) == [], str(check_sql(j2_ts_q, j2_ts_raw)))
    j2_ts_view = ("SELECT strftime('%Y-%m', order_purchase_timestamp) AS month, "
                  "ROUND(SUM(CASE WHEN delivery_delay_days <= 0 THEN 1 ELSE 0 END) * 100.0 "
                  "/ COUNT(*), 2) AS on_time_pct FROM order_metrics WHERE order_status='delivered' "
                  "AND delivery_delay_days IS NOT NULL GROUP BY 1")
    check("J2 时间戳口径：delivery_delay_days 版通过", check_sql(j2_ts_q, j2_ts_view) == [], str(check_sql(j2_ts_q, j2_ts_view)))

    # ---------- J6：分组取首，明细 SQL 该被拦，ROW_NUMBER 该过 ----------
    j6_q = "2017 年和 2018 年，各自订单量最高的月份是哪个月？分别是多少单？"
    j6_bad = ("SELECT strftime('%Y', order_purchase_timestamp) AS yr, "
              "strftime('%m', order_purchase_timestamp) AS m, COUNT(*) AS orders "
              "FROM order_metrics GROUP BY 1,2 ORDER BY 1,3 DESC")
    iss = check_sql(j6_q, j6_bad)
    check("J6 拦到缺分组取首", any("ROW_NUMBER" in x for x in iss), str(iss))
    j6_ok = ("WITH t AS (SELECT strftime('%Y', order_purchase_timestamp) AS yr, "
             "strftime('%m', order_purchase_timestamp) AS m, COUNT(*) AS orders FROM order_metrics "
             "GROUP BY 1,2), r AS (SELECT *, ROW_NUMBER() OVER "
             "(PARTITION BY yr ORDER BY orders DESC) AS rn FROM t) "
             "SELECT yr, m, orders FROM r WHERE rn=1 ORDER BY yr")
    check("J6 ROW_NUMBER 版通过", check_sql(j6_q, j6_ok) == [], str(check_sql(j6_q, j6_ok)))

    # ---------- 比率题：只给分子分母该被拦 ----------
    j9_q = "5 星订单里，有多大比例写了文字评价？"
    j9_bad = ("SELECT COUNT(*) AS total, SUM(CASE WHEN review_comment_message IS NOT NULL "
              "THEN 1 ELSE 0 END) AS with_comment FROM order_metrics WHERE review_score=5")
    iss = check_sql(j9_q, j9_bad)
    check("比率题拦到缺比率列", any("ratio" in x for x in iss), str(iss))
    j9_ok = ("SELECT ROUND(SUM(CASE WHEN review_comment_message IS NOT NULL THEN 1 ELSE 0 END) "
             "* 100.0 / COUNT(*), 2) AS ratio FROM order_metrics WHERE review_score=5")
    check("比率题带除法通过", check_sql(j9_q, j9_ok) == [], str(check_sql(j9_q, j9_ok)))

    # ---------- 粒度：两视图混用 + 平均，没去重该被拦 ----------
    j8_q = "只考虑已签收订单数不少于 500 的类目，平均评分最高的 5 个类目是哪些？"
    j8_bad = ("SELECT oim.product_category, ROUND(AVG(o.review_score),3) AS avg_score "
              "FROM order_item_metrics oim JOIN order_metrics o ON oim.order_id=o.order_id "
              "WHERE o.order_status='delivered' GROUP BY 1 HAVING COUNT(*) >= 500 "
              "ORDER BY 2 DESC LIMIT 5")
    iss = check_sql(j8_q, j8_bad)
    check("J8 拦到粒度未声明", any("粒度" in x for x in iss), str(iss))
    j8_ok = ("WITH oc AS (SELECT DISTINCT oim.product_category, o.order_id, o.review_score "
             "FROM order_item_metrics oim JOIN order_metrics o ON oim.order_id=o.order_id "
             "WHERE o.order_status='delivered') SELECT product_category, "
             "ROUND(AVG(review_score),3) AS avg_score FROM oc GROUP BY 1 "
             "HAVING COUNT(*) >= 500 ORDER BY 2 DESC LIMIT 5")
    check("J8 去重版通过", check_sql(j8_q, j8_ok) == [], str(check_sql(j8_q, j8_ok)))

    # ---------- 订单数：明细视图 COUNT(*) 数的是件数 ----------
    cnt_q = "各类目各有多少订单？"
    cnt_bad = ("SELECT product_category, COUNT(*) AS orders FROM order_item_metrics "
               "WHERE order_status='delivered' GROUP BY 1")
    iss = check_sql(cnt_q, cnt_bad)
    check("订单数拦到 COUNT(*)", any("DISTINCT order_id" in x for x in iss), str(iss))
    cnt_ok = ("SELECT product_category, COUNT(DISTINCT order_id) AS orders "
              "FROM order_item_metrics WHERE order_status='delivered' GROUP BY 1")
    check("订单数 DISTINCT 版通过", check_sql(cnt_q, cnt_ok) == [], str(check_sql(cnt_q, cnt_ok)))
    cnt_order_view = ("SELECT customer_state, COUNT(*) AS orders FROM order_metrics "
                      "WHERE order_status='delivered' GROUP BY 1")
    check("订单视图 COUNT(*) 不拦", check_sql(cnt_q, cnt_order_view) == [], str(check_sql(cnt_q, cnt_order_view)))

    # ---------- 平均评分：明细行上直接 AVG 该被拦 ----------
    avg_q = "各商品类目的平均评分是多少？"
    avg_bad = ("SELECT product_category, AVG(review_score) AS s FROM order_item_metrics "
               "WHERE review_score IS NOT NULL GROUP BY 1")
    iss = check_sql(avg_q, avg_bad)
    check("平均评分拦到行级 AVG", any("order_id" in x for x in iss), str(iss))
    avg_ok = ("WITH o AS (SELECT product_category, order_id, AVG(review_score) AS score "
              "FROM order_item_metrics WHERE review_score IS NOT NULL GROUP BY 1,2) "
              "SELECT product_category, ROUND(AVG(score),3) AS s FROM o GROUP BY 1")
    check("平均评分预聚合版通过", check_sql(avg_q, avg_ok) == [], str(check_sql(avg_q, avg_ok)))

    # ---------- J13 复购率：必须按 customer_unique_id 合并用户 ----------
    j13_q = ("复购率是多少？口径：以 customers 表的 customer_unique_id 作为同一个用户；"
             "统计全量订单、不限订单状态；同一用户累计下单 ≥2 次算复购。")
    j13_bad = ("SELECT ROUND(COUNT(DISTINCT customer_id) * 100.0 / "
               "(SELECT COUNT(*) FROM order_metrics), 2) AS repurchase_rate_pct")
    iss = check_sql(j13_q, j13_bad)
    check("J13 拦到按 customer_id 当用户", any("customer_unique_id" in x for x in iss), str(iss))
    j13_ok = ("WITH u AS (SELECT customer_unique_id AS uid, COUNT(*) AS n FROM orders "
              "GROUP BY customer_unique_id) SELECT ROUND(SUM(CASE WHEN n >= 2 THEN 1 ELSE 0 END) "
              "* 100.0 / COUNT(*), 2) AS repurchase_rate_pct FROM u")
    check("J13 用户级版通过", check_sql(j13_q, j13_ok) == [], str(check_sql(j13_q, j13_ok)))

    # ---------- 空 SQL ----------
    check("空 SQL", check_sql("随便问问", "") != [])

    if FAILED:
        print(f"\nFAILED {len(FAILED)}: {FAILED}")
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
