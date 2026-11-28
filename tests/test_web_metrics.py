# -*- coding: utf-8 -*-
"""tests/test_web_metrics.py —— P4 计时埋点与 /api/metrics 的自测（不联网、不调模型）。

跑法（仓库根目录，用跑 web_api 的那个解释器）：
    python tests/test_web_metrics.py

思路：把 get_agent 打成假 agent（返回固定 trace、睡 30ms），用 TestClient 打两个接口，
断言指标落盘、P95 计算正确、SSE 事件齐全。
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAILED = []


def check(name, cond, detail=""):
    print(("[OK ] " if cond else "[FAIL] ") + name + ("" if cond else f"  {detail}"))
    if not cond:
        FAILED.append(name)


def fake_trace(question):
    return {
        "question": question,
        "sql": "SELECT 1",
        "result_columns": ["x"],
        "result_rows": [[1]],
        "conclusion": "结论：1",
        "latency_ms": 30,
        "usage": {"call1": {"total_tokens": 120}, "call2": {"total_tokens": 80}},
        "rounds": 2,
        "error": None,
        "guard_notes": [],
    }


class FakeAgent:
    def ask_agent(self, question, on_delta=None, on_stage=None):
        # 模拟流式：先吐两片正文增量（覆盖 SSE token 事件与真首 token 时延），再返回整包
        if on_stage:
            on_stage("正在执行 run_sql…")
        if on_delta:
            for piece in ("结论：", "1"):
                on_delta(piece)
        time.sleep(0.03)
        return fake_trace(question)


def main():
    tmpdir = tempfile.mkdtemp(prefix="rm_metrics_")
    log = Path(tmpdir) / "metrics.jsonl"
    os.environ["REVIEWMIND_METRICS"] = str(log)

    import metrics
    import web_api
    from fastapi.testclient import TestClient

    # 单元：P95 最近秩法
    vals = list(range(1, 101))
    with log.open("w", encoding="utf-8") as f:
        for v in vals:
            f.write(json.dumps({"ok": True, "latency_ms": v, "tokens": 10, "rounds": 1}) + "\n")
    s = metrics.summary(200)
    check("P95 最近秩 = 95", s["latency_ms"]["p95"] == 95, str(s))
    check("P50 最近秩 = 50", s["latency_ms"]["p50"] == 50, str(s))
    check("均值 token", s["tokens"]["avg"] == 10, str(s))

    # 空文件不炸
    os.environ["REVIEWMIND_METRICS"] = str(Path(tmpdir) / "empty.jsonl")
    s0 = metrics.summary(10)
    check("空指标文件返回 n=0", s0["n"] == 0 and s0["latency_ms"]["p95"] == 0, str(s0))

    # 接口：假 agent
    log = Path(tmpdir) / "api.jsonl"
    os.environ["REVIEWMIND_METRICS"] = str(log)
    web_api.get_agent = lambda: FakeAgent()
    client = TestClient(web_api.app)

    r = client.post("/api/ask", json={"question": "2017 年每月 GMV？"})
    check("POST /api/ask 200", r.status_code == 200, r.text[:200])
    body = r.json()
    check("payload ok=True", body["ok"] is True, str(body)[:200])
    check("payload tokens=200", body["tokens"] == 200, str(body.get("tokens")))

    # SSE
    events, tokens, stages = [], [], []
    cur = None
    with client.stream("POST", "/api/ask/stream", json={"question": "各州订单数？"}) as resp:
        check("SSE 200", resp.status_code == 200)
        for line in resp.iter_lines():
            if line.startswith("event:"):
                cur = line.split(":", 1)[1].strip()
                events.append(cur)
            elif line.startswith("data:") and cur == "stage":
                try:
                    stages.append(json.loads(line.split(":", 1)[1].strip()).get("text") or "")
                except Exception:
                    pass
            elif line.startswith("data:") and cur == "token":
                try:
                    d = json.loads(line.split(":", 1)[1].strip())
                except Exception:
                    continue
                tokens.append(d.get("text") or "")
    check("SSE 含 stage/result/done", events[:1] == ["stage"] and "result" in events and events[-1] == "done", str(events))
    check("SSE 推了 token 事件", events.count("token") == 2, str(events))
    check("token 增量按序拼接", "".join(tokens) == "结论：1", str(tokens))
    check("工具进度被转发为 stage", any("run_sql" in t for t in stages), str(stages))

    m = client.get("/api/metrics").json()
    check("指标 n=2", m["n"] == 2, str(m))
    check("ok_rate=1", m["ok_rate"] == 1.0, str(m))
    check("P95 有值", m["latency_ms"]["p95"] >= 30, str(m))
    check("token 均值=200", m["tokens"]["avg"] == 200, str(m))
    check("first_stage 有记录", m["first_stage_ms"]["p50"] >= 0, str(m))
    # 只有流式那次能测到首 token；0 不算，所以 n 应为 1
    check("first_token 有记录且>0", m["first_token_ms"]["n"] == 1 and m["first_token_ms"]["p50"] > 0, str(m.get("first_token_ms")))

    # 落盘可读
    lines = [ln for ln in log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    check("指标落盘 2 行", len(lines) == 2, str(len(lines)))

    # 鉴权：设了口令后 /api/metrics 也必须带 X-Access-Code
    from fastapi import HTTPException

    web_api.ACCESS_CODE = "s3cret"
    r_deny = client.get("/api/metrics")
    check("/api/metrics 无口令 401", r_deny.status_code == 401, str(r_deny.status_code))
    r_ok = client.get("/api/metrics", headers={"X-Access-Code": "s3cret"})
    check("/api/metrics 带口令 200", r_ok.status_code == 200, str(r_ok.status_code))
    web_api.ACCESS_CODE = ""

    if FAILED:
        print(f"\nFAILED {len(FAILED)}: {FAILED}")
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
