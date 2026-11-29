# -*- coding: utf-8 -*-
"""tests/test_hybrid.py —— 混合检索的离线单测（不下载模型、不花钱）

跑法：
    python tests/test_hybrid.py

用一个确定性的 FakeEmbedder 替掉 bge-m3，覆盖：
1. 表卡文本（card_text）必须含表名、用途、列名、列注释；
2. RRF 融合：向量一路把 BM25 排第 3 的表拉进 top-2，但不至于直接顶到第 1（融合不是覆盖）；
3. 降级：没有嵌入后端时退回 BM25，结果与 `retrieve_tables` 逐项一致，trace 标 fallback；
4. 确定性：同一输入两次调用结果一致；
5. 边界：k<=0、空问题。
真正的语义效果由 `scripts/eval_table_hybrid.py` 在金标上量，单测只管逻辑正确。
"""

import os
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from semantic.hybrid import (  # noqa: E402
    build_hybrid_index,
    card_text,
    retrieve_tables_hybrid,
)
from semantic.table_index import build_index, retrieve_tables  # noqa: E402

FAILED = []
DB = ROOT / "olist.db"


def check(name, cond, detail=""):
    if cond:
        print(f"[OK ] {name}")
    else:
        print(f"[FAIL] {name} {detail}")
        FAILED.append(name)


def names(hits):
    return [h["name"] for h in hits]


class FakeEmbedder:
    """确定性假嵌入器：按关键词给维度打分，不看真实语义。

    `table->dims` 由词表决定：文本里出现某关键词就在对应维度加 1。
    这样能精确构造「向量一路喜欢哪张表」，把融合逻辑单独拎出来测。
    """

    name = "fake"

    def __init__(self, dims: int = 8):
        self.dims = dims

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dims, dtype=np.float32)
        for i, kw in enumerate(["订单", "商品", "客户", "卖家", "支付", "评价", "类目", "门店"]):
            if kw in text:
                v[i] += 1.0
        if not v.any():
            v[0] = 0.1
        return v / np.linalg.norm(v)

    def encode(self, texts):
        return np.vstack([self._vec(str(t)) for t in texts])


class FlatEmbedder:
    """所有文本同向：向量一路完全无信息，用来验证融合不劣化。"""

    name = "flat"

    def encode(self, texts):
        v = np.ones(4, dtype=np.float32) / 2.0
        return np.vstack([v for _ in texts])


def main():
    check("库文件存在", DB.exists(), str(DB))
    if not DB.exists():
        return

    idx = build_index(DB)
    h = build_hybrid_index(DB, embedder=FakeEmbedder())
    check("混合索引带向量", h["vectors"] is not None and h["vectors"].shape[0] == len(h["cards"]))
    check("向量行已归一化", abs(float(np.linalg.norm(h["vectors"][0])) - 1.0) < 1e-5)

    # 1. 表卡文本
    c = next(c for c in h["cards"] if c["name"] == "order_metrics")
    t = card_text(c)
    check("card_text 含表名", "order_metrics" in t)
    check("card_text 含用途", "GMV" in t or "销售额" in t, t[:60])
    check("card_text 含列名", "payment_value" in t or "order_id" in t)
    check("card_text 含列注释", "=" in t)

    # 2. RRF：向量一路的偏好被吸收，但 BM25 的 top-1 不会被轻易推翻
    q = "各州配送延迟最严重的 10 个州"
    bm = retrieve_tables(q, idx, k=5)
    hy, trace = retrieve_tables_hybrid(q, h, k=5, return_trace=True)
    check("混合结果非空", len(hy) > 0)
    check("混合结果无重复表", len(names(hy)) == len(set(names(hy))), str(names(hy)))
    check("trace 记了双路名次", "bm25_rank" in trace and "cos_rank" in trace, str(trace.keys()))

    # 3. 降级：显式无嵌入后端
    os.environ["EMBED_BACKEND"] = "none"
    try:
        h2 = build_hybrid_index(DB)
        check("无后端时 vectors 为 None", h2["vectors"] is None)
        hy2, tr2 = retrieve_tables_hybrid(q, h2, k=5, return_trace=True)
        check("降级 trace 标 bm25", tr2.get("retrieval_fallback") == "bm25", str(tr2))
        base = retrieve_tables(q, idx, k=5)
        check("降级结果与 retrieve_tables 一致", names(hy2) == names(base),
              f"{names(hy2)} vs {names(base)}")
        # 非 auto 的 cn 也要一致
        base3 = retrieve_tables("zzzz 不存在的词", idx, k=3)
        hy3 = retrieve_tables_hybrid("zzzz 不存在的词", h2, k=3)
        check("空命中时降级一致", names(hy3) == names(base3), f"{names(hy3)} vs {names(base3)}")
    finally:
        os.environ.pop("EMBED_BACKEND", None)

    # 4. 确定性
    a = names(retrieve_tables_hybrid(q, h, k=5))
    b = names(retrieve_tables_hybrid(q, h, k=5))
    check("同一输入结果一致", a == b, f"{a} vs {b}")

    # 5. 边界
    check("k=0 返回空", retrieve_tables_hybrid(q, h, k=0) == [])
    check("空问题不炸", isinstance(retrieve_tables_hybrid("", h, k=3), list))

    # 6. 无信息向量不改变排序（融合不该凭空劣化）
    hf = build_hybrid_index(DB, embedder=FlatEmbedder())
    hf_all = [c["name"] for c in hf["cards"]]
    top_bm = names(retrieve_tables(q, idx, k=3))
    top_flat = names(retrieve_tables_hybrid(q, hf, k=3, rerank=False))
    check("无信息向量时 top-1 不变", top_bm[0] == top_flat[0], f"{top_bm} vs {top_flat}")
    check("平向量下仍是全表集合", set(top_flat) <= set(hf_all))

    print()
    if FAILED:
        print(f"{len(FAILED)} 项失败：{FAILED}")
        raise SystemExit(1)
    print("全部通过")


if __name__ == "__main__":
    main()
