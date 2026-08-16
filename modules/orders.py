# -*- coding: utf-8 -*-
"""模块: 订单管理 (下游主机厂订单)"""
from datetime import datetime

import db
from modules.delivery import order_delivery_estimate
from util import enrich_order, fq, num


def _list(form, query):
    status = query.get("status", "")
    if status:
        rows = db.query(
            """SELECT o.*, c.name AS customer_name, c.customer_type
               FROM sales_orders o
               JOIN customers c ON c.id = o.customer_id
               WHERE o.status = ?
               ORDER BY o.delivery_date, o.id DESC""",
            (status,),
        )
    else:
        rows = db.query(
            """SELECT o.*, c.name AS customer_name, c.customer_type
               FROM sales_orders o
               JOIN customers c ON c.id = o.customer_id
               ORDER BY o.delivery_date, o.id DESC"""
        )
    for r in rows:
        enrich_order(r)
        q = db.query(
            "SELECT COALESCE(SUM(quantity),0) AS q FROM order_items WHERE order_id = ?", (r["id"],)
        )[0]["q"]
        r["total_qty_f"] = fq(q)
    customers = db.query("SELECT * FROM customers ORDER BY customer_type, id")
    products = db.query("SELECT * FROM products ORDER BY id")
    return (
        "orders.html",
        {"rows": rows, "customers": customers, "products": products, "status": status},
        "订单管理",
        "orders",
    )


def _detail(form, query):
    oid = int(query.get("id") or 0)
    order = db.query_one(
        """SELECT o.*, c.name AS customer_name, c.customer_type, c.phone, c.payment_terms
           FROM sales_orders o
           JOIN customers c ON c.id = o.customer_id
           WHERE o.id = ?""",
        (oid,),
    )
    if not order:
        raise ValueError("订单不存在")
    enrich_order(order)
    items = db.query(
        """SELECT oi.*, p.name AS product_name, p.sku, p.unit
           FROM order_items oi
           JOIN products p ON p.id = oi.product_id
           WHERE oi.order_id = ?
           ORDER BY oi.id""",
        (oid,),
    )
    for it in items:
        it["qty_f"] = fq(it["quantity"])
        it["price_f"] = fq(it["price"])
    products = db.query("SELECT * FROM products ORDER BY id")
    return (
        "order_detail.html",
        {"order": order, "items": items, "products": products, "estimate": order_delivery_estimate(oid)},
        f"订单 {order['order_no']}",
        "orders",
    )


def _order_customer_part_no(customer_id, product_id):
    """件号规则: 该客户登记过件号就带出客户件号, 否则用主件号(成品 sku)"""
    row = db.query_one(
        "SELECT customer_part_no FROM customer_part_numbers WHERE product_id = ? AND customer_id = ?",
        (product_id, customer_id),
    )
    if row:
        return row["customer_part_no"]
    row = db.query_one("SELECT sku FROM products WHERE id = ?", (product_id,))
    return row["sku"] if row else ""


def _add(form, query):
    customer_id = int(form.get("customer_id") or 0)
    product_id = int(form.get("product_id") or 0)
    quantity = num(form.get("quantity"))
    delivery_date = form.get("delivery_date", "").strip()
    if not customer_id:
        raise ValueError("请选择客户")
    if not product_id:
        raise ValueError("请选择成品")
    if not quantity or quantity <= 0:
        raise ValueError("数量必须大于 0")
    if not delivery_date:
        raise ValueError("请选择交货时间")
    today = datetime.now().strftime("%Y%m%d")
    n = db.query(
        "SELECT COUNT(*) AS c FROM sales_orders WHERE order_no LIKE ?", (f"SO-{today}-%",)
    )[0]["c"] + 1
    order_no = f"SO-{today}-{n:03d}"
    order_id = db.execute(
        """INSERT INTO sales_orders (order_no, customer_id, delivery_date, status, notes)
           VALUES (?,?,?,'pending',?)""",
        (order_no, customer_id, delivery_date, form.get("notes", "")),
    )
    db.execute(
        "INSERT INTO order_items (order_id, product_id, quantity, price, customer_part_no) VALUES (?,?,?,?,?)",
        (order_id, product_id, quantity, num(form.get("price")),
         _order_customer_part_no(customer_id, product_id)),
    )
    return ("redirect", f"/orders/detail?id={order_id}")


def _add_item(form, query):
    order_id = int(form.get("order_id") or 0)
    product_id = int(form.get("product_id") or 0)
    quantity = num(form.get("quantity"))
    order = db.query_one("SELECT * FROM sales_orders WHERE id = ?", (order_id,))
    if not order:
        raise ValueError("订单不存在")
    if order["status"] == "delivered":
        raise ValueError("订单已交货, 不能再加成品")
    if not product_id or not quantity or quantity <= 0:
        raise ValueError("请选择成品并填写大于 0 的数量")
    db.execute(
        """INSERT INTO order_items (order_id, product_id, quantity, price, customer_part_no) VALUES (?,?,?,?,?)
           ON CONFLICT(order_id, product_id) DO UPDATE SET quantity = quantity + excluded.quantity""",
        (order_id, product_id, quantity, num(form.get("price")),
         _order_customer_part_no(order["customer_id"], product_id)),
    )
    return ("redirect", f"/orders/detail?id={order_id}")


def _confirm(form, query):
    order_id = int(form.get("order_id") or 0)
    order = db.query_one("SELECT * FROM sales_orders WHERE id = ?", (order_id,))
    if not order:
        raise ValueError("订单不存在")
    if order["status"] == "delivered":
        raise ValueError("订单已交货")
    db.execute("UPDATE sales_orders SET status = 'confirmed' WHERE id = ?", (order_id,))
    return ("redirect", f"/orders/detail?id={order_id}")


routes = [
    ("GET", "/orders", _list),
    ("GET", "/orders/detail", _detail),
    ("POST", "/orders/add", _add),
    ("POST", "/orders/additem", _add_item),
    ("POST", "/orders/confirm", _confirm),
]
