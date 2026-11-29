# -*- coding: utf-8 -*-
"""pack v2 —— 把「一个域怎么算数」变成可版本化、可校验、可回滚的包。

v4 架构 §2.2 定的是 6 件套（pack.json / schema_card / glossary / join_graph /
data_calendar / dialect_profile / question_suite）。本模块只做三件事：

1. **口径条目规范化**：v1 的 {id, metric, rule, pitfall, aliases, source} 升到 v2，
   新增 `evidence`（独立字段，不再塞进 pitfall 的 JSON 里）、`confidence`、`version`。
   v1 文件不改也能读——加载时按缺省补齐，所以老 glossary 仍然可用。
2. **证据与置信的渲染**：只有「非高置信」才把置信写进提示词，避免把 17 条口径
   每条都加一行废话；证据只挑前 3 条、单条截断，控制 token。
3. **包级校验**：文件齐全、哈希一致、schema 漂移（库变了但包没重建）要报警。
   这是防「静默失效」的最低成本手段，不追求完整形式化。

刻意不做：包签名、依赖解析、灰度发布。这些等真的有多个域同时在线再说。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

PACK_FORMAT = "reviewmind-pack/2"
PACK_VERSION = "2.0"

# 6 件套（pack.json 之外）。缺文件只报警，不阻止加载——先能跑，再谈严格。
REQUIRED_FILES = (
    "schema_card.json",
    "glossary.json",
    "join_graph.json",
    "data_calendar.json",
    "dialect_profile.json",
    "question_suite.json",
)

CONFIDENCE_HIGH = 0.85
CONFIDENCE_MEDIUM = 0.60

# 证据种类：列/实测值/文档/历史 SQL/人工说明。kind 只用于渲染措辞与校验。
EVIDENCE_KINDS = ("column", "measure", "doc", "query", "note")

_EVIDENCE_PREFIX = {
    "column": "字段",
    "measure": "实测",
    "doc": "文档",
    "query": "SQL",
    "note": "说明",
}

MAX_EVIDENCE_IN_PROMPT = 3
MAX_EVIDENCE_CHARS = 80


# ---------------------------------------------------------------------------
# 哈希
# ---------------------------------------------------------------------------

def canonical(obj) -> str:
    """稳定序列化：键排序、紧凑分隔符、保留中文。哈希与 diff 都靠它。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(obj) -> str:
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _norm_type(raw) -> str:
    """类型只留首词并大写。

    画像卡把视图列的未知类型写成 "NULL"，PRAGMA 给的是空串——两者都是
    「不知道」，必须归一，否则漂移检查每次启动都在叫。
    """
    text = str(raw or "").split("(")[0].strip().upper()
    return "" if text in ("", "NULL", "NONE") else text


def schema_digest(tables: list[dict]) -> str:
    """只对「结构」取哈希：表名、列名、类型、主外键。

    刻意不含行数/空值率/样例——这些每天都会变，算进来哈希永远对不上，
    漂移告警就会变成噪声，最后没人看。
    """
    shape = []
    for t in sorted(tables, key=lambda x: str(x.get("name", ""))):
        cols = [
            [str(c.get("name", "")), _norm_type(c.get("type")), bool(c.get("primary_key"))]
            for c in t.get("columns") or []
        ]
        cols.sort()
        fks = sorted(
            [str(f.get("column", "")), str(f.get("ref_table", "")), str(f.get("ref_column", ""))]
            for f in t.get("foreign_keys") or []
        )
        shape.append([str(t.get("name", "")), str(t.get("kind", "table")), cols, fks])
    return digest(shape)


