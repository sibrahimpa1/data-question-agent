"""A synthetic sales warehouse for Harbor Supply Co. (a made-up B2B tools distributor).

Two stories are planted for the agent to find:
- In October 2026 the South region ran deep discounts on Tools, so its gross margin fell.
- In September 2026 a batch of the 18V cordless drill came back at a much higher rate.
Generation is deterministic, so every number in the demo, tests and evals is stable.
"""
import datetime as dt
import os
import random
import sqlite3
import tempfile
from pathlib import Path

DEMO_DB = Path(__file__).resolve().parent.parent / "data" / "harbor.db"
DB = Path(os.environ["WAREHOUSE_PATH"]) if os.environ.get("WAREHOUSE_PATH") else DEMO_DB   # your own read-only copy

REGIONS = ["North", "South", "East", "West"]
SEGMENTS = ["Contractor", "Facility", "Reseller"]
CHANNELS = ["Web", "Sales rep", "Phone"]
PRODUCTS = [  # name, category, price, cost
    ("Cordless Drill 18V", "Tools", 129.0, 74.0), ("Impact Driver 20V", "Tools", 149.0, 88.0), ("Circular Saw 7in", "Tools", 119.0, 70.0),
    ("Hammer Drill Pro", "Tools", 189.0, 112.0), ("Safety Glasses (12)", "Safety", 24.0, 9.5), ("Hard Hat Class E", "Safety", 32.0, 13.0),
    ("Hi-Vis Vest (10)", "Safety", 45.0, 19.0), ("Wood Screws 5kg", "Fasteners", 38.0, 17.0), ("Anchor Bolts (50)", "Fasteners", 29.0, 12.5),
    ("Cable Ties (1000)", "Electrical", 18.0, 6.0), ("Junction Box IP65", "Electrical", 16.0, 6.5), ("LED Work Light", "Electrical", 59.0, 31.0),
]
REASONS = ["Damaged in transit", "Wrong item", "Not needed", "Defective"]

SCHEMA = """
CREATE TABLE regions (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE customers (id INTEGER PRIMARY KEY, company TEXT NOT NULL, email TEXT, phone TEXT, region_id INTEGER, segment TEXT, created_at TEXT);
CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT, category TEXT, list_price REAL, unit_cost REAL);
CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, order_date TEXT, channel TEXT, status TEXT);
CREATE TABLE order_items (order_id INTEGER, product_id INTEGER, qty INTEGER, unit_price REAL, discount REAL);
CREATE TABLE returns (order_id INTEGER, product_id INTEGER, qty INTEGER, return_date TEXT, reason TEXT);
CREATE TABLE marketing_spend (month TEXT, channel TEXT, amount REAL);
CREATE TABLE employees (id INTEGER PRIMARY KEY, name TEXT, role TEXT, region_id INTEGER, salary REAL);
"""

WORDS_A = ["North", "Blue", "Iron", "Cedar", "Summit", "River", "Granite", "Oak", "Harbor", "Pine", "Bright", "Stone", "Atlas", "Prime", "Union"]
WORDS_B = ["Builders", "Electric", "Facilities", "Contracting", "Supply", "Mechanical", "Construction", "Maintenance", "Works", "Services"]


