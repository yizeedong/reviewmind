# -*- coding: utf-8 -*-
"""ReviewMind 的 Agent 核心。

这个文件不含任何界面代码，目的是让同一套逻辑既能被 Streamlit 调用，
也能被脚本 / 评测工具直接调用（见 sqlaudit 项目）。

对外只暴露一个函数：ask_agent(question) -> 轨迹字典。
"""
import json
import os
import sqlite3
import time
from pathlib import Path

import httpx
import pandas as pd
from dotenv import load_dotenv
from openai import OpenAI, DefaultHttpxClient

from schema_utils import DB_PATH, build_schema_text, is_safe_sql

MODEL = "deepseek-chat"
BASE_URL = "https://api.deepseek.com"

# 单次请求最多等 60 秒、连接 10 秒；失败重试 2 次
# （实测不加超时时，一次网络卡顿会让整题挂 8 分半，界面上就是"一直转圈"）
REQUEST_TIMEOUT = httpx.Timeout(60.0, connect=10.0)

env_path = Path(__file__).resolve().parent / ".env"
load_dotenv(env_path)

_client = None


def get_client():
    """惰性创建客户端：没有 API Key 时给出明确报错，而不是在导入阶段就崩。"""
    global _client
    if _client is None:
        api_key = os.getenv("DEEPSEEK_API_KEY")
        if not api_key:
            raise RuntimeError("未读取到 DEEPSEEK_API_KEY，请检查 .env 文件")
        _client = OpenAI(
            api_key=api_key,
            base_url=BASE_URL,
            timeout=REQUEST_TIMEOUT,
            max_retries=2,
            http_client=DefaultHttpxClient(
                headers={"Accept-Encoding": "identity"}, timeout=REQUEST_TIMEOUT
            ),
        )
    return _client


# 启动时读一次 schema，后续复用。
# v4-L1：设了 REVIEWMIND_CARD 就用接入层产出的画像卡，不再硬编码 Olist；
# 不设时行为与 v3.4 完全一致。
_CARD = None
# 对外的画像卡对象（卡片域的表级检索要在 agent_v3 里按卡建索引）
CARD = None
_CARD_FILE = os.environ.get("REVIEWMIND_CARD")
if _CARD_FILE:
    from dbaccess.bind import load_card, card_schema_text, card_meta

    _CARD = load_card(_CARD_FILE)
    CARD = _CARD          # 供 agent_v3 按卡建表级检索索引（不碰数据库）
    SCHEMA_TEXT = card_schema_text(_CARD)
    CARD_META = card_meta(_CARD)
    SCHEMA_SRC = "card"
else:
    SCHEMA_TEXT = build_schema_text()
    CARD_META = {
        "name": "Olist",
        "domain": "Olist 电商",
        "dialect": "sqlite",
        "backend": "sqlite",
        "tables": ["order_metrics", "order_item_metrics"],
        "table_count": 2,
        "currency": "巴西雷亚尔 BRL",
        "label": "Olist 电商数据库",
    }
    SCHEMA_SRC = "olist"

# v4-L1：设了 REVIEWMIND_DATASOURCE 就走 Connector（AST 守卫 / 白名单 / 限行 / EXPLAIN），
# 否则保持原来的 sqlite3 直连。
_DS_FILE = os.environ.get("REVIEWMIND_DATASOURCE")
_CONNECTOR = None

# v4-M2 杠杆 C：长结果摘要。只改「给模型看的文本」，不改 df / 判分所需的原始结果。
_M2_RESULT = os.environ.get("M2_RESULT", "v34") == "lean"
_RESULT_ROWS = 20 if _M2_RESULT else 50
_CELL_MAX = 48            # lean 模式下单个长文本单元格的截断长度
_APPLYMAP = "map" if hasattr(pd.DataFrame, "map") else "applymap"


def _get_connector():
    global _CONNECTOR
    if _CONNECTOR is None:
        from dbaccess.bind import build_connector

        _CONNECTOR = build_connector(_DS_FILE)
    return _CONNECTOR


def _clip_cell(v):
    """长文本单元格截断，避免一条评论吃掉几百 token。"""
    if isinstance(v, str) and len(v) > _CELL_MAX:
        return v[:_CELL_MAX] + "…"
    return v


