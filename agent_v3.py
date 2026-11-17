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
from semantic.retrieve import build_idf, load_glossary, retrieve

MAX_ROUNDS = 10

# ---------- 口径知识库：v3 把它从代码搬到文件，用检索取 ----------
# 环境变量 GLOSSARY 可切换：glossary.json（17 条，含 test 来源）或 glossary_lean.json（11 条，无泄漏）
_SEM_DIR = Path(__file__).resolve().parent / "semantic"
_GLOSSARY_FILE = os.environ.get("GLOSSARY", "glossary.json")
_GLOSSARY = load_glossary(str(_SEM_DIR / _GLOSSARY_FILE))
_IDF = build_idf(_GLOSSARY)

print(f"[v3] 口径库 {_GLOSSARY_FILE}：{len(_GLOSSARY)} 条")

def lookup_caliber(query):
    """按问题检索最相关的 3 条口径，返回给模型。"""
    hits = retrieve(query, _GLOSSARY, k=3, idf=_IDF)
    if not hits:
        return "没有找到相关口径。按数据字典的字面含义理解，并在结论里声明你用的口径。"
    return "\n\n".join(
        f"【{item['metric']}】规则：{item['rule']}\n坑：{item['pitfall']}"
        for item, _ in hits
    )


def list_tables():
    return SCHEMA_TEXT


# ---------- 工具说明书（v2 共 4 个） ----------
TOOLS_V2 = [
    {
        "type": "function",
        "function": {
            "name": "list_tables",
            "description": "查看数据库里有哪些视图、每个视图有哪些字段。不确定字段名时先调这个，不要猜。",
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
            "description": (
                "对 Olist 电商数据库执行只读 SQL。只能查 order_metrics（订单粒度）和 "
                "order_item_metrics（订单商品粒度）两个视图，只允许 SELECT 或 WITH。"
            ),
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

SYSTEM_PROMPT_V2 = """你是一个电商经营数据分析助手，可以多轮调用工具来回答用户的问题。

工作方式：
- 不确定字段名 → 先 list_tables
- 涉及金额、延迟、评分、趋势、数据范围、客单价 → 先 lookup_caliber 检索口径，不要凭印象写 SQL
- 需要数据 → 用 run_sql 查，一次只查你真正需要的东西
- 拿到的数据不够回答 → 继续查，最多 10 轮
- 题目本身没法直接答（口径有歧义且差异大、维度不存在、时间范围不明）→ 用 ask_clarification 提问，不要自己编一个口径硬答

输出要求：
- 先给结论，再给关键数字，中文，简洁
- 引用数字必须来自工具返回的结果，不要自己累加或推算
- 明确写出采用的口径，第一句以「口径：」开头（如果本题是澄清或指出缺字段，则不需要）
- 金额单位是巴西雷亚尔 BRL
- 不要暴露工具调用过程，也不要输出任何标记或代码块
"""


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
            return list_tables()
        if name == "lookup_caliber":
            return lookup_caliber(args.get("query", ""))
        if name == "run_sql":
            sql = args.get("sql", "")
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


def ask_agent(question, history=None):
    t0 = time.time()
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
    state = {"sql": None, "df": None, "ok_query": False, "clarify": None}

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT_V2},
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
            resp = client.chat.completions.create(
                model=MODEL,
                messages=messages,
                tools=TOOLS_V2,
                temperature=0.1,
            )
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
