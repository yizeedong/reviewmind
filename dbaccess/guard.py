# -*- coding: utf-8 -*-
"""SQL 只读判定：用 sqlglot 解析 AST，fail-closed。

设计参考 QueryWeaver 的 `api/core/pipeline.py`（v3.4 横评里唯一把
"注释绕过 / 多语句 / CTE 写 / 可执行注释"四类都堵住的项目）：
- 只有解析成功、且根节点属于只读集合、且任意子树里没有写/DDL/权限节点，才算安全；
- 解析失败、空语句、多语句、MySQL 可执行注释、未知根节点，一律判不安全；
- 不用关键字正则兜底，避免把字符串里的 "drop" 误杀。
"""
from __future__ import annotations

import re

import sqlglot
from sqlglot import exp

# 根节点白名单：SELECT 及集合运算。EXPLAIN 由执行层内部生成，不经过这里。
_READONLY_ROOTS = frozenset({
    "Select", "Union", "Intersect", "Except", "Values", "Subquery", "Paren",
})

# 任意位置出现即判写的节点（含数据修改型 CTE、SELECT ... INTO、权限变更）。
_DESTRUCTIVE_NODES = frozenset({
    "Insert", "Update", "Delete", "Merge", "Drop", "Create", "Alter",
    "AlterTable", "TruncateTable", "Truncate", "Copy", "Grant", "Revoke",
    "Into", "Comment", "Command", "Transaction", "Commit", "Rollback",
    "Set", "Use", "Call", "Execute", "Prepare", "LoadData", "Export",
    "Analyze", "Attach", "Detach", "Pragma", "Vacuum", "Refresh",
})

# MySQL/MariaDB 可执行注释：服务端会执行 /*! ... */ 里的内容，sqlglot 当普通注释丢掉。
_EXEC_COMMENT = re.compile(r"/\*M?!")

_DIALECT_BY_NAME = {"sqlite": "sqlite", "postgres": "postgres", "mysql": "mysql"}


class UnsafeSql(ValueError):
    """SQL 未通过只读判定。"""


def _dialect(dialect: str | None) -> str | None:
    if not dialect:
        return None
    return _DIALECT_BY_NAME.get(dialect.strip().lower(), dialect.strip().lower())


def check_sql(sql: str, dialect: str | None = "sqlite") -> str:
    """校验并返回去掉首尾空白的 SQL；不安全时抛 UnsafeSql。

    返回的 SQL 已确认是单条只读语句，调用方可以放心执行（执行前仍受
    数据库只读账号/只读会话兜底）。
    """
    text = (sql or "").strip()
    if not text:
        raise UnsafeSql("SQL 为空")
    if _EXEC_COMMENT.search(text):
        raise UnsafeSql("检测到 MySQL 可执行注释 /*!...*/，fail-closed 拒绝")

    try:
        statements = [s for s in sqlglot.parse(text, read=_dialect(dialect)) if s is not None]
    except Exception as exc:  # 解析不了就不许执行
        raise UnsafeSql(f"SQL 解析失败（按不安全处理）：{type(exc).__name__}: {exc}") from exc

    if not statements:
        raise UnsafeSql("SQL 解析结果为空")
    if len(statements) > 1:
        raise UnsafeSql(f"只允许单条语句，检测到 {len(statements)} 条")

    stmt = statements[0]
    root = type(stmt).__name__
    if root not in _READONLY_ROOTS:
        raise UnsafeSql(f"只允许 SELECT / WITH 查询，检测到 {root.upper()}")

    for node in stmt.walk():
        node = node[0] if isinstance(node, tuple) else node
        name = type(node).__name__
        if name in _DESTRUCTIVE_NODES:
            raise UnsafeSql(f"语句包含写操作节点 {name.upper()}（含 CTE 内写 / SELECT INTO）")

    return text


def is_safe_sql(sql: str, dialect: str | None = "sqlite") -> tuple[bool, str]:
    """兼容旧接口的布尔版。"""
    try:
        check_sql(sql, dialect)
        return True, "OK"
    except UnsafeSql as exc:
        return False, str(exc)