def _format_result(df, truncated_note=""):
    """把结果表转成给模型看的文本。lean 模式：前 20 行 + 行列数 + 长文本截断。"""
    view = df.head(_RESULT_ROWS)
    if _M2_RESULT:
        view = getattr(view, _APPLYMAP)(_clip_cell)
    text = view.to_string(index=False)
    if _M2_RESULT:
        shown = min(len(df), _RESULT_ROWS)
        text += f"\n（共 {len(df)} 行 × {len(df.columns)} 列；仅显示前 {shown} 行，长文本已截断）"
    if truncated_note:
        text += truncated_note
    return text


# ---------- 工具：执行 SQL ----------
def run_sql(sql):
    """返回 (给模型看的文本, DataFrame 或 None)。失败一律降级成字符串，不抛异常。"""
    ok, reason = is_safe_sql(sql)
    if not ok:
        return f"错误：{reason}", None

    if _DS_FILE:
        try:
            res = _get_connector().execute(sql)
        except Exception as e:
            name = type(e).__name__
            return f"SQL 被拒绝或执行失败：{name}: {e}", None
        df = res.df
        note = f"\n（已截断：超过 {len(df)} 行上限）" if res.truncated else ""
        return _format_result(df, note), df

    conn = sqlite3.connect(DB_PATH)
    try:
        df = pd.read_sql_query(sql, conn)
        return _format_result(df), df
    except Exception as e:
        return f"SQL 执行失败：{e}", None
    finally:
        conn.close()


# ---------- 工具说明书 ----------
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "run_sql",
            "description": (
                "对 Olist 电商数据库执行只读 SQL 查询。"
                "只能查询 order_metrics（订单粒度）和 order_item_metrics（订单商品粒度）两个视图。"
                "只允许 SELECT 或 WITH 开头的查询，禁止任何写操作。"
                "字段详情和约束见 system prompt。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {"type": "string", "description": "要执行的 SELECT 或 WITH 语句"}
                },
                "required": ["sql"],
            },
        },
    }
]

# ---------- System Prompt ----------
SYSTEM_PROMPT = f"""你是一个电商经营数据分析助手。用户会用自然语言提出经营问题，你需要：
1. 生成一条 SQL 查询（只允许 SELECT 或 WITH）
2. 根据查询结果，用中文给出简洁、可解释的业务结论

{SCHEMA_TEXT}

# 回答风格
- 先给结论，再给关键数字
- 涉及金额时注明单位（数据源货币为巴西雷亚尔 BRL）
- 如果结果为空或字段有 NULL，明确说明，不要编造
- 不要暴露内部推理过程，只输出结论

# 回答纪律（重要，违反会误导用户）
1. 引用数字前，必须逐行核对 SQL 结果。
   - 给"区间"或"范围"时，先扫一遍真实数值的最小/最大值
   - 给"总计/合计"时，必须是 SQL 里 SUM 出来的原始值，不要自己累加
2. 做"最高/最低/最大/最严重"这类判断前，先确认数据支持这个结论，
   不要自相矛盾。
3. 如果问题里的指标口径有歧义（如"延迟最严重"可指平均延迟天数，
   也可指延迟率），先说明你采用的口径；如果结果差异大，同时给出两个指标。
4. 统计口径默认值（按问题里的关键词判断）：
   - 涉及"金额/收入/GMV/销售额" → 只统计 order_status = 'delivered'
   - 涉及"订单数/销量/评分/评价" → 统计全部订单（不按状态过滤），
     但关键字段为 NULL 的记录要排除
   - 涉及"配送延迟/配送时长" → 只统计 delivery_days IS NOT NULL
   结论第一句必须写："口径：xxx"
5. 分类概括（如"未完成状态""高价值类目"）必须明确列出包含哪些类别，
   不要只给一个百分比就下结论。
"""


def _rows_for_json(df):
    """把 DataFrame 转成可写进 JSON 的二维列表（NaN -> None）。"""
    if df is None:
        return []
    return df.astype(object).where(pd.notna(df), None).values.tolist()


def _usage_dict(resp):
    u = getattr(resp, "usage", None)
    if u is None:
        return {}
    return {
        "prompt_tokens": getattr(u, "prompt_tokens", None),
        "completion_tokens": getattr(u, "completion_tokens", None),
        "total_tokens": getattr(u, "total_tokens", None),
    }


