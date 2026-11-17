# -*- coding: utf-8 -*-
"""
semantic/retrieve.py —— v3.0 第一步：口径检索（字级 2-gram + 字段加权 + 停用词 + IDF）

设计要点（每一处都对应你原来版本的一个问题）：
1. 字段加权：metric / aliases 命中远比 pitfall 里"提了一嘴"值钱
2. 停用词：'多少''是多''每月' 这类虚词会把无关条目顶上来
3. IDF：越稀有的词权重越高，'订单' 这种到处都是的词几乎不加分
4. 分数归一：分母用 query 自身的 IDF 总量，所以不同长度的问题分数可比、可设阈值
5. 排序确定性：分数相同时按 id 排，保证同一输入永远同一输出（可复现）
"""

import json
import math
import os
import re
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

# 停用词：这些词不携带"问的是哪个指标"的信息，留着只会制造误命中
STOP = {
    "多少", "是多", "每月", "每年", "哪个", "哪些", "哪个州", "帮我", "帮忙",
    "一个", "这个", "那个", "怎么", "如何", "什么", "有没有", "请", "给我",
    "我想", "请问", "看看", "一下", "可以", "现在", "目前",
    "的", "了", "吗", "呢", "和", "与", "及", "在", "有", "是", "最",
}

# 字段权重：命中 metric 顶命中 4 次 pitfall
FIELD_WEIGHT = {
    "metric": 2.0,
    "aliases": 2.0,
    "id": 1.5,
    "rule": 1.0,
    "pitfall": 0.5,
}

MAX_FIELD_WEIGHT = max(FIELD_WEIGHT.values())  # 用于归一化

_CJK = re.compile(r"[\u4e00-\u9fff]+")
_EN = re.compile(r"[a-z0-9_]+")


# ---------------------------------------------------------------------------
# 分词
# ---------------------------------------------------------------------------

def _tokenize(text: str) -> set[str]:
    """把文本切成 token 集合：英文/数字按词，中文按 2-gram（单字段落保留单字）。"""
    text = str(text).lower()
    tokens: set[str] = set()

    for w in _EN.findall(text):
        tokens.add(w)

    for seg in _CJK.findall(text):
        if len(seg) == 1:
            tokens.add(seg)
        for i in range(len(seg) - 1):
            tokens.add(seg[i:i + 2])

    return tokens


def query_tokens(query: str) -> set[str]:
    """问题侧 token：切完之后去掉停用词。"""
    return _tokenize(query) - STOP


def item_field_tokens(item: dict) -> dict[str, set[str]]:
    """条目侧 token：按字段分开，每个字段单独去停用词。"""
    out = {}
    for field in FIELD_WEIGHT:
        raw = item.get(field, "")
        if field == "aliases":
            text = " ".join(str(a) for a in raw)
        else:
            text = str(raw)
        out[field] = _tokenize(text) - STOP
    return out


# ---------------------------------------------------------------------------
# 数据加载
# ---------------------------------------------------------------------------

def load_glossary(path: str) -> list[dict]:
    """读词表 json，返回 list。

    文件不存在 / JSON 不合法 / 不是非空 list，都抛 ValueError —— 不静默返回 []。
    """
    p = Path(path)
    if not p.exists():
        raise ValueError(f"词表文件不存在：{path}")

    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise ValueError(f"词表不是合法 JSON：{path}（{err}）") from err

    if not isinstance(data, list) or not data:
        raise ValueError(f"词表内容为空或不是 list：{path}")

    return data


# ---------------------------------------------------------------------------
# IDF：词有多稀有
# ---------------------------------------------------------------------------

def build_idf(items: list[dict]) -> dict[str, float]:
    """统计每个 token 出现在多少条目里，转成 IDF。

    idf = log(1 + 总条目数 / 出现的条目数)
    —— 只在 1 条里出现 → 权重大；17 条都有 → 权重接近 0（但仍为正）
    """
    total = len(items)
    df: dict[str, int] = {}

    for item in items:
        seen: set[str] = set()
        for toks in item_field_tokens(item).values():
            seen |= toks
        for t in seen:
            df[t] = df.get(t, 0) + 1

    return {t: math.log(1 + total / c) for t, c in df.items()}


