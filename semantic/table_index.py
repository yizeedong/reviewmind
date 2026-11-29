# -*- coding: utf-8 -*-
"""
semantic/table_index.py —— v4-P1 表级检索（结构化 BM25 降级路径 + 中英桥接）

背景：P1 拍板的是「混合检索」（BM25 ⊕ embedding + RRF + rerank，见
docs/ReviewMind_v4_生产级规划_20261127.md D2）。本模块先落**降级路径**：
纯词面 + 中文术语桥接，不依赖任何嵌入服务，用来
  1) 给混合检索提供 BM25 那一路，
  2) 在嵌入服务不可用时兜底（trace 里标 retrieval_fallback=bm25），
  3) 先建 recall 评测，后面上 embedding 才有对照基线。

设计要点：
- 检索单元是「表卡」：表名 + 用途 + 列名 + 列注释；不读数据行，索引构建 O(表数)。
- 字段加权：表名命中 > 用途 > 列名 > 列注释。
- 中文桥接：问题里的「类目/评分/配送/卖家」对不上英文列名，用 BRIDGE 把中文
  术语扩成英文词，折扣权重 0.6——只做加分，不改变原始 query 的归一化分母。
- 确定性：同分按表名升序，保证同一输入永远同一输出（可复现、可缓存）。
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from semantic.retrieve import STOP, _tokenize

# ---------------------------------------------------------------------------
# 表卡：每个域一张，键是域 id；域 id 由库文件名推断
# ---------------------------------------------------------------------------

TABLE_CARDS: dict[str, dict[str, str]] = {
    "olist": {
        "order_metrics": "订单粒度宽表（一行一个订单）。适合 GMV/销售额、订单数、支付方式、客单价、配送延迟、评分、客户城市/州。",
        "order_item_metrics": "订单商品粒度宽表（一行一个商品明细）。适合类目销售、商品、卖家、商品价格、运费、评分分布。",
        "customers": "客户主数据（一行一个 customer_id）。含 customer_unique_id（真实用户标识）、城市、州。算复购/同用户多单时用。",
        "orders": "订单主表（一行一个订单，含 customer_id 外键、各时间戳、订单状态）。视图缺字段时才直接查。",
        "order_items": "订单商品明细原始表（一行一个商品行，含 product_id、seller_id、单价、运费）。宽表 order_item_metrics 的来源。",
        "order_payments": "支付记录明细（一行一种支付方式，同一订单可多行，含分期数）。订单级金额已汇总到 order_metrics.payment_value。",
        "reviews": "评价明细（一行一条评价，同一订单可多条，含评分、评论文本、评价时间）。",
        "products": "商品主数据（类目名、重量、长宽高、图片数、描述长度）。",
        "sellers": "卖家主数据（卖家编号、城市、州）。",
        "category_translation": "类目翻译表：葡萄牙语类目名 → 英文类目名。",
    },
    "jaffle": {
        "orders": "订单主表（一行一个订单，含 customer_id、store_id、订单日期、状态、金额小计、税、运费、总额）。",
        "order_items": "订单商品行（一行一个商品，含数量、单价、折扣）。",
        "customers": "客户主数据（姓名、邮箱、城市、地区、注册时间）。",
        "products": "商品主数据（名称、类目、售价、成本、是否在售）。",
        "stores": "门店主数据（门店名、城市、地区、面积、开业时间）。",
        "supplies": "供货记录（供应商、门店、商品、供货日期、数量、单价）。",
    },
}

# 中文经营分析术语 → 英文 schema 词。只写「词面上对不上」的，能直接对上的不用写。
BRIDGE: dict[str, tuple[str, ...]] = {
    "类目": ("category",),
    "品类": ("category",),
    "分类": ("category",),
    "商品": ("product", "item"),
    "产品": ("product", "item"),
    "卖家": ("seller",),
    "商家": ("seller", "store"),
    "评分": ("review", "score"),
    "评价": ("review",),
    "打分": ("review", "score"),
    "支付": ("payment",),
    "付款": ("payment",),
    "结算": ("payment",),
    "配送": ("delivery", "shipping", "delivered"),
    "物流": ("delivery", "shipping"),
    "发货": ("delivery", "shipping"),
    "签收": ("delivered", "delivery"),
    "延迟": ("delay",),
    "运费": ("freight", "shipping"),
    "邮费": ("freight", "shipping"),
    "客户": ("customer",),
    "用户": ("customer", "user", "unique"),
    "买家": ("customer",),
    "消费者": ("customer",),
    "会员": ("customer",),
    "订单": ("order",),
    "单量": ("order",),
    "门店": ("store",),
    "店铺": ("store", "shop"),
    "供应商": ("supply", "supplies"),
    "供货": ("supply", "supplies"),
    "库存": ("supplies", "quantity"),
    "价格": ("price",),
    "单价": ("price", "unit_price"),
    "金额": ("value", "total", "payment"),
    "收入": ("value", "total", "payment"),
    "销售额": ("total", "payment", "value"),
    "时间": ("timestamp", "date", "created"),
    "日期": ("date",),
    "月份": ("month", "date", "timestamp"),
    "州": ("state",),
    "省": ("state",),
    "地区": ("region", "state"),
    "城市": ("city",),
    "数量": ("quantity", "qty"),
    "件数": ("quantity", "qty"),
    "折扣": ("discount",),
    "税": ("tax",),
    "重量": ("weight",),
    "注册": ("created",),
    "开业": ("opened",),
    # 趋势/增长类：问题问的是「变化」，落到存金额的事实表上（指标层不知道具体表）
    "增长": ("value", "total", "payment"),
    "同比": ("value", "total", "payment"),
    "环比": ("value", "total", "payment"),
    "表现": ("total", "value", "payment"),
    # 退货/取消：状态字段在订单表上，不在明细表上
    "退货": ("status", "returned"),
    "退款": ("status", "payment"),
    "取消": ("status",),
}

# 字段权重：命中表名比命中一句列注释值钱得多
FIELD_WEIGHT = {
    "name": 3.0,
    "purpose": 1.2,
    "column": 0.8,
    "note": 0.6,
    # 中文单字（purpose + 列注释里的汉字），只做兜底弱信号：
    # 没有桥接词、2-gram 也对不上时（「差评」「进货价」这类同义/口语说法），
    # 至少还能靠「评」「价」这类字命中。故意压得很低，避免虚词把表顶上来。
    "cn": 0.9,
}
MAX_FIELD_WEIGHT = max(FIELD_WEIGHT.values())

# 中文单字兜底：这些字不承载「问的是哪张表」的信息，进索引只会制造误命中
CN_STOP = set(
    "的了是在有和与及或个这那我你他她它们吗呢吧啊就都也还很太最多少哪个些么什为要会"
    "能可对把被从到给让而如但所以因一二三四五六七八九十每上下里中前后时"
)
# 查询侧汉字权重：比原词低，比桥接词再低一点
CN_QUERY_WEIGHT = 0.5
# 外键补表只从最靠前的 EXPAND_ANCHORS 张表往外扩，最多补 EXPAND_MAX 张（见 link_map）
EXPAND_MAX = 2
EXPAND_ANCHORS = 2

# 桥接词只拿折扣分，避免「类目」把 products 顶过真正的宽表
BRIDGE_WEIGHT = 0.6

_CJK = re.compile(r"[\u4e00-\u9fff]+")


def domain_of(db_path: str | Path) -> str:
    """从库文件名推域 id：jaffle_shop.db → jaffle，其余按 olist。"""
    stem = Path(db_path).stem.lower()
    return "jaffle" if "jaffle" in stem else "olist"


def _split_identifier(name: str) -> set[str]:
    """product_category_name → {product_category_name, product, category, name}。"""
    out = {name.lower()}
    out.update(p for p in name.lower().split("_") if p)
    return out


def _cjk_terms(text: str) -> list[str]:
    """桥接用：从问题里挑最长匹配的中文术语（1~4 字），避免「类目」被 2-gram 拆碎。

    允许 1 字：`州` / `省` / `税` 这类单字就是完整的分析维度词，2-gram 匹配不到。
    """
    found: list[str] = []
    for seg in _CJK.findall(str(text)):
        i = 0
        while i < len(seg):
            hit = ""
            for size in (4, 3, 2, 1):
                cand = seg[i:i + size]
                if len(cand) == size and cand in BRIDGE:
                    hit = cand
                    break
            if hit:
                found.append(hit)
                i += len(hit)
            else:
                i += 1
    return found


def load_cards(db_path: str | Path) -> list[dict]:
    """读库结构，拼表卡。只读 sqlite_master + PRAGMA，不扫数据。"""
    db_path = str(db_path)
    domain = domain_of(db_path)
    purposes = TABLE_CARDS.get(domain, {})

    from schema_utils import COLUMN_NOTES  # 函数内导入，避免循环依赖

    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT name, type FROM sqlite_master "
            "WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        cards = []
        for name, kind in rows:
            cols = conn.execute(f"PRAGMA table_info({name})").fetchall()
            cards.append({
                "name": name,
                "kind": kind,
                "purpose": purposes.get(name, ""),
                "columns": [
                    {"name": c[1], "type": c[2] or "", "note": COLUMN_NOTES.get((name, c[1]), "")}
                    for c in cols
                ],
            })
    finally:
        conn.close()
    return cards


def _cn_chars(text: str) -> set[str]:
    """中文单字集合（去掉 CN_STOP 与标点）。"""
    return {c for seg in _CJK.findall(str(text)) for c in seg if c not in CN_STOP}


def _field_tokens(card: dict) -> dict[str, set[str]]:
    name_toks = _split_identifier(card["name"])
    purpose_toks = _tokenize(card["purpose"]) - STOP
    col_toks: set[str] = set()
    note_toks: set[str] = set()
    cn_toks: set[str] = _cn_chars(card["purpose"])
    for col in card["columns"]:
        col_toks |= _split_identifier(col["name"])
        if col["note"]:
            note_toks |= _tokenize(col["note"]) - STOP
            cn_toks |= _cn_chars(col["note"])
    return {"name": name_toks, "purpose": purpose_toks, "column": col_toks,
            "note": note_toks, "cn": cn_toks}


def _entity_owner(cards: list[dict]) -> dict[str, str]:
    """列前缀 → 拥有该实体的表：orders → order，算 order_id 的归属表。"""
    owners = {}
    for c in cards:
        n = c["name"].lower()
        if n.endswith("s"):
            owners[n[:-1]] = c["name"]
    return owners


def link_map(cards: list[dict]) -> dict[str, set[str]]:
    """外键 1 跳邻接表：共享实体 id 的两张表互连（orders.order_id ↔ order_payments.order_id）。

    只认「有主」的 id：前缀必须是一张表的单数名（customer_id → customers），
    所以 order_item_id / supply_id 这类行号不会被当成外键。
    用途：多表题里维表被词面命中、事实表没命中时，用结构把事实表补回来。
    """
    owners = _entity_owner(cards)
    cards_by_name = {c["name"]: c for c in cards}
    links: dict[str, set[str]] = {c["name"]: set() for c in cards}
    for card in cards:
        for col in card["columns"]:
            nm = col["name"].lower()
            if not nm.endswith("_id"):
                continue
            owner = owners.get(nm[:-3])
            if not owner or owner == card["name"] or owner not in cards_by_name:
                continue
            links[card["name"]].add(owner)
            links[owner].add(card["name"])
    return links


def cards_from_schema_card(card: dict) -> list[dict]:
    """L1 画像卡（schema_card.json）→ 表卡，结构同 load_cards，不依赖数据库连接。

    卡片域（PG/MySQL 等非 sqlite 后端）只能从这里建索引：画像卡里已经有
    表名、注释、列名与列注释，正好是检索单元需要的字段。
    """
    cards: list[dict] = []
    for t in card.get("tables", []) or []:
        name = t.get("name")
        if not name:
            continue
        columns = []
        for c in t.get("columns", []) or []:
            if not c.get("name"):
                continue
            columns.append({
                "name": c["name"],
                "type": c.get("type") or "",
                "note": (c.get("comment") or "").strip(),
            })
        cards.append({
            "name": name,
            "kind": t.get("kind") or "table",
            "purpose": (t.get("comment") or "").strip(),
            "columns": columns,
        })
    return cards


def build_index(db_path: str | Path) -> dict:
    """建索引：表卡 + 字段 token + IDF。返回可直接传给 retrieve_tables 的 dict。"""
    cards = load_cards(db_path)
    return _index_from_cards(cards, domain_of(db_path))


def build_index_from_card(card: dict, domain: str | None = None) -> dict:
    """用 L1 画像卡建索引，供卡片域（任意后端）做表级检索。"""
    cards = cards_from_schema_card(card)
    if domain is None:
        src = card.get("source", {}) or {}
        domain = (src.get("name") or "card").lower()
    return _index_from_cards(cards, domain)


def _index_from_cards(cards: list[dict], domain: str) -> dict:
    """表卡 → {domain, cards, fields, idf, links}，sqlite 与卡片域共用。"""
    fields = [_field_tokens(c) for c in cards]

    total = len(cards)
    df: dict[str, int] = {}
    for toks in fields:
        seen: set[str] = set()
        for s in toks.values():
            seen |= s
        for t in seen:
            df[t] = df.get(t, 0) + 1

    import math
    idf = {t: math.log(1 + total / c) for t, c in df.items()}
    return {"domain": domain, "cards": cards, "fields": fields,
            "idf": idf, "links": link_map(cards)}


def _score(query: str, idx: dict, i: int, bridge: bool = True,
           cn: bool = False) -> tuple[float, list[str]]:
    q = _tokenize(query) - STOP

    # 查询侧 token 权重：原词 1.0；桥接出的英文词 BRIDGE_WEIGHT 折扣。
    # 桥接词同时进分子和分母，分数才留在 0~1；分母是查询侧的，不随表变化，不影响排序。
    weights: dict[str, float] = {t: 1.0 for t in q}
    labels: dict[str, str] = {t: t for t in q}
    if bridge:
        for term in _cjk_terms(query):
            for en in BRIDGE[term]:
                if weights.get(en, 0.0) < BRIDGE_WEIGHT:
                    weights[en] = BRIDGE_WEIGHT
                    labels[en] = f"{term}→{en}"
    if cn:
        # 字级兜底：只在桥接词也没覆盖到时起作用，权重低于桥接词。
        for ch in _cn_chars(query):
            if weights.get(ch, 0.0) < CN_QUERY_WEIGHT:
                weights[ch] = CN_QUERY_WEIGHT
                labels[ch] = f"字:{ch}"
    if not weights:
        return 0.0, []

    idf = idx["idf"]
    fields = idx["fields"][i]

    numerator = 0.0
    denominator = 0.0
    matched: list[str] = []
    for t, factor in weights.items():
        w = idf.get(t, 0.0)
        if w <= 0:
            continue
        denominator += w * MAX_FIELD_WEIGHT * factor
        best = max((FIELD_WEIGHT[f] for f, toks in fields.items() if t in toks), default=0.0)
        if best > 0:
            numerator += w * best * factor
            matched.append(labels[t])

    if denominator <= 0:
        return 0.0, []
    return numerator / denominator, matched


def retrieve_tables(
    query: str,
    index: dict,
    k: int = 10,
    bridge: bool = True,
    cn: str | bool = "auto",
    expand: bool = True,
) -> list[dict]:
    """按相关度返回前 k 张表：[{name, score, matched}, ...]，同分按表名升序。

    bridge=False 用于消融实验（纯词面基线）。
    cn: "auto"（默认）词面一个都没命中时才退到中文单字级；True 始终带字级；
        False 关闭。字级噪声大，能不用就不用，所以默认 auto。
    expand=True 打开外键 1 跳补表（默认开）：维表被命中、事实表没被命中时，
           按结构补回来（最多补 EXPAND_MAX 张，标 matched=[←锚点表]）。
    """
    if k <= 0 or not index["cards"]:
        return []

    use_cn = cn is True
    scored = []
    for i, card in enumerate(index["cards"]):
        s, matched = _score(query, index, i, bridge=bridge, cn=use_cn)
        if s > 0:
            scored.append({"name": card["name"], "score": round(s, 6), "matched": matched})
    if str(cn).lower() == "auto" and not scored:
        for i, card in enumerate(index["cards"]):
            s, matched = _score(query, index, i, bridge=bridge, cn=True)
            if s > 0:
                scored.append({"name": card["name"], "score": round(s, 6), "matched": matched})
    scored.sort(key=lambda x: (-x["score"], x["name"]))

    if not expand or not index.get("links"):
        return scored[:k]

    links = index["links"]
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


def render_tables(hits: list[dict]) -> str:
    """给 trace / 调试看的紧凑文本。"""
    if not hits:
        return "（无命中）"
    return "\n".join(f"- {h['name']}  score={h['score']:.3f}  hit={','.join(h['matched'][:6])}" for h in hits)


if __name__ == "__main__":
    import sys

    db = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parents[1] / "olist.db")
    q = sys.argv[2] if len(sys.argv) > 2 else "各州配送延迟最严重的 10 个州？"
    idx = build_index(db)
    print(f"域={idx['domain']} 表数={len(idx['cards'])} 查询={q}")
    print(render_tables(retrieve_tables(q, idx, k=5)))
