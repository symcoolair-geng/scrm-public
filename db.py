# -*- coding: utf-8 -*-
"""数据库访问层: 所有模块都通过这里读写 SQLite"""
import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "scrm.db")


def get_conn():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    """按 schema.sql 建表 (幂等: 已存在的表不会重复创建)"""
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = get_conn()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        with open(os.path.join(BASE_DIR, "schema.sql"), encoding="utf-8") as f:
            conn.executescript(f.read())
        # 旧库升级: 补新增列 (新库建表时已包含)
        for table, col in (("order_items", "customer_part_no"),
                           ("purchase_orders", "notes"),
                           ("outsource_orders", "notes")):
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
        conn.commit()
    finally:
        conn.close()


def query(sql, params=()):
    """查询多行 -> 返回 dict 列表"""
    conn = get_conn()
    try:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def query_one(sql, params=()):
    """查询一行 -> 返回 dict 或 None"""
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql, params=()):
    """执行单条写语句, 返回 lastrowid"""
    conn = get_conn()
    try:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def transaction(fn):
    """在同一个事务里执行多步写操作: fn(conn) 里用 conn.execute, 全部成功才提交"""
    conn = get_conn()
    try:
        result = fn(conn)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def upsert_stock(table, id_col, item_id, delta):
    """库存增减 (自动创建库存行): table='product_stock' 或 'part_stock'"""
    assert table in ("product_stock", "part_stock")
    assert id_col in ("product_id", "part_id")
    conn = get_conn()
    try:
        row = conn.execute(
            f"SELECT quantity FROM {table} WHERE {id_col}=?", (item_id,)
        ).fetchone()
        if row:
            conn.execute(
                f"UPDATE {table} SET quantity = quantity + ? WHERE {id_col}=?",
                (delta, item_id),
            )
        else:
            conn.execute(
                f"INSERT INTO {table} ({id_col}, quantity) VALUES (?,?)", (item_id, delta)
            )
        conn.commit()
    finally:
        conn.close()
