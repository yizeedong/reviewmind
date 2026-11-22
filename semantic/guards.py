# -*- coding: utf-8 -*-
"""semantic/guards.py —— 生成 SQL 的确定性自检（run_sql 之前的那道闸）

为什么需要它：B1、B4 两题模型都"看过口径，但没落进 SQL"——
B1 检索到了类目销售额，SQL 却漏了 order_status='delivered'；
B4 题面写着 Top 10，SQL 却没有 LIMIT 10，直接返回 27 个州。

提示词是概率性的，这类"格式/约束"错误不该靠概率兜。这里用代码在 SQL
执行前对账：违反就把问题原样回灌给模型，让它重写一版。规则本身仍来自
口径库（glossary.json），代码只负责"有没有照做"。

设计原则：
1. 只拦"确定错了"的情况，不猜语义——误拦会把本来正确的 SQL 挡掉；
2. 每条问题都给出可直接照做的修改建议（模型下一轮能照抄）；
3. 纯函数、无 IO、无网络，可离线单测。

用法：
    from semantic.guards import check_sql
    issues = check_sql(question, sql)
    if issues:
        return "SQL 自检未通过，未执行：\n- " + "\n- ".join(issues)
"""

import re

# 题面里的 Top-N 约束：Top 10 / 前 10 / 最高的 10 个 / 排名前 3 / 头 5
_TOPN_RE = re.compile(r"(?:top|排名前|前|最高的?|最低的?|头)\s*(\d+)", re.I)

# 题面问的是"钱"（才会触发已签收过滤的检查）
_AMOUNT_Q_RE = re.compile(r"收入|销售额|成交额|营业额|流水|gmv|客单价|营收|金额", re.I)

# SQL 里真的在做金额聚合
_AMOUNT_SQL_RE = re.compile(
    r"\b(?:sum|avg)\s*\(\s*(?:[a-z_]+\.)?(?:payment_value|price)\s*\)", re.I
)

# 已经有已签收过滤（= / IN / LIKE 都算，写法不同但语义一致）
_DELIVERED_RE = re.compile(r"order_status\s*(?:=|==|in|like)\s*\(?\s*'?\"?delivered", re.I)

# 题面问的是"运费"（运费收入不是 GMV，口径不要求按订单状态过滤）
_FREIGHT_Q_RE = re.compile(r"运费|freight", re.I)

# SQL 里真的在汇总运费
_FREIGHT_SQL_RE = re.compile(
    r"\b(?:sum|avg)\s*\(\s*(?:[a-z_]+\.)?freight_value\s*\)", re.I
)

_LIMIT_RE = re.compile(r"\blimit\s+(\d+)", re.I)
_ORDER_BY_RE = re.compile(r"\border\s+by\b", re.I)

# 写操作：run_sql 已经有白名单，这里再挡一次，保证"自检"覆盖到
_WRITE_RE = re.compile(
    r"\b(?:insert|update|delete|drop|alter|truncate|create|replace\s+into|grant|revoke|attach|detach)\b",
    re.I,
)


def topn_of(question: str) -> int | None:
    """题面要求返回前几名；没有约束返回 None。

    只认"前面带 Top/前/最高/最低/排名前/头"的数字，避免把
    "2018 年" "10 月" 这种年份月份误认成 Top-N。
    """
    m = _TOPN_RE.search(str(question or ""))
    if not m:
        return None
    try:
        n = int(m.group(1))
    except ValueError:
        return None
    return n if 1 <= n <= 1000 else None


def check_sql(question: str, sql: str) -> list[str]:
    """检查一条候选 SQL 是否满足题面的硬约束，返回问题列表（空 = 通过）。

    只做四类确定性检查：
    1. Top-N：题面要前 N 名 → SQL 必须有 ORDER BY + LIMIT N（N 要一致）；
    2. 金额口径：题面问收入/GMV/客单价，SQL 又在 SUM/AVG 金额列 →
       必须有 order_status='delivered' 过滤（口径库 gmv / category_revenue 的规则）；
    2b. 运费口径：题面问运费，SQL 在 SUM/AVG freight_value →
       不能有 order_status='delivered' 过滤（口径库 seller_freight：运费收入不是 GMV）；
    3. 只读：出现写操作关键字直接拦（双保险，run_sql 也会拦）。
    """
    sql = str(sql or "")
    issues: list[str] = []
    if not sql.strip():
        return ["SQL 为空"]

    # 1. Top-N
    n = topn_of(question)
    if n is not None:
        m = _LIMIT_RE.search(sql)
        if not m:
            issues.append(
                f"题面要求 Top {n}，SQL 没有 LIMIT {n}，会返回全部行；"
                f"补上 ORDER BY <排名指标> DESC LIMIT {n}"
            )
        elif int(m.group(1)) != n:
            issues.append(
                f"题面要求 Top {n}，SQL 写成了 LIMIT {m.group(1)}；把 N 改成 {n}"
            )
        elif not _ORDER_BY_RE.search(sql):
            issues.append("Top N 题必须有 ORDER BY 明确排名口径，否则 LIMIT 取到的是任意 N 行")

    # 2. 金额口径必须只统计已签收
    if _AMOUNT_Q_RE.search(str(question or "")) and _AMOUNT_SQL_RE.search(sql):
        if not _DELIVERED_RE.search(sql):
            issues.append(
                "口径 gmv/category_revenue：题面问的是支付金额（GMV/销售额），"
                "要求只统计已签收订单：在 WHERE 里加 order_status='delivered'"
                "（不要把 price+freight_value 当成交额）"
            )

    # 2b. 运费口径相反：运费收入按商品行累加，不按订单状态过滤
    if (
        _FREIGHT_Q_RE.search(str(question or ""))
        and _FREIGHT_SQL_RE.search(sql)
        and _DELIVERED_RE.search(sql)
    ):
        issues.append(
            "题面问的是运费，口径 seller_freight 不按订单状态过滤："
            "去掉 order_status='delivered'，直接按商品行汇总 freight_value"
            "（已签收过滤只属于 GMV/销售额）"
        )

    # 3. 只读
    if _WRITE_RE.search(sql):
        issues.append("只允许 SELECT 查询；写操作一律拒绝，不要执行")

    return issues


def describe(issues: list[str]) -> str:
    """把问题列表拼成回灌给模型的一段话（保持简洁，省 token）。"""
    return "SQL 自检未通过，未执行：\n- " + "\n- ".join(issues) + "\n请修正后重新调用 run_sql。"
