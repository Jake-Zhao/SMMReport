import os
import sqlite3

# SQLite 主数据源。默认放在当前工作目录的 data/ 下，
# 可通过环境变量 SMM_DB_PATH 覆盖（skill 打包版按输出目录定位）。
DB_PATH = os.environ.get(
    'SMM_DB_PATH', os.path.join('data', 'metal_prices.db'))

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS metal_prices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    crawl_time TEXT NOT NULL,
    price_date TEXT NOT NULL,
    metal_name TEXT NOT NULL,
    price TEXT,
    price_range TEXT,
    change TEXT,
    unit TEXT,
    source TEXT,
    UNIQUE(price_date, metal_name, price, price_range, change, unit, source)
);
"""

CREATE_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_price_date ON metal_prices(price_date);",
    "CREATE INDEX IF NOT EXISTS idx_metal_name ON metal_prices(metal_name);",
    "CREATE INDEX IF NOT EXISTS idx_crawl_time ON metal_prices(crawl_time);",
]

# ---------------------------------------------------------------------------
# 新能源（锂电材料）价格表
# 与 metal_prices 分表存储：新能源品种需要「分类 / 规格 / 品种ID」维度，
# 且单位多样（元/吨、元/Wh、美元/吨、元/千克、% 等），不适合塞进原有结构。
# ---------------------------------------------------------------------------
CREATE_NE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS newenergy_prices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    crawl_time TEXT NOT NULL,
    price_date TEXT NOT NULL,
    category TEXT,
    product_id TEXT,
    product_name TEXT NOT NULL,
    spec TEXT,
    price TEXT,
    low_price TEXT,
    high_price TEXT,
    change TEXT,
    change_rate TEXT,
    unit TEXT,
    source TEXT,
    UNIQUE(price_date, product_id, product_name, spec)
);
"""

CREATE_NE_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_ne_date ON newenergy_prices(price_date);",
    "CREATE INDEX IF NOT EXISTS idx_ne_name ON newenergy_prices(product_name);",
    "CREATE INDEX IF NOT EXISTS idx_ne_cat ON newenergy_prices(category);",
    "CREATE INDEX IF NOT EXISTS idx_ne_pid ON newenergy_prices(product_id);",
    "CREATE INDEX IF NOT EXISTS idx_ne_crawl ON newenergy_prices(crawl_time);",
]

def get_connection():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """创建数据库和表及索引，不存在则创建；必要时迁移新能源表结构"""
    conn = get_connection()
    try:
        conn.execute(CREATE_TABLE_SQL)
        for sql in CREATE_INDEXES:
            conn.execute(sql)
        # 迁移：旧版新能源表的唯一约束包含价格字段，同一天同品种会存多条。
        # 新版改为 (price_date, product_id, product_name, spec) 唯一，
        # 保证同一天同一品种只有一条记录（后写覆盖）。
        cur = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' "
            "AND name='newenergy_prices'")
        existing = cur.fetchone()
        if existing and 'price, low_price' in (existing[0] or ''):
            conn.execute("DROP TABLE newenergy_prices")
        conn.execute(CREATE_NE_TABLE_SQL)
        for sql in CREATE_NE_INDEXES:
            conn.execute(sql)
        conn.commit()
    finally:
        conn.close()

def insert_prices(data_list, source="SMM"):
    """
    批量插入，基于 (price_date, metal_name, price, price_range, change, unit, source) 去重
    同一次抓取的完全相同记录不重复插入；同一天不同价格视为新记录允许插入
    返回 (inserted, skipped)
    """
    if not data_list:
        return 0, 0
    init_db()
    conn = get_connection()
    inserted = 0
    skipped = 0
    try:
        for row in data_list:
            price_date = row.get("日期", row.get("price_date", "N/A"))
            metal_name = row.get("品种", row.get("metal_name", "N/A"))
            price = row.get("均价", row.get("price", "N/A"))
            price_range = row.get("价格范围", row.get("price_range", "N/A"))
            change = row.get("涨跌", row.get("change", "N/A"))
            unit = row.get("单位", row.get("unit", "N/A"))
            crawl_time = row.get("抓取时间", row.get("crawl_time", ""))
            cur = conn.execute(
                "INSERT OR IGNORE INTO metal_prices (crawl_time, price_date, metal_name, price, price_range, change, unit, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (crawl_time, price_date, metal_name, price, price_range, change, unit, source),
            )
            if cur.rowcount == 1:
                inserted += 1
            else:
                skipped += 1
        conn.commit()
    finally:
        conn.close()
    return inserted, skipped