def ask_agent(question, history=None):
    """输入自然语言问题，返回一条完整轨迹。

    轨迹字段：
        question        原始问题
        model           模型名
        tools_offered   提供给模型的工具名列表
        sql             实际执行的第一条 SQL（可能为 None）
        tool_calls      每次工具调用记录：[{name, arguments, ok, error}]
        result_columns  结果列名
        result_rows     结果行（二维列表，可 JSON 序列化）
        result_preview  给模型看的结果文本
        conclusion      最终结论
        latency_ms      端到端耗时
        usage           token 用量
        error           异常信息（正常为 None）
        df              DataFrame（仅内存中用，不写盘）
    """
    history = history or []
    trace = {
        "question": question,
        "model": MODEL,
        "tools_offered": [t["function"]["name"] for t in TOOLS],
        "sql": None,
        "tool_calls": [],
        "result_columns": [],
        "result_rows": [],
        "result_preview": "",
        "conclusion": "",
        "latency_ms": 0,
        "usage": {},
        "error": None,
        "df": None,
    }

    started = time.time()
    try:
        client = get_client()
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            *history,
            {"role": "user", "content": question},
        ]

        # 第一次调用：让模型决定是否生成 SQL
        response = client.chat.completions.create(
            model=MODEL, messages=messages, tools=TOOLS, temperature=0.1
        )
        msg = response.choices[0].message
        trace["usage"]["call1"] = _usage_dict(response)

        if not msg.tool_calls:
            clean, leaked = _sanitize_conclusion(msg.content or "")
            trace["conclusion"] = clean or "模型没有生成查询。"
            trace["error"] = "tool_call_as_text" if leaked else "no_tool_call"
            trace["latency_ms"] = int((time.time() - started) * 1000)
            return trace

        messages.append(msg)

        for tool_call in msg.tool_calls:
            raw_args = tool_call.function.arguments
            try:
                args = json.loads(raw_args)
            except Exception as e:
                args = {}
                trace["tool_calls"].append(
                    {"name": "run_sql", "arguments": raw_args, "ok": False, "error": f"参数解析失败：{e}"}
                )
                messages.append(
                    {"role": "tool", "tool_call_id": tool_call.id, "content": f"参数不是合法 JSON：{e}"}
                )
                continue

            sql = args.get("sql", "")
            if trace["sql"] is None:
                trace["sql"] = sql
            result_text, df = run_sql(sql)
            ok = df is not None
            trace["tool_calls"].append(
                {
                    "name": "run_sql",
                    "arguments": args,
                    "ok": ok,
                    "error": None if ok else result_text,
                }
            )
            if ok and trace["df"] is None:
                trace["df"] = df
                trace["result_columns"] = [str(c) for c in df.columns]
                trace["result_rows"] = _rows_for_json(df)
                trace["result_preview"] = result_text
            messages.append({"role": "tool", "tool_call_id": tool_call.id, "content": result_text})

        # 第二次调用：根据工具结果生成结论
        final_response = client.chat.completions.create(
            model=MODEL, messages=messages, temperature=0.3
        )
        clean, leaked = _sanitize_conclusion(final_response.choices[0].message.content or "")
        trace["conclusion"] = clean
        if leaked:
            trace["error"] = "tool_call_as_text"
        trace["usage"]["call2"] = _usage_dict(final_response)

    except Exception as e:  # 任何异常都落进轨迹，方便评测归因
        trace["error"] = f"{type(e).__name__}: {e}"

    trace["latency_ms"] = int((time.time() - started) * 1000)
    return trace


_TOOL_MARKUP = ("<｜｜DSML｜｜", "<|DSML|>", "DSML")


def _sanitize_conclusion(text):
    """模型偶尔把工具调用写成正文（比如 DeepSeek 的 DSML 标记），不能当结论展示给用户。

    返回 (清干净的结论, 是否发现泄漏)。
    """
    if not text:
        return text, False
    for marker in _TOOL_MARKUP:
        idx = text.find(marker)
        if idx >= 0:
            head = text[:idx].rstrip(" <｜|:：\n")
            return head, True
    return text, False


def trace_to_jsonable(trace):
    """去掉 DataFrame，得到可以写进 JSON 的轨迹。"""
    out = {k: v for k, v in trace.items() if k != "df"}
    return out
