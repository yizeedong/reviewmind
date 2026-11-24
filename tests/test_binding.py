# -*- coding: utf-8 -*-
"""绑定集成测试：卡片 / glossary / datasource → Agent（不联网）。

验证 v4-L1 的承诺：换域只换三个 JSON，不改 .py。
    python tests/test_binding.py
    python -m unittest tests.test_binding -v

Agent 侧在子进程里跑：agent_core / agent_v3 在 import 时读环境变量，
同进程内改环境不可靠，子进程才是真实路径。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dbaccess.bind import card_meta, card_schema_text, load_card  # noqa: E402
from dbaccess.coldstart import cold_start, confirm, to_glossary  # noqa: E402
from dbaccess.config import DataSource  # noqa: E402
from dbaccess.connector import Connector  # noqa: E402
from dbaccess.profile import ProfileOptions, profile_database  # noqa: E402
from demo.jaffle_shop import build  # noqa: E402

PY = sys.executable

PROBE = r'''
import json, os, sys
sys.path.insert(0, os.environ["RM_ROOT"])
import agent_core as ac

out = {
    "src": ac.SCHEMA_SRC,
    "meta": ac.CARD_META,
    "schema": ac.SCHEMA_TEXT,
    "select": ac.run_sql("SELECT COUNT(*) AS n FROM customers")[0],
    "blocked": ac.run_sql("DELETE FROM customers")[0],
}
from agent_v3 import build_system_prompt
out["prompt"] = build_system_prompt("2024 年各月销售额是多少？")
print("<<<JSON>>>" + json.dumps(out, ensure_ascii=False))
'''


class BindingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.db = build(d / "jaffle.db", verbose=False)
        src = DataSource.from_inputs(
            cls.db,
            name="jaffle_shop",
            domain="jaffle_shop 零售订单：门店、商品、订单明细、补货",
            sensitive_columns="customers.email,customers.phone,customers.address",
        )
        connector = Connector(src)
        card = profile_database(
            connector,
            ProfileOptions(sample=1000, sensitive=src.sensitive_columns),
        )
        connector.close()

        cls.card = card
        cls.card_path = d / "schema_card.json"
        cls.card_path.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
        cls.ds_path = src.save(d / "datasource.json")

        candidates = confirm(cold_start(card), all_items=True)
        cls.glossary = to_glossary(candidates, name="jaffle")
        cls.glossary_path = d / "glossary.json"
        cls.glossary_path.write_text(
            json.dumps(cls.glossary, ensure_ascii=False), encoding="utf-8"
        )
        cls.d = d

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    # ---------- 工具 ----------
    def _probe(self, card_path: Path, currency: str = "美元 USD") -> dict:
        env = dict(os.environ)
        env.update({
            "RM_ROOT": str(ROOT),
            "REVIEWMIND_CARD": str(card_path),
            "REVIEWMIND_DATASOURCE": str(self.ds_path),
            "GLOSSARY": str(self.glossary_path),
            "REVIEWMIND_CURRENCY": currency,
            "PREFLIGHT": "1",
            "PYTHONIOENCODING": "utf-8",
        })
        proc = subprocess.run(
            [PY, "-c", PROBE], cwd=str(ROOT), env=env,
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        payload = proc.stdout.split("<<<JSON>>>", 1)[1].strip()
        return json.loads(payload.splitlines()[0])

    # ---------- 卡片本身 ----------
    def test_card_text_and_meta(self) -> None:
        card = load_card(self.card_path)
        text = card_schema_text(card)
        for table in ("customers", "stores", "products", "orders", "order_items", "supplies"):
            self.assertIn(table, text)
        meta = card_meta(card)
        self.assertEqual(meta["name"], "jaffle_shop")
        self.assertIn("零售订单", meta["domain"])
        self.assertEqual(meta["table_count"], 6)

    # ---------- 卡片 → Agent ----------
    def test_agent_binds_card(self) -> None:
        out = self._probe(self.card_path)
        self.assertEqual(out["src"], "card")               # 走的是卡片，不是硬编码 Olist
        self.assertEqual(out["meta"]["table_count"], 6)
        self.assertIn("customers", out["schema"])
        self.assertNotIn("order_metrics", out["schema"])   # 首域视图不该出现
        self.assertIn("2000", out["select"])               # 真查到了 jaffle 的 2000 个客户
        self.assertTrue(
            any(w in out["blocked"] for w in ("拒绝", "错误", "失败")), out["blocked"]
        )

    # ---------- 卡片 → 提示词 ----------
    def test_prompt_uses_card_meta(self) -> None:
        out = self._probe(self.card_path)
        prompt = out["prompt"]
        self.assertIn("jaffle_shop", prompt)
        self.assertIn("美元 USD", prompt)
        self.assertIn("customers", prompt)
        self.assertNotIn("巴西雷亚尔", prompt)
        self.assertNotIn("order_metrics", prompt)

    # ---------- 换卡片不改代码 ----------
    def test_second_card_no_code_change(self) -> None:
        card2 = json.loads(self.card_path.read_text(encoding="utf-8"))
        card2["source"]["domain"] = "另一个业务域：库存与发货"
        p2 = self.d / "schema_card_2.json"
        p2.write_text(json.dumps(card2, ensure_ascii=False), encoding="utf-8")

        first = self._probe(self.card_path, currency="美元 USD")
        second = self._probe(p2, currency="欧元 EUR")

        self.assertIn("另一个业务域", second["prompt"])
        self.assertNotIn("另一个业务域", first["prompt"])
        self.assertIn("欧元 EUR", second["prompt"])
        self.assertIn("美元 USD", first["prompt"])
        self.assertEqual(second["src"], "card")
        # 同一份代码、同一个库，只是卡片的域/货币变了
        self.assertEqual(first["select"], second["select"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
