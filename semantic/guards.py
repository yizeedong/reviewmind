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

# ---------- v4：泛化盲测暴露的三类“最后一公里”缺口（J1/J2/J6） ----------
# A1. 题面要比率：占比 / 百分比 / …率
_RATIO_Q_RE = re.compile(r"占比|比例|百分比|百分之|率")

# A2. 题面要“跟上期比”：环比 / 较上月 / 涨跌幅
_TREND_Q_RE = re.compile(r"环比|较上个?月|比上个?月|相比上个?月|涨跌幅?|跌幅")

# A3. 题面要“分组内取首”：各自最高的月份 / 每个类目最多 …
_FIRST_IN_GROUP_Q_RE = re.compile(
    r"(?:各自|每个|各个|各)[^，。？]{0,8}(?:最高|最多|最大|最低|最少|最小)"
    r"|(?:最高|最多|最大)的月份"
)

# SQL 里真的有窗口函数（环比用 LAG/LEAD，分组取首用 ROW_NUMBER/RANK）
_WINDOW_FN_RE = re.compile(r"\b(?:lag|lead|row_number|rank|dense_rank)\s*\([^)]*\)\s*over\s*\(", re.I)

# SQL 里真的有除法列（占比/比率必须落成算术列，只给分子分母不算）
_DIVISION_RE = re.compile(r"[)\w.]\s*/\s*[(\w.]")

# B. 两个日期列直接比较（字符串比较会把“当天下午签收”算成迟到）
_DATE_CMP_RE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]*_date)\s*(<=|>=|<|>)\s*([A-Za-z_][A-Za-z0-9_]*_date)\b", re.I
)
_DATE_WRAP_RE = re.compile(r"(?:date|datetime|julianday)\s*\(\s*$", re.I)

# 题面已经写明"按时间戳/时刻算"时，日期列的原始比较就是对的，不该拦
# （J2 真值口径是 delivery_delay_days ≤ 0，即时间戳比较；date() 截断反而是另一套口径）
_TS_Q_RE = re.compile(r"时间戳|时刻|时分秒|delivery_delay_days", re.I)

# C. 粒度：同时用到订单视图与商品明细视图，又做平均/占比（行级加权 ≠ 订单级）
_GRAIN_MIX_RE = re.compile(r"order_metrics", re.I)
_GRAIN_ITEM_RE = re.compile(r"order_item_metrics", re.I)
_GRAIN_AVG_RE = re.compile(r"\bavg\s*\(", re.I)
_GRAIN_DECLARED_RE = re.compile(
    r"distinct\s+[^;]{0,60}?\border_id\b|group\s+by\s+order_id|grain", re.I
)

# D. 题面问“订单数/单量”，SQL 在明细视图上 COUNT(*)（数的是商品行，不是订单）
_ORDER_COUNT_Q_RE = re.compile(r"订单数|订单量|单量|多少\s*个?\s*订单|多少单|几单")
_COUNT_ALL_RE = re.compile(r"count\s*\(\s*\*\s*\)", re.I)
_COUNT_DISTINCT_ORDER_RE = re.compile(r"count\s*\(\s*distinct[^()]{0,80}?\border_id\b", re.I)

# E. 题面问“平均评分”，SQL 直接在商品明细行上 AVG(review_score)（按件数加权）
_AVG_SCORE_Q_RE = re.compile(r"平均评分|平均分|评分最高|评分最低|评分")
_AVG_SCORE_SQL_RE = re.compile(r"\bavg\s*\([^()]{0,60}review_score", re.I)
_GROUP_BY_RE = re.compile(r"\bgroup\s+by\s+([^;]+)", re.I)
_DIM_NAMES = {
    "payment_type", "product_category", "customer_state", "seller_state", "order_status",
    "customer_city", "seller_city", "product_id", "seller_id", "customer_id", "review_score",
}
_ORDER_LEVEL_RE = re.compile(r"group\s+by\s+[^;]{0,80}?\border_id\b|group\s+by\s+1\s*,\s*2\b", re.I)

# F. 复购类题：同一用户要靠 customer_unique_id 合并多单（order_metrics 的 customer_id 一单一号）
_PURCHASE_Q_RE = re.compile(r"复购|重复购买|多次购买")
_UNIQUE_USER_RE = re.compile(r"customer_unique_id", re.I)