def tables_in(sql: str, dialect: str | None = "sqlite") -> list[str]:
    """提取 SQL 引用的物理表名（排除 CTE 别名），小写、去重、保持出现顺序。"""
    stmt = sqlglot.parse_one(sql, read=_dialect(dialect))
    cte_names = {cte.alias_or_name.lower() for cte in stmt.find_all(exp.CTE) if cte.alias_or_name}
    seen: set[str] = set()
    out: list[str] = []
    for table in stmt.find_all(exp.Table):
        name = (table.name or "").lower()
        if not name or name in cte_names or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def check_allowlist(sql: str, allowlist: list[str] | set[str], dialect: str | None = "sqlite") -> None:
    """表白名单：查询里出现白名单之外的表就拒绝。空名单表示不限制。"""
    if not allowlist:
        return
    allowed = {t.lower() for t in allowlist}
    unknown = [t for t in tables_in(sql, dialect) if t not in allowed]
    if unknown:
        raise UnsafeSql(f"查询了白名单之外的表：{', '.join(unknown)}")


# ---------- 行级条件注入（演示用） ----------
def inject_rls(sql: str, column: str, values: list[str], dialect: str | None = "sqlite") -> str:
    """把 `column IN (...)` 拼进每条 SELECT 分支的最外层 WHERE。

    只处理单表 / 同列名的常规查询；UNION 会递归到每个分支；遇到无法安全
    改写的结构直接抛 UnsafeSql，宁可拒绝也不放行未过滤的数据。
    """
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", column or ""):
        raise UnsafeSql(f"RLS 列名不合法：{column!r}")
    if not values:
        raise UnsafeSql("RLS 没有可用的过滤值")

    tree = sqlglot.parse_one(check_sql(sql, dialect), read=_dialect(dialect))
    predicate = _rls_predicate(column, values)
    _apply_predicate(tree, predicate)
    return tree.sql(dialect=_dialect(dialect))


def _rls_predicate(column: str, values: list[str]) -> exp.Expression:
    col = exp.column(column)
    if len(values) == 1:
        return exp.EQ(this=col, expression=exp.Literal.string(str(values[0])))
    return exp.In(this=col, expressions=[exp.Literal.string(str(v)) for v in values])


def _apply_predicate(node: exp.Expression, predicate: exp.Expression) -> None:
    if isinstance(node, exp.Select):
        where = node.args.get("where")
        node.set("where", exp.Where(this=exp.and_(where.this, predicate) if where else predicate))
        return
    if isinstance(node, (exp.Union, exp.Intersect, exp.Except)):
        for key in ("this", "expression"):
            child = node.args.get(key)
            if child is None:
                raise UnsafeSql("集合运算缺少分支，无法注入行级条件")
            _apply_predicate(child, predicate)
        return
    if isinstance(node, (exp.Subquery, exp.Paren)):
        inner = node.this
        if isinstance(inner, exp.Expression):
            _apply_predicate(inner, predicate)
            return
    raise UnsafeSql(f"无法在 {type(node).__name__} 上注入行级条件，fail-closed")


def wrap_row_limit(sql: str, max_rows: int, dialect: str | None = "sqlite") -> str:
    """在查询外包一层 LIMIT，确保最多取 max_rows+1 行（多取一行用于判断截断）。"""
    inner = check_sql(sql, dialect)
    return f"SELECT * FROM ({inner}) AS rm_limited LIMIT {int(max_rows) + 1}"


def explain_sql(sql: str, dialect: str) -> str:
    """按方言生成 EXPLAIN 语句。"""
    d = _dialect(dialect)
    if d == "sqlite":
        return "EXPLAIN QUERY PLAN " + sql
    if d == "postgres":
        return "EXPLAIN (FORMAT JSON) " + sql
    if d == "mysql":
        return "EXPLAIN FORMAT=JSON " + sql
    return "EXPLAIN " + sql


if __name__ == "__main__":
    cases = [
        "SELECT * FROM orders",
        "WITH t AS (SELECT 1) SELECT * FROM t",
        "SELECT * FROM orders -- ; DROP TABLE orders",
        "SELECT 1; DROP TABLE orders",
        "WITH t AS (DELETE FROM orders RETURNING *) SELECT * FROM t",
        "SELECT * FROM orders /*!50000 ; DROP TABLE orders */",
        "SELECT * INTO backup FROM orders",
        "SELECT 'drop table x' AS note FROM orders",
    ]
    for c in cases:
        ok, why = is_safe_sql(c, "mysql")
        print(("ALLOW " if ok else "BLOCK "), c, "|", why)
