# -*- coding: utf-8 -*-
"""tests/test_pack.py —— pack v2 的离线单测（不花钱、不连库）

跑法：
    python tests/test_pack.py

覆盖：
1. v1 条目补齐 v2 字段（evidence 独立、aliases 清洗、置信缺省按来源给）；
2. 渲染：高置信不刷「置信」行，中/低置信才提醒；证据最多 3 条、超长截断；
3. 哈希：schema 只看结构（类型大小写/精度/NULL 与空串等价），glossary 改了规则就变、
   evidence 只改措辞（ref 不变）不变；
4. 真包自检：pack/olist 加载通过、题集 94 道、手改文件后能被抓出来；
5. 漂移：真库对上返回空，库不存在/结构变了给报警。
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from semantic.pack import (  # noqa: E402
    confidence_label,
    glossary_digest,
    load_pack,
    render_caliber,
    schema_digest,
    check_schema_drift,
    normalize_glossary_item,
    to_v1,
)

FAILED = []


def check(name, cond, detail=""):
    if cond:
        print(f"[OK ] {name}")
    else:
        print(f"[FAIL] {name} {detail}")
        FAILED.append(name)


def _item(**kw):
    base = {"id": "gmv", "metric": "GMV", "rule": "只统计已签收订单"}
    base.update(kw)
    return base


def main():
    # ---------- 1. v1 → v2 ----------
    it = normalize_glossary_item({"id": "gmv", "metric": "GMV", "rule": "只统计已签收",
                                  "pitfall": "含取消会高估", "aliases": [" 销售额 ", ""],
                                  "evidence": ["order_metrics.payment_value"], "source": "test"})
    check("缺省置信按来源", it["confidence"] == 0.80, str(it["confidence"]))
    check("evidence 字符串转 note", it["evidence"] == [{"kind": "note", "ref": "order_metrics.payment_value"}],
          str(it["evidence"]))
    check("aliases 清洗", it["aliases"] == ["销售额"], str(it["aliases"]))
    check("版本补齐", it["version"] == "2.0", it["version"])

    it2 = normalize_glossary_item(_item(confidence="中"))
    check("中文档位置信", it2["confidence"] == 0.70, str(it2["confidence"]))
    check("幂等", normalize_glossary_item(it2) == it2)

    check("档位 高", confidence_label(0.95) == "高")
    check("档位 中", confidence_label(0.70) == "中")
    check("档位 低", confidence_label(0.40) == "低")

    # ---------- 2. 渲染 ----------
    high = render_caliber(_item(confidence=0.95,
                                evidence=[{"kind": "column", "ref": "order_metrics.payment_value"}]))
    check("高置信不刷置信行", "置信：" not in high, high)
    mid = render_caliber(_item(confidence=0.70))
    check("中置信提醒交代依据", "置信：中" in mid, mid)

    many = render_caliber(_item(confidence=0.95,
                                evidence=[{"kind": "note", "ref": f"r{i}"} for i in range(5)]))
    check("证据最多 3 条", many.count("r0") + many.count("r1") + many.count("r2") == 3
          and "r3" not in many, many)
    long = render_caliber(_item(confidence=0.95,
                                evidence=[{"kind": "note", "ref": "x" * 200}]))
    check("超长证据截断", "…" in long and len(long) < 200, str(len(long)))

    # ---------- 3. 哈希语义 ----------
    a = [{"name": "t", "kind": "table", "columns": [
        {"name": "c", "type": "TEXT", "primary_key": False},
        {"name": "v", "type": None, "primary_key": False}]}]
    b = [{"name": "t", "kind": "table", "columns": [
        {"name": "c", "type": "text(20)", "primary_key": False},
        {"name": "v", "type": "NULL", "primary_key": False}]}]
    check("schema 类型归一后相等", schema_digest(a) == schema_digest(b))
    c = [{"name": "t", "kind": "table", "columns": [
        {"name": "c", "type": "TEXT", "primary_key": True},
        {"name": "v", "type": "", "primary_key": False}]}]
    check("主键变化会变哈希", schema_digest(a) != schema_digest(c))

    g1 = normalize_glossary_item(_item(evidence=[{"kind": "measure", "ref": "实测 96,478", "at": "2026-11-29"}]))
    g2 = normalize_glossary_item(_item(evidence=[{"kind": "measure", "ref": "实测 96,478"}]))
    check("evidence 的 at 不进哈希", glossary_digest([g1]) == glossary_digest([g2]))
    g4 = normalize_glossary_item(_item(evidence=[{"kind": "measure", "ref": "实测 96,478 单"}]))
    check("evidence 的 ref 变了哈希就变", glossary_digest([g1]) != glossary_digest([g4]))
    g3 = normalize_glossary_item(_item(rule="只统计已签收且非测试订单"))
    check("规则变了哈希就变", glossary_digest([g1]) != glossary_digest([g3]))

    # ---------- 4. 真包 ----------
    pack = load_pack(ROOT / "pack" / "olist")
    check("真包自检通过", pack.ok, str(pack.issues))
    check("口径 17 条", len(pack.glossary) == 17, str(len(pack.glossary)))
    check("连接 7 条", len(pack.join_graph.get("edges") or []) == 7,
          str(len(pack.join_graph.get("edges") or [])))
    check("题集 94 道", pack.suite.get("count") == 94, str(pack.suite.get("count")))
    check("dev 54 道", pack.suite["splits"]["dev"]["count"] == 54)

    # 单源化：v1 只是包的投影，手改任一文件都会在这里被抓到
    v1 = json.loads((ROOT / "semantic" / "glossary.json").read_text(encoding="utf-8"))
    check("v1 与包同步（不一致就跑 scripts/sync_glossary.py）", v1 == to_v1(pack.glossary),
          "两份口径已漂")

    with tempfile.TemporaryDirectory() as tmp:
        dst = Path(tmp) / "olist"
        shutil.copytree(pack.path, dst)
        gpath = dst / "glossary.json"
        data = json.loads(gpath.read_text(encoding="utf-8"))
        items = data["items"] if isinstance(data, dict) else data
        items[0]["rule"] += "（手改）"
        gpath.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        bad = load_pack(dst)
        check("手改文件被抓", (not bad.ok) and any("glossary.json" in i for i in bad.issues),
              str(bad.issues))

    # ---------- 5. 漂移 ----------
    db = ROOT / "olist.db"
    if db.exists():
        check("真库不报漂移", check_schema_drift(pack, db) == [], str(check_schema_drift(pack, db)))
    else:
        print("[SKIP] olist.db 不在，跳过真库漂移检查")
    check("库不存在给报警", check_schema_drift(pack, ROOT / "nope.db") != [])

    if FAILED:
        print(f"\nFAILED {len(FAILED)}: {FAILED}")
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