def _strip_literals(sql: str) -> str:
    """去掉字符串字面量与注释，避免把 '2017/01' 里的斜杠当成除法、把注释里的 SQL 当真。"""
    s = re.sub(r"/\*.*?\*/", " ", str(sql or ""), flags=re.S)
    s = re.sub(r"--[^\n]*", " ", s)
    s = re.sub(r"'(?:''|[^'])*'", "''", s)
    s = re.sub(r'"(?:""|[^"])*"', '""', s)
    return s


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

    只做九类确定性检查：
    1. Top-N：题面要前 N 名 → SQL 必须有 ORDER BY + LIMIT N（N 要一致）；
    2. 金额口径：题面问收入/GMV/客单价，SQL 又在 SUM/AVG 金额列 →
       必须有 order_status='delivered' 过滤（口径库 gmv / category_revenue 的规则）；
    2b. 运费口径：题面问运费，SQL 在 SUM/AVG freight_value →
       不能有 order_status='delivered' 过滤（口径库 seller_freight：运费收入不是 GMV）；
    3. 只读：出现写操作关键字直接拦（双保险，run_sql 也会拦）；
    4. 派生列落表：题面要占比/比率、环比/涨跌、分组内取首 → SQL 必须出现
       除法列 / LAG·LEAD / ROW_NUMBER·RANK，不能只给明细靠结论口算；
    5. 日期语义：两个 *_date 列直接字符串比较 → 题面说"日期"就要求 date() 包裹，
       题面明说"时间戳/时刻/时间"就放行（J2 真值是时间戳口径）；
    6. 粒度声明：同时用订单视图和明细视图做平均/占比且没声明粒度 → 拦下要求去重/声明；
    7. 订单数：明细视图上 COUNT(*) 且没 COUNT(DISTINCT order_id) → 数的是件数；
    8. 平均评分：明细行上直接 AVG(review_score) 且没按 order_id 预聚合 → 按件数加权。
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

    bare = _strip_literals(sql)

    # 4a. 比率类题：结果表里必须有除法列（或 AVG 形式的比率）
    if _RATIO_Q_RE.search(str(question or "")):
        if not _DIVISION_RE.search(bare) and not _GRAIN_AVG_RE.search(bare):
            issues.append(
                "题面要的是比率（占比/百分比/…率），SQL 只给了分子分母或明细，"
                "结果表里没有比率列；加一列 ROUND(分子 * 100.0 / 分母, 2) AS ratio"
            )

    # 4b. 环比/涨跌类题：必须用窗口函数算出上期值
    if _TREND_Q_RE.search(str(question or "")) and not _WINDOW_FN_RE.search(bare):
        issues.append(
            "题面要跟上一期比（环比/涨跌），SQL 只出各期明细，涨跌幅只存在于结论里；"
            "用 LAG(<指标>) OVER (ORDER BY <时间>) 取上期值，再算 (本期-上期)/上期"
        )

    # 4c. 分组取首：每组最高的那一行必须用窗口函数标号
    if _FIRST_IN_GROUP_Q_RE.search(str(question or "")) and not _WINDOW_FN_RE.search(bare):
        issues.append(
            "题面要“每个分组里最高的那一行”，SQL 只出分组明细；"
            "用 ROW_NUMBER() OVER (PARTITION BY <分组列> ORDER BY <指标> DESC) 取 rn=1"
        )

    # 5. 日期语义：两个 *_date 列直接比较 → 先按题面确认是"日期"口径还是"时间戳"口径
    if not _TS_Q_RE.search(str(question or "")):
        for m in _DATE_CMP_RE.finditer(bare):
            prefix = bare[max(0, m.start() - 16):m.start()]
            if _DATE_WRAP_RE.search(prefix):
                continue
            issues.append(
                f"日期列不能直接按字符串比较（{m.group(1)} {m.group(2)} {m.group(3)}）："
                "题面说的是“日期不晚于”时，预计签收日期是当天 00:00，实际当天下午签收会被误判迟到；"
                f"改成 date({m.group(1)}) {m.group(2)} date({m.group(3)})，"
                "或直接用视图里的 delivery_delay_days（时间戳口径）"
            )
            break

    # 6. 粒度：两个视图混用 + 平均/占比 → 必须显式去重或声明粒度
    if (
        _GRAIN_MIX_RE.search(bare)
        and _GRAIN_ITEM_RE.search(bare)
        and (_GRAIN_AVG_RE.search(bare) or _DIVISION_RE.search(bare))
        and not _GRAIN_DECLARED_RE.search(bare)
    ):
        issues.append(
            "同一条 SQL 同时用了订单视图 order_metrics 和明细视图 order_item_metrics，"
            "又算平均/占比：明细视图一行是一件商品，直接平均会按件数加权，和订单级结果不同；"
            "先明确粒度——订单级先按 order_id 去重（或 GROUP BY order_id）再聚合，"
            "并在结论里写明是订单级还是明细行级"
        )

    # 7. 订单数：明细视图一行一件商品，COUNT(*) 数出来是件数
    if (
        _ORDER_COUNT_Q_RE.search(str(question or ""))
        and _GRAIN_ITEM_RE.search(bare)
        and _COUNT_ALL_RE.search(bare)
        and not _COUNT_DISTINCT_ORDER_RE.search(bare)
        and not _GRAIN_DECLARED_RE.search(bare)
    ):
        issues.append(
            "题面问的是订单数，order_item_metrics 一行是一件商品，COUNT(*) 数的是件数；"
            "改用 COUNT(DISTINCT order_id)，或先按 order_id 聚合成订单级再 COUNT(*)"
        )

    # 8. 平均评分：评分是订单级字段，直接在商品行上 AVG 会按件数加权
    if (
        _AVG_SCORE_Q_RE.search(str(question or ""))
        and _AVG_SCORE_SQL_RE.search(bare)
        and _GRAIN_ITEM_RE.search(bare)
        and not _ORDER_LEVEL_RE.search(bare)
        and not _GRAIN_DECLARED_RE.search(bare)
    ):
        issues.append(
            "平均评分是订单级指标，直接在 order_item_metrics 商品行上 AVG 会按件数加权；"
            "先按 (分组列, order_id) 聚合出每单评分，再对分组列求平均"
        )

    # 9. 按维度分组算平均/比率：空维度必须显式排除，否则多出一个 NULL 组
    if _GRAIN_AVG_RE.search(bare) or (
        _RATIO_Q_RE.search(str(question or "")) and _DIVISION_RE.search(bare)
    ):
        m = _GROUP_BY_RE.search(bare)
        if m:
            for piece in m.group(1).split(","):
                col = piece.strip().split()[0]
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", col):
                    continue
                base = col.split(".")[-1].lower()
                if base not in _DIM_NAMES:
                    continue
                if re.search(rf"\b{base}\b\s+is\s+not\s+null", bare, re.I):
                    continue
                if re.search(rf"trim\s*\(\s*{base}\s*\)\s*<>", bare, re.I):
                    continue
                issues.append(
                    f"按 {base} 分组算平均/比率时没有排除空值：会多出一个 {base} 为 NULL 的分组；"
                    f"加 WHERE {base} IS NOT NULL（或 TRIM({base}) <> ''）再分组"
                )
                break

    # 10. 复购率：必须按 customer_unique_id 合并同一用户的多单
    if (
        _PURCHASE_Q_RE.search(str(question or ""))
        and _DIVISION_RE.search(bare)
        and not _UNIQUE_USER_RE.search(bare)
    ):
        issues.append(
            "复购率要按“用户”算，但 SQL 里没有 customer_unique_id：order_metrics / orders 里的 "
            "customer_id 一单一号，按它分组会把每个用户都算成只买过一次（复购率 0%）；"
            "JOIN customers 用 customer_unique_id 合并同一用户的多笔订单，"
            "再算 复购用户数 / 总用户数"
        )

    return issues


def describe(issues: list[str]) -> str:
    """把问题列表拼成回灌给模型的一段话（保持简洁，省 token）。"""
    return "SQL 自检未通过，未执行：\n- " + "\n- ".join(issues) + "\n请修正后重新调用 run_sql。"
