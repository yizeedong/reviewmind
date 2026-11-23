# -*- coding: utf-8 -*-
"""把 schema_card 渲染成提示词片段。

v3.4 的教训：schema 文本每多一行，每轮都在烧 token。这里默认只渲染
「本次问题可能用到的表」，并且沿用 profile 已经压好的每表 ≤40 行文本。
"""
from __future__ import annotations

from typing import Iterable


def render_card_header(card: dict) -> str:
    src = card.get("source", {})
    stats = card.get("stats", {})
    lines = [
        f"数据库：{src.get('name')}（{src.get('backend')} / {src.get('dialect')}）",
    ]
    if src.get("domain"):
        lines.append(f"业务域：{src['domain']}")
    lines.append(f"规模：{stats.get('table_count', 0)} 张表、{stats.get('view_count', 0)} 个视图")
    if src.get("sensitive_columns"):
        lines.append(f"敏感列（已隐藏，不要查询）：{', '.join(src['sensitive_columns'])}")
    lines.append("口径提示：以下画像由机器生成，业务口径仍以 glossary 为准。")
    return "\n".join(lines)


def render_schema_text(
    card: dict,
    tables: Iterable[str] | None = None,
    *,
    include_header: bool = True,
) -> str:
    """渲染指定表的 schema 文本；tables=None 时渲染全部。"""
    wanted = {t.lower() for t in tables} if tables else None
    parts: list[str] = []
    if include_header:
        parts.append(render_card_header(card))
    for table in card.get("tables", []):
        if wanted is not None and table["name"].lower() not in wanted:
            continue
        parts.append(table.get("text") or "")
    if wanted:
        found = {t["name"].lower() for t in card.get("tables", [])}
        missing = sorted(wanted - found)
        if missing:
            parts.append(f"（注意：画像中没有这些表 {', '.join(missing)}）")
    return "\n\n".join(p for p in parts if p)


def table_names(card: dict) -> list[str]:
    return [t["name"] for t in card.get("tables", [])]


def render_glossary(entries: list[dict], *, max_entries: int = 40) -> str:
    """把 glossary 条目压成提示词里的口径清单。"""
    lines = ["【口径清单】"]
    for item in entries[:max_entries]:
        rule = (item.get("rule") or "").strip().replace("\n", " ")
        if not rule:
            continue
        lines.append(f"- {item.get('metric') or item.get('id')}：{rule}")
    return "\n".join(lines)
