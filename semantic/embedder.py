# -*- coding: utf-8 -*-
"""semantic/embedder.py —— P1 混合检索的向量一路（bge-m3，不依赖 torch）

规划 D2 拍的是 BM25 ⊕ bge-m3 向量 + RRF + 轻量 rerank。本模块只负责**把文本变成
归一化向量**，融合逻辑在 `semantic/hybrid.py`。

三个后端，按可用性自动降级：

1. `onnx`（默认，本机）：onnxruntime + tokenizers 跑 bge-m3 的 int8 ONNX。
   CPU、无 torch、无 transformers，单条短文本 ~几十 ms。
2. `http`（部署用）：OpenAI 兼容的 `POST {EMBED_BASE_URL}/embeddings`，
   模型名 `EMBED_MODEL`。给有嵌入服务的环境用，不绑厂商。
3. `none`：两边都不可用 → 返回 None，检索侧自动退回 BM25，
   trace 标 `retrieval_fallback=bm25`（这是**设计内的降级**，不是异常）。

模型文件（bge-m3 的 ONNX 导出，Xenova/bge-m3）：
    tokenizer.json、onnx/model_int8.onnx
目录查找顺序：`EMBED_MODEL_DIR` 环境变量 → `<repo>/models/bge-m3-onnx` → `C:/models/bge-m3-onnx`。

bge-m3 的句向量口径是 **CLS pooling + L2 归一化**（和 sentence-transformers 的
`pooling_mode_cls_token=True` 一致），不是 mean pooling；这里照做，换模型要改 `_pool`。
"""

from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]

DEFAULT_DIRS = (
    REPO / "models" / "bge-m3-onnx",
    Path("C:/models/bge-m3-onnx"),
)

MAX_LEN = 512
BATCH = 16


def _resolve_model_dir(explicit: str | None = None) -> Path | None:
    """按优先级找模型目录；找不到返回 None（不抛，交给上层降级）。"""
    cands = []
    if explicit:
        cands.append(Path(explicit))
    env = os.environ.get("EMBED_MODEL_DIR")
    if env:
        cands.append(Path(env))
    cands.extend(DEFAULT_DIRS)
    for d in cands:
        if (d / "tokenizer.json").exists() and (
            (d / "onnx" / "model_int8.onnx").exists() or (d / "model_int8.onnx").exists()
        ):
            return d
    return None


