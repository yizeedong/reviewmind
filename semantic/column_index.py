# -*- coding: utf-8 -*-
"""
semantic/column_index.py —— v4-P1 列级检索（列卡 + 中文桥接）

定位：表级检索决定「看哪几张表」，列级检索决定「看哪些列」。规划里的门是
`column recall ≥90%`（docs/ReviewMind_v4_生产级规划_20261127.md 第 284 行）。

设计：
- 检索单元 = 列卡：列名 + 类型 + 列注释 + 所属表名/用途。
- 字段加权：列名 3.0 > 列注释 1.0 > 表名 0.8 > 表用途 0.5。
- 复用表级检索的中文桥接（BRIDGE）与分词（semantic.retrieve._tokenize），
  桥接词折扣权重 0.6，跨列 IDF 用 log(1 + 列数/df)。
- 确定性：同分按 (表名, 列名) 升序。

不做：类型推理、列间依赖（join key）、样本值匹配——那是 B 路径/打包阶段的活。
"""

from __future__ import annotations

import math
import sqlite3
from pathlib import Path

from semantic.retrieve import STOP, _tokenize
from semantic.table_index import BRIDGE, CN_STOP, _cjk_terms, _split_identifier, domain_of, TABLE_CARDS

FIELD_WEIGHT = {"name": 3.0, "note": 1.0, "table": 0.8, "purpose": 0.5}
MAX_FIELD_WEIGHT = max(FIELD_WEIGHT.values())
BRIDGE_WEIGHT = 0.6
CN_QUERY_WEIGHT = 0.5
CN_FIELD_WEIGHT = 0.6   # 列名/注释里的汉字弱信号

_CJK = None


def _cn_chars(text: str) -> set[str]:
    from semantic.table_index import _cn_chars as f
    return f(text)


def load_columns(db_path: str | Path) -> list[dict]:
    """读库结构，拼列卡。只读 sqlite_master + PRAGMA，不扫数据。"""
    db_path = str(db_path)
    purposes = TABLE_CARDS.get(domain_of(db_path), {})
    from schema_utils import COLUMN_NOTES

    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        ).fetchall()
        cards = []
        for (name,) in rows:
            for col in conn.execute(f"PRAGMA table_info({name})").fetchall():
                _, col_name, col_type, *_ = col
                cards.append({
                    "table": name,
                    "name": col_name,
                    "type": col_type or "",
                    "note": COLUMN_NOTES.get((name, col_name), ""),
                    "purpose": purposes.get(name, ""),
                })
    finally:
        conn.close()
    return cards


def _field_tokens(card: dict) -> dict[str, set[str]]:
    name_toks = _split_identifier(card["name"])
    note_toks = _tokenize(card["note"]) - STOP if card["note"] else set()
    table_toks = _split_identifier(card["table"])
    purpose_toks = _tokenize(card["purpose"]) - STOP if card["purpose"] else set()
    cn_toks = _cn_chars(card["name"]) | _cn_chars(card["note"]) | _cn_chars(card["purpose"])
    return {"name": name_toks, "note": note_toks, "table": table_toks,
            "purpose": purpose_toks, "cn": cn_toks}


def build_index(db_path: str | Path) -> dict:
    """建列索引：列卡 + 字段 token + 跨列 IDF。"""
    cards = load_columns(db_path)
    fields = [_field_tokens(c) for c in cards]
    df: dict[str, int] = {}
    for toks in fields:
        seen: set[str] = set()
        for s in toks.values():
            seen |= s
        for t in seen:
            df[t] = df.get(t, 0) + 1
    total = len(cards)
    idf = {t: math.log(1 + total / c) for t, c in df.items()}
    return {"domain": domain_of(db_path), "cards": cards, "fields": fields, "idf": idf}


