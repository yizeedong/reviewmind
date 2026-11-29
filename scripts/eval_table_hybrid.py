# -*- coding: utf-8 -*-
"""scripts/eval_table_hybrid.py —— A/B 对照：BM25（A 路径） vs 混合检索（B 路径）

跑法：
    python scripts/eval_table_hybrid.py                     # 开发集 54 题，四组对照
    python scripts/eval_table_hybrid.py --set eval/table_holdout2.json --once
    python scripts/eval_table_hybrid.py --modes bm25,hybrid --expand 0

四组配置：
    bm25            A 路径（词面 + 桥接 + 字级兜底），等价于 table_index.retrieve_tables
    dense           只用 bge-m3 余弦（看语义一路裸能力）
    hybrid          RRF 融合，不 rerank
    hybrid_rerank   RRF 融合 + 启发式 rerank（默认生产配置）

口径与 `eval_table_recall.py` 完全一致（Recall@k 部分召回 / Hit@k 完全召回 / MRR / 延迟），
唯一区别是延迟包含**查询编码**（BM25 组不含），所以两组延迟不能直接比。

`--once`：留出集只跑一次（结果文件已存在就拒绝），与 eval_table_holdout.py 同一条纪律。
"""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from semantic.hybrid import build_hybrid_index, retrieve_tables_hybrid  # noqa: E402

DB = {"olist": ROOT / "olist.db", "jaffle": ROOT / "demo/jaffle_shop.db"}
KS = (1, 3, 5, 10)

MODES = {
    "bm25": dict(mode="bm25"),
    "dense": dict(mode="dense"),
    "hybrid": dict(mode="hybrid", rerank=False),
    "hybrid_rerank": dict(mode="hybrid", rerank=True),
}


