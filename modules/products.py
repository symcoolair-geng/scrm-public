# -*- coding: utf-8 -*-
"""模块: 成品管理 (成品档案 + 成品库存 + 客户件号对照)

件号规则 ★:
    同一物料各客户件号不同, 以客户A公司件号为主件号(权重最高)登记在 products.sku;
    其他客户件号登记在 customer_part_numbers 对照表, 下订单时自动带出。
"""
import db
from util import find_item_by_name, fq, num


def _list(form, query):
    rows = db.query(
        """SELECT p.*, COALESCE(s.quantity, 0) AS stock
           FROM products p
           LEFT JOIN product_stock s ON s.product_id = p.id
           ORDER BY p.id"""
    )
    for r in rows:
        r["stock_f"] = fq(r["stock"])
        r["alias_count"] = db.query(
            "SELECT COUNT(*) AS c FROM customer_part_numbers WHERE product_id = ?", (r["id"],)
        )[0]["c"]
    return ("products.html", {"rows": rows}, "成品与库存", "inventory")


def _add(form, query):
    name = form.get("name", "").strip()
    if not name:
        raise ValueError("成品名称不能为空")
    existing, _ = find_item_by_name("products", name)
    if existing:
        raise ValueError(
            f"名称『{name}』与已有成品『{existing['name']}』（件号 {existing['sku']}）是同一物料（仅文字顺序不同）。"
            f"系统已自动纠正，请使用件号 {existing['sku']}，不要重复建档。"
        )
    n = db.query("SELECT COALESCE(MAX(id), 0) + 1 AS n FROM products")[0]["n"]
    sku = form.get("sku", "").strip() or f"CP-{n:03d}"
    unit = form.get("unit", "").strip() or "件"
    price = num(form.get("price"))
    initial = num(form.get("initial_stock")) or 0
    pid = db.execute(
        """INSERT INTO products (sku, name, spec, unit, default_price, safety_stock, notes)
           VALUES (?,?,?,?,?,0,?)""",
        (sku, name, form.get("spec", ""), unit, price, form.get("notes", "")),
    )
    if initial > 0:
        db.upsert_stock("product_stock", "product_id", pid, initial)
        db.execute(
            "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES ('product',?,?,'期初入库',?)",
            (pid, initial, sku),
        )
    return ("redirect", "/products")


def _aliases(form, query):
    """件号对照页: 查看/登记某成品在各客户下的件号"""
    pid = int(query.get("product_id") or form.get("product_id") or 0)
    product = db.query_one("SELECT * FROM products WHERE id = ?", (pid,))
    if not product:
        raise ValueError("成品不存在")
    rows = db.query(
        """SELECT cpn.*, c.name AS customer_name, c.customer_type
           FROM customer_part_numbers cpn
           JOIN customers c ON c.id = cpn.customer_id
           WHERE cpn.product_id = ?
           ORDER BY c.customer_type, c.id""",
        (pid,),
    )
    customers = db.query("SELECT * FROM customers ORDER BY customer_type, id")
    return (
        "product_aliases.html",
        {"product": product, "rows": rows, "customers": customers},
        f"件号对照 - {product['sku']}",
        "inventory",
    )


def _alias_add(form, query):
    product_id = int(form.get("product_id") or 0)
    customer_id = int(form.get("customer_id") or 0)
    no = form.get("customer_part_no", "").strip()
    if not product_id or not customer_id:
        raise ValueError("请选择成品和客户")
    if not no:
        raise ValueError("客户件号不能为空")
    conn = db.get_conn()
    try:
        conn.execute(
            """INSERT INTO customer_part_numbers (product_id, customer_id, customer_part_no)
               VALUES (?,?,?)
               ON CONFLICT(product_id, customer_id) DO UPDATE SET customer_part_no = excluded.customer_part_no""",
            (product_id, customer_id, no),
        )
        conn.commit()
    finally:
        conn.close()
    return ("redirect", f"/products/aliases?product_id={product_id}")


def _alias_delete(form, query):
    alias_id = int(form.get("alias_id") or 0)
    product_id = int(form.get("product_id") or 0)
    if alias_id:
        db.execute("DELETE FROM customer_part_numbers WHERE id = ?", (alias_id,))
    return ("redirect", f"/products/aliases?product_id={product_id}")


routes = [
    ("GET", "/products", _list),
    ("POST", "/products/add", _add),
    ("GET", "/products/aliases", _aliases),
    ("POST", "/products/aliases/add", _alias_add),
    ("POST", "/products/aliases/delete", _alias_delete),
]
