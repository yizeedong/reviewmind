# -*- coding: utf-8 -*-
"""semantic/hybrid.py —— P1 混合检索：BM25 ⊕ bge-m3 向量 + RRF + 轻量 rerank

规划 D2 拍板的是「BM25（2-gram/字段加权 + IDF）⊕ bge-m3 向量，RRF 融合，再轻量 rerank」。
BM25 那一路就是 `semantic/table_index.py`（A 路径，同时是嵌入不可用时的降级）；
向量那一路是 `semantic/embedder.py`；本模块负责**融合**。

为什么要两路：
- 词面强在精确标识符（`order_item_metrics`、`customer_unique_id`）和已知中文术语桥接；
- 向量强在同义/口语（`收进来多少钱` / `差评` / `进货价`）—— 这正是 A 路径在留出集上
  塌到 Recall@1 57.5% 的那一类失败，手写词表补不到边。

融合用 RRF（Reciprocal Rank Fusion, k=60）而不是分数加权：两路分数量纲不同
（BM25 归一化到 0~1，余弦在 0.3~0.8 区间），RRF 只看名次，不需要调权重、不受量纲影响。

rerank 是**启发式**的，不是 cross-encoder：取 RRF 前 `rerank_topn` 张，按
`rrf + w_cos*cos + w_bm25*bm25` 重排。规划里的「轻量 rerank」指的就是这一档；
真要上 cross-encoder（bge-reranker），接口已经留好（`rerank_fn` 参数），换个函数即可。

降级：embedder 为 None 或编码抛错 → 直接返回 BM25 结果，并在 `trace` 里标
`retrieval_fallback=bm25`。这是设计内行为，不抛异常。
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from semantic.embedder import Embedder, TextCache, get_embedder
from semantic.table_index import (
    _score,
    build_index,
    build_index_from_card,
    link_map,
    EXPAND_ANCHORS,
    EXPAND_MAX,
)

RRF_K = 60
DEFAULT_RERANK_W_COS = 0.15
DEFAULT_RERANK_W_BM25 = 0.10


# ---------------------------------------------------------------------------
# 表卡 → 待编码文本
# ---------------------------------------------------------------------------

def card_text(card: dict) -> str:
    """把表卡拼成一段自解释文本给 bge-m3。

    不用 JSON：模型没见过这种 schema 序列化，自然语言句子的检索效果更稳。
    列注释（COLUMN_NOTES）是手写的中文语义，权重最高，必须进文本。
    """
    cols = [c["name"] for c in card["columns"]]
    notes = [f"{c['name']}={c['note']}" for c in card["columns"] if c.get("note")]
    parts = [f"数据表 {card['name']}（{card.get('kind', 'table')}）。"]
    if card.get("purpose"):
        parts.append(str(card["purpose"]))
    if cols:
        parts.append("包含字段：" + "、".join(cols) + "。")
    if notes:
        parts.append("字段含义：" + "；".join(notes) + "。")
    return "".join(parts)


# ---------------------------------------------------------------------------
# 索引
# ---------------------------------------------------------------------------

def build_hybrid_index(db_path: str | Path | None = None, *,
                       card: dict | None = None, domain: str | None = None,
                       embedder: Embedder | None = None) -> dict:
    """建混合索引：词面索引（table_index）+ 表卡向量。

    `card` 给了就走卡片域（与 `build_index_from_card` 一致），否则读 sqlite。
    embedder 不可用时 emb=None，检索自动退回 BM25。
    """
    base = build_index_from_card(card, domain) if card is not None else build_index(db_path)
    emb = embedder if embedder is not None else get_embedder()
    texts = [card_text(c) for c in base["cards"]]
    vectors = None
    if emb is not None:
        try:
            vectors = TextCache(emb).encode(texts)
        except Exception as err:  # noqa: BLE001 - 编码失败要降级，不能炸检索
            emb = None
            vectors = None
            base["embed_error"] = f"{type(err).__name__}: {err}"
    return {**base, "texts": texts, "vectors": vectors, "embedder": emb}


# ---------------------------------------------------------------------------
# 检索
# ---------------------------------------------------------------------------

def _bm25_scores(query: str, index: dict, bridge: bool, cn: str | bool) -> list[float]:
    """所有表的 BM25 分数（与 retrieve_tables 同口径，含字级兜底触发条件）。"""
    use_cn = cn is True
    scores = [_score(query, index, i, bridge=bridge, cn=use_cn)[0]
              for i in range(len(index["cards"]))]
    if str(cn).lower() == "auto" and not any(s > 0 for s in scores):
        scores = [_score(query, index, i, bridge=bridge, cn=True)[0]
                  for i in range(len(index["cards"]))]
    return scores


def _ranks(scores: list[float], names: list[str]) -> list[int]:
    """分数降序名次（1 起），同分并列取**最好**名次；完全并列再按表名定序只为确定性。

    并列必须共享名次：否则「向量一路对所有表打分完全相同」（模型异常、全零向量、
    等向量兜底）时，名次会退化成字母序，RRF 会凭空制造一个假的排序偏好。
    """
    order = sorted(range(len(scores)), key=lambda i: (-scores[i], names[i]))
    ranks = [0] * len(scores)
    prev_score = None
    prev_rank = 0
    for pos, i in enumerate(order, start=1):
        s = round(scores[i], 12)
        if prev_score is not None and s == prev_score:
            ranks[i] = prev_rank
        else:
            ranks[i] = pos
            prev_rank = pos
            prev_score = s
    return ranks


def _fuse(bm25: list[float], cos: list[float], names: list[str], rrf_k: int = RRF_K):
    """RRF 融合两路名次；返回 (fused, bm25_rank, cos_rank)。"""
    r1 = _ranks(bm25, names)
    r2 = _ranks(cos, names)
    fused = [1.0 / (rrf_k + r1[i]) + 1.0 / (rrf_k + r2[i]) for i in range(len(names))]
    return fused, r1, r2


def _rerank(fused, cos, bm25, names, topn: int, w_cos: float, w_bm25: float):
    """启发式 rerank：只重排 RRF 前 topn，分数是 rrf + 余弦/BM25 的小权重加成。

    大权重会把 RRF 的优势抹掉（等于退回单路），所以默认 0.15 / 0.10，只做微调。
    """
    idx = sorted(range(len(names)), key=lambda i: (-fused[i], names[i]))[:topn]
    bmax = max(bm25) or 1.0
    out = {i: fused[i] + w_cos * cos[i] + w_bm25 * (bm25[i] / bmax) for i in idx}
    for i in idx:
        fused[i] = out[i]
    return fused


def _expand(scored: list[dict], index: dict, k: int) -> list[dict]:
    """外键 1 跳补表（与 table_index.retrieve_tables 的 expand 同一套规则）。"""
    links = index.get("links") or {}
    if not links:
        return scored[:k]
    score_of = {h["name"]: h["score"] for h in scored}
    merged: list[dict] = []
    seen: set[str] = set()
    added = 0
    for pos, hit in enumerate(scored):
        if hit["name"] not in seen:
            merged.append(hit)
            seen.add(hit["name"])
        if pos >= EXPAND_ANCHORS or added >= EXPAND_MAX:
            continue
        cands = sorted((n for n in links.get(hit["name"], ()) if n not in seen),
                       key=lambda n: (-score_of.get(n, 0.0), n))
        for name in cands[: EXPAND_MAX - added]:
            merged.append({"name": name, "score": 0.0, "matched": [f"←{hit['name']}"]})
            seen.add(name)
            added += 1
    return merged[:k]


def retrieve_tables_hybrid(
    query: str,
    hindex: dict,
    k: int = 10,
    bridge: bool = True,
    cn: str | bool = "auto",
    expand: bool = True,
    rerank: bool = True,
    rerank_topn: int = 20,
    w_cos: float = DEFAULT_RERANK_W_COS,
    w_bm25: float = DEFAULT_RERANK_W_BM25,
    mode: str = "hybrid",
    return_trace: bool = False,
):
    """混合检索前 k 张表；返回格式与 `table_index.retrieve_tables` 相同。

    嵌入不可用/编码失败 → 退回 BM25（trace.retrieval_fallback = "bm25"）。
    """
    cards = hindex["cards"]
    names = [c["name"] for c in cards]
    if k <= 0 or not cards:
        return ([], {"retrieval_fallback": "none"}) if return_trace else []

    bm25 = _bm25_scores(query, hindex, bridge, cn)
    trace = {"mode": "hybrid"}

    emb = hindex.get("embedder")
    vectors = hindex.get("vectors")
    if mode == "bm25":
        trace["mode"] = "bm25"
        fused = bm25
        cos = None
    elif emb is None or vectors is None:
        trace["retrieval_fallback"] = "bm25"
        if hindex.get("embed_error"):
            trace["embed_error"] = hindex["embed_error"]
        fused, matched = bm25, None
        cos = None
    else:
        try:
            qv = emb.encode([query])[0]
            cos = [float(x) for x in (vectors @ qv)]
            if mode == "dense":
                trace["mode"] = "dense"
                fused = list(cos)
            else:
                fused, r1, r2 = _fuse(bm25, cos, names)
                trace.update({"bm25_rank": r1, "cos_rank": r2})
                if rerank:
                    fused = _rerank(fused, cos, bm25, names, rerank_topn, w_cos, w_bm25)
                    trace["rerank"] = (f"heuristic(w_cos={w_cos},w_bm25={w_bm25},"
                                       f"topn={rerank_topn})")
        except Exception as err:  # noqa: BLE001
            trace["retrieval_fallback"] = "bm25"
            trace["embed_error"] = f"{type(err).__name__}: {err}"
            fused, cos = bm25, None

    scored = []
    for i in range(len(names)):
        s, hit_terms = _score(query, hindex, i, bridge=bridge,
                              cn=(cn is True or str(cn).lower() == "auto" and not any(bm25)))
        scored.append({"name": names[i], "score": round(fused[i], 6),
                       "matched": hit_terms if s > 0 else []})
    scored.sort(key=lambda x: (-x["score"], x["name"]))
    hits = _expand(scored, hindex, k) if expand else scored[:k]
    trace["k"] = k
    return (hits, trace) if return_trace else hits
