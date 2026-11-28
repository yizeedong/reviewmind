# -*- coding: utf-8 -*-
"""tests/test_stream.py —— 流式调用解析的单测（不联网、不调模型）。

跑法（仓库根目录）：
    python tests/test_stream.py

覆盖四件事：
1. 正文增量逐片回调 on_delta，拼回完整 content
2. 工具调用按 index 跨 chunk 累积（name / arguments 都是碎片）
3. 网关不认 stream_options 时去掉它重试
4. on_delta=None 时走非流式，原样返回底层对象
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import agent_v3  # noqa: E402

FAILED = []


def check(name, cond, detail=""):
    print(("[OK ] " if cond else "[FAIL] ") + name + ("" if cond else f"  {detail}"))
    if not cond:
        FAILED.append(name)


# ---------- 假 SDK 对象 ----------
def chunk(content=None, tool_calls=None, usage=None):
    delta = type("_Delta", (), {"content": content, "tool_calls": tool_calls})()
    choice = type("_Choice", (), {"delta": delta, "index": 0})()
    return type("_Chunk", (), {"choices": [choice], "usage": usage})()


def tc(index, id_=None, name=None, arguments=None):
    fn = type("_Fn", (), {"name": name, "arguments": arguments})()
    return type("_TC", (), {"index": index, "id": id_, "function": fn})()


def usage(p=11, c=22, t=33):
    return type("_Usage", (), {"prompt_tokens": p, "completion_tokens": c, "total_tokens": t})()


class FakeCompletions:
    def __init__(self, chunks, typeerror_on_stream_options=False):
        self.chunks = list(chunks)
        self.calls = []
        self.typeerror_on_stream_options = typeerror_on_stream_options

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.typeerror_on_stream_options and "stream_options" in kwargs:
            raise TypeError("unexpected keyword argument 'stream_options'")
        if kwargs.get("stream"):
            return iter(self.chunks)
        # 非流式：返回一个和 _Resp 同形的对象
        msg = type("_M", (), {"content": "非流式", "tool_calls": None})()
        return type("_R", (), {"choices": [type("_C", (), {"message": msg})()], "usage": usage()})()


class FakeClient:
    def __init__(self, chunks, typeerror_on_stream_options=False):
        self.chat = type(
            "_Chat",
            (),
            {"completions": FakeCompletions(chunks, typeerror_on_stream_options)},
        )()


def main():
    # 1) 正文流
    pieces = []
    client = FakeClient([
        chunk(content="口径："),
        chunk(content="GMV 只算"),
        chunk(content="已签收。"),
        chunk(usage=usage()),
    ])
    resp = agent_v3._call_model(client, [], [], 0.0, on_delta=pieces.append)
    check("on_delta 收到 3 片", pieces == ["口径：", "GMV 只算", "已签收。"], str(pieces))
    check("content 拼回完整正文", resp.choices[0].message.content == "口径：GMV 只算已签收。", str(resp.choices[0].message.content))
    check("无工具调用时为 None", resp.choices[0].message.tool_calls is None, str(resp.choices[0].message.tool_calls))
    check("usage 取到末片的值", resp.usage and resp.usage.total_tokens == 33, str(resp.usage))
    check("流式请求带了 stream_options", client.chat.completions.calls[0].get("stream_options") == {"include_usage": True}, str(client.chat.completions.calls[0]))

    # 2) 工具调用跨 chunk 累积（两个调用、参数分片）
    client = FakeClient([
        chunk(tool_calls=[tc(0, id_="call_a", name="run_", arguments='{"sq')]),
        chunk(tool_calls=[tc(0, name="sql", arguments='l": "SELECT 1"}')]),
        chunk(tool_calls=[tc(1, id_="call_b", name="ask_clarification", arguments='{"reason": "缺维度"}')]),
        chunk(usage=usage()),
    ])
    resp = agent_v3._call_model(client, [], [], 0.0, on_delta=lambda _: None)
    calls = resp.choices[0].message.tool_calls
    check("两个工具调用", len(calls) == 2, str([(c.id, c.function.name) for c in calls]))
    check("按 index 拼回 name", calls[0].function.name == "run_sql", calls[0].function.name)
    check("按 index 拼回 arguments", calls[0].function.arguments == '{"sql": "SELECT 1"}', calls[0].function.arguments)
    check("第二个调用独立", calls[1].id == "call_b" and calls[1].function.name == "ask_clarification", str(calls[1].function.name))

    # 3) 网关不认 stream_options → 去掉重试
    client = FakeClient([chunk(content="ok"), chunk(usage=usage())], typeerror_on_stream_options=True)
    resp = agent_v3._call_model(client, [], [], 0.0, on_delta=lambda _: None)
    check("TypeError 后重试成功", resp.choices[0].message.content == "ok", str(resp.choices[0].message.content))
    check("重试去掉了 stream_options", "stream_options" not in client.chat.completions.calls[1], str(client.chat.completions.calls[1]))

    # 4) 非流式路径不变
    client = FakeClient([])
    resp = agent_v3._call_model(client, [], [], 0.0, on_delta=None)
    check("非流式原样返回", resp.choices[0].message.content == "非流式", str(resp))
    check("非流式不带 stream", not client.chat.completions.calls[0].get("stream"), str(client.chat.completions.calls[0]))
    check("非流式温度透传", client.chat.completions.calls[0].get("temperature") == 0.0, str(client.chat.completions.calls[0]))

    # 5) 自一致性投票：多数一致时选多数那条
    def tr(cols, rows, err=None, rounds=3, usage=None, conclusion=""):
        return {"result_columns": cols, "result_rows": rows, "error": err,
                "rounds": rounds, "usage": usage or {"call1": {"total_tokens": 100}},
                "conclusion": conclusion}

    a = tr(["x"], [[1]])
    b = tr(["x"], [[2]], err="no_tool_call")
    picked = agent_v3._pick([a, tr(["x"], [[1]]), b])
    check("投票选多数一致的那条", picked["result_rows"] == [[1]], str(picked["result_rows"]))
    check("投票记录票数", picked.get("votes") == 3 and picked.get("vote_agree") == 2, str(picked.get("votes")))
    check("投票合并 usage", "vote3_call1" in picked["usage"], str(list(picked["usage"])))

    # 6) 全不一致 → 挑无错、轮次少的
    picked = agent_v3._pick([tr(["x"], [[3]], err="no_tool_call", rounds=9), tr(["x"], [[4]], rounds=2)])
    check("全不一致时挑错误少的", picked["result_rows"] == [[4]], str(picked["result_rows"]))

    # 7) 只有一遍时原样返回
    only = tr(["x"], [[5]])
    check("单遍不投票原样返回", agent_v3._pick([only]) is only)

    if FAILED:
        print(f"\nFAILED {len(FAILED)}: {FAILED}")
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