def glossary_digest(items: list[dict]) -> str:
    """只对「口径内容」取哈希：决定答案对错的字段。

    version/source/confidence 也算——改了置信度就是要重新评测，
    但 evidence 的措辞微调不该让整包失效，所以 evidence 只取 ref。
    """
    shape = [
        [
            str(it.get("id", "")),
            str(it.get("metric", "")),
            str(it.get("rule", "")),
            str(it.get("pitfall", "")),
            sorted(it.get("aliases") or []),
            float(it.get("confidence", 0.0)),
            str(it.get("version", "")),
            sorted(str(e.get("ref", "")) for e in it.get("evidence") or []),
        ]
        for it in items
    ]
    shape.sort()
    return digest(shape)


# ---------------------------------------------------------------------------
# 口径条目：v1 → v2
# ---------------------------------------------------------------------------

def _norm_evidence(raw) -> list[dict]:
    if not raw:
        return []
    if isinstance(raw, dict):
        raw = [raw]
    out: list[dict] = []
    for e in raw:
        if isinstance(e, str):
            e = {"kind": "note", "ref": e}
        if not isinstance(e, dict):
            continue
        ref = str(e.get("ref") or e.get("value") or "").strip()
        if not ref:
            continue
        kind = str(e.get("kind") or "note").strip().lower()
        if kind not in EVIDENCE_KINDS:
            kind = "note"
        item = {"kind": kind, "ref": ref}
        if e.get("at"):
            item["at"] = str(e["at"])
        out.append(item)
    return out


def _norm_confidence(raw, source: str = "") -> float:
    """置信是 0~1 的浮点，字符串档位也能吃（high/medium/low/高/中/低）。

    缺省值按来源给：人工/文档来的给高，冷启动启发式给中，
    test 来源（由评测失败反推出来的口径）给中高——它是真踩过坑的，但样本只有一题。
    """
    if isinstance(raw, bool):   # bool 是 int 的子类，先挡掉
        raise ValueError("confidence 不该是 bool")
    if isinstance(raw, (int, float)):
        c = float(raw)
    elif isinstance(raw, str) and raw.strip():
        word = raw.strip().lower()
        c = {
            "high": 0.95, "高": 0.95, "confirmed": 0.95,
            "medium": 0.70, "中": 0.70, "中高": 0.80,
            "low": 0.40, "低": 0.40,
        }.get(word, None)
        if c is None:
            try:
                c = float(word)
            except ValueError:
                c = None
        if c is None:
            c = _default_confidence(source)
    else:
        c = _default_confidence(source)
    return round(min(max(c, 0.0), 1.0), 2)


def _default_confidence(source: str) -> float:
    s = str(source or "").lower()
    if s.startswith("profile:heuristic") or s.startswith("coldstart"):
        return 0.70
    if s == "test":
        return 0.80
    if s in ("dev", "common", "doc"):
        return 0.95
    return 0.75


def confidence_label(c: float) -> str:
    if c >= CONFIDENCE_HIGH:
        return "高"
    if c >= CONFIDENCE_MEDIUM:
        return "中"
    return "低"


def normalize_glossary_item(raw: dict, *, version: str = PACK_VERSION, source: str = "") -> dict:
    """把一条口径补齐成 v2。幂等：已经是 v2 的条目再洗一遍不变。"""
    if not isinstance(raw, dict):
        raise TypeError(f"口径条目必须是 dict，收到 {type(raw).__name__}")
    mid = str(raw.get("id") or "").strip()
    if not mid:
        raise ValueError(f"口径条目缺 id：{canonical(raw)[:120]}")
    src = str(raw.get("source") or source or "pack")
    return {
        "id": mid,
        "metric": str(raw.get("metric") or mid).strip(),
        "rule": str(raw.get("rule") or "").strip(),
        "pitfall": str(raw.get("pitfall") or "").strip(),
        "aliases": [str(a).strip() for a in (raw.get("aliases") or []) if str(a).strip()],
        "evidence": _norm_evidence(raw.get("evidence")),
        "confidence": _norm_confidence(raw.get("confidence"), src),
        "version": str(raw.get("version") or version),
        "source": src,
    }


