# -*- coding: utf-8 -*-
"""C2 大表画像耗时 + C3 敏感列识别覆盖。

python scripts/c2c3_probe.py
"""
from __future__ import annotations

import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dbaccess.config import DataSource
from dbaccess.connector import Connector
from dbaccess.profile import ProfileOptions, profile_database
from dbaccess.profile import SENSITIVE_PATTERNS

TMP = Path("C:/Users/Administrator/AppData/Local/Temp/c2c3")
TMP.mkdir(parents=True, exist_ok=True)


def build_big(rows: int = 100_000) -> Path:
    db = TMP / "big.db"
    if db.exists():
        db.unlink()
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE big (id INTEGER PRIMARY KEY, customer_id TEXT, amount REAL, "
        "status TEXT, city TEXT, created_at TEXT, note TEXT, qty INTEGER, "
        "price REAL, tax REAL, flag INTEGER, payload TEXT)"
    )
    statuses = ["completed", "shipped", "returned", "pending"]
    cities = [f"city{i:02d}" for i in range(20)]
    batch = []
    for i in range(rows):
        batch.append((
            i, f"C{i % 5000:05d}", round((i % 997) * 1.37, 2),
            statuses[i % 4], cities[i % 20],
            f"2024-{(i % 12) + 1:02d}-{(i % 28) + 1:02d}T10:00:00",
            f"note {i % 1000}", i % 5, round((i % 200) * 0.5, 2),
            round((i % 50) * 0.1, 2), i % 2, "x" * 20,
        ))
        if len(batch) >= 5000:
            conn.executemany("INSERT INTO big VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", batch)
            batch.clear()
    if batch:
        conn.executemany("INSERT INTO big VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", batch)
    conn.commit()
    conn.close()
    return db


def timed_profile(db: Path, sample: int) -> tuple[float, dict]:
    src = DataSource.from_inputs(db, name="big", domain="压测大表")
    conn = Connector(src)
    t0 = time.time()
    card = profile_database(conn, ProfileOptions(sample=sample))
    dt = time.time() - t0
    conn.close()
    return dt, card


def c2() -> None:
    print("=" * 20, "C2 大表画像耗时（100,000 行 × 12 列）")
    db = build_big()
    for sample in (5000, 200000):
        dt, card = timed_profile(db, sample)
        table = card["tables"][0]
        print(f"sample={sample:>7,}  rows={table['sampled_rows']:>7,}  "
              f"sampled={table['sampled']}  {dt:.2f}s")
        for c in table["columns"]:
            if c.get("top_values"):
                print(f"  枚举列 {c['name']}: {len(c['top_values'])} 个值（上限 20）")


def c3() -> None:
    print("=" * 20, "C3 敏感列识别覆盖")
    db = TMP / "pii.db"
    if db.exists():
        db.unlink()
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE pii (id INTEGER PRIMARY KEY, email TEXT, phone TEXT, mobile TEXT, "
        "telephone TEXT, address TEXT, addr TEXT, ip_address TEXT, ssn TEXT, "
        "passport_no TEXT, bank_account TEXT, credit_card_no TEXT, postal_code TEXT, "
        "zip_code TEXT, latitude REAL, longitude REAL, full_name TEXT, real_name TEXT, "
        "contact TEXT, city TEXT, unit_price REAL, email_verified INTEGER, "
        "store_address TEXT, note TEXT)"
    )
    conn.execute(
        "INSERT INTO pii VALUES (1,'a@b.com','123','456','789','x','y','1.2.3.4','s',"
        "'p','b','c','1','2',1.0,2.0,'张三','李四','wx','上海',9.9,1,'z','n')"
    )
    conn.commit()
    conn.close()

    src = DataSource.from_inputs(db, name="pii", domain="敏感列测试")
    c = Connector(src)
    card = profile_database(c)
    c.close()
    table = card["tables"][0]
    flagged = [x["name"] for x in table["columns"] if x.get("sensitive")]
    clean = [x["name"] for x in table["columns"] if not x.get("sensitive")]
    print("自动识别为敏感：", ", ".join(flagged))
    print("未识别：", ", ".join(clean))
    print("正则条数：", len(SENSITIVE_PATTERNS))

    # 人工覆盖：加（sensitive）与减（sensitive_exclude）
    src2 = DataSource.from_inputs(db, name="pii", domain="敏感列测试",
                                  sensitive_columns="contact,note",
                                  sensitive_exclude="email_verified,store_address")
    c2 = Connector(src2)
    card2 = profile_database(c2, ProfileOptions(sensitive=src2.sensitive_columns))
    c2.close()
    t2 = card2["tables"][0]
    flagged2 = [x["name"] for x in t2["columns"] if x.get("sensitive")]
    print("显式 + contact,note / 豁免 email_verified,store_address 后：", ", ".join(flagged2))
    print("误判解除：", "能" if "email_verified" not in flagged2 and "store_address" not in flagged2 else "不能")
    print("新增：", "能" if "contact" in flagged2 and "note" in flagged2 else "不能")


if __name__ == "__main__":
    c2()
    c3()
