# -*- coding: utf-8 -*-
"""scripts/eval_table_holdout.py —— 表级检索留出集评测（只跑一次，防过拟合闸门）

为什么单列一个脚本：
    eval/table_gold.json 的 54 题是开发集，BRIDGE 词表是照着它的失败例补出来的，
    在上面刷到 Recall@5=100% 说明不了泛化能力。本脚本跑独立留出集的 20 题
    （题面不复用开发集措辞），作为一次性闸门。

规则（硬约束，写在代码里）：
    1. 默认拒绝重跑：结果文件已存在就退出，必须显式 --force。
    2. 结果里记下留出集文件的 sha256。若题面被改过，sha256 对不上说明换了一套题。
    3. 跑完就作废：看到分数之后不许回头改 BRIDGE 再声称「留出集通过」。
       要改可以，改完必须另写一套新题当新留出集，并在文档里注明旧集已烧掉。

跑法：
    python scripts/eval_table_holdout.py                                  # 默认 eval/table_holdout.json
    python scripts/eval_table_holdout.py --set eval/table_holdout2.json   # 第二套
    python scripts/eval_table_holdout.py --force                          # 明确知道在烧集时才用
"""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from semantic.table_index import build_index  # noqa: E402
from eval_table_recall import evaluate, fmt_table  # noqa: E402

DB = {"olist": ROOT / "olist.db", "jaffle": ROOT / "demo/jaffle_shop.db"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default=str(ROOT / "eval" / "table_holdout.json"), help="留出集文件")
    ap.add_argument("--out", default=None, help="结果文件，默认 out/<留出集文件名>")
    ap.add_argument("--k", type=int, default=10, help="先取前 k 张再算 Recall@1/5")
    ap.add_argument("--force", action="store_true", help="覆盖已有结果（等于烧掉留出集）")
    args = ap.parse_args()

    holdout = Path(args.set)
    if not holdout.exists():
        raise SystemExit(f"找不到留出集 {holdout}")
    out_path = Path(args.out) if args.out else ROOT / "out" / holdout.name

    if out_path.exists() and not args.force:
        print(f"[拒绝] {out_path} 已存在。留出集只能跑一次；")
        print("       要重跑请确认这是新一轮留出集（换题），或显式加 --force 并承担作废。")
        raise SystemExit(2)

    payload = json.loads(holdout.read_text(encoding="utf-8"))
    items = payload["items"]
    digest = sha256(holdout)

    indexes, build_ms = {}, {}
    for domain, path in DB.items():
        if not path.exists():
            print(f"[跳过] 缺库 {path}")
            continue
        t0 = time.perf_counter()
        indexes[domain] = build_index(path)
        build_ms[domain] = round((time.perf_counter() - t0) * 1000, 1)
        print(f"[index] {domain}: {len(indexes[domain]['cards'])} 张表，构建 {build_ms[domain]} ms")

    items = [it for it in items if it["domain"] in indexes]
    on = evaluate(items, indexes, bridge=True, topk=args.k)
    off = evaluate(items, indexes, bridge=False, topk=args.k)

    print(fmt_table("留出集·生产配置（桥接 + 字级兜底 + 外键补表）", on))
    print(fmt_table("留出集·桥接关（消融）", off))
    print(f"\n桥接对 Recall@1 的增益：{on['summary']['recall@1'] - off['summary']['recall@1']:+.1%}")

    # 逐题明细：留出集的用处就在看清哪一类题塌了
    print("\n### 逐题")
    for r in on["per_question"]:
        flag = "OK " if r["hit@5"] == 1.0 else "MISS"
        print(f"{flag} {r['id']:5s} R@1={r['recall@1']:.2f} 首个金标名次={r['first_gold_rank']}"
              f"  金标={r['gold']}  top5={r['top']}")
        if r["hit@5"] < 1.0:
            row_off = next(x for x in off["per_question"] if x["id"] == r["id"])
            print(f"      桥接关时 R@5={row_off['recall@5']:.2f} top5={row_off['top']}")

    s = on["summary"]
    verdict = {
        "recall@1_ge_0.85": s["recall@1"] >= 0.85,
        "recall@5_ge_0.95": s["recall@5"] >= 0.95,
    }
    print("\n### 闸门（留出集，非开发集）")
    print(f"  Recall@1 {s['recall@1']:.1%} ≥ 85% → {'过' if verdict['recall@1_ge_0.85'] else '未过'}")
    print(f"  Recall@5 {s['recall@5']:.1%} ≥ 95% → {'过' if verdict['recall@5_ge_0.95'] else '未过'}")

    out = {
        "meta": {
            "holdout": str(holdout),
            "holdout_sha256": digest,
            "n": s["n"],
            "k": args.k,
            "index_build_ms": build_ms,
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "warning": "本结果一经产出，该留出集即作废；不得据其回改 BRIDGE 后重跑并声称通过。",
        },
        "summary": {"bridge_on": s, "bridge_off": off["summary"], "gates": verdict},
        "per_question": {"bridge_on": on["per_question"], "bridge_off": off["per_question"]},
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n[out] {out_path}")


if __name__ == "__main__":
    main()