def evaluate(items, hindexes, opts: dict, topk: int = 10, expand: bool = True) -> dict:
    per_q, latencies = [], []
    for it in items:
        idx = hindexes[it["domain"]]
        t0 = time.perf_counter()
        hits = retrieve_tables_hybrid(it["question"], idx, k=topk, expand=expand, **opts)
        latencies.append((time.perf_counter() - t0) * 1000)

        ranked = [h["name"] for h in hits]
        gold = it["gold_tables"]
        gold_set = set(gold)
        row = {"id": it["id"], "domain": it["domain"], "gold": gold, "top": ranked[:5]}
        for k in KS:
            top = set(ranked[:k])
            covered = len(gold_set & top)
            row[f"recall@{k}"] = covered / len(gold_set)
            row[f"hit@{k}"] = 1.0 if covered == len(gold_set) else 0.0
        first = next((i + 1 for i, n in enumerate(ranked) if n in gold_set), None)
        row["rr"] = 0.0 if first is None else 1.0 / first
        row["first_gold_rank"] = first
        per_q.append(row)

    latencies.sort()

    def pct(p):
        if not latencies:
            return 0.0
        i = min(len(latencies) - 1, int(round((len(latencies) - 1) * p)))
        return round(latencies[i], 2)

    def agg(rows, key):
        return round(sum(r[key] for r in rows) / len(rows), 4) if rows else 0.0

    summary = {"n": len(per_q), "mrr": agg(per_q, "rr"),
               "latency_ms": {"p50": pct(0.50), "p95": pct(0.95),
                              "max": round(max(latencies), 2) if latencies else 0.0}}
    for k in KS:
        summary[f"recall@{k}"] = agg(per_q, f"recall@{k}")
        summary[f"hit@{k}"] = agg(per_q, f"hit@{k}")

    by_domain = {}
    for d in sorted({r["domain"] for r in per_q}):
        rows = [r for r in per_q if r["domain"] == d]
        by_domain[d] = {"n": len(rows), "mrr": agg(rows, "rr")}
        for k in KS:
            by_domain[d][f"recall@{k}"] = agg(rows, f"recall@{k}")
            by_domain[d][f"hit@{k}"] = agg(rows, f"hit@{k}")

    return {"summary": summary, "by_domain": by_domain, "per_question": per_q,
            "missed_at_5": [r for r in per_q if r["hit@5"] < 1.0]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default=str(ROOT / "eval" / "table_gold.json"), help="题集文件")
    ap.add_argument("--modes", default="bm25,dense,hybrid,hybrid_rerank", help="逗号分隔")
    ap.add_argument("--expand", type=int, default=1, help="1 开外键补表（k>=5 建议开）")
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--once", action="store_true", help="留出集只跑一次")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    gold = Path(args.set).resolve()
    if not gold.exists():
        raise SystemExit(f"找不到题集 {gold}")
    out_path = ROOT / "out" / f"table_hybrid_{gold.stem}.json"
    if args.once and out_path.exists() and not args.force:
        print(f"[拒绝] {out_path} 已存在。留出集只跑一次；要重跑请换题或显式 --force。")
        raise SystemExit(2)

    payload = json.loads(gold.read_text(encoding="utf-8"))
    items = payload["items"]
    digest = hashlib.sha256(gold.read_bytes()).hexdigest()

    t0 = time.perf_counter()
    hindexes, build_ms = {}, {}
    for domain, path in DB.items():
        if not path.exists():
            print(f"[跳过] 缺库 {path}")
            continue
        tb = time.perf_counter()
        hindexes[domain] = build_hybrid_index(path)
        build_ms[domain] = round((time.perf_counter() - tb) * 1000, 1)
        h = hindexes[domain]
        print(f"[index] {domain}: {len(h['cards'])} 张表，构建 {build_ms[domain]} ms，"
              f"嵌入 {getattr(h.get('embedder'), 'name', None)}")
    items = [it for it in items if it["domain"] in hindexes]
    print(f"[总计] 建索引 {round((time.perf_counter() - t0) * 1000, 1)} ms，题数 {len(items)}")

    results = {}
    for name in args.modes.split(","):
        name = name.strip()
        if name not in MODES:
            raise SystemExit(f"未知模式 {name}，可选：{','.join(MODES)}")
        t1 = time.perf_counter()
        results[name] = evaluate(items, hindexes, MODES[name], topk=args.k,
                                 expand=bool(args.expand))
        s = results[name]["summary"]
        print(f"[{name}] R@1 {s['recall@1']:.1%}  R@3 {s['recall@3']:.1%}  "
              f"R@5 {s['recall@5']:.1%}  MRR {s['mrr']:.3f}  "
              f"P50/P95 {s['latency_ms']['p50']}/{s['latency_ms']['p95']} ms  "
              f"({round(time.perf_counter() - t1, 1)} s)")

    # 对照表
    names = list(results)
    print(f"\n## {gold.name}（n={len(items)}，expand={bool(args.expand)}）\n")
    print("| 配置 | R@1 | R@3 | R@5 | MRR | P50/P95 ms |")
    print("|---|---|---|---|---|---|")
    for n in names:
        s = results[n]["summary"]
        print(f"| {n} | {s['recall@1']:.1%} | {s['recall@3']:.1%} | {s['recall@5']:.1%} "
              f"| {s['mrr']:.3f} | {s['latency_ms']['p50']}/{s['latency_ms']['p95']} |")

    base = results.get("bm25", {}).get("summary")
    if base:
        print("\n### 相对 BM25 的增量（Recall@1 / MRR）")
        for n in names:
            s = results[n]["summary"]
            print(f"- {n}: R@1 {s['recall@1'] - base['recall@1']:+.1%}，"
                  f"MRR {s['mrr'] - base['mrr']:+.3f}")

    miss = results[names[-1]]["missed_at_5"]
    if miss:
        print(f"\n### 生产配置 Recall@5 未满分（{len(miss)} 题）")
        for r in miss:
            print(f"- {r['id']}：金标 {r['gold']}，top5 {r['top']}，首个金标名次 {r['first_gold_rank']}")

    out = {"meta": {"gold": str(gold.relative_to(ROOT)), "sha256": digest,
                    "modes": names, "k": args.k, "expand": bool(args.expand),
                    "index_build_ms": build_ms,
                    "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")},
           "results": results}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n[out] {out_path}")


if __name__ == "__main__":
    main()
