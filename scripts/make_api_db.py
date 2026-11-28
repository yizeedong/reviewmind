"""生成「只暴露语义层」的契约库：把两个视图物化成普通表，原始表不带过去。

用途：验证「接口契约」方案——如果 Agent 只能看到 order_metrics / order_item_metrics，
它遇到不能回答的问题应该直接说不能算，而不是绕过视图去 JOIN 原始表。

用法：
    python scripts/make_api_db.py                 # 默认 olist.db -> out/olist_api.db
    python scripts/make_api_db.py --src x.db --out y.db
    REVIEWMIND_DB=out/olist_api.db python scripts/run_eval.py ...   # 让评测指向契约库
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXPOSED = ("order_metrics", "order_item_metrics")
INDEX_KEYS = ("order_id", "order_purchase_timestamp", "product_category")


def build(src: Path, out: Path) -> dict:
    if not src.exists():
        raise SystemExit(f"源库不存在：{src}")
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()

    t0 = time.time()
    src_conn = sqlite3.connect(str(src))
    dst = sqlite3.connect(str(out))
    try:
        rows = {}
        for obj in EXPOSED:
            hit = src_conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name=? AND type IN ('view','table')", (obj,)
            ).fetchone()
            if not hit:
                raise SystemExit(f"源库里没有对象：{obj}")
            rows[obj] = src_conn.execute(f"SELECT COUNT(*) FROM {obj}").fetchone()[0]

        dst.execute("ATTACH DATABASE ? AS s", (str(src),))
        for obj in EXPOSED:
            dst.execute(f"CREATE TABLE main.{obj} AS SELECT * FROM s.{obj}")
        dst.execute("DETACH DATABASE s")

        for obj in EXPOSED:
            names = [r[1] for r in dst.execute(f"PRAGMA table_info({obj})")]
            for key in INDEX_KEYS:
                if key in names:
                    dst.execute(f"CREATE INDEX IF NOT EXISTS idx_{obj}_{key} ON {obj}({key})")
        dst.commit()
        objects = [r[0] for r in dst.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY 1")]
        copied = {o: dst.execute(f"SELECT COUNT(*) FROM {o}").fetchone()[0] for o in objects}
    finally:
        src_conn.close()
        dst.close()

    return {"out": str(out), "rows": rows, "copied": copied, "objects": objects,
            "seconds": round(time.time() - t0, 1), "size_mb": round(out.stat().st_size / 1e6, 1)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(ROOT / "olist.db"))
    ap.add_argument("--out", default=str(ROOT / "out" / "olist_api.db"))
    a = ap.parse_args(argv)
    info = build(Path(a.src), Path(a.out))
    print(f"[ok] {info['out']}  {info['size_mb']} MB  {info['seconds']}s")
    print(f"[ok] 源行数：{info['rows']}")
    print(f"[ok] 对象：{', '.join(info['objects'])}  副本行数：{info['copied']}")
    extra = [o for o in info["objects"] if o not in EXPOSED]
    if extra:
        print(f"[warn] 契约库里出现了非语义层对象：{extra}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
