# -*- coding: utf-8 -*-
"""metrics.py —— 极轻量的请求指标记录（P4：首 token / P95 计时）。

为什么不用 Prometheus/Langfuse：当前是单机单进程，先要的是"能算出 P95"。
每次 /api/ask 落一行 JSON 到 out/metrics.jsonl，/api/metrics 读最后 N 行算分位数。
文件 IO 加锁、异常吞掉——指标坏了不能影响回答。

环境变量：
    REVIEWMIND_METRICS  指标文件路径（默认 out/metrics.jsonl），测试时指向临时文件
"""
import json
import os
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_LOCK = threading.Lock()


def log_path() -> Path:
    p = Path(os.environ.get("REVIEWMIND_METRICS", str(ROOT / "out" / "metrics.jsonl")))
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def record(**fields) -> None:
    """追加一条指标。任何异常都吞掉（指标不该拖垮主流程）。"""
    row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **fields}
    try:
        with _LOCK:
            with log_path().open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _percentile(sorted_vals, q):
    """最近秩法（nearest-rank）：P95 就是第 ceil(0.95*n) 个，简单可复核。"""
    if not sorted_vals:
        return 0
    import math

    k = max(1, min(len(sorted_vals), math.ceil(q * len(sorted_vals))))
    return sorted_vals[k - 1]


def _tail(limit: int, path: Path | None = None):
    """读文件最后 limit 行；文件很大时也只读尾部，避免整文件载入。"""
    path = path or log_path()
    if not path.exists():
        return []
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            block = min(size, 256 * 1024)
            f.seek(size - block)
            chunk = f.read().decode("utf-8", "ignore")
        lines = [ln for ln in chunk.splitlines() if ln.strip()]
        # 第一行可能被截断，丢弃
        if size > block and lines:
            lines = lines[1:]
        out = []
        for ln in lines[-limit:]:
            try:
                out.append(json.loads(ln))
            except Exception:
                continue
        return out
    except Exception:
        return []


def summary(limit: int = 200) -> dict:
    """最近 limit 次请求的分位数汇总。空文件返回全 0，不抛异常。"""
    rows = _tail(limit)
    n = len(rows)
    ok = sum(1 for r in rows if r.get("ok"))
    lat = sorted(int(r.get("latency_ms") or 0) for r in rows)
    ttfb = sorted(int(r.get("first_stage_ms") or 0) for r in rows)
    # 真首 token：只有流式请求才有这个字段，0 表示"没量到"，不能算进分位数
    ttft = sorted(int(r.get("first_token_ms") or 0) for r in rows if int(r.get("first_token_ms") or 0) > 0)
    toks = [int(r.get("tokens") or 0) for r in rows]
    rounds = [int(r.get("rounds") or 0) for r in rows]
    return {
        "n": n,
        "ok_rate": round(ok / n, 4) if n else 0.0,
        "latency_ms": {
            "p50": _percentile(lat, 0.50),
            "p95": _percentile(lat, 0.95),
            "max": lat[-1] if lat else 0,
            "avg": round(sum(lat) / n) if n else 0,
        },
        "first_stage_ms": {
            "p50": _percentile(ttfb, 0.50),
            "p95": _percentile(ttfb, 0.95),
        },
        "first_token_ms": {
            "n": len(ttft),
            "p50": _percentile(ttft, 0.50),
            "p95": _percentile(ttft, 0.95),
        },
        "tokens": {"avg": round(sum(toks) / n) if n else 0, "max": max(toks) if toks else 0},
        "rounds": {"avg": round(sum(rounds) / n, 2) if n else 0},
    }