def normalize_glossary(items: list[dict], *, version: str = PACK_VERSION) -> list[dict]:
    out = [normalize_glossary_item(it, version=version) for it in items]
    ids = [it["id"] for it in out]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise ValueError(f"口径 id 重复：{sorted(dup)}")
    return out


# v1 的六个字段；v2 多出来的 evidence/confidence/version 不进旧文件。
V1_FIELDS = ("id", "metric", "rule", "pitfall", "aliases", "source")


def to_v1(items: list[dict]) -> list[dict]:
    """把 v2 口径投影回 v1 六字段。

    v1 文件（semantic/glossary.json）不再是人写的第二份真源，而是从包生成的下游产物：
    `scripts/sync_glossary.py` 用它写文件，`tests/test_pack.py` 用它查漂移。
    投影是有损的（evidence/confidence/version 丢弃），所以只能 v2 → v1，不能反推。

    已经漂过一次：delay_rate 旧文件写「分母 96,470」，包里改成有签收时间的 96,476。
    """
    out = []
    for raw in items:
        it = normalize_glossary_item(raw)
        out.append({k: it[k] for k in V1_FIELDS})
    return out


# ---------------------------------------------------------------------------
# 渲染（提示词里看到的那几行）
# ---------------------------------------------------------------------------

def _evidence_line(item: dict) -> str:
    evs = item.get("evidence") or []
    if not evs:
        return ""
    parts = []
    for e in evs[:MAX_EVIDENCE_IN_PROMPT]:
        ref = str(e.get("ref", ""))
        if len(ref) > MAX_EVIDENCE_CHARS:
            ref = ref[: MAX_EVIDENCE_CHARS - 1] + "…"
        parts.append(f"{_EVIDENCE_PREFIX.get(e.get('kind', 'note'), '说明')}：{ref}")
    return "依据：" + "；".join(parts)


def render_caliber(item: dict, *, with_confidence: bool = True) -> str:
    """一条口径在提示词里的形状。

    高置信不加「置信」行——17 条全标高置信等于没标；只有中/低才提醒模型
    在结论里交代依据，这才是置信字段真正省下来的东西。
    """
    item = normalize_glossary_item(item)
    lines = [f"【{item['metric']}】规则：{item['rule']}"]
    if item.get("pitfall"):
        lines.append(f"坑：{item['pitfall']}")
    ev = _evidence_line(item)
    if ev:
        lines.append(ev)
    label = confidence_label(item["confidence"])
    if with_confidence and label != "高":
        lines.append(f"置信：{label}（结论里要说明你按哪条依据算的，必要时先向用户确认）")
    return "\n".join(lines)


def render_hits(hits, *, with_confidence: bool = True) -> str:
    """把 retrieve() 的结果渲染成提示词块（口径之间空一行）。"""
    return "\n\n".join(
        render_caliber(item, with_confidence=with_confidence) for item, _ in hits
    )


# ---------------------------------------------------------------------------
# 加载与校验
# ---------------------------------------------------------------------------

