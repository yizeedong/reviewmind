# -*- coding: utf-8 -*-
"""数据源配置：v4 只要求 3 项人工输入。

1. 连接串（含账号、库名；密码建议走环境变量 `${PG_PASSWORD}`）
2. 业务域一句话（给提示词定语境，可空）
3. 敏感列清单（可空；为空时按列名规则自动识别）

其余全部由画像与治理层自动补齐。配置落盘为 `datasource.json`，
不含明文口令的版本通过 `to_public_dict()` 导出。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy.engine import make_url

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

_BACKEND_TO_DIALECT = {
    "sqlite": "sqlite",
    "postgresql": "postgres",
    "postgres": "postgres",
    "mysql": "mysql",
    "mariadb": "mysql",
}


def expand_env(text: str) -> str:
    """把 ${VAR} 展开成环境变量；缺失时保留原样，方便报错定位。"""
    if not text:
        return text

    def _sub(m: re.Match) -> str:
        return os.environ.get(m.group(1), m.group(0))

    return _ENV_RE.sub(_sub, text)


def normalize_url(url: str | Path) -> str:
    """把常见写法统一成 SQLAlchemy URL。

    - 裸路径 / 相对路径 -> sqlite:///绝对路径
    - postgres:// -> postgresql+psycopg2://
    - mysql://    -> mysql+pymysql://
    - ${ENV}      -> 环境变量值
    """
    url = expand_env(str(url or "").strip())
    if not url:
        raise ValueError("连接串为空")

    if "://" not in url:
        p = Path(url).expanduser().resolve()
        return "sqlite:///" + p.as_posix()

    if url.startswith("postgres://"):
        url = "postgresql+psycopg2://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg2://" + url[len("postgresql://"):]
    elif url.startswith("mysql://"):
        url = "mysql+pymysql://" + url[len("mysql://"):]
    elif url.startswith("sqlite://") and not url.startswith("sqlite:///"):
        # sqlite://relative.db 这种写法容易踩坑，统一按绝对路径处理
        rel = url[len("sqlite://"):]
        if rel and rel != ":memory:":
            p = Path(rel).expanduser().resolve()
            return "sqlite:///" + p.as_posix()
    return url


def dialect_of(url: str) -> str:
    """返回 sqlglot 认识的方言名：sqlite / postgres / mysql。"""
    backend = make_url(normalize_url(url)).get_backend_name()
    if backend not in _BACKEND_TO_DIALECT:
        raise ValueError(f"暂不支持的数据库类型：{backend}（支持 SQLite / PostgreSQL / MySQL）")
    return _BACKEND_TO_DIALECT[backend]


def backend_of(url: str) -> str:
    return make_url(normalize_url(url)).get_backend_name()


def redacted_url(url: str) -> str:
    """去掉密码，用于日志 / 卡片 / 汇报。"""
    try:
        u = make_url(normalize_url(url))
    except Exception:
        return "<无法解析的连接串>"
    if u.password:
        u = u.set(password="***")
    return u.render_as_string(hide_password=False)


def _default_name(url: str) -> str:
    u = make_url(normalize_url(url))
    if u.get_backend_name() == "sqlite":
        database = u.database or "sqlite"
        if database == ":memory:":
            return "memory"
        return Path(database).stem
    return f"{u.get_backend_name()}_{u.database or 'db'}"


@dataclass
class RlsRule:
    """演示用行级条件：把 `column = value` 拼进每条 SQL 的最外层 WHERE。"""

    column: str
    value: str | None = None
    values: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.column or ""):
            raise ValueError(f"RLS 列名不合法：{self.column!r}")
        if not self.value and not self.values:
            raise ValueError("RLS 规则至少要给 value 或 values")
        if self.value and self.values:
            raise ValueError("RLS 规则 value 与 values 只能二选一")

    @property
    def predicate_values(self) -> list[str]:
        return [self.value] if self.value else list(self.values)


@dataclass
class DataSource:
    url: str
    domain: str = ""
    name: str = ""
    sensitive_columns: list[str] = field(default_factory=list)
    # 误判豁免：列名命中正则但业务上不敏感（如 email_verified），显式排除
    sensitive_exclude: list[str] = field(default_factory=list)
    schema_allowlist: list[str] = field(default_factory=list)
    rls: RlsRule | list[RlsRule] | None = None
    max_rows: int = 10_000
    timeout_s: int = 30
    profile_sample: int = 5_000
    profile_row_cap: int = 200_000
    # 超过这个行数就走「前 N 行」采样，避免 ORDER BY RANDOM() 把大表拖死
    random_sample_max_rows: int = 200_000
    explain_row_cap: int = 5_000_000

    def __post_init__(self) -> None:
        self.url = normalize_url(self.url)
        self.name = self.name or _default_name(self.url)
        if self.rls is not None and isinstance(self.rls, dict):
            self.rls = RlsRule(**self.rls)
        elif isinstance(self.rls, (list, tuple)):
            self.rls = [RlsRule(**r) if isinstance(r, dict) else r for r in self.rls]
        self.sensitive_columns = _dedupe([c.strip() for c in (self.sensitive_columns or []) if c.strip()])
        self.sensitive_exclude = _dedupe([c.strip() for c in (self.sensitive_exclude or []) if c.strip()])
        self.schema_allowlist = _dedupe([c.strip() for c in (self.schema_allowlist or []) if c.strip()])
        if self.max_rows < 1:
            raise ValueError("max_rows 必须 >= 1")
        if self.timeout_s < 1:
            raise ValueError("timeout_s 必须 >= 1")

    @classmethod
    def from_inputs(
        cls,
        url: str,
        domain: str = "",
        sensitive_columns: str | list[str] | None = None,
        sensitive_exclude: str | list[str] | None = None,
        **kwargs,
    ) -> "DataSource":
        if isinstance(sensitive_columns, str):
            sensitive_columns = re.split(r"[,，;\s]+", sensitive_columns)
        if isinstance(sensitive_exclude, str):
            sensitive_exclude = re.split(r"[,，;\s]+", sensitive_exclude)
        return cls(url=url, domain=domain, sensitive_columns=list(sensitive_columns or []),
                   sensitive_exclude=list(sensitive_exclude or []), **kwargs)

    # ---------- 序列化 ----------
    def to_dict(self) -> dict:
        d = asdict(self)
        if isinstance(self.rls, list):
            d["rls"] = [asdict(r) for r in self.rls]
        elif self.rls is not None:
            d["rls"] = asdict(self.rls)
        return d

    def to_public_dict(self) -> dict:
        d = self.to_dict()
        d["url"] = redacted_url(self.url)
        return d

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: str | Path) -> "DataSource":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        rls = data.get("rls")
        if isinstance(rls, dict):
            data["rls"] = RlsRule(**rls)
        return cls(**data)


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        low = item.lower()
        if low not in seen:
            seen.add(low)
            out.append(item)
    return out


if __name__ == "__main__":  # 小自测
    print(normalize_url("olist.db"))
    print(redacted_url("postgresql://u:p@localhost:5432/db"))
    print(dialect_of("postgres://u:p@localhost/db"))
    ds = DataSource.from_inputs("sqlite:///olist.db", "电商", "phone,email")
    print(json.dumps(ds.to_public_dict(), ensure_ascii=False, indent=2))
