# -*- coding: utf-8 -*-
"""scripts/eval_table_recall.py —— 表级检索评测（Recall@k / MRR / 延迟）

跑法：
    python scripts/eval_table_recall.py                # 桥接开 + 关，两组对照
    python scripts/eval_table_recall.py --no-ablation  # 只跑正式配置（桥接开）

口径：
- Recall@k（部分召回）：|金标 ∩ top-k| / |金标|，多表题按比例记分。
- Hit@k（完全召回）：金标表全部进 top-k 才算 1。验收门是 Recall@5 ≥95%，这里两个都报。
- MRR：第一张金标表的名次倒数。
- 延迟只算检索本身（索引构建单列），单位 ms。

结果同时写到 out/table_recall.json，供进度表和回归对比用。
"""

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from semantic.table_index import build_index, retrieve_tables  # noqa: E402

GOLD = ROOT / "eval" / "table_gold.json"
DB = {"olist": ROOT / "olist.db", "jaffle": ROOT / "demo/jaffle_shop.db"}
KS = (1, 3, 5, 10)


def evaluate(items, indexes, bridge: bool, topk: int = 10, cn: str | bool = "auto",
             expand: bool = True) -> dict:
    """返回指标 dict；items 是金标条目，indexes 是 {domain: index}。"""
    per_q = []
    latencies = []

    for it in items:
        idx = indexes[it["domain"]]
        t0 = time.perf_counter()
        hits = retrieve_tables(it["question"], idx, k=topk, bridge=bridge, cn=cn, expand=expand)
        latencies.append((time.perf_counter() - t0) * 1000)

        ranked = [h["name"] for h in hits]
        gold = it["gold_tables"]
        gold_set = set(gold)

        row = {"id": it["id"], "domain": it["domain"], "gold": gold, "top": ranked[:5]}
        for k in KS:
            top = ranked[:k]
            covered = len(gold_set & set(top))
            row[f"recall@{k}"] = covered / len(gold_set)
            row[f"hit@{k}"] = 1.0 if covered == len(gold_set) else 0.0
        first = next((i + 1 for i, name in enumerate(ranked) if name in gold_set), None)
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

    summary = {
        "n": len(per_q),
        "mrr": agg(per_q, "rr"),
        "latency_ms": {"p50": pct(0.50), "p95": pct(0.95), "max": round(max(latencies), 2) if latencies else 0.0},
    }
    for k in KS:
        summary[f"recall@{k}"] = agg(per_q, f"recall@{k}")
        summary[f"hit@{k}"] = agg(per_q, f"hit@{k}")

    by_domain = {}
    for domain in sorted({r["domain"] for r in per_q}):
        rows = [r for r in per_q if r["domain"] == domain]
        by_domain[domain] = {"n": len(rows), "mrr": agg(rows, "rr")}
        for k in KS:
            by_domain[domain][f"recall@{k}"] = agg(rows, f"recall@{k}")
            by_domain[domain][f"hit@{k}"] = agg(rows, f"hit@{k}")

    missed = [r for r in per_q if r["hit@5"] < 1.0]
    return {"summary": summary, "by_domain": by_domain, "per_question": per_q, "missed_at_5": missed}


def fmt_table(name: str, res: dict) -> str:
    s = res["summary"]
    lines = [f"\n## {name}（n={s['n']}）", "",
             "| 指标 | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | 延迟 P50/P95 |",
             "|---|---|---|---|---|---|---|"]
    lines.append(
        f"| 部分召回 | {s['recall@1']:.1%} | {s['recall@3']:.1%} | {s['recall@5']:.1%} | {s['recall@10']:.1%} "
        f"| {s['mrr']:.3f} | {s['latency_ms']['p50']}/{s['latency_ms']['p95']} ms |"
    )
    lines.append(
        f"| 完全召回 | {s['hit@1']:.1%} | {s['hit@3']:.1%} | {s['hit@5']:.1%} | {s['hit@10']:.1%} "
        f"| — | — |"
    )
    lines.append("")
    lines.append("| 域 | n | Recall@1 | Recall@5 | Hit@5 | MRR |")
    lines.append("|---|---|---|---|---|---|")
    for d, v in res["by_domain"].items():
        lines.append(f"| {d} | {v['n']} | {v['recall@1']:.1%} | {v['recall@5']:.1%} | {v['hit@5']:.1%} | {v['mrr']:.3f} |")
    if res["missed_at_5"]:
        lines.append("")
        lines.append(f"### Recall@5 未满分的题（{len(res['missed_at_5'])} 题）")
        for r in res["missed_at_5"]:
            lines.append(f"- {r['id']}：金标 {r['gold']}，top5 {r['top']}，首个金标名次 {r['first_gold_rank']}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-ablation", action="store_true", help="只跑桥接开（正式配置）")
    args = ap.parse_args()

    items = json.loads(GOLD.read_text(encoding="utf-8"))["items"]

    indexes, build_ms = {}, {}
    for domain, path in DB.items():
        if not path.exists():
            continue
        t0 = time.perf_counter()
        indexes[domain] = build_index(path)
        build_ms[domain] = round((time.perf_counter() - t0) * 1000, 1)
        print(f"[index] {domain}: {len(indexes[domain]['cards'])} 张表，构建 {build_ms[domain]} ms")
    items = [it for it in items if it["domain"] in indexes]

    results = {"bridge_on": evaluate(items, indexes, bridge=True)}
    if not args.no_ablation:
        results["bridge_off"] = evaluate(items, indexes, bridge=False)

    print(fmt_table("生产配置（词面 + 桥接 + 字级兜底 + 外键补表）", results["bridge_on"]))
    if "bridge_off" in results:
        print(fmt_table("桥接关（消融基线，其余同生产配置）", results["bridge_off"]))
        d = results["bridge_on"]["summary"]["recall@1"] - results["bridge_off"]["summary"]["recall@1"]
        print(f"\n桥接对 Recall@1 的增益：{d:+.1%}")

    out = {
        "meta": {
            "gold": str(GOLD.relative_to(ROOT)),
            "ks": list(KS),
            "index_build_ms": build_ms,
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        },
        "results": results,
    }
    out_path = ROOT / "out" / "table_recall.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n[out] {out_path}")


if __name__ == "__main__":
    main()