class Embedder:
    """统一接口：`encode(list[str]) -> np.ndarray`，行已 L2 归一化。"""

    name = "none"

    def encode(self, texts: list[str]) -> np.ndarray:  # pragma: no cover - 抽象
        raise NotImplementedError

    def cosine(self, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        """a: (d,) 或 (n,d)，b: (m,d) → 余弦（输入已归一化时就是点积）。"""
        a = np.atleast_2d(a)
        return a @ b.T


class OnnxEmbedder(Embedder):
    """bge-m3 ONNX 推理。懒加载：第一次 encode 才建 session，失败则永久降级。"""

    name = "onnx"

    def __init__(self, model_dir: Path):
        self.dir = Path(model_dir)
        self._session = None
        self._tok = None
        self._lock = threading.Lock()
        self._error: str | None = None

    # -- 延迟初始化 ---------------------------------------------------------
    def _load(self) -> None:
        if self._session is not None or self._error is not None:
            return
        with self._lock:
            if self._session is not None or self._error is not None:
                return
            try:
                import onnxruntime as ort
                from tokenizers import Tokenizer

                path = self.dir / "onnx" / "model_int8.onnx"
                if not path.exists():
                    path = self.dir / "model_int8.onnx"
                opts = ort.SessionOptions()
                opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                opts.intra_op_num_threads = max(1, min(8, (os.cpu_count() or 4)))
                self._session = ort.InferenceSession(str(path), sess_options=opts,
                                                     providers=["CPUExecutionProvider"])
                self._tok = Tokenizer.from_file(str(self.dir / "tokenizer.json"))
                self._tok.enable_truncation(MAX_LEN)
                self._tok.enable_padding(length=None)
            except Exception as err:  # noqa: BLE001 - 降级路径要吃掉所有错误
                self._error = f"{type(err).__name__}: {err}"
                self._session = None

    @property
    def available(self) -> bool:
        self._load()
        return self._session is not None

    @property
    def error(self) -> str | None:
        self._load()
        return self._error

    # -- 推理 ---------------------------------------------------------------
    def _pool(self, out: np.ndarray, mask: np.ndarray) -> np.ndarray:
        """CLS pooling（bge-m3 口径）→ L2 归一化。"""
        vec = out[:, 0, :]
        norm = np.linalg.norm(vec, axis=1, keepdims=True)
        return vec / np.clip(norm, 1e-12, None)

    def encode(self, texts: list[str]) -> np.ndarray:
        self._load()
        if self._session is None:
            raise RuntimeError(f"嵌入模型不可用：{self._error}")
        inputs = {i.name for i in self._session.get_inputs()}
        out_name = self._pick_output()
        chunks = []
        for start in range(0, len(texts), BATCH):
            batch = [str(t) if t else " " for t in texts[start:start + BATCH]]
            encs = self._tok.encode_batch(batch)
            ids = np.array([e.ids for e in encs], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in inputs:
                feed["token_type_ids"] = np.zeros_like(ids)
            hidden = self._session.run([out_name], feed)[0]
            if hidden.ndim == 3:
                vecs = self._pool(hidden, mask)
            else:  # 已导出句向量
                vecs = hidden / np.clip(np.linalg.norm(hidden, axis=1, keepdims=True), 1e-12, None)
            chunks.append(vecs.astype(np.float32))
        return np.vstack(chunks) if chunks else np.zeros((0, 1024), dtype=np.float32)

    def _pick_output(self) -> str:
        """优先取 3 维的 last_hidden_state；没有就取 2 维句向量。"""
        outs = self._session.get_outputs()
        for o in outs:
            shape = o.shape or []
            if len(shape) == 3:
                return o.name
        return outs[0].name


class HttpEmbedder(Embedder):
    """OpenAI 兼容 /embeddings 后端（部署环境用，本机不启用）。"""

    name = "http"

    def __init__(self, base_url: str, model: str, api_key: str = "", timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self._error: str | None = None

    @property
    def available(self) -> bool:
        if not self.base_url or not self.model:
            self._error = "EMBED_BASE_URL / EMBED_MODEL 未配置"
            return False
        return True

    @property
    def error(self) -> str | None:
        return self._error

    def encode(self, texts: list[str]) -> np.ndarray:
        import httpx

        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        rows = []
        for start in range(0, len(texts), BATCH):
            payload = {"model": self.model, "input": [str(t) if t else " " for t in texts[start:start + BATCH]]}
            r = httpx.post(f"{self.base_url}/embeddings", json=payload, headers=headers,
                           timeout=self.timeout)
            r.raise_for_status()
            rows.extend(d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d.get("index", 0)))
        arr = np.asarray(rows, dtype=np.float32)
        return arr / np.clip(np.linalg.norm(arr, axis=1, keepdims=True), 1e-12, None)


def get_embedder(backend: str | None = None, model_dir: str | None = None) -> Embedder | None:
    """按 `EMBED_BACKEND`（auto|onnx|http|none）返回后端；不可用返回 None。"""
    backend = (backend or os.environ.get("EMBED_BACKEND") or "auto").lower()

    if backend == "none":
        return None
    if backend in ("auto", "http"):
        base = os.environ.get("EMBED_BASE_URL", "").strip()
        model = os.environ.get("EMBED_MODEL", "").strip()
        if base and model:
            return HttpEmbedder(base, model, os.environ.get("EMBED_API_KEY", ""))
        if backend == "http":
            return None
    if backend in ("auto", "onnx"):
        d = _resolve_model_dir(model_dir)
        if d is not None:
            return OnnxEmbedder(d)
    return None


class TextCache:
    """文本 → 向量缓存（评测/索引构建时同一段文本不重复编码）。"""

    def __init__(self, embedder: Embedder):
        self.embedder = embedder
        self._map: dict[str, int] = {}
        self._rows: list[np.ndarray] = []

    def encode(self, texts: list[str]) -> np.ndarray:
        todo = [t for t in texts if t not in self._map]
        uniq = list(dict.fromkeys(todo))
        if uniq:
            vecs = self.embedder.encode(uniq)
            for t, v in zip(uniq, vecs):
                self._map[t] = len(self._rows)
                self._rows.append(v)
        return np.vstack([self._rows[self._map[t]] for t in texts])
