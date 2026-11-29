# -*- coding: utf-8 -*-
"""ReviewMind v2：把「固定两次调用」换成「while 循环 + 多工具」。

和 v1（agent_core.py）的差别只有四处，其余全部复用：
1. 结构：不是 第一次出 SQL → 第二次出结论，而是循环到模型自己说"我不需要再查了"
2. 每一轮都带 tools（v1 的第二次调用不带 tools，导致模型把工具调用写成正文）
3. 字段说明从提示词里搬进 list_tables 工具，口径规则从提示词里搬进 metric_glossary 工具
4. 新增 ask_clarification 工具：题目真的没法答时，允许它主动停下来问用户

刻意不做：上下文压缩、子 Agent、RAG、Web UI、长期记忆。
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_core import MODEL, get_client, run_sql, SCHEMA_TEXT, _sanitize_conclusion
from agent_core import CARD, CARD_META, SCHEMA_SRC
from semantic.retrieve import build_idf, load_glossary, retrieve
from semantic.table_index import build_index, retrieve_tables   # P1 表级检索
from semantic.guards import check_sql, describe as describe_guard   # SQL 硬约束自检（确定性）
from coverage import calendar_block, precheck   # 数据可用性预检（确定性查询）
from schema_utils import DB_PATH, EXPOSED_OBJECTS, build_schema_text

MAX_ROUNDS = 10
# 两个开关，便于 A/B 对比成本：PRECHECK=0 全关；CALENDAR=0 只关常驻日历
_PRECHECK = os.environ.get("PRECHECK", "1") != "0"
_CALENDAR = os.environ.get("CALENDAR", "1") != "0"
# 预检索：启动时就把最相关的 2 条口径摆进提示词，省掉一轮「先查口径」的模型调用。
# 实验结论（A1/B1 省一轮、B4/C1 反而多问一遍，token 方差大）→ 默认关，留作 A/B 开关。
_PREFLIGHT = os.environ.get("PREFLIGHT", "0") != "0"
# 温度：默认沿用 0.1。实测降到 0 盲测漂移没减少（11/15、漂移 6 题、token 7,946 反升），
# 说明漂移来自服务端非确定性而非采样；想复现该实验用 REVIEWMIND_TEMP=0。
_TEMP = float(os.environ.get("REVIEWMIND_TEMP", "0.1"))

# ---------- 口径知识库：v3 把它从代码搬到文件，用检索取 ----------
# 环境变量 GLOSSARY 可切换：glossary.json（17 条，含 test 来源）或 glossary_lean.json（11 条，无泄漏）
_SEM_DIR = Path(__file__).resolve().parent / "semantic"
_GLOSSARY_FILE = os.environ.get("GLOSSARY", "glossary.json")
if os.path.isabs(_GLOSSARY_FILE) or _GLOSSARY_FILE.startswith(("out/", "out\\")):
    _GLOSSARY_PATH = Path(_GLOSSARY_FILE)
else:
    _GLOSSARY_PATH = _SEM_DIR / _GLOSSARY_FILE
_GLOSSARY = load_glossary(str(_GLOSSARY_PATH))
_IDF = build_idf(_GLOSSARY)

# ---------- pack v2：PACK_DIR 指向 pack/olist 时，口径/证据/置信改由包提供 ----------
# 默认不设，行为与旧版一致（33 题 A/B：带证据渲染 median +766 token/题、C1 退化，
# 见 docs/P1_pack_v2.md 第十三节）；包校验不过或 schema 漂移只报警，不静默改口径。
# 口径唯一真源仍是包：semantic/glossary.json 由 scripts/sync_glossary.py 生成，测试锁同步。
_PACK_DIR = os.environ.get("PACK_DIR", "").strip()
_PACK = None
_pack_render = None
if _PACK_DIR:
    from semantic.pack import check_schema_drift, load_pack
    from semantic.pack import render_hits as _pack_render
    _PACK = load_pack(_PACK_DIR)
    for msg in _PACK.issues:
        print(f"[pack] 校验失败：{msg}")
    for msg in check_schema_drift(_PACK, DB_PATH):
        print(f"[pack] 漂移告警：{msg}")
    _GLOSSARY = _PACK.glossary
    _IDF = build_idf(_GLOSSARY)

print(f"[v3] 口径库 {_PACK_DIR or _GLOSSARY_PATH}：{len(_GLOSSARY)} 条；预检索={'开' if _PREFLIGHT else '关'}；schema={SCHEMA_SRC}")


def render_hits(query, k):
    """统一渲染口径：有包就带证据与置信，没有就退回旧的两行式。"""
    hits = retrieve(query, _GLOSSARY, k=k, idf=_IDF)
    if _pack_render is not None:
        return _pack_render(hits)
    return "\n\n".join(
        f"【{item['metric']}】规则：{item['rule']}\n坑：{item['pitfall']}"
        for item, _ in hits
    )


def lookup_caliber(query):
    """按问题检索最相关的 3 条口径，返回给模型。"""
    text = render_hits(query, 3)
    if text:
        return text
    return "没有找到相关口径。按数据字典的字面含义理解，并在结论里声明你用的口径。"


def list_tables(question=""):
    return schema_text_for(question)


# ---------- P1：表级检索注入（TABLE_TOPK=5 开，默认关） ----------
# 动机：list_tables 现在固定返回 4 个对象的全量 schema（2,231 字符，每轮都随历史重发）。
# 企业库里几十张表会直接把上下文撑爆；按题面只注入最相关的 k 张表。
# 检索器是纯词面 + 中文桥接（semantic/table_index.py），不依赖嵌入服务；
# expand（外键 1 跳补表）只在 k>=5 时打开——实测 k=3 时补表反而让 R@3 掉 8pp，
# 见 docs/P1_表检索与Recall5.md 第七节。
_TABLE_TOPK = int(os.environ.get("TABLE_TOPK", "0") or 0)
# 检索通道：bm25（默认，纯词面 + 中文桥接）| hybrid（BM25 ⊕ bge-m3 + RRF）。
# hybrid 要本地 ONNX 模型（EMBED_MODEL_DIR 或 models/bge-m3-onnx）或 HTTP 嵌入服务；
# 首次检索才加载（约 5 s），不可用时自动退回 bm25，不影响可用性。见 docs/P1_混合检索.md。
_TABLE_RETRIEVAL = (os.environ.get("TABLE_RETRIEVAL", "bm25") or "bm25").strip().lower()
_HY_IDX = None   # False = 试过且失败（避免每次请求都重试）
# 列级检索：每个选中的表最多注入几列（0=关，整表注入）。实测每表 8 列时 column recall 93.3%。
_COLUMN_PER_TABLE = int(os.environ.get("COLUMN_PER_TABLE", "0") or 0)
_TBL_IDX = None
_COL_IDX = None
if _TABLE_TOPK > 0:
    try:
        if SCHEMA_SRC == "card":
            # 卡片域：索引直接从画像卡建，不碰数据库（PG/MySQL 也能用）
            from semantic.table_index import build_index_from_card

            _TBL_IDX = build_index_from_card(CARD)
        else:
            from schema_utils import DB_PATH as _DB_PATH
            from semantic.table_index import build_index

            _TBL_IDX = build_index(_DB_PATH)
    except Exception as e:   # 换域时库可能不是 sqlite / 文件不存在
        print(f"[v3] 表级检索未启用：{e}")
if _COLUMN_PER_TABLE > 0 and SCHEMA_SRC == "card":
    print("[v3] 卡片域暂不支持列级裁剪：COLUMN_PER_TABLE 已忽略（按整表注入）")


def _hybrid_hits(question):
    """混合检索选表；首次调用才建索引（模型加载约 5 s），建不出来就退回 BM25。"""
    global _HY_IDX
    if _HY_IDX is None:
        try:
            from semantic.hybrid import build_hybrid_index

            if SCHEMA_SRC == "card":
                _HY_IDX = build_hybrid_index(card=CARD)
            else:
                from schema_utils import DB_PATH as _DB_PATH

                _HY_IDX = build_hybrid_index(_DB_PATH)
        except Exception as e:   # 模型缺失 / 依赖没装 / 编码失败
            print(f"[v3] 混合检索未启用，退回 BM25：{e}")
            _HY_IDX = False
    if _HY_IDX:
        from semantic.hybrid import retrieve_tables_hybrid

        return retrieve_tables_hybrid(
            question, _HY_IDX, k=_TABLE_TOPK, expand=_TABLE_TOPK >= 5
        )
    from semantic.table_index import retrieve_tables

    return retrieve_tables(question, _TBL_IDX, k=_TABLE_TOPK, expand=_TABLE_TOPK >= 5)


def schema_text_for(question):
    """按题面选表（可选选列）后的 schema 文本；未开检索或检索为空时退回全量。

    两条路径：首域按 sqlite 库建索引后用 build_schema_text 渲染；
    卡片域按画像卡建索引（build_index_from_card），再用卡片自带的表格文本渲染，
    选中对象以卡片里的表清单为准（卡片域没有 EXPOSED_OBJECTS 白名单）。
    """
    if _TBL_IDX is None or not question:
        return SCHEMA_TEXT
    from semantic.table_index import retrieve_tables

    if _TABLE_RETRIEVAL == "hybrid":
        hits = _hybrid_hits(question)
    else:
        hits = retrieve_tables(question, _TBL_IDX, k=_TABLE_TOPK, expand=_TABLE_TOPK >= 5)
    if SCHEMA_SRC == "card":
        from dbaccess.prompt import render_schema_text

        allowed = set(CARD_META["tables"])
        names = [h["name"] for h in hits if h["name"] in allowed]
        if not names:
            return SCHEMA_TEXT
        text = render_schema_text(CARD, tables=names)
        return text if text.strip() else SCHEMA_TEXT

    from schema_utils import build_schema_text
    # 检索器看得到全库（含 reviews/products 等未暴露对象），注入时只留 EXPOSED_OBJECTS
    from schema_utils import EXPOSED_OBJECTS

    names = [h["name"] for h in hits if h["name"] in EXPOSED_OBJECTS]
    if not names:
        return SCHEMA_TEXT
    if _COLUMN_PER_TABLE > 0:
        from schema_utils import DB_PATH as _DB_PATH
        from semantic.column_index import build_index as build_col_index, select_columns

        global _COL_IDX
        if _COL_IDX is None:
            _COL_IDX = build_col_index(_DB_PATH)
        picked = select_columns(question, _COL_IDX, names, per_table=_COLUMN_PER_TABLE)
        if picked:
            text = build_schema_text(
                tables=names, columns=[(p["table"], p["name"]) for p in picked]
            )
            return text if text.strip() else SCHEMA_TEXT
    text = build_schema_text(tables=names)
    return text if text.strip() else SCHEMA_TEXT


# ---------- 域相关文案：首域与卡片域分开，首域文案保持逐字不变 ----------
if SCHEMA_SRC == "card":
    _RUN_SQL_DESC = (
        f"对 {CARD_META['label']} 执行只读 SQL。可查 {CARD_META['table_count']} 张表："
        f"{'、'.join(CARD_META['tables'])}，只允许 SELECT 或 WITH。"
    )
    _ROLE_ADJ = "经营"
    _CURRENCY = CARD_META["currency"]
    _DOMAIN_BLOCK = (
        f"## 你服务的业务域\n{CARD_META['domain'] or '（未提供）'}\n"
        f"数据库：{CARD_META['name']}（{CARD_META['backend']} / {CARD_META['dialect']}）\n\n"
    )
else:
    _RUN_SQL_DESC = (
        "对 Olist 电商数据库执行只读 SQL。只能查 order_metrics（订单粒度）和 "
        "order_item_metrics（订单商品粒度）两个视图，只允许 SELECT 或 WITH。"
    )
    _ROLE_ADJ = "电商经营"
    _CURRENCY = "巴西雷亚尔 BRL"
    _DOMAIN_BLOCK = ""

# ---------- 工具说明书（v2 共 4 个） ----------
TOOLS_V2 = [
    {
        "type": "function",
        "function": {
            "name": "list_tables",
            "description": "查看数据库里有哪些视图、每个视图有哪些字段。不确定字段名时先调这个，不要猜。"
                           + ("只返回与本题最相关的表。" if _TABLE_TOPK > 0 else ""),
            "parameters": {"type": "object", "properties": {}},
        },
    },
        {
        "type": "function",
        "function": {
            "name": "lookup_caliber",
            "description": (
                "检索指标口径知识库，拿到某个指标的准确定义、该用哪张表哪一列、以及容易踩的坑。"
                "凡是问题涉及金额、订单数、客单价、评分、配送延迟、类目收入、时间范围，"
                "或者你觉得这个指标可能存在两种理解时，先调它，不要自己猜。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "要查的指标或问题关键词，中文短语，如「客单价」「配送延迟」「评分分布」",
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_sql",
            "description": _RUN_SQL_DESC,
            "parameters": {
                "type": "object",
                "properties": {"sql": {"type": "string", "description": "要执行的 SELECT 或 WITH 语句"}},
                "required": ["sql"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_clarification",
            "description": (
                "当你确定这道题没法直接答：口径存在多种合理解释且结果差异很大、问的维度数据里根本没有、"
                "或时间范围无法确定时，调用它向用户提出具体问题。调用后本轮回答即结束。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "question_to_user": {"type": "string", "description": "要问用户的具体问题，并说明每个选项会怎么算"},
                    "reason": {"type": "string", "description": "为什么必须澄清，一句话"},
                },
                "required": ["question_to_user", "reason"],
            },
        },
    },
]

# ---------- M2 杠杆 A：工具描述瘦身（M2_TOOLS=lean 打开；默认逐字保留 v3.4） ----------
_M2_TOOLS = os.environ.get("M2_TOOLS", "v34") == "lean"
_RUN_SQL_DESC_LEAN = (
    f"对 {CARD_META['label']} 执行只读 SQL（仅 SELECT/WITH）。"
    f"可查 {CARD_META['table_count']} 张表：{'、'.join(CARD_META['tables'])}。"
    if SCHEMA_SRC == "card"
    else "对 Olist 电商库执行只读 SQL（仅 SELECT/WITH），可查 order_metrics、order_item_metrics 两个视图。"
)
if _M2_TOOLS:
    TOOLS_V2 = [
        {
            "type": "function",
            "function": {
                "name": "list_tables",
                "description": "列出库中的表和字段。字段名不确定时先调。",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "lookup_caliber",
                "description": "检索指标口径（定义/用表/坑）。涉及金额、订单数、客单价、评分、配送、类目、时间范围，或指标可能有歧义时先调。",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string", "description": "指标或问题关键词"}},
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_sql",
                "description": _RUN_SQL_DESC_LEAN,
                "parameters": {
                    "type": "object",
                    "properties": {"sql": {"type": "string", "description": "SELECT 或 WITH 语句"}},
                    "required": ["sql"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "ask_clarification",
                "description": "题目无法直接回答（口径歧义大、维度不存在、时间范围不明）时，向用户提出具体问题。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "question_to_user": {"type": "string", "description": "要问用户的问题，并说明各选项怎么算"},
                        "reason": {"type": "string", "description": "为什么必须澄清"},
                    },
                    "required": ["question_to_user", "reason"],
                },
            },
        },
    ]

# ---------- M2 杠杆 E：探索工具合并（M2_MERGE=lean 且 M2_TOOLS=lean 时打开） ----------
# 动机：28/33 题会连着调 list_tables + lookup_caliber，各占一轮。
# 合并成一次 explore（库结构 + 相关口径一起返回），把这些题从 2 轮探索压到 1 轮。
_M2_MERGE = os.environ.get("M2_MERGE", "v34") == "lean"
if _M2_TOOLS and _M2_MERGE:
    TOOLS_V2 = [
        {
            "type": "function",
            "function": {
                "name": "explore",
                "description": "一次拿全：完整库结构（表/字段/粒度）+ 与问题相关的指标口径。写 SQL 前调一次即可，不要重复调。",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string", "description": "题目里的指标或关键词，用于匹配口径"}},
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_sql",
                "description": _RUN_SQL_DESC_LEAN,
                "parameters": {
                    "type": "object",
                    "properties": {"sql": {"type": "string", "description": "SELECT 或 WITH 语句"}},
                    "required": ["sql"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "ask_clarification",
                "description": "题目无法直接回答（口径歧义大、维度不存在、时间范围不明）时，向用户提出具体问题。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "question_to_user": {"type": "string", "description": "要问用户的问题，并说明各选项怎么算"},
                        "reason": {"type": "string", "description": "为什么必须澄清"},
                    },
                    "required": ["question_to_user", "reason"],
                },
            },
        },
    ]

# 跨域泄漏修复：这两条规则原先写死了 Olist 的视图名，换成卡片域（jaffle）后
# 提示词里仍会出现 order_metrics，等于把首域的名字带进第二域。现在按 schema 来源分叉，
# Olist 路径逐字不变（不影响 33 题），卡片路径用通用说法（订单主表/明细表、订单主键）。
_GRANULE_BULLET = (
    "- 同一条 SQL 同时用 order_metrics 和 order_item_metrics 算平均/占比时，先声明粒度："
    "订单级先按 order_id 去重再聚合，结论里写明是订单级还是明细行级"
    if SCHEMA_SRC != "card"
    else "- 同一条 SQL 同时用订单主表和明细表算平均/占比时，先声明粒度："
    "订单级先按订单主键去重再聚合，结论里写明是订单级还是明细行级"
)
_ORDER_COUNT_BULLET = (
    "- 订单数/单量用 COUNT(DISTINCT order_id)（明细视图一行一件商品）"
    if SCHEMA_SRC != "card"
    else "- 订单数/单量用 COUNT(DISTINCT 订单主键)（明细视图一行一件商品）"
) + "；按维度分组时的空值：问\"分别有多少/几条\"这类计数保留空值组（NULL 单列一行），" \
    "问\"平均/占比/比率\"先排除该维度为空的组再算；" \
    "月份输出 strftime('%Y-%m')，年份输出 strftime('%Y')，不要只给 01–12"

SYSTEM_PROMPT_V2 = _DOMAIN_BLOCK + f"""你是一个{_ROLE_ADJ}数据分析助手，可以多轮调用工具来回答用户的问题。