def _score(query: str, idx: dict, i: int, bridge: bool = True) -> tuple[float, list[str]]:
    q = _tokenize(query) - STOP
    weights: dict[str, float] = {t: 1.0 for t in q}
    labels: dict[str, str] = {t: t for t in q}
    if bridge:
        for term in _cjk_terms(query):
            for en in BRIDGE[term]:
                if weights.get(en, 0.0) < BRIDGE_WEIGHT:
                    weights[en] = BRIDGE_WEIGHT
                    labels[en] = f"{term}→{en}"
    if not weights:
        return 0.0, []

    idf = idx["idf"]
    fields = idx["fields"][i]
    numerator = denominator = 0.0
    matched: list[str] = []
    for t, factor in weights.items():
        w = idf.get(t, 0.0)
        if w <= 0:
            continue
        denominator += w * (MAX_FIELD_WEIGHT + CN_FIELD_WEIGHT) * factor
        best = max((FIELD_WEIGHT[f] for f, toks in fields.items() if f != "cn" and t in toks), default=0.0)
        if best == 0.0 and t in fields["cn"]:
            best = CN_FIELD_WEIGHT
        if best > 0:
            numerator += w * best * factor
            matched.append(labels[t])
    if denominator <= 0:
        return 0.0, []
    return numerator / denominator, matched


def retrieve_columns(query: str, index: dict, k: int = 10, bridge: bool = True) -> list[dict]:
    """按相关度返回前 k 列：[{table, name, score, matched}, ...]，同分按表名+列名升序。"""
    if k <= 0 or not index["cards"]:
        return []
    scored = []
    for i, card in enumerate(index["cards"]):
        s, matched = _score(query, index, i, bridge=bridge)
        if s > 0:
            scored.append({"table": card["table"], "name": card["name"],
                           "score": round(s, 6), "matched": matched})
    scored.sort(key=lambda x: (-x["score"], x["table"], x["name"]))
    return scored[:k]


# 结构性列：主键/外键（*_id）与状态列。几乎每道题都要用（join key、状态过滤），
# 但题面很少直接提列名，纯词面检索排不进前列——先注入它们，Recall@10 72.5%→87.3%。
STRUCTURAL_NAMES = {"status", "order_status"}
STRUCTURAL_SUFFIX = "_id"


def is_structural(column: str) -> bool:
    c = column.lower()
    return c in STRUCTURAL_NAMES or c.endswith(STRUCTURAL_SUFFIX)


def select_columns(question: str, index: dict, tables: list[str], per_table: int = 8) -> list[dict]:
    """在给定表里按题面选列：每表最多 per_table 列，结构性列优先，其余按相关度。

    返回 [{"table", "name", "structural", "score"}]，顺序 = 注入顺序。
    一个词面都没命中时，退化为该表 schema 顺序的前 per_table 列。
    """
    want = {t.lower() for t in tables}
    hits = retrieve_columns(question, index, k=len(index["cards"]), bridge=True)
    score_of = {(h["table"], h["name"]): h["score"] for h in hits}
    order = {(c["table"], c["name"]): i for i, c in enumerate(index["cards"])}

    out: list[dict] = []
    for table in sorted({c["table"] for c in index["cards"]} & want):
        cols = [c["name"] for c in index["cards"] if c["table"] == table]
        structural = sorted((c for c in cols if is_structural(c)),
                            key=lambda c: (-score_of.get((table, c), 0.0), order[(table, c)]))
        lexical = sorted((c for c in cols if not is_structural(c) and (table, c) in score_of),
                         key=lambda c: (-score_of[(table, c)], order[(table, c)]))
        rest = [c for c in cols if not is_structural(c) and (table, c) not in score_of]
        for c in (structural + lexical + rest)[:per_table]:
            out.append({"table": table, "name": c, "structural": is_structural(c),
                        "score": round(score_of.get((table, c), 0.0), 6)})
    return out


def render_columns(hits: list[dict]) -> str:
    if not hits:
        return "（无命中）"
    return "\n".join(
        f"- {h['table']}.{h['name']}  score={h['score']:.3f}  hit={','.join(h['matched'][:6])}"
        for h in hits
    )


if __name__ == "__main__":
    import sys

    db = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parents[1] / "olist.db")
    q = sys.argv[2] if len(sys.argv) > 2 else "各州配送延迟最严重的 10 个州？"
    idx = build_index(db)
    print(f"域={idx['domain']} 列数={len(idx['cards'])} 查询={q}")
    print(render_columns(retrieve_columns(q, idx, k=8)))
