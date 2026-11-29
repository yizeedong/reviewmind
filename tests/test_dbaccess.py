# -*- coding: utf-8 -*-
"""L1 接入层自测（不依赖网络，几秒跑完）。

    python tests/test_dbaccess.py
    python -m unittest tests.test_dbaccess -v
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dbaccess.coldstart import cold_start, confirm, to_glossary, to_pack_glossary  # noqa: E402
from dbaccess.config import DataSource, RlsRule, dialect_of, normalize_url  # noqa: E402
from dbaccess.connector import Connector  # noqa: E402
from dbaccess.guard import UnsafeSql, check_sql, inject_rls, wrap_row_limit  # noqa: E402
from dbaccess.profile import ProfileOptions, profile_database  # noqa: E402
from demo.jaffle_shop import build  # noqa: E402


class DbAccessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = build(Path(cls.tmp.name) / "jaffle.db", verbose=False)
        cls.source = DataSource.from_inputs(
            cls.db,
            domain="零售测试域",
            sensitive_columns="customers.email,customers.phone,customers.address",
        )
        cls.connector = Connector(cls.source)
        cls.probe = cls.connector.probe()
        cls.card = profile_database(
            cls.connector,
            ProfileOptions(sample=1000, sensitive=cls.source.sensitive_columns),
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.connector.close()
        cls.tmp.cleanup()

    # ---------- 连接与 URL ----------
    def test_url_normalization(self) -> None:
        self.assertEqual(dialect_of("postgres://u:p@localhost/db"), "postgres")
        self.assertEqual(dialect_of("mysql://u:p@localhost/db"), "mysql")
        self.assertEqual(dialect_of("sqlite:///x.db"), "sqlite")
        self.assertTrue(normalize_url("some.db").startswith("sqlite:///"))

    def test_probe_readonly(self) -> None:
        self.assertTrue(self.probe.ok, self.probe.message)
        self.assertTrue(self.probe.write_blocked)
        self.assertEqual(self.probe.details.get("table_count"), 6)
        # 绕过 Connector 直接写，也必须被连接级只读拦住
        with self.assertRaises(Exception):
            with self.connector.engine.connect() as conn:
                conn.exec_driver_sql("DELETE FROM customers")

    # ---------- 守卫 ----------
    def test_guard_blocks(self) -> None:
        bad = [
            "DROP TABLE orders",
            "UPDATE orders SET status='x'",
            "SELECT 1; DELETE FROM orders",
            "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x",
            "SELECT * INTO backup FROM orders",
            "PRAGMA query_only=OFF",
        ]
        for sql in bad:
            with self.assertRaises(UnsafeSql, msg=sql):
                check_sql(sql, "sqlite")
        with self.assertRaises(UnsafeSql):
            check_sql("SELECT /*!50000 1 */", "mysql")

    def test_guard_allows(self) -> None:
        for sql in [
            "SELECT * FROM orders",
            "WITH t AS (SELECT 1 AS a) SELECT a FROM t",
            "SELECT 'drop table x' AS s",
            "SELECT COUNT(*) FROM orders WHERE status = 'completed'",
        ]:
            check_sql(sql, "sqlite")

    def test_rls_injection(self) -> None:
        rewritten = inject_rls(
            "SELECT region, COUNT(*) AS n FROM customers GROUP BY region",
            "region", ["EMEA"], "sqlite",
        )
        direct = self.connector.execute(
            "SELECT COUNT(*) AS n FROM customers WHERE region='EMEA'", rls=None
        ).df.iloc[0, 0]
        guarded = self.connector.execute(
            "SELECT COUNT(*) AS n FROM customers",
            rls=RlsRule(column="region", values=["EMEA"]),
        ).df.iloc[0, 0]
        self.assertEqual(int(direct), int(guarded))
        self.assertIn("REGION", rewritten.upper())

    def test_row_limit(self) -> None:
        result = self.connector.execute("SELECT * FROM orders", max_rows=3)
        self.assertTrue(result.truncated)
        self.assertEqual(len(result.df), 3)
        self.assertIn("LIMIT", result.executed_sql.upper())

    def test_allowlist(self) -> None:
        with self.assertRaises(UnsafeSql):
            self.connector.execute("SELECT * FROM customers", allowlist=["orders"])

    # ---------- 敏感列 ----------
    def test_sensitive_exclude(self) -> None:
        """误判豁免：命中正则的列可以被显式排除，且已加清单仍然生效。"""
        import sqlite3

        db = Path(self.tmp.name) / "pii.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE pii (id INTEGER, email TEXT, email_verified INTEGER, contact TEXT)")
        con.execute("INSERT INTO pii VALUES (1, 'a@b.com', 1, 'wx123')")
        con.commit()
        con.close()

        src = DataSource.from_inputs(
            db, name="pii", domain="敏感列测试",
            sensitive_columns="contact", sensitive_exclude="email_verified",
        )
        connector = Connector(src)
        try:
            card = profile_database(connector)
        finally:
            connector.close()
        cols = {c["name"]: c for c in card["tables"][0]["columns"]}
        self.assertTrue(cols["email"].get("sensitive"))
        self.assertTrue(cols["contact"].get("sensitive"))       # 显式清单仍生效
        self.assertFalse(cols["email_verified"].get("sensitive"))  # 正则误判被解除
        self.assertIn("已隐藏 2 个敏感列", card["tables"][0]["text"])

    # ---------- 画像 ----------
    def test_profile_quality(self) -> None:
        self.assertEqual(self.card["stats"]["table_count"], 6)
        self.assertEqual(len(self.card["tables"]), 6)
        for table in self.card["tables"]:
            self.assertLessEqual(len(table["text"].splitlines()), 40, table["name"])
            self.assertTrue(table["text"].startswith("## "))
        customers = next(t for t in self.card["tables"] if t["name"] == "customers")
        self.assertNotIn("email", customers["text"])
        self.assertIn("已隐藏 3 个敏感列", customers["text"])
        self.assertNotIn("email", json.dumps(customers["sample_rows"]))
        # 时间与枚举应被识别
        self.assertTrue(any(t.get("time") for t in customers["columns"]))
        orders = next(t for t in self.card["tables"] if t["name"] == "orders")
        status = next(c for c in orders["columns"] if c["name"] == "status")
        self.assertIn("completed", [v["value"] for v in status["top_values"]])

    # ---------- 冷启动 ----------
    def test_coldstart_confirm_export(self) -> None:
        candidates = cold_start(
            self.card,
            history_sql=["SELECT * FROM orders WHERE status = 'completed'",
                         "SELECT COUNT(*) FROM orders WHERE status = 'completed'"],
        )
        self.assertGreater(candidates["summary"]["metrics"], 0)
        self.assertGreater(candidates["summary"]["calibers"], 0)
        self.assertTrue(any(c["source"] == "history_sql" for c in candidates["calibers"]))
        self.assertTrue(all(c["status"] == "candidate" for c in candidates["calibers"]))

        candidates = confirm(candidates, all_items=True)
        self.assertEqual(candidates["summary"]["confirmed"], candidates["summary"]["needs_human"])

        glossary = to_glossary(candidates, name="test")
        self.assertTrue(glossary)
        for entry in glossary:
            self.assertEqual(set(entry), {"id", "metric", "rule", "pitfall", "aliases", "source"})

        unconfirmed = to_glossary(cold_start(self.card), name="t2")
        self.assertEqual(unconfirmed, [])

        # pack v2 导出：evidence 独立成列表，不再把 JSON 塞进 pitfall
        packed = to_pack_glossary(candidates, name="test")
        self.assertTrue(packed)
        for entry in packed:
            self.assertEqual(
                set(entry),
                {"id", "metric", "rule", "pitfall", "aliases", "evidence",
                 "confidence", "version", "source"},
            )
            self.assertEqual(entry["version"], "2.0")
            self.assertIsInstance(entry["confidence"], float)
            self.assertGreaterEqual(entry["confidence"], 0.0)
            self.assertLessEqual(entry["confidence"], 1.0)
            self.assertFalse(entry["pitfall"].strip().startswith("{"))
            self.assertIsInstance(entry["evidence"], list)
            for ev in entry["evidence"]:
                self.assertIn(ev["kind"], {"column", "measure", "doc", "query", "note"})
                self.assertTrue(ev["ref"])
                self.assertNotIn("{'value'", ev["ref"])

        # 冷启动缺省给中档置信，而不是「未标」或高置信
        self.assertTrue(all(0.5 <= e["confidence"] <= 0.85 for e in packed))

    def test_card_roundtrip(self) -> None:
        payload = json.loads(json.dumps(self.card, ensure_ascii=False))
        self.assertEqual(payload["stats"], self.card["stats"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