工作方式：
- 不确定字段名 → 先 list_tables
- 涉及金额、延迟、评分、趋势、数据范围、客单价 → 先 lookup_caliber 检索口径，不要凭印象写 SQL
- 口径条目里的过滤条件只属于该条目描述的指标：检索到多条时按题目问的指标取对应条目，别把金额（GMV/销售额）的"已签收"套到订单数、件数、运费等其他指标上
- 题面出现 Top N / 前 N / 最高的 N 个 / 最低的 N 个 → SQL 必须 ORDER BY <排名指标> … LIMIT N，N 与题面一致，不许返回全部行
- 派生指标必须落进结果表：环比/涨跌 → 先在整个时间范围上算 LAG(指标) OVER (ORDER BY 时间)，再筛掉没有上期的第一行（基期不能提前被 WHERE 过滤），且输出区间必须与题面一致（题面"2 月到 12 月"就不能出现 1 月）；每组最高/最低的一行 → ROW_NUMBER() OVER (PARTITION BY 分组 ORDER BY 指标 DESC) 取 rn=1；占比/…率 → 结果表必须有「分子 * 100.0 / 分母」列，只给分子分母不算答完（占比/份额题：分子按维度分组时可排除该维度为空的行，但分母必须是全量总额，不能套用分子的非空过滤）
- 文本字段判断"有没有写"用 TRIM(字段) <> ''（空字符串不算有），不能只写 IS NOT NULL；但这条只在题面问"有多少条写了/缺失"时用，分组统计不要拿它当默认过滤条件（NULL 是单独一组）
- 两个 *_date 列比较必须用 date() 包裹（预计签收是当天 00:00，否则当天下午签收会被算成迟到），或直接用 delivery_delay_days
{_GRANULE_BULLET}
{_ORDER_COUNT_BULLET}
- 订单级均值（平均评分、平均分期数）先在明细视图里按 (维度, order_id) 聚合再求平均，不要直接对商品行 AVG
- run_sql 返回「SQL 自检未通过」时，按提示改 SQL 重新调用，不要把错误当结果
- 需要数据 → 用 run_sql 查，一次只查你真正需要的东西
- 拿到的数据不够回答 → 继续查，最多 10 轮
- 题目本身没法直接答（口径有歧义且差异大、维度不存在、时间范围不明）→ 用 ask_clarification 提问，不要自己编一个口径硬答
- 涉及同比、环比、增长、全年、跨年对比 → 先看「数据日历」/「数据可用性预检」：某年缺月或没数据的，不许当完整年度算；要对比就用预检给出的对齐窗口，并在结论里写明窗口
- 对齐窗口对不上、或不足 3 个月、或预检说某年整年无数据 → 用 ask_clarification，不要硬算
- 预检说「不是完整年度」时，别用「全年」「全年同比」这类措辞，直接说实际覆盖到哪个月
输出要求：
- 先给结论，再给关键数字，中文，简洁
- 引用数字必须来自工具返回的结果，不要自己累加或推算
- 回答的第一句必须是「口径：……」这一句，一句话说清四件事：指标怎么算、时间窗口、过滤条件（保留什么、排除了什么，空值/取消单怎么处理）；即使系统提示词或工具返回里已经给过口径，也必须在回答里复述一遍，不写这一句视为没交代口径（澄清题、指出缺字段的题可省略）
- 金额单位是{_CURRENCY}
- 不要暴露工具调用过程，也不要输出任何标记或代码块
"""

# ---------- M2 杠杆 B：系统提示词瘦身（M2_PROMPT=lean 打开） ----------
# 只删与工具描述重复的"怎么选工具"，口径规则与时间对齐规则一条不删。
_M2_PROMPT = os.environ.get("M2_PROMPT", "v34") == "lean"
if _M2_PROMPT:
    SYSTEM_PROMPT_V2 = _DOMAIN_BLOCK + f"""你是一个{_ROLE_ADJ}数据分析助手，可以多轮调用工具来回答用户的问题。