def load_glossary_file(path: str | Path) -> tuple[list[dict], dict]:
    """读 v1 list 或 v2 {"version","items"}，统一返回 (规范化条目, 元信息)。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    meta: dict = {}
    if isinstance(data, dict):
        meta = {k: v for k, v in data.items() if k != "items"}
        data = data.get("items") or []
    return normalize_glossary(data or []), meta


class Pack:
    """一个已加载的包。字段只读约定，不做 setter。"""

    def __init__(self, path: Path, meta: dict, files: dict):
        self.path = path
        self.meta = meta
        self.files = files
        self.issues: list[str] = []
        self.glossary = normalize_glossary(
            files.get("glossary.json") or [],
            version=str(meta.get("version") or PACK_VERSION),
        )
        self.card = files.get("schema_card.json") or {}
        self.join_graph = files.get("join_graph.json") or {}
        self.calendar = files.get("data_calendar.json") or {}
        self.dialect = files.get("dialect_profile.json") or {}
        self.suite = files.get("question_suite.json") or {}

    @property
    def ok(self) -> bool:
        return not self.issues

    @property
    def name(self) -> str:
        return str(self.meta.get("name") or "")

    def __repr__(self) -> str:
        return f"<Pack {self.name} v{self.meta.get('version')} {self.path}>"


def load_pack(pack_dir: str | Path) -> Pack:
    """加载 pack 目录并做结构校验。缺文件只记 issue（先能跑），格式不认直接报错。"""
    d = Path(pack_dir)
    meta_path = d / "pack.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"{d} 不是 pack 目录：缺 pack.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if meta.get("format") != PACK_FORMAT:
        raise ValueError(f"包格式不认：{meta.get('format')!r}（本代码只认 {PACK_FORMAT}）")

    files: dict = {}
    for name in REQUIRED_FILES:
        p = d / name
        if not p.exists():
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        if name == "glossary.json" and isinstance(data, dict):
            data = data.get("items") or []
        files[name] = data

    pack = Pack(d, meta, files)
    pack.issues = verify_pack(pack)
    return pack


def verify_pack(pack: Pack) -> list[str]:
    """包自检：文件齐、哈希对得上、题集规模像样。返回人话问题清单。"""
    issues: list[str] = []
    for name in REQUIRED_FILES:
        if name not in pack.files:
            issues.append(f"缺文件：{name}")

    for name, info in (pack.meta.get("files") or {}).items():
        p = pack.path / name
        if not p.exists():
            continue
        if file_sha256(p) != (info or {}).get("sha256"):
            issues.append(f"{name} 的 sha256 与 pack.json 不一致（改了文件但没重建包）")

    hashes = pack.meta.get("hashes") or {}
    if pack.card:
        if hashes.get("schema") != schema_digest(pack.card.get("tables") or []):
            issues.append("schema_hash 与 schema_card.json 对不上")
    if pack.glossary:
        if hashes.get("glossary") != glossary_digest(pack.glossary):
            issues.append("glossary_hash 与 glossary.json 对不上")

    dev = ((pack.suite.get("splits") or {}).get("dev") or {}).get("count") or 0
    if pack.suite and not (40 <= dev <= 60):
        issues.append(f"开发题集 {dev} 道，不在 40~60 的约定区间")

    return issues


def live_schema_tables(db_path: str | Path) -> list[dict]:
    """从 sqlite 里读「结构」，与画像卡同形，便于直接比对哈希。"""
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT name, type FROM sqlite_master "
            "WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        out = []
        for name, kind in rows:
            cols = []
            for _cid, cname, ctype, _notnull, _dflt, pk in conn.execute(
                f'PRAGMA table_info("{name}")'
            ):
                cols.append({
                    "name": cname,
                    "type": str(ctype or "").upper(),
                    "primary_key": bool(pk),
                })
            out.append({"name": name, "kind": "view" if kind == "view" else "table", "columns": cols})
        return out
    finally:
        conn.close()


def check_schema_drift(pack: Pack, db_path: str | Path) -> list[str]:
    """库结构变了但包没重建 → 报警。只做 sqlite；其他后端留给 L1 的画像卡比对。"""
    if str(pack.meta.get("source", {}).get("dialect") or "sqlite").lower() != "sqlite":
        return []
    if not Path(db_path).exists():
        return [f"库不存在：{db_path}"]
    live = live_schema_tables(db_path)
    want = schema_digest(live)
    got = (pack.meta.get("hashes") or {}).get("schema")
    card_live = schema_digest(pack.card.get("tables") or [])
    if card_live != want:
        return ["库结构已变但 pack 未重建：跑 python scripts/build_pack.py --pack <pack 目录>"]
    if got != card_live:
        return ["pack.json 的 schema_hash 与包内 schema_card 不一致：包被手改过，重新打包"]
    return []
