# -*- coding: utf-8 -*-
"""scripts/eval_column_recall.py —— 列级检索评测（Column Recall / 预算口径 / 延迟）

跑法：
    python scripts/eval_column_recall.py

两种口径都报，因为它们回答的是不同问题：

1. **裸检索 Recall@k**：全库 75 列一起排序，看金标列进没进前 k。
   用来判断列级打分本身好不好（和表级 Recall@k 同构）。
2. **预算口径（生产形态）**：先按题面选 5 张表（表级检索，expand 开），
   每表只注入前 `--per-table` 列（结构性列优先），再看金标列被没被覆盖。
   这才是接进 Agent 时会发生的形态——列级检索的价值是「宽表里少注入无用列」。

- 金标：`eval/column_gold.json`，只收有 reference_sql 的 41 题；
  列 = sqlglot 抽出的列引用 ∩ 金标表的真实列（别名如 gmv/month 已被排除）。
- 跨表同名列按列名去重（order_status 在多个视图里都有，join 后同源）。
- 验收门：column recall ≥90%（docs/ReviewMind_v4_生产级规划_20261127.md 第 284 行）。

结果写 out/column_recall.json。
"""

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from semantic.column_index import build_index as build_col_index, retrieve_columns, select_columns  # noqa: E402
from semantic.table_index import build_index as build_tbl_index, retrieve_tables  # noqa: E402

GOLD = ROOT / "eval" / "column_gold.json"
DB = {"olist": ROOT / "olist.db", "jaffle": ROOT / "demo/jaffle_shop.db"}
KS = (1, 3, 5, 10, 20)
BUDGETS = (6, 8, 10)
TABLE_K = 5
# Agent 实际只注入 EXPOSED_OBJECTS 里的对象，非暴露表（reviews/products…）的列
# 即使检索到了也不会出现在提示词里。所以预算口径要按「实际注入面」再算一遍。
EXPOSED_ONLY = True


def _dedupe(hits):
    out, seen = [], set()
    for h in hits:
        if h["name"] not in seen:
            seen.add(h["name"])
            out.append(h["name"])
    return out


def evaluate_raw(items, indexes, topk: int = 20) -> dict:
    per_q, latencies = [], []
    for it in items:
        idx = indexes[it["domain"]]
        t0 = time.perf_counter()
        hits = retrieve_columns(it["question"], idx, k=topk)
        latencies.append((time.perf_counter() - t0) * 1000)

        ranked = _dedupe(hits)
        gold = it["gold_columns"]
        gold_set = set(gold)
        row = {"id": it["id"], "domain": it["domain"], "gold": gold, "top": ranked[:10]}
        for k in KS:
            covered = len(gold_set & set(ranked[:k]))
            row[f"recall@{k}"] = covered / len(gold_set)
            row[f"hit@{k}"] = 1.0 if covered == len(gold_set) else 0.0
        first = next((i + 1 for i, n in enumerate(ranked) if n in gold_set), None)
        row["rr"] = 0.0 if first is None else 1.0 / first
        row["first_gold_rank"] = first
        per_q.append(row)
    return {"per_question": per_q, "latency_ms": _lat(latencies),
            "summary": _summary(per_q), "missed_at_10": [r for r in per_q if r["hit@10"] < 1.0]}


def evaluate_budget(items, col_idx, tbl_idx, per_table: int, exposed_only: bool = False) -> dict:
    per_q = []
    for it in items:
        tabs = [h["name"] for h in retrieve_tables(it["question"], tbl_idx[it["domain"]],
                                                    k=TABLE_K, expand=True)]
        if exposed_only and it["domain"] == "olist":
            from schema_utils import EXPOSED_OBJECTS
            tabs = [t for t in tabs if t in EXPOSED_OBJECTS]
        sel = select_columns(it["question"], col_idx[it["domain"]], tabs, per_table=per_table)
        keep = {s["name"] for s in sel}
        gold = set(it["gold_columns"])
        per_q.append({
            "id": it["id"], "domain": it["domain"], "gold": sorted(gold),
            "kept": sorted(keep),
            "recall": len(gold & keep) / len(gold),
            "missed": sorted(gold - keep),
            "injected_cols": len(keep),
        })
    n = len(per_q)
    return {
        "per_table": per_table,
        "exposed_only": exposed_only,
        "recall": round(sum(r["recall"] for r in per_q) / n, 4),
        "avg_injected_cols": round(sum(r["injected_cols"] for r in per_q) / n, 1),
        "by_domain": {d: {"n": len([r for r in per_q if r["domain"] == d]),
                          "recall": round(sum(r["recall"] for r in per_q if r["domain"] == d) /
                                          len([r for r in per_q if r["domain"] == d]), 4)}
                      for d in sorted({r["domain"] for r in per_q})},
        "per_question": per_q,
        "missed_any": [r for r in per_q if r["missed"]],
    }