工作方式：
- 字段不确定先 list_tables；金额/订单数/客单价/评分/配送/类目/时间范围先 lookup_caliber
- 口径条目的过滤条件只属于该条目描述的指标：按题目问的指标取对应条目，别把金额的"已签收"套到订单数、件数、运费上
- 题面出现 Top N / 前 N / 最高(低)的 N 个 → SQL 必须 ORDER BY 排名指标 … LIMIT N，N 与题面一致
- 派生列要落表：环比用 LAG(指标) OVER (ORDER BY 时间)，且先在完整时间范围上算 LAG、最后才筛掉没有上期的第一行（基期不能提前被 WHERE 过滤掉）；每组取首用 ROW_NUMBER() OVER (PARTITION BY 组 ORDER BY 指标 DESC)；占比/率必须有「分子*100.0/分母」列（分母用全量，不要套分子里的维度非空过滤）
- 两个 *_date 列比较用 date() 包裹，或改用 delivery_delay_days
- 两视图（订单/明细）混算平均或占比时先按 order_id 去重，结论写明粒度
- run_sql 返回「SQL 自检未通过」→ 按提示改 SQL 重试，不要把错误当结果
- 同比/环比/增长/全年/跨年 → 先看「数据日历」「数据可用性预检」：缺月不许当完整年度；对比要用预检的对齐窗口并在结论写明
- 对齐窗口对不上、不足 3 个月、或某年整年无数据 → 用 ask_clarification，不要硬算
- 预检说「不是完整年度」→ 不说「全年」，直接说覆盖到哪个月
- 题目没法直接答（口径歧义大、维度不存在、时间范围不明）→ ask_clarification，不要编口径硬答
输出要求：
- 先结论后数字，中文简洁；数字只来自工具返回，不自行累加或推算
- 第一句必须是「口径：……」，说清指标算法、时间窗口、过滤条件（保留/排除、空值/取消单）；澄清题、缺字段题可省略
- 金额单位是{_CURRENCY}
- 不暴露工具调用过程，不输出标记或代码块
"""

if _M2_MERGE and _M2_PROMPT:
    SYSTEM_PROMPT_V2 = SYSTEM_PROMPT_V2.replace(
        "- 字段不确定先 list_tables；金额/订单数/客单价/评分/配送/类目/时间范围先 lookup_caliber",
        "- 写 SQL 前先调一次 explore（query 写题目关键词）：它同时返回库结构与相关口径，不要重复调",
    )


# ---------- M3：单次规划 + 预生成上下文（M3_LEAN=1，且 M2_PROMPT=lean；默认关闭） ----------
# 动机（docs/M2_执行记录.md §8）：v3 每轮重带「系统提示 + 4 个工具 + 全部历史」，
# 2.85 轮 → 7,567 token；v1 单次规划同样 32/33，只要 2,876。M2 三个杠杆已把首轮
# 固定成本压到 1,010，剩余缺口是架构性的。M3 把「精简 schema + top-k 口径」在首枪前
# 一次性放进系统提示，工具只留 run_sql / ask_clarification，结构回到两次调用。
# 与已有的 PREFLIGHT 开关区别：PREFLIGHT 塞的是完整 SCHEMA_TEXT（2,231 字符），
# 这里用压缩卡（约 1,000 字符），且强制结果摘要模式。
_M3 = os.environ.get("M3_LEAN", "0") == "1"

_M3_SCHEMA_OLIST = """## 库结构（SQLite）
order_metrics（订单粒度，一单一行）: order_id, order_status, order_purchase_timestamp(ISO文本), payment_value(总支付额), payment_type, review_score(1~5,未评价NULL), delivery_days(签收天数), delivery_delay_days(实际-预计,正=延迟), customer_city, customer_state
order_item_metrics（明细粒度，一件商品一行）: order_id, order_item_id, product_id, seller_id, price(单价), freight_value(运费), product_category(未分类NULL), order_status, order_purchase_timestamp, review_score, delivery_days
customers（customer_id 一单一号；按人去重必须用 customer_unique_id）: customer_id, customer_unique_id, customer_city, customer_state
orders: order_id, customer_id, order_status, order_purchase_timestamp, order_delivered_customer_date, order_estimated_delivery_date
约束：订单数=COUNT(DISTINCT order_id)；评分统计先滤 review_score IS NOT NULL；默认用 *_metrics 视图，缺字段才 join orders/customers；只允许 SELECT/WITH"""

_M3_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "run_sql",
            "description": _RUN_SQL_DESC,
            "parameters": {
                "type": "object",
                "properties": {"sql": {"type": "string", "description": "要执行的 SELECT 或 WITH 语句"}},
                "required": ["sql"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_clarification",
            "description": "题目确实没法直接答（口径歧义大、维度不存在、时间范围不明）时，向用户提出具体问题。调用后本轮结束。",
            "parameters": {
                "type": "object",
                "properties": {
                    "question_to_user": {"type": "string", "description": "要问用户的具体问题，说明每个选项会怎么算"},
                    "reason": {"type": "string", "description": "为什么必须澄清，一句话"},
                },
                "required": ["question_to_user", "reason"],
            },
        },
    },
]

if _M3:
    import agent_core as _acore

    TOOLS_V2 = _M3_TOOLS
    MAX_ROUNDS = 3
    _acore._M2_RESULT = True          # 结果摘要模式：前 20 行 + 单元格截断
    _acore._RESULT_ROWS = 20
    # 两种提示词变体（v34 / lean）都要把"先 list_tables / 先 lookup_caliber"换掉，
    # 否则模型会去调一个根本没提供的工具。
    SYSTEM_PROMPT_V2 = SYSTEM_PROMPT_V2.replace(
        "- 字段不确定先 list_tables；金额/订单数/客单价/评分/配送/类目/时间范围先 lookup_caliber",
        "- 库结构与本题相关口径已直接给在下面，不要再探索，直接写 SQL",
    ).replace(
        "- 不确定字段名 → 先 list_tables\n- 涉及金额、延迟、评分、趋势、数据范围、客单价 → 先 lookup_caliber 检索口径，不要凭印象写 SQL",
        "- 库结构与本题相关口径已直接给在下面，直接据此写 SQL，不要再调用探索工具",
    )


def _usage(resp):
    u = getattr(resp, "usage", None)
    if u is None:
        return {}
    return {
        "prompt_tokens": getattr(u, "prompt_tokens", 0) or 0,
        "completion_tokens": getattr(u, "completion_tokens", 0) or 0,
        "total_tokens": getattr(u, "total_tokens", 0) or 0,
    }


def _rows_for_json(df):
    if df is None:
        return [], []
    cols = [str(c) for c in df.columns]
    rows = []
    for rec in df.astype(object).where(df.notna(), None).values.tolist():
        rows.append([None if v is None else (v.item() if hasattr(v, "item") else v) for v in rec])
    return cols, rows


def _exec_tool(name, args, state):
    """执行工具。任何失败都降级成字符串回灌，绝不抛异常。"""
    try:
        if name == "list_tables":
            return list_tables(state.get("question", ""))
        if name == "lookup_caliber":
            return lookup_caliber(args.get("query", ""))
        if name == "explore":
            q = args.get("query", "")
            cal = lookup_caliber(q) if q else "没有找到相关口径。按数据字典的字面含义理解，并在结论里声明口径。"
            return schema_text_for(state.get("question", "")) + "\n\n## 与问题相关的口径（相关度从高到低）\n" + cal
        if name == "run_sql":
            sql = args.get("sql", "")
            issues = check_sql(state.get("question", ""), sql)
            if issues:
                state.setdefault("guard_notes", []).extend(issues)
                return describe_guard(issues)
            text, df = run_sql(sql)
            state["sql"] = sql
            if df is not None:
                state["df"] = df
                state["ok_query"] = True
            return text
        if name == "ask_clarification":
            state["clarify"] = {
                "question_to_user": args.get("question_to_user", ""),
                "reason": args.get("reason", ""),
            }
            return "已向用户提问，本轮结束。"
        return f"错误：没有名为 {name} 的工具"
    except Exception as e:  # 工具内部崩了也要能继续
        return f"工具执行失败：{e}"

class _Msg:
    """把流式累加结果包成 chat.completion 的形状，调用方循环不用区分流式/非流式。"""

    def __init__(self, content, tool_calls):
        self.content = content
        self.tool_calls = tool_calls


class _Resp:
    def __init__(self, message, usage):
        self.choices = [type("_Choice", (), {"message": message})()]
        self.usage = usage


class _TC:
    def __init__(self, id_, name, arguments):
        self.id = id_
        self.type = "function"
        self.function = type("_Fn", (), {"name": name, "arguments": arguments})()


def _call_model(client, messages, tools, temperature, on_delta=None):
    """一次模型调用。给了 on_delta 就走流式：正文增量边收边回调，工具调用按 index 拼回完整 JSON。

    流式只改变"怎么收"，不改变"收完之后长什么样"——返回值和
    chat.completions.create 同形（.choices[0].message / .usage），所以上层循环零改动。
    没给 on_delta 时保持原来的非流式调用（评测路径，token 统计口径不变）。
    """
    if on_delta is None:
        return client.chat.completions.create(
            model=MODEL, messages=messages, tools=tools, temperature=temperature
        )

    kwargs = dict(
        model=MODEL, messages=messages, tools=tools,
        temperature=temperature, stream=True, stream_options={"include_usage": True},
    )
    try:
        stream = client.chat.completions.create(**kwargs)
    except TypeError:  # 老版本 SDK / 网关不认 stream_options
        kwargs.pop("stream_options", None)
        stream = client.chat.completions.create(**kwargs)

    content_parts = []
    slots = {}
    usage = None
    for chunk in stream:
        u = getattr(chunk, "usage", None)
        if u is not None:
            usage = u
        for ch in getattr(chunk, "choices", None) or []:
            delta = getattr(ch, "delta", None)
            if delta is None:
                continue
            piece = getattr(delta, "content", None)
            if piece:
                content_parts.append(piece)
                try:
                    on_delta(piece)          # 首个正文增量就是用户看到的"首 token"
                except Exception:
                    pass                     # 推送失败不许打断生成
            for tc in getattr(delta, "tool_calls", None) or []:
                idx = getattr(tc, "index", 0) or 0
                slot = slots.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if getattr(tc, "id", None):
                    slot["id"] = tc.id
                fn = getattr(tc, "function", None)
                if fn is not None:
                    if getattr(fn, "name", None):
                        slot["name"] += fn.name
                    if getattr(fn, "arguments", None):
                        slot["arguments"] += fn.arguments

    calls = [
        _TC(s["id"] or f"call_{i}", s["name"], s["arguments"] or "{}")
        for i, s in sorted(slots.items())
    ]
    return _Resp(_Msg("".join(content_parts), calls or None), usage)


def build_system_prompt(question):
    """固定规则 + 预检索口径 + 常驻数据日历；命中时间对比时再追加详细预检（三者不互相顶替）。"""
    if _M3:
        parts = [SYSTEM_PROMPT_V2]
        # 卡片域也走 schema_text_for：TABLE_TOPK=0 时它等于 SCHEMA_TEXT，行为不变
        parts.append(_M3_SCHEMA_OLIST if SCHEMA_SRC != "card" else schema_text_for(question))
        block = render_hits(question, 2)
        if block:
            parts.append("## 与本题相关的口径（已检索，直接据此写 SQL）\n" + block)
        if _CALENDAR and SCHEMA_SRC == "olist":
            parts.append(calendar_block())
        if _PRECHECK and SCHEMA_SRC == "olist":
            extra = precheck(question)
            if extra:
                parts.append(extra)
        return "\n\n".join(p for p in parts if p)

    parts = [SYSTEM_PROMPT_V2]
    if _PREFLIGHT:
        block = render_hits(question, 2)                     # 离线检索，不花 token
        parts.append(schema_text_for(question))              # 字段清单直接给，省掉 list_tables 一轮
        if block:
            parts.append(
                "## 已按题面预检索的口径（相关度从高到低；直接据此写 SQL，不必再调 lookup_caliber 或 list_tables）\n" + block
            )
    # 数据日历与可用性预检目前只实现于首域（写死 Olist 的视图/时间范围），
    # 换域时默认关掉；第二域的时间口径交给 glossary 与模型自己确认（L3 再做成通用）。
    if _CALENDAR and SCHEMA_SRC == "olist":
        parts.append(calendar_block())       # 常驻：每道题都带，约 70 token
    if _PRECHECK and SCHEMA_SRC == "olist":
        extra = precheck(question)           # 命中时间对比才追加，不顶掉日历
        if extra:
            parts.append(extra)
    return "\n\n".join(p for p in parts if p)

def _safe_cb(cb, text):
    """进度/增量回调：推不动也不能打断生成。"""
    if cb is None:
        return
    try:
        cb(text)
    except Exception:
        pass


def _ask_once(question, on_delta=None, on_stage=None):
    """跑一遍完整的多轮工具循环，返回一条 trace。"""
    t0 = time.time()
    _safe_cb(on_stage, "正在理解问题、匹配口径…")
    trace = {
        "question": question,
        "model": MODEL,
        "agent": "v3",
        "tools_offered": [t["function"]["name"] for t in TOOLS_V2],
        "sql": None,
        "tool_calls": [],
        "result_columns": [],
        "result_rows": [],
        "result_preview": "",
        "conclusion": "",
        "latency_ms": 0,
        "usage": {},
        "error": None,
        "rounds": 0,
        "df": None,
    }
    state = {"sql": None, "df": None, "ok_query": False, "clarify": None, "question": question}

    messages = [
        {"role": "system", "content": build_system_prompt(question)},   # ← 原来是 SYSTEM_PROMPT_V2
        {"role": "user", "content": question},
    ]

    try:
        client = get_client()
    except Exception as e:
        trace["error"] = "no_client"
        trace["conclusion"] = f"（无法连接模型：{e}）"
        trace["latency_ms"] = int((time.time() - t0) * 1000)
        return trace

    try:
        for turn in range(1, MAX_ROUNDS + 1):
            trace["rounds"] = turn
            resp = _call_model(client, messages, TOOLS_V2, _TEMP, on_delta)
            trace["usage"][f"call{turn}"] = _usage(resp)
            msg = resp.choices[0].message
            calls = getattr(msg, "tool_calls", None) or []

            if not calls:
                text, leaked = _sanitize_conclusion(msg.content or "")
                trace["conclusion"] = text
                if leaked:
                    trace["error"] = "tool_call_as_text"
                break

            messages.append({
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"},
                    }
                    for tc in calls
                ],
            })

            for tc in calls:
                name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except Exception:
                    args = {}
                _safe_cb(on_stage, f"正在执行 {name}…")
                out = _exec_tool(name, args, state)
                trace["tool_calls"].append({
                    "name": name,
                    "arguments": args,
                    "ok": not str(out).startswith(("错误", "工具执行失败", "SQL 执行失败")),
                    "error": None if not str(out).startswith(("错误", "工具执行失败", "SQL 执行失败")) else str(out)[:200],
                })
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": str(out)})

            if state["clarify"]:
                c = state["clarify"]
                trace["conclusion"] = (
                    f"需要先确认口径：{c['question_to_user']}\n（原因：{c['reason']}）"
                )
                break
        else:
            trace["error"] = "max_rounds"
            trace["conclusion"] = "（已达到最大工具轮次，未能给出结论）"

    except Exception as e:
        trace["error"] = f"exception: {type(e).__name__}"
        trace["conclusion"] = f"（执行出错：{e}）"

    if state["sql"]:
        trace["sql"] = state["sql"]
    if state.get("guard_notes"):
        trace["guard_notes"] = state["guard_notes"]
    if state["df"] is not None:
        cols, rows = _rows_for_json(state["df"])
        trace["result_columns"] = cols
        trace["result_rows"] = rows
        trace["result_preview"] = state["df"].head(20).to_string(index=False)
        trace["df"] = state["df"]

    if not state["ok_query"] and not state["clarify"] and trace["error"] is None:
        trace["error"] = "no_tool_call"

    trace["latency_ms"] = int((time.time() - t0) * 1000)
    return trace


# ---------- 自一致性投票（治漂移） ----------
# 背景：温度降到 0 之后盲测漂移没有减少（gen-temp0-r11 仍 6 题漂移），说明漂移来自
# 模型服务端的非确定性（batch/MoE 路由），不是采样温度能压住的。唯一有效的工程手段
# 是"多跑一次、按结果多数投票"：多花 1 次调用，换同一题多次作答一致。
_VOTE = max(1, int(os.environ.get("REVIEWMIND_VOTE", "1")))


def _vote_key(trace):
    """两次作答"算同一个结果"的判据：先看结果表，再看结论正文。

    只比数值会比错（浮点尾数、行序），所以结果表先规范化成 (列名, 行签名)；
    没有结果表（澄清/缺字段/报错）时退回比结论文本的前 120 字。
    """
    cols = trace.get("result_columns") or []
    rows = trace.get("result_rows") or []
    if cols or rows:
        try:
            rows_sig = tuple(tuple(r) for r in rows[:200])
        except Exception:
            rows_sig = tuple(str(r) for r in rows[:200])
        return ("table", tuple(cols), rows_sig)
    text = (trace.get("conclusion") or "").strip().replace(" ", "")[:120]
    return ("text", text)


def _pick(traces):
    """从 N 条 trace 里挑出多数一致的那条；全不一致时挑错误最少、轮次最少的一条。"""
    if len(traces) == 1:
        return traces[0]
    groups = {}
    for t in traces:
        groups.setdefault(_vote_key(t), []).append(t)
    best_key, best = max(groups.items(), key=lambda kv: len(kv[1]))
    picked = best[0]
    if len(best) == 1:
        picked = sorted(
            traces,
            key=lambda t: (t.get("error") is not None, t.get("rounds") or 0),
        )[0]
    picked["votes"] = len(traces)
    picked["vote_agree"] = len(best)
    # 投票的 token 也要算进成本，否则成本看板会漏掉多跑的那几次
    merged = {}
    for i, t in enumerate(traces):
        for k, v in (t.get("usage") or {}).items():
            merged[f"vote{i + 1}_{k}"] = v
    picked["usage"] = merged
    return picked


def ask_agent(question, history=None, on_delta=None, on_stage=None):
    """跑一轮问数（可选自一致性投票）。

    on_delta：正文增量回调（Web 端推首 token），只有第一遍会推。
    on_stage：阶段文案回调（如"正在执行 run_sql…"）——工具轮次里用户先看到的反馈，
              没有它的话，模型不写前言时用户要等到最后一轮才有字。
    REVIEWMIND_VOTE=N：跑 N 遍取多数（默认 1=不投票）。多跑的那几遍不推流，
              最后按 _pick 的规则合并成一条 trace。
    """
    traces = []
    for i in range(_VOTE):
        if i:
            _safe_cb(on_stage, f"第一次结果可能不稳定，正在复核（第 {i + 1} 遍）…")
        t = _ask_once(
            question,
            on_delta=on_delta if i == 0 else None,
            on_stage=on_stage if i == 0 else None,
        )
        traces.append(t)
        if t.get("error") == "no_client":
            break
    return _pick(traces)
