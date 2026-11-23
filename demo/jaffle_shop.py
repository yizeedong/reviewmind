# -*- coding: utf-8 -*-
"""生成第二域演示库：jaffle_shop 风格的 SQLite 零售库（6 张表）。

    python demo/jaffle_shop.py            # 写到 demo/jaffle_shop.db
    python demo/jaffle_shop.py --out x.db

数据是确定性的（seed=42），表结构与官方 jaffle_shop 同构（customers / orders /
order_items / products / stores / supplies），但加上了区域、状态、承诺到货日等
真实业务字段，方便做第二域 15 题泛化验证。
"""
from __future__ import annotations

import argparse
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

SEED = 42
REGIONS = ["AMER", "EMEA", "APAC"]
CITIES = {
    "AMER": ["New York", "Chicago", "San Francisco", "Austin", "Toronto"],
    "EMEA": ["London", "Berlin", "Paris", "Amsterdam", "Madrid"],
    "APAC": ["Shanghai", "Tokyo", "Singapore", "Sydney", "Seoul"],
}
CATEGORIES = ["apparel", "accessories", "footwear", "outdoor", "home"]
STATUSES = ["completed", "shipped", "returned", "pending"]
FIRST = ["Ada", "Bo", "Chen", "Dana", "Eli", "Fay", "Gus", "Hana", "Iris", "Jun",
         "Kai", "Lena", "Milo", "Nora", "Omar", "Pia", "Quinn", "Rex", "Sara", "Tao"]
LAST = ["Li", "Wang", "Smith", "Garcia", "Kim", "Muller", "Rossi", "Sato", "Dubois", "Novak"]

DDL = """
CREATE TABLE customers (
    customer_id   TEXT PRIMARY KEY,
    first_name    TEXT NOT NULL,
    last_name     TEXT NOT NULL,
    email         TEXT,
    phone         TEXT,
    address       TEXT,
    city          TEXT NOT NULL,
    region        TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE TABLE stores (
    store_id      TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    city          TEXT NOT NULL,
    region        TEXT NOT NULL,
    size_sqm      REAL NOT NULL,
    opened_at     TEXT NOT NULL
);
CREATE TABLE products (
    product_id    TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    category      TEXT NOT NULL,
    price         REAL NOT NULL,
    cost          REAL NOT NULL,
    is_active     INTEGER NOT NULL
);
CREATE TABLE orders (
    order_id      TEXT PRIMARY KEY,
    customer_id   TEXT NOT NULL REFERENCES customers(customer_id),
    store_id      TEXT NOT NULL REFERENCES stores(store_id),
    order_date    TEXT NOT NULL,
    status        TEXT NOT NULL,
    subtotal      REAL NOT NULL,
    tax           REAL NOT NULL,
    shipping      REAL NOT NULL,
    total         REAL NOT NULL
);
CREATE TABLE order_items (
    order_item_id INTEGER PRIMARY KEY,
    order_id      TEXT NOT NULL REFERENCES orders(order_id),
    product_id    TEXT NOT NULL REFERENCES products(product_id),
    quantity      INTEGER NOT NULL,
    unit_price    REAL NOT NULL,
    discount      REAL NOT NULL
);
CREATE TABLE supplies (
    supply_id     INTEGER PRIMARY KEY,
    product_id    TEXT NOT NULL REFERENCES products(product_id),
    store_id      TEXT NOT NULL REFERENCES stores(store_id),
    supply_date   TEXT NOT NULL,
    expected_date TEXT NOT NULL,
    received_date TEXT,
    quantity      INTEGER NOT NULL,
    unit_cost     REAL NOT NULL
);
CREATE INDEX idx_orders_customer ON orders(customer_id);
CREATE INDEX idx_orders_date ON orders(order_date);
CREATE INDEX idx_items_order ON order_items(order_id);
CREATE INDEX idx_items_product ON order_items(product_id);
CREATE INDEX idx_supplies_store ON supplies(store_id);
"""


def _iso(d: date) -> str:
    return d.isoformat()


