# -*- coding: utf-8 -*-
"""只读连接器：SQLAlchemy 统一 SQLite / PostgreSQL / MySQL。

三层只读保障，任何一层不成立就 fail-closed：
1. 连接串用只读账号（部署侧责任，文档写清）；
2. 会话级只读：SQLite `PRAGMA query_only=ON`、PG `default_transaction_read_only=on`、
   MySQL `SET SESSION TRANSACTION READ ONLY`；
3. 启动探针：在只读会话里真跑一条 `UPDATE ... WHERE 1=0`，**期望它失败**；
   如果居然成功，说明只读没生效，直接拒绝服务（探针本身不修改任何行）。

执行侧还有 sqlglot AST 判定、表白名单、RLS 注入、行数上限、EXPLAIN 代价上限。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

import pandas as pd
import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.engine import Engine

from .config import DataSource, backend_of, dialect_of, redacted_url
from .guard import (
    UnsafeSql,
    check_allowlist,
    check_sql,
    explain_sql,
    inject_rls,
    wrap_row_limit,
)


@dataclass
class ProbeResult:
    ok: bool
    backend: str
    server_version: str = ""
    message: str = ""
    write_blocked: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "backend": self.backend,
            "server_version": self.server_version,
            "message": self.message,
            "write_blocked": self.write_blocked,
            "details": self.details,
        }


@dataclass
class QueryResult:
    df: pd.DataFrame
    executed_sql: str
    elapsed_ms: int
    truncated: bool = False
    explained_rows: int | None = None

    @property
    def columns(self) -> list[str]:
        return [str(c) for c in self.df.columns]

    @property
    def row_count(self) -> int:
        return int(len(self.df))


class Connector:
    """一个数据源一个实例；线程内复用 engine 连接池。"""

    def __init__(self, source: DataSource, *, connect: bool = True):
        self.source = source
        self.backend = backend_of(source.url)
        self.dialect = dialect_of(source.url)
        self._engine = self._build_engine()
        self._server_version = ""
        if connect:
            self._server_version = self._read_version()

    # ---------- 建引擎与会话只读 ----------
    def _build_engine(self) -> Engine:
        url = self.source.url
        connect_args: dict[str, Any] = {}
        if self.backend == "sqlite":
            connect_args = {"timeout": self.source.timeout_s, "check_same_thread": False}
        elif self.backend == "postgresql":
            connect_args = {"connect_timeout": 10}
        elif self.backend == "mysql":
            connect_args = {"connect_timeout": 10}
        engine = sa.create_engine(url, connect_args=connect_args, pool_pre_ping=True, future=True)

        timeout_ms = int(self.source.timeout_s * 1000)

        @event.listens_for(engine, "connect")
        def _on_connect(dbapi_conn, _record):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            try:
                if self.backend == "sqlite":
                    cur.execute("PRAGMA query_only=ON")
                    cur.execute("PRAGMA foreign_keys=ON")
                elif self.backend == "postgresql":
                    cur.execute("SET default_transaction_read_only = on")
                    cur.execute(f"SET statement_timeout = {timeout_ms}")
                    cur.execute("SET idle_in_transaction_session_timeout = 60000")
                elif self.backend == "mysql":
                    cur.execute("SET SESSION TRANSACTION READ ONLY")
                    cur.execute(f"SET SESSION max_execution_time = {timeout_ms}")
                    cur.execute("SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED")
            finally:
                cur.close()

        return engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def _read_version(self) -> str:
        try:
            with self._engine.connect() as conn:
                if self.backend == "sqlite":
                    return str(conn.exec_driver_sql("SELECT sqlite_version()").scalar())
                if self.backend == "postgresql":
                    return str(conn.exec_driver_sql("SHOW server_version").scalar())
                if self.backend == "mysql":
                    return str(conn.exec_driver_sql("SELECT VERSION()").scalar())
        except Exception:
            return ""
        return ""

    # ---------- 只读探针 ----------
    def probe(self) -> ProbeResult:
        """真跑一条不修改任何行的写语句，期望被拒绝。"""
        started = time.time()
        inspector = sa.inspect(self._engine)
        try:
            tables = inspector.get_table_names()
        except Exception as exc:
            return ProbeResult(
                ok=False,
                backend=self.backend,
                server_version=self._server_version,
                message=f"无法读取表清单：{type(exc).__name__}: {exc}",
            )

        details: dict[str, Any] = {
            "elapsed_ms": 0,
            "table_count": len(tables),
            "url": redacted_url(self.source.url),
        }
        if not tables:
            details["note"] = "库里没有用户表，跳过写探针，仅验证 SELECT"
            ok = self._check_select()
            details["elapsed_ms"] = int((time.time() - started) * 1000)
            return ProbeResult(
                ok=ok,
                backend=self.backend,
                server_version=self._server_version,
                message="空库：写探针跳过" if ok else "空库且 SELECT 失败",
                write_blocked=False,
                details=details,
            )

        table = tables[0]
        try:
            columns = [c["name"] for c in inspector.get_columns(table)]
        except Exception as exc:
            return ProbeResult(
                ok=False,
                backend=self.backend,
                server_version=self._server_version,
                message=f"无法读取 {table} 的列：{exc}",
            )
        col = columns[0]
        details.update({"probe_table": table, "probe_column": col})

        q_table = self._quote(table)
        q_col = self._quote(col)
        probe_sql = f"UPDATE {q_table} SET {q_col} = {q_col} WHERE 1=0"

        write_succeeded = False
        error_text = ""
        try:
            with self._engine.connect() as conn:
                trans = conn.begin()
                try:
                    conn.exec_driver_sql(probe_sql)
                    write_succeeded = True
                finally:
                    trans.rollback()  # 成功也绝不留下任何修改
        except Exception as exc:
            error_text = f"{type(exc).__name__}: {exc}"

        # 写被拒绝后，确认读仍然可用（排除"连不上所以写失败"的假阳性）
        select_ok = self._check_select()
        details["write_error"] = error_text[:500]
        details["select_ok"] = select_ok
        details["elapsed_ms"] = int((time.time() - started) * 1000)

        if write_succeeded:
            return ProbeResult(
                ok=False,
                backend=self.backend,
                server_version=self._server_version,
                message="只读探针失败：该账号仍可写入，拒绝接入（请换只读账号）",
                write_blocked=False,
                details=details,
            )
        if not select_ok:
            return ProbeResult(
                ok=False,
                backend=self.backend,
                server_version=self._server_version,
                message="写入被拒，但 SELECT 也失败，无法确认只读生效",
                write_blocked=True,
                details=details,
            )
        return ProbeResult(
            ok=True,
            backend=self.backend,
            server_version=self._server_version,
            message="只读探针通过：写被拒绝，读可用",
            write_blocked=True,
            details=details,
        )

    def _check_select(self) -> bool:
        try:
            with self._engine.connect() as conn:
                return conn.exec_driver_sql("SELECT 1").scalar() == 1
        except Exception:
            return False

    def _quote(self, name: str) -> str:
        return self._engine.dialect.identifier_preparer.quote(name)

    # ---------- 执行 ----------
    def execute(
        self,
        sql: str,
        *,
        allowlist: list[str] | None = None,
        rls: Any = None,
        max_rows: int | None = None,
        cost_check: bool = True,
    ) -> QueryResult:
        """校验 -> 注入治理 -> 执行 -> 截断。任何校验失败抛 UnsafeSql。"""
        started = time.time()
        allowlist = allowlist if allowlist is not None else self.source.schema_allowlist
        rls = rls if rls is not None else self.source.rls
        max_rows = int(max_rows or self.source.max_rows)

        check_sql(sql, self.dialect)
        check_allowlist(sql, allowlist, self.dialect)

        rewritten = sql
        if rls is not None:
            rules = rls if isinstance(rls, (list, tuple)) else [rls]
            for rule in rules:
                rewritten = inject_rls(rewritten, rule.column, rule.predicate_values, self.dialect)

        explained: int | None = None
        if cost_check:
            explained = self.explain_rows(rewritten)
            if explained is not None and explained > self.source.explain_row_cap:
                raise UnsafeSql(
                    f"EXPLAIN 预估扫描 {explained:,} 行，超过上限 {self.source.explain_row_cap:,}"
                )

        limited = wrap_row_limit(rewritten, max_rows, self.dialect)
        with self._engine.connect() as conn:
            result = conn.exec_driver_sql(limited)
            columns = [str(c) for c in result.keys()]
            fetched = result.fetchmany(max_rows + 1)
            result.close()

        truncated = len(fetched) > max_rows
        rows = fetched[:max_rows]
        df = pd.DataFrame(rows, columns=columns)
        return QueryResult(
            df=df,
            executed_sql=limited,
            elapsed_ms=int((time.time() - started) * 1000),
            truncated=truncated,
            explained_rows=explained,
        )

    def explain_rows(self, sql: str) -> int | None:
        """执行 EXPLAIN 并尽量解析出"预计扫描行数"；解析不了返回 None（不阻断）。"""
        stmt = explain_sql(sql, self.dialect)
        try:
            with self._engine.connect() as conn:
                result = conn.exec_driver_sql(stmt)
                rows = result.fetchall()
        except Exception:
            return None
        if not rows:
            return None
        try:
            if self.backend == "postgresql":
                payload = rows[0][0]
                if isinstance(payload, str):
                    payload = json.loads(payload)
                if isinstance(payload, list):
                    payload = payload[0]
                return _max_plan_rows(payload.get("Plan", {}))
            if self.backend == "mysql":
                payload = rows[0][0]
                if isinstance(payload, str):
                    payload = json.loads(payload)
                return _mysql_rows(payload)
        except Exception:
            return None
        return None  # SQLite 的 EXPLAIN QUERY PLAN 不给扫描行数

    # ---------- 生命周期 ----------
    def close(self) -> None:
        self._engine.dispose()

    def __enter__(self) -> "Connector":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _max_plan_rows(node: dict) -> int | None:
    """PG EXPLAIN JSON：取所有节点 Plan Rows 的最大值，近似最坏扫描量。"""
    if not isinstance(node, dict):
        return None
    values: list[int] = []
    cur = node.get("Plan Rows")
    if isinstance(cur, (int, float)):
        values.append(int(cur))
    for child in node.get("Plans", []) or []:
        sub = _max_plan_rows(child)
        if sub is not None:
            values.append(sub)
    return max(values) if values else None


def _mysql_rows(payload: dict) -> int | None:
    block = payload.get("query_block") or {}
    cost = (block.get("cost_info") or {}).get("query_cost")
    if cost is not None:
        try:
            return int(float(cost))
        except (TypeError, ValueError):
            pass
    total = 0
    found = False
    stack = [block]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            rows = cur.get("rows_examined_per_scan")
            if isinstance(rows, (int, float)):
                total += int(rows)
                found = True
            for value in cur.values():
                if isinstance(value, (dict, list)):
                    stack.append(value)
        elif isinstance(cur, list):
            stack.extend([x for x in cur if isinstance(x, (dict, list))])
    return total if found else None


if __name__ == "__main__":
    from .config import DataSource

    src = DataSource.from_inputs("sqlite:///olist.db", "巴西电商")
    with Connector(src) as c:
        print(c.probe().to_dict())
        out = c.execute("SELECT order_status, COUNT(*) AS n FROM order_metrics GROUP BY 1 ORDER BY 2 DESC", cost_check=False)
        print(out.df.head(), out.elapsed_ms, out.truncated)
