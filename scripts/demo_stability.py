# -*- coding: utf-8 -*-
"""演示题稳定性复跑：同一题连问 N 次，比对 SQL / 结果 / 结论是否漂移。

用法（仓库根目录，先 start_demo.py 把服务起起来）：
    python scripts/demo_stability.py --runs 3
    python scripts/demo_stability.py --runs 3 --url http://127.0.0.1:8000 --out out/demo_stability.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

QUESTIONS = [
    "2017 年每月 GMV 是多少？",
    "收入最高的 10 个商品类目？",
    "各支付方式的订单数和平均客单价？",
    "配送延迟最严重的 10 个州？",
    "1 星订单的订单状态分布？",
]

GREEN, YELLOW, RED, DIM, RESET = "\033[32m", "\033[33m", "\033[31m", "\033[2m", "\033[0m"


def ask(url: str, question: str, timeout: float = 180.0) -> dict:
    req = urllib.request.Request(
        url.rstrip("/") + "/api/ask",
        data=json.dumps({"question": question}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    data["_wall_ms"] = int((time.time() - t0) * 1000)
    return data


def norm_sql(sql: str | None) -> str:
    if not sql:
        return ""
    s = re.sub(r"--[^\n]*", " ", sql)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def norm_rows(rows) -> str:
    return json.dumps(rows, ensure_ascii=False, sort_keys=True, default=str)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--out", default=str(ROOT / "out" / "demo_stability.json"))
    args = ap.parse_args()

    out = {"url": args.url, "runs": args.runs, "started_at": time.strftime("%Y-%m-%d %H:%M:%S"), "questions": []}
    all_ok = True

    for q in QUESTIONS:
        rec = {"question": q, "attempts": [], "sql_same": None, "rows_same": None, "conclusion_same": None}
        print(f"\n{DIM}{'='*60}{RESET}\n{q}")
        for i in range(1, args.runs + 1):
            try:
                d = ask(args.url, q)
            except Exception as e:
                d = {"ok": False, "error": f"HTTP 失败：{e}", "tokens": 0, "latency_ms": 0}
            a = {
                "ok": bool(d.get("ok")),
                "error": d.get("error"),
                "sql": d.get("sql"),
                "rows": d.get("rows"),
                "conclusion": d.get("conclusion"),
                "tokens": d.get("tokens"),
                "rounds": d.get("rounds"),
                "latency_ms": d.get("latency_ms"),
                "wall_ms": d.get("_wall_ms"),
            }
            rec["attempts"].append(a)
            flag = f"{GREEN}ok{RESET}" if a["ok"] else f"{RED}FAIL{RESET}"
            print(f"  #{i} {flag} {a['wall_ms']}ms {a['tokens']}tok {a['rounds']}轮 "
                  f"rows={len(a['rows'] or [])} sql={(a['sql'] or '')[:70]!r}")
            if not a["ok"]:
                print(f"     {RED}{a['error']}{RESET}")

        sqls = {norm_sql(a["sql"]) for a in rec["attempts"]}
        rowss = {norm_rows(a["rows"]) for a in rec["attempts"]}
        concs = {(a["conclusion"] or "").strip() for a in rec["attempts"]}
        rec["sql_same"] = len(sqls) == 1
        rec["rows_same"] = len(rowss) == 1
        rec["conclusion_same"] = len(concs) == 1
        rec["all_ok"] = all(a["ok"] for a in rec["attempts"])
        rec["avg_tokens"] = round(sum(a["tokens"] or 0 for a in rec["attempts"]) / len(rec["attempts"]))
        rec["avg_wall_ms"] = round(sum(a["wall_ms"] for a in rec["attempts"]) / len(rec["attempts"]))
        if not (rec["all_ok"] and rec["rows_same"]):
            all_ok = False
        print(f"  → SQL {'一致' if rec['sql_same'] else '有差异'} / "
              f"结果 {'一致' if rec['rows_same'] else '有差异'} / "
              f"结论 {'一致' if rec['conclusion_same'] else '有差异'} / "
              f"均 {rec['avg_tokens']}tok {rec['avg_wall_ms']}ms")
        out["questions"].append(rec)
        out["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n{'='*60}")
    total_tok = sum(a["tokens"] or 0 for r in out["questions"] for a in r["attempts"])
    stable_rows = sum(1 for r in out["questions"] if r["rows_same"] and r["all_ok"])
    print(f"结果稳定 {stable_rows}/{len(out['questions'])} 题 · 共 {total_tok} token · 明细 {args.out}")
    print(f"{GREEN if all_ok else YELLOW}{'全部可复现' if all_ok else '有漂移，录制只能选稳定题/RESET'}{RESET}")
    sys.exit(0 if all_ok else 2)


if __name__ == "__main__":
    main()
