# -*- coding: utf-8 -*-
"""ReviewMind v4 · L1 接入层。

把「接一个新库要改代码」变成「给一个连接串 + 一句话业务域」。
对外四件事：连接（只读探针）、画像（schema_card）、治理（只读 / 限流 / RLS）、
语义冷启动（候选指标与口径）。

模块：
    config     数据源配置（3 项输入）
    guard      sqlglot AST 只读判定（fail-closed）
    connector  SQLAlchemy 连接 + 只读探针 + 执行
    profile    schema 画像
    coldstart  语义资产冷启动
    prompt     把 schema_card 渲染成提示词
    cli        命令行入口：python -m dbaccess.cli connect --url ...
"""

from .config import DataSource, dialect_of, normalize_url, redacted_url
from .connector import Connector, ProbeResult, QueryResult
from .guard import UnsafeSql, check_sql, tables_in

__all__ = [
    "DataSource",
    "normalize_url",
    "redacted_url",
    "dialect_of",
    "Connector",
    "ProbeResult",
    "QueryResult",
    "UnsafeSql",
    "check_sql",
    "tables_in",
]
