# -*- coding: utf-8 -*-
"""把接入产物绑到 Agent 上：datasource.json / schema_card.json / glossary.json。

原则：Agent 侧只认环境变量，不认业务域。换库 = 换三个文件路径，不改 .py。

| 环境变量 | 作用 | 不设时 |
| --- | --- | --- |
| REVIEWMIND_DATASOURCE | datasource.json 路径（含连接串/白名单/RLS/限行） | 回退 Olist 的 sqlite 直连 |
| REVIEWMIND_CARD | schema_card.json 路径 | 回退 `build_schema_text()` |
| REVIEWMIND_GLOSSARY | glossary.json 路径 | 回退 semantic/glossary.json |
| REVIEWMIND_CURRENCY | 货币说明，写进提示词 | "巴西雷亚尔 BRL"（首域） |
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def load_json(path: str | Path) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def env_path(name: str) -> Path | None:
    raw = os.environ.get(name)
    if not raw:
        return None
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = (Path(__file__).resolve().parent.parent / p).resolve()
    return p


def load_card(path: str | Path) -> dict:
    card = load_json(path)
    if not isinstance(card, dict) or "tables" not in card:
        raise ValueError(f"不是合法的 schema_card：{path}")
    return card


def card_schema_text(card: dict) -> str:
    """卡片 -> 提示词里的 schema 文本（每表已压到 ≤40 行）。"""
    from dbaccess.prompt import render_schema_text

    return render_schema_text(card)


def card_meta(card: dict) -> dict:
    """给提示词用的元信息：库名、业务域、表清单、货币。"""
    src = card.get("source", {}) or {}
    tables = [t.get("name") for t in card.get("tables", []) if t.get("name")]
    domain = (src.get("domain") or "").strip()
    name = src.get("name") or "数据库"
    currency = os.environ.get("REVIEWMIND_CURRENCY") or src.get("currency") or "巴西雷亚尔 BRL"
    return {
        "name": name,
        "domain": domain,
        "dialect": src.get("dialect") or "",
        "backend": src.get("backend") or "",
        "tables": tables,
        "table_count": len(tables),
        "currency": currency,
        "label": f"{name}（{domain}）" if domain else name,
    }


def load_glossary(path: str | Path) -> list[dict]:
    """读 v3.4 格式的 glossary（id/metric/rule/pitfall/aliases/source）。"""
    data = load_json(path)
    if isinstance(data, dict):
        data = data.get("entries") or data.get("glossary") or []
    if not isinstance(data, list):
        raise ValueError(f"不是合法的 glossary：{path}")
    return [e for e in data if isinstance(e, dict) and e.get("metric")]


def build_connector(datasource_path: str | Path):
    """按 datasource.json 建 Connector（只读会话 + 守卫 + 限行都在里面）。"""
    from dbaccess.config import DataSource
    from dbaccess.connector import Connector

    return Connector(DataSource.load(datasource_path))


def active_backend() -> str:
    """当前生效的后端：card / olist。"""
    return "card" if (env_path("REVIEWMIND_CARD") or env_path("REVIEWMIND_DATASOURCE")) else "olist"
