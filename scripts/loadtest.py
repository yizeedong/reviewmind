# -*- coding: utf-8 -*-
"""scripts/loadtest.py —— P5 并发压测：N 个请求同时打 /api/ask，看会不会互相踩。

测什么（都是生产里真会出事的）：
1. 并发下有没有报错 / 500 / 超时；
2. 每个回答是不是对应自己那道题（不是串了别人的 SQL 或结论）；
3. 延迟分位数（P50/P95/max）在并发下涨多少；
4. SQLite 只读连接在并发下会不会锁（报 database is locked 就算失败）。

用法（先起服务）：
    uvicorn web_api:app --port 8011
    python scripts/loadtest.py --base http://127.0.0.1:8011 --n 10
"""
import argparse
import json
import statistics
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

QUESTIONS = [
    "2017 年每月 GMV 是多少？",
    "收入最高的 10 个商品类目？",
    "各支付方式的订单数和平均客单价？",
    "配送延迟最严重的 10 个州？",
    "1 星订单的订单状态分布？",
    "2017 年各月的订单数是多少？",
    "平均评分最高的 5 个商品类目？",
    "各个州的订单数分别是多少？",
    "2018 年 1 月的 GMV 是多少？",
    "运费总额最高的 10 个州？",
]


def post(base, question, timeout=180):
    body = json.dumps({"question": question}).encode("utf-8")
    req = urllib.request.Request(
        base.rstrip("/") + "/api/ask",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            code = resp.status
    except Exception as e:  # 超时/连接被拒/500
        return {
            "question": question,
            "asked": question,
            "http": 0,
            "error": f"{type(e).__name__}: {e}",
            "ms": int((time.perf_counter() - t0) * 1000),
        }
    payload["http"] = code
    payload["ms"] = int((time.perf_counter() - t0) * 1000)
    payload["asked"] = question
    return payload


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8011")
    ap.add_argument("--n", type=int, default=10, help="并发数（题目循环取用）")
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    qs = [QUESTIONS[i % len(QUESTIONS)] for i in range(args.n)]
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.n) as pool:
        results = list(pool.map(lambda q: post(args.base, q, args.timeout), qs))
    wall = int((time.perf_counter() - t0) * 1000)

    ok = 0
    crossed = []
    for r in results:
        good = (
            r.get("http") == 200
            and r.get("ok") is True
            and r.get("question") == r.get("asked")
            and not r.get("error")
        )
        ok += bool(good)
        if r.get("http") == 200 and r.get("ok") and r.get("question") != r.get("asked"):
            crossed.append({"asked": r.get("asked"), "echoed": r.get("question")})

    ms = sorted(r["ms"] for r in results)
    peak = max(int(r.get("rounds") or 0) for r in results)
    toks = [int(r.get("tokens") or 0) for r in results]

    def pct(p):
        k = max(1, min(len(ms), -(-int(p * len(ms)) // 1)))
        return ms[k - 1]

    summary = {
        "n": args.n,
        "ok": ok,
        "failed": [
            {"q": r["question"], "http": r.get("http"), "error": r.get("error")}
            for r in results
            if not (r.get("http") == 200 and r.get("ok") is True and not r.get("error"))
        ],
        "cross_talk": crossed,
        "wall_ms": wall,
        "latency_ms": {"p50": pct(0.50), "p95": pct(0.95), "max": ms[-1]},
        "avg_tokens": int(statistics.mean(toks)) if toks else 0,
        "max_rounds": peak,
        "locked": [r["question"] for r in results if "locked" in str(r.get("error") or "")],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.out:
        from pathlib import Path

        Path(args.out).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if ok == args.n else 1


if __name__ == "__main__":
    raise SystemExit(main())