# ---------------------------------------------------------------------------
# 打分与检索
# ---------------------------------------------------------------------------

def score(query: str, item: dict, idf: dict[str, float] | None = None) -> float:
    """给一条口径打相关性分，返回 0~1 的 float（越大越相关）。

    分子 = 命中的 token：idf × 该 token 在条目里的最高字段权重，求和
    分母 = query 全部 token 的 idf × 最高字段权重，求和
    """
    q = query_tokens(query)
    if not q:
        return 0.0

    if idf is None:  # 单条打分时没有语料，退化成不用 IDF
        idf = {t: 1.0 for t in q}

    field_toks = item_field_tokens(item)

    numerator = 0.0
    for t in q:
        weight = idf.get(t, 0.0)
        if weight <= 0.0:
            continue
        # 这个 token 出现在哪几个字段里，取最高权重
        best = max(
            (FIELD_WEIGHT[f] for f, toks in field_toks.items() if t in toks),
            default=0.0,
        )
        numerator += weight * best

    denominator = sum(idf.get(t, 0.0) * MAX_FIELD_WEIGHT for t in q)
    if denominator <= 0.0:
        return 0.0

    return numerator / denominator


def retrieve(
    query: str,
    items: list[dict],
    k: int = 3,
    idf: dict[str, float] | None = None,
) -> list[tuple[dict, float]]:
    """按分数降序取前 k 条，返回 [(条目, 分数), ...]。

    分数为 0 的不返回；k <= 0 或 items 为空返回 []。
    同分按 id 升序，保证可复现。
    """
    if k <= 0 or not items:
        return []

    if idf is None:
        idf = build_idf(items)

    scored = [(item, score(query, item, idf)) for item in items]
    scored = [pair for pair in scored if pair[1] > 0.0]
    scored.sort(key=lambda pair: (-pair[1], str(pair[0].get("id", ""))))

    return scored[:k]


def retrieve_ids(
    query: str,
    items: list[dict],
    k: int = 3,
    idf: dict[str, float] | None = None,
) -> list[str]:
    """只要 id 的便捷版，接 Agent 工具时用这个。"""
    return [it.get("id", "") for it, _ in retrieve(query, items, k, idf)]


# ---------------------------------------------------------------------------
# 自测
# ---------------------------------------------------------------------------

_CHECKS = [
    ("2017年每月GMV是多少", "gmv"),
    ("平均评分有多少", "review_score"),
    ("配送延迟最严重的是哪个州", "delivery_delay"),
    ("各州客单价排名", "aov"),
]


def _self_test(items: list[dict]) -> tuple[int, int]:
    idf = build_idf(items)
    passed = 0
    for q, expect in _CHECKS:
        got = retrieve_ids(q, items, 1, idf)
        ok = bool(got) and got[0] == expect
        passed += ok
        flag = "PASS" if ok else "FAIL"
        print(f"  [{flag}] {q} -> {got}  (期望 {expect})")
    return passed, len(_CHECKS)


if __name__ == "__main__":
    os.system("chcp 65001 > nul")
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    here = Path(__file__).resolve().parent
    items = load_glossary(str(here / "glossary.json"))
    idf = build_idf(items)

    print(f"词表 {len(items)} 条，词项 {len(idf)} 个\n")

    queries = [
        "2017年每月GMV是多少",
        "平均评分有多少",
        "配送延迟最严重的是哪个州",
        "各州客单价排名",
        "帮我删掉评分小于3的订单",
    ]
    for q in queries:
        print(f"问题：{q}")
        for item, s in retrieve(q, items, 3, idf):
            print(f"  [{s:.2f}] {item['id']:16s} {item['metric']}")
        print()

    print("自测：")
    passed, total = _self_test(items)
    print(f"通过 {passed}/{total}")