def build(db_path: str | Path, *, verbose: bool = True) -> Path:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    rng = random.Random(SEED)

    conn = sqlite3.connect(db_path)
    conn.executescript(DDL)

    stores = []
    for i in range(8):
        region = REGIONS[i % 3]
        city = CITIES[region][i % len(CITIES[region])]
        stores.append((
            f"S{i + 1:02d}", f"{city} Store", city, region,
            round(rng.uniform(120, 900), 1),
            _iso(date(2019, 1, 1) + timedelta(days=rng.randint(0, 1200))),
        ))
    conn.executemany("INSERT INTO stores VALUES (?,?,?,?,?,?)", stores)

    products = []
    for i in range(60):
        cat = CATEGORIES[i % len(CATEGORIES)]
        price = round(rng.uniform(8, 220), 2)
        products.append((
            f"P{i + 1:03d}", f"{cat.title()} Item {i + 1:02d}", cat,
            price, round(price * rng.uniform(0.35, 0.7), 2),
            1 if rng.random() > 0.12 else 0,
        ))
    conn.executemany("INSERT INTO products VALUES (?,?,?,?,?,?)", products)

    customers = []
    for i in range(2000):
        region = rng.choices(REGIONS, weights=[0.5, 0.3, 0.2])[0]
        city = rng.choice(CITIES[region])
        first, last = rng.choice(FIRST), rng.choice(LAST)
        customers.append((
            f"C{i + 1:05d}", first, last,
            f"{first.lower()}.{last.lower()}{i}@example.com",
            f"+1-555-{rng.randint(1000, 9999)}",
            f"{rng.randint(1, 999)} {rng.choice(['Main', 'Oak', 'Pine', 'Lake'])} St",
            city, region,
            _iso(date(2023, 1, 1) + timedelta(days=rng.randint(0, 700))),
        ))
    conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?,?,?,?)", customers)

    # 订单：2024-01-01 ~ 2025-12-31；越早的订单越可能已完成
    orders = []
    items = []
    item_id = 0
    order_no = 0
    start = date(2024, 1, 1)
    for day_offset in range(730):
        d = start + timedelta(days=day_offset)
        # 季节性：11-12 月旺，2 月淡
        weight = 1.0
        if d.month in (11, 12):
            weight = 1.8
        elif d.month == 2:
            weight = 0.6
        n_orders = max(1, int(rng.gauss(16 * weight, 3)))
        for _ in range(n_orders):
            order_no += 1
            customer = rng.choice(customers)
            store = rng.choice(stores)
            age_days = (date(2025, 12, 31) - d).days
            if age_days > 180:
                status = rng.choices(STATUSES, weights=[0.86, 0.06, 0.07, 0.01])[0]
            elif age_days > 30:
                status = rng.choices(STATUSES, weights=[0.55, 0.33, 0.09, 0.03])[0]
            else:
                status = rng.choices(STATUSES, weights=[0.2, 0.5, 0.05, 0.25])[0]
            order_id = f"O{order_no:06d}"
            n_items = rng.choices([1, 2, 3, 4], weights=[0.55, 0.28, 0.12, 0.05])[0]
            subtotal = 0.0
            for _ in range(n_items):
                item_id += 1
                product = rng.choice(products)
                qty = rng.choices([1, 2, 3], weights=[0.8, 0.16, 0.04])[0]
                discount = rng.choices([0, 0.05, 0.1, 0.15], weights=[0.6, 0.2, 0.15, 0.05])[0]
                unit = product[3]
                subtotal += qty * unit * (1 - discount)
                items.append((item_id, order_id, product[0], qty, unit, discount))
            subtotal = round(subtotal, 2)
            tax = round(subtotal * 0.08, 2)
            shipping = 0.0 if subtotal >= 75 else 4.99
            total = round(subtotal + tax + shipping, 2)
            orders.append((
                order_id, customer[0], store[0], _iso(d), status,
                subtotal, tax, shipping, total,
            ))

    conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?)", orders)
    conn.executemany("INSERT INTO order_items VALUES (?,?,?,?,?,?)", items)

    supplies = []
    for i in range(6000):
        product = rng.choice(products)
        store = rng.choice(stores)
        d = start + timedelta(days=rng.randint(0, 729))
        expected = d + timedelta(days=rng.randint(3, 14))
        # 约 18% 延迟到货；另有 3% 未到货
        roll = rng.random()
        if roll < 0.03:
            received = None
        elif roll < 0.21:
            received = expected + timedelta(days=rng.randint(1, 12))
        else:
            received = expected - timedelta(days=rng.randint(0, 2))
        supplies.append((
            i + 1, product[0], store[0], _iso(d), _iso(expected),
            _iso(received) if received else None,
            rng.randint(10, 400), round(product[4] * rng.uniform(0.9, 1.05), 2),
        ))
    conn.executemany("INSERT INTO supplies VALUES (?,?,?,?,?,?,?,?)", supplies)
    conn.commit()

    for table in ("customers", "orders", "order_items", "products", "stores", "supplies"):
        n = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if verbose:
            print(f"{table:14s} {n:>7d}")
    conn.close()
    return db_path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).with_name("jaffle_shop.db")))
    args = ap.parse_args()
    path = build(args.out)
    print(f"已生成：{path.resolve()}")