def get_all_prices(order_by="price_date, id"):
    """查询全部历史，按日期和插入顺序排序，返回 list[dict] 映射为 CSV 字段"""
    init_db()
    conn = get_connection()
    try:
        cur = conn.execute(f"SELECT crawl_time, price_date, metal_name, price, price_range, change, unit, source FROM metal_prices ORDER BY {order_by}")
        rows = cur.fetchall()
        result = []
        for r in rows:
            result.append({
                "日期": r["price_date"],
                "品种": r["metal_name"],
                "均价": r["price"],
                "价格范围": r["price_range"],
                "涨跌": r["change"],
                "单位": r["unit"],
                "抓取时间": r["crawl_time"],
                "source": r["source"],
            })
        return result
    finally:
        conn.close()

def get_table_info():
    conn = get_connection()
    try:
        cur = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='metal_prices'")
        table_sql = cur.fetchone()
        cur2 = conn.execute("SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name='metal_prices'")
        indexes = cur2.fetchall()
        cur3 = conn.execute("SELECT COUNT(*) as cnt FROM metal_prices")
        cnt = cur3.fetchone()["cnt"]
        return table_sql, indexes, cnt
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 新能源（锂电材料）价格表读写
# ---------------------------------------------------------------------------

def insert_newenergy_prices(data_list, source="SMM-NE"):
    """
    批量插入新能源价格，基于 (price_date, product_id, product_name, spec) 去重。

    同一品种同一天只保留一条记录：使用 INSERT OR REPLACE，
    后写入的数据（更新的快照）覆盖先写入的历史回填值。
    返回 (inserted, skipped)
    """
    if not data_list:
        return 0, 0
    init_db()
    conn = get_connection()
    inserted = 0
    skipped = 0
    try:
        for row in data_list:
            price_date = row.get("日期", "N/A")
            product_name = row.get("品种名", "N/A")
            spec = row.get("规格", "")
            price = row.get("均价", "N/A")
            low_price = row.get("最低价", "N/A")
            high_price = row.get("最高价", "N/A")
            change = row.get("涨跌", "N/A")
            change_rate = row.get("涨跌幅", "N/A")
            unit = row.get("单位", "N/A")
            category = row.get("分类", "")
            product_id = row.get("品种ID", "")
            crawl_time = row.get("抓取时间", "")
            cur = conn.execute(
                "INSERT OR REPLACE INTO newenergy_prices "
                "(crawl_time, price_date, category, product_id, product_name, spec, "
                " price, low_price, high_price, change, change_rate, unit, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (crawl_time, price_date, category, product_id, product_name, spec,
                 price, low_price, high_price, change, change_rate, unit, source),
            )
            if cur.rowcount == 1:
                inserted += 1
            else:
                skipped += 1
        conn.commit()
    finally:
        conn.close()
    return inserted, skipped


def get_all_newenergy_prices(order_by="price_date, id"):
    """查询全部新能源历史价格，返回 list[dict]"""
    init_db()
    conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT crawl_time, price_date, category, product_id, product_name, spec, "
            "price, low_price, high_price, change, change_rate, unit, source "
            f"FROM newenergy_prices ORDER BY {order_by}")
        rows = cur.fetchall()
        result = []
        for r in rows:
            result.append({
                "日期": r["price_date"],
                "分类": r["category"],
                "品种名": r["product_name"],
                "规格": r["spec"],
                "均价": r["price"],
                "最低价": r["low_price"],
                "最高价": r["high_price"],
                "涨跌": r["change"],
                "涨跌幅": r["change_rate"],
                "单位": r["unit"],
                "品种ID": r["product_id"],
                "抓取时间": r["crawl_time"],
                "source": r["source"],
            })
        return result
    finally:
        conn.close()


def get_newenergy_table_info():
    """返回新能源表的行数与分类统计"""
    init_db()
    conn = get_connection()
    try:
        cur = conn.execute("SELECT COUNT(*) AS cnt FROM newenergy_prices")
        cnt = cur.fetchone()["cnt"]
        cur2 = conn.execute(
            "SELECT category, COUNT(*) AS cnt FROM newenergy_prices "
            "GROUP BY category ORDER BY cnt DESC")
        cats = [(r["category"], r["cnt"]) for r in cur2.fetchall()]
        return cnt, cats
    finally:
        conn.close()