def _lat(latencies):
    latencies = sorted(latencies)

    def pct(p):
        if not latencies:
            return 0.0
        i = min(len(latencies) - 1, int(round((len(latencies) - 1) * p)))
        return round(latencies[i], 2)

    return {"p50": pct(0.50), "p95": pct(0.95),
            "max": round(max(latencies), 2) if latencies else 0.0}


def _summary(per_q):
    n = len(per_q)

    def agg(key):
        return round(sum(r[key] for r in per_q) / n, 4) if n else 0.0

    s = {"n": n, "mrr": agg("rr")}
    for k in KS:
        s[f"recall@{k}"] = agg(f"recall@{k}")
        s[f"hit@{k}"] = agg(f"hit@{k}")
    s["by_domain"] = {}
    for d in sorted({r["domain"] for r in per_q}):
        rows = [r for r in per_q if r["domain"] == d]
        s["by_domain"][d] = {"n": len(rows), "mrr": round(sum(r["rr"] for r in rows) / len(rows), 4)}
        for k in KS:
            s["by_domain"][d][f"recall@{k}"] = round(sum(r[f"recall@{k}"] for r in rows) / len(rows), 4)
            s["by_domain"][d][f"hit@{k}"] = round(sum(r[f"hit@{k}"] for r in rows) / len(rows), 4)
    return s


def fmt_raw(res):
    s = res["summary"]
    lines = [f"\n## 一、裸检索（全库列一起排序，n={s['n']}）", "",
             "| 指标 | Recall@1 | Recall@3 | Recall@5 | Recall@10 | Recall@20 | MRR | 延迟 P50/P95 |",
             "|---|---|---|---|---|---|---|---|"]
    lines.append(f"| 部分召回 | {s['recall@1']:.1%} | {s['recall@3']:.1%} | {s['recall@5']:.1%} "
                 f"| {s['recall@10']:.1%} | {s['recall@20']:.1%} | {s['mrr']:.3f} "
                 f"| {res['latency_ms']['p50']}/{res['latency_ms']['p95']} ms |")
    lines.append("")
    lines.append("| 域 | n | Recall@1 | Recall@10 | Recall@20 | MRR |")
    lines.append("|---|---|---|---|---|---|")
    for d, v in s["by_domain"].items():
        lines.append(f"| {d} | {v['n']} | {v['recall@1']:.1%} | {v['recall@10']:.1%} "
                     f"| {v['recall@20']:.1%} | {v['mrr']:.3f} |")
    return "\n".join(lines)


def fmt_budget(res):
    return (f"- 每表 {res['per_table']:>2} 列：**column recall {res['recall']:.1%}**，"
            f"平均注入 {res['avg_injected_cols']} 列/题（分域 "
            + "、".join(f"{d} {v['recall']:.1%}(n={v['n']})" for d, v in res["by_domain"].items()) + "）")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-table", type=int, default=8, help="预算口径每表注入列数（默认 8）")
    args = ap.parse_args()

    items = json.loads(GOLD.read_text(encoding="utf-8"))["items"]

    col_idx, tbl_idx, build_ms = {}, {}, {}
    for domain, path in DB.items():
        if not path.exists():
            continue
        t0 = time.perf_counter()
        col_idx[domain] = build_col_index(path)
        tbl_idx[domain] = build_tbl_index(path)
        build_ms[domain] = round((time.perf_counter() - t0) * 1000, 1)
        print(f"[index] {domain}: {len(col_idx[domain]['cards'])} 列 / "
              f"{len(tbl_idx[domain]['cards'])} 表，构建 {build_ms[domain]} ms")
    items = [it for it in items if it["domain"] in col_idx]

    raw = evaluate_raw(items, col_idx)
    budgets = [evaluate_budget(items, col_idx, tbl_idx, m) for m in BUDGETS]
    budgets_exposed = [evaluate_budget(items, col_idx, tbl_idx, m, exposed_only=True)
                       for m in BUDGETS]
    chosen = evaluate_budget(items, col_idx, tbl_idx, args.per_table, exposed_only=True)

    print(fmt_raw(raw))
    print(f"\n## 二、预算口径（先选表 top-{TABLE_K} + expand，再每表限列）\n")
    for b in budgets:
        print(fmt_budget(b))
    print(f"\n## 三、预算口径（按 Agent 实际注入面：只算 EXPOSED_OBJECTS 里的表）\n")
    for b in budgets_exposed:
        print(fmt_budget(b))
    print(f"\n验收门 column recall ≥90%：**{'通过' if chosen['recall'] >= 0.9 else '未通过'}**"
          f"（每表 {chosen['per_table']} 列、实际注入面口径）")

    out = {
        "meta": {
            "gold": str(GOLD.relative_to(ROOT)),
            "ks": list(KS),
            "table_k": TABLE_K,
            "budgets": list(BUDGETS),
            "per_table": args.per_table,
            "index_build_ms": build_ms,
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        },
        "raw": raw,
        "budget": {str(b["per_table"]): b for b in budgets},
        "budget_exposed": {str(b["per_table"]): b for b in budgets_exposed},
    }
    out_path = ROOT / "out" / "column_recall.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n[out] {out_path}")


if __name__ == "__main__":
    main()
