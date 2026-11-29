# -*- coding: utf-8 -*-
"""ReviewMind Web API：把 agent_v3.ask_agent 包成浏览器能调的 HTTP 接口。

为什么需要它：Streamlit 只能自己渲染，前端（Next.js）要的是一个 HTTP 契约。

启动（Windows，在仓库根目录）：
    D:/Tools/miniconda3/envs/dsh-agent/python.exe -m uvicorn web_api:app --reload --port 8000

自测：
    curl http://127.0.0.1:8000/api/health
    curl -X POST http://127.0.0.1:8000/api/ask -H "Content-Type: application/json" -d "{\"question\":\"2017 年每月 GMV 是多少？\"}"

接口：
    GET  /api/health       健康检查（前端启动时探活）
    GET  /api/examples     示例问题（前端空态直接用）
    POST /api/ask          一次性返回完整结果（最简单，先跑通这个）
    POST /api/ask/stream   SSE 分阶段推送：stage → result → done
"""
import json
import os
import queue
import threading
import time
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

import metrics

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

# 只允许这些来源跨域访问；部署后把 Vercel 域名加进环境变量 CORS_ORIGINS
ORIGINS = [
    o.strip()
    for o in os.environ.get(
        "CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
    ).split(",")
    if o.strip()
]
# 可选访问口令：设了就必须带 X-Access-Code 头，没设就是本地开发模式
ACCESS_CODE = os.environ.get("ACCESS_CODE", "").strip()