def _beside(path):
    """An empty file next to `path`. The caller fills it and renames it into place, so nobody ever reads half a warehouse."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".")
    os.close(fd)
    os.chmod(tmp, 0o644)
    return tmp


def build(path=DEMO_DB):
    path = Path(path)
    tmp = _beside(path)
    rnd = random.Random(7)
    con = sqlite3.connect(tmp)
    con.executescript(SCHEMA)
    con.executemany("INSERT INTO regions VALUES (?,?)", [(i + 1, r) for i, r in enumerate(REGIONS)])
    custs = []
    for i in range(1, 241):
        name = f"{rnd.choice(WORDS_A)} {rnd.choice(WORDS_B)} {i:03d}"
        slug = name.lower().replace(" ", "")
        custs.append((i, name, f"buyer@{slug}.example", f"+1-555-{rnd.randint(1000, 9999)}", rnd.randint(1, 4), rnd.choice(SEGMENTS),
                      (dt.date(2024, 6, 1) + dt.timedelta(days=rnd.randint(0, 800))).isoformat()))
    con.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?,?)", custs)
    con.executemany("INSERT INTO products VALUES (?,?,?,?,?)", [(i + 1, *p) for i, p in enumerate(PRODUCTS)])
    con.executemany("INSERT INTO employees VALUES (?,?,?,?,?)", [(i + 1, f"Rep {i + 1}", "Sales rep", (i % 4) + 1, 52000 + rnd.randint(0, 30000)) for i in range(12)])
    cust_region = {c[0]: c[4] for c in custs}
    day, end, oid = dt.date(2025, 1, 1), dt.date(2026, 10, 31), 0
    orders, items, rets = [], [], []
    while day <= end:
        season = 1.0 + 0.25 * (day.month in (3, 4, 5, 9, 10)) - 0.2 * (day.weekday() >= 5) + 0.12 * (day.year - 2025)
        for _ in range(int(rnd.gauss(14 * season, 3))):
            oid += 1
            cid = rnd.randint(1, 240)
            status = "cancelled" if rnd.random() < 0.04 else "completed"
            orders.append((oid, cid, day.isoformat(), rnd.choices(CHANNELS, [5, 3, 2])[0], status))
            for pid in rnd.sample(range(1, 13), rnd.choice([1, 1, 2, 2, 3])):
                qty = rnd.randint(1, 6)
                disc = rnd.choice([0, 0, 0, 0.05, 0.05, 0.1])
                if cust_region[cid] == 2 and PRODUCTS[pid - 1][1] == "Tools" and day.year == 2026 and day.month == 10:
                    disc = rnd.choice([0.25, 0.3, 0.3])  # planted: South's October tools promotion
                price = PRODUCTS[pid - 1][2]
                items.append((oid, pid, qty, price, disc))
                p_ret = 0.025
                if pid == 1 and day.year == 2026 and day.month == 9:
                    p_ret = 0.32  # planted: bad drill batch
                if status == "completed" and rnd.random() < p_ret:
                    reason = "Defective" if p_ret > 0.1 and rnd.random() < 0.8 else rnd.choice(REASONS)
                    rets.append((oid, pid, rnd.randint(1, qty), (day + dt.timedelta(days=rnd.randint(3, 20))).isoformat(), reason))
        day += dt.timedelta(days=1)
    con.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", orders)
    con.executemany("INSERT INTO order_items VALUES (?,?,?,?,?)", items)
    con.executemany("INSERT INTO returns VALUES (?,?,?,?,?)", rets)
    spend = []
    m = dt.date(2025, 1, 1)
    while m <= end:
        for ch, base in (("Search", 9000), ("Social", 4500), ("Trade shows", 3000)):
            spend.append((m.strftime("%Y-%m"), ch, round(base * (1 + 0.15 * (m.month in (3, 9))) * rnd.uniform(0.9, 1.1), 2)))
        m = (m.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    con.executemany("INSERT INTO marketing_spend VALUES (?,?,?)", spend)
    con.commit()
    con.close()
    os.replace(tmp, path)
    return path


# Loads from upstream (dbt, Fivetran, the ERP export). Each one is applied to a copy of the warehouse, so
# the demo and tests can show numbers moving after a load without touching the base file.
LOADS = {
    "L-0861": "The ERP pushes late cancellations for October Web orders (chargebacks) and two new columns upstream "
                   "added: customers.tax_id and orders.coupon_code.",
    "L-0862": "A routine refresh; no rows change.",
    "L-0863": "The ERP starts marking orders that shipped in parts as 'partial'. Until then they were 'completed'.",
}


def apply_load(src, dst, load_id):
    import shutil
    if load_id not in LOADS:
        raise KeyError(load_id)
    dst = Path(dst)
    tmp = _beside(dst)
    shutil.copyfile(src, tmp)
    con = sqlite3.connect(tmp)
    cols = {c[1] for c in con.execute("PRAGMA table_info(orders)")}
    if load_id == "L-0861" and "coupon_code" not in cols:
        con.execute("ALTER TABLE customers ADD COLUMN tax_id TEXT")
        con.execute("ALTER TABLE orders ADD COLUMN coupon_code TEXT")
        con.execute("UPDATE customers SET tax_id = printf('US-%09d', id * 7919 % 1000000000)")
        con.execute("UPDATE orders SET coupon_code = 'FALL' || (id % 3 + 1) * 5 WHERE order_date >= '2026-10-01' AND id % 4 = 0")
        late = [r[0] for r in con.execute("""SELECT id FROM orders WHERE channel='Web' AND status='completed'
            AND order_date BETWEEN '2026-10-20' AND '2026-10-31' ORDER BY id LIMIT 14""")]
        con.executemany("UPDATE orders SET status='cancelled' WHERE id=?", [(i,) for i in late])
    if load_id == "L-0863":
        con.execute("UPDATE orders SET status='partial' WHERE status='completed' AND order_date >= '2026-08-01' AND id % 9 = 0")
    con.commit()
    con.close()
    os.replace(tmp, dst)
    return dst


if __name__ == "__main__":
    print(build())
