"""make_api_db 的回归测试：只搬两个语义层视图，原始表不得出现。

不依赖 olist.db——在临时目录造一个迷你库（raw 表 + 两个视图）。
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import make_api_db  # noqa: E402


def _make_source(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE orders (order_id TEXT, status TEXT, ts TEXT);
        CREATE TABLE items (order_id TEXT, price REAL);
        CREATE TABLE customers (customer_id TEXT, unique_id TEXT);
        INSERT INTO orders VALUES ('o1','delivered','2017-01-01'),('o2','canceled','2017-02-01');
        INSERT INTO items VALUES ('o1',10.0),('o2',5.0);
        INSERT INTO customers VALUES ('c1','u1');
        CREATE VIEW order_metrics AS SELECT order_id, status, ts FROM orders;
        CREATE VIEW order_item_metrics AS SELECT order_id, price FROM items;
        """
    )
    conn.commit()
    conn.close()


def test_build_only_exposes_semantic_layer(tmp: Path) -> None:
    src = tmp / "src.db"
    out = tmp / "out" / "api.db"
    _make_source(src)
    info = make_api_db.build(src, out)

    assert out.exists(), "契约库没生成"
    assert set(info["objects"]) == {"order_metrics", "order_item_metrics"}, info["objects"]
    assert info["copied"] == {"order_metrics": 2, "order_item_metrics": 2}, info["copied"]

    conn = sqlite3.connect(str(out))
    try:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "orders" not in names and "customers" not in names, names
        assert "order_metrics" in names and "order_item_metrics" in names, names
        assert conn.execute("SELECT COUNT(*) FROM order_metrics").fetchone()[0] == 2
    finally:
        conn.close()
    print("[OK] 契约库只含语义层两表，原始表未泄漏")


def test_rebuild_is_idempotent(tmp: Path) -> None:
    src = tmp / "src.db"
    out = tmp / "api.db"
    _make_source(src)
    make_api_db.build(src, out)
    info = make_api_db.build(src, out)          # 第二次应覆盖而不是报错
    assert info["copied"]["order_metrics"] == 2, info
    print("[OK] 重复构建覆盖成功")


def main() -> int:
    import tempfile

    n = 0
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        for fn in (test_build_only_exposes_semantic_layer, test_rebuild_is_idempotent):
            sub = base / fn.__name__
            sub.mkdir()
            fn(sub)
            n += 1
    print(f"\n全部通过（{n} 组）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