app = FastAPI(title="ReviewMind API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

_agent = None
_import_error: Optional[str] = None


def get_agent():
    """延迟导入：/api/health 不该因为模型配置缺失而挂掉。"""
    global _agent, _import_error
    if _agent is None and _import_error is None:
        try:
            import agent_v3

            _agent = agent_v3
        except Exception as e:  # 缺依赖 / 缺 key / 口径库坏了，都在这里暴露
            _import_error = f"{type(e).__name__}: {e}"
    if _agent is None:
        raise HTTPException(status_code=500, detail=f"后端不可用：{_import_error}")
    return _agent


def check_code(code: Optional[str]) -> None:
    if ACCESS_CODE and code != ACCESS_CODE:
        raise HTTPException(status_code=401, detail="访问口令不正确")


class AskBody(BaseModel):
    question: str = ""
    history: list = []  # 先留位：当前 ask_agent 只吃单轮，接多轮时再用


# 空态示例 = 录制题：5 题都过了「同题 3 连跑结果一致」，
# 原「支付方式客单价」「配送延迟州排名」两题会漂移（口径自由度太多），已换掉。
_DEFAULT_EXAMPLES = [
    "2017 年每月 GMV 是多少？",
    "收入最高的 10 个商品类目？",
    "1 星订单的订单状态分布？",
    "2017 年每个月的订单数是多少？",
    "各州的客户数是多少？",
]

# 示例题必须跟着库走：换到第二域时前端空态不能再展示 Olist 的问题。
# 用 REVIEWMIND_EXAMPLES 覆盖，竖线分隔（示例：A|B|C）。
EXAMPLES = [
    q.strip() for q in os.environ.get("REVIEWMIND_EXAMPLES", "").split("|") if q.strip()
] or _DEFAULT_EXAMPLES


def to_payload(trace: dict) -> dict:
    """把 agent 的 trace 变成前端契约。前端只认这个结构，内部字段随便改。"""
    usage = trace.get("usage") or {}
    tokens = sum(int(v.get("total_tokens", 0) or 0) for v in usage.values())
    conclusion = trace.get("conclusion") or ""
    return {
        "ok": trace.get("error") is None and bool(conclusion),
        "question": trace.get("question"),
        "conclusion": conclusion,
        "sql": trace.get("sql"),
        "columns": trace.get("result_columns") or [],
        "rows": trace.get("result_rows") or [],
        "latency_ms": trace.get("latency_ms") or 0,
        "tokens": tokens,
        "rounds": trace.get("rounds") or 0,
        "error": trace.get("error"),
        "guard_notes": trace.get("guard_notes") or [],
    }


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _record(payload: dict, t0: float, first_stage_ms: int = 0, first_token_ms: int = 0) -> None:
    """记一行指标：P95/成本看板的数据源，指标失败不影响回答（metrics 内部吞异常）。

    first_token_ms 只有流式请求才有值；0 表示没量到，不能当 0ms 算进分位数。
    """
    metrics.record(
        ok=bool(payload.get("ok")),
        latency_ms=int((time.perf_counter() - t0) * 1000),
        first_stage_ms=int(first_stage_ms),
        first_token_ms=int(first_token_ms),
        tokens=int(payload.get("tokens") or 0),
        rounds=int(payload.get("rounds") or 0),
        question_len=len(payload.get("question") or ""),
    )


@app.get("/api/health")
def health():
    ok = _agent is not None or _import_error is None
    return {
        "ok": ok,
        "agent_loaded": _agent is not None,
        "import_error": _import_error,
        "auth_required": bool(ACCESS_CODE),
    }


@app.get("/api/examples")
def examples():
    return {"examples": EXAMPLES}


@app.get("/api/metrics")
def get_metrics(limit: int = 200, x_access_code: Optional[str] = Header(None, alias="X-Access-Code")):
    """最近 N 次请求的 P50/P95/均值。看板与验收（首 token <2s、P95 <8s）都读这里。

    设了 ACCESS_CODE 时这个接口也要校验：指标不含问题原文，但容量信息同样不该对公网敞开。
    """
    check_code(x_access_code)
    return metrics.summary(limit=max(1, min(int(limit), 5000)))


@app.post("/api/ask")
def ask(body: AskBody, x_access_code: Optional[str] = Header(None, alias="X-Access-Code")):
    check_code(x_access_code)
    question = (body.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="question 不能为空")
    agent = get_agent()
    t0 = time.perf_counter()
    trace = agent.ask_agent(question)  # 同步函数，FastAPI 会自动放进线程池
    payload = to_payload(trace)
    _record(payload, t0)
    return payload


@app.post("/api/ask/stream")
def ask_stream(body: AskBody, x_access_code: Optional[str] = Header(None, alias="X-Access-Code")):
    check_code(x_access_code)
    question = (body.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="question 不能为空")
    agent = get_agent()
    t_req = time.perf_counter()

    def generate():
        box: dict = {}
        t0 = time.time()
        q: "queue.Queue[tuple]" = queue.Queue()

        def on_delta(piece: str) -> None:
            # agent 在模型线程里回调，这里只入队，不直接 yield（生成器不能跨线程）
            q.put(("token", piece))

        def on_stage(text: str) -> None:
            # 工具轮次的进度（正在查口径/SQL…）：第一条正文要等 SQL 跑完才出
            q.put(("stage", text))

        def work():
            try:
                box["trace"] = agent.ask_agent(question, on_delta=on_delta, on_stage=on_stage)
            except Exception as e:
                box["error"] = f"{type(e).__name__}: {e}"
            finally:
                q.put(("end", None))

        thread = threading.Thread(target=work, daemon=True)
        thread.start()

        # 首字节时延：SSE 第一条事件发出前已经等了多久
        first_stage_ms = int((time.perf_counter() - t_req) * 1000)
        first_token_ms = 0
        yield sse("stage", {"text": "正在理解问题、匹配口径…", "elapsed_ms": 0})

        # 正文增量逐条推出（真首 token）；同一时刻没有增量就发心跳，让前端知道没卡死
        while True:
            try:
                kind, piece = q.get(timeout=2.0)
            except queue.Empty:
                if not thread.is_alive() and q.empty():
                    break
                yield sse(
                    "stage",
                    {
                        "text": f"已用时 {int(time.time() - t0)}s：正在查数并组织结论…",
                        "elapsed_ms": int((time.time() - t0) * 1000),
                    },
                )
                continue
            if kind == "end":
                break
            if kind == "stage":
                yield sse("stage", {"text": piece, "elapsed_ms": int((time.time() - t0) * 1000)})
                continue
            if first_token_ms == 0:
                first_token_ms = int((time.perf_counter() - t_req) * 1000)
            yield sse("token", {"text": piece, "elapsed_ms": int((time.time() - t0) * 1000)})

        if "error" in box:
            payload = {"ok": False, "question": question, "tokens": 0, "rounds": 0}
            yield sse("error", {"message": box["error"]})
        else:
            payload = to_payload(box["trace"])
            payload["first_token_ms"] = first_token_ms
            yield sse("result", payload)
        _record(payload, t_req, first_stage_ms=first_stage_ms, first_token_ms=first_token_ms)
        yield sse("done", {"elapsed_ms": int((time.time() - t0) * 1000), "first_token_ms": first_token_ms})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # 防止 nginx / Vercel 把流缓冲成一次性返回
        },
    )
