# -*- coding: utf-8 -*-
"""模块: 客户管理 (老客户 / 散客)

客户类型: big=老客户(长期合作客户), small=散客(零散客户)
"""
import db


def _list(form, query):
    rows = db.query(
        """SELECT c.*,
                  (SELECT COUNT(*) FROM sales_orders o WHERE o.customer_id = c.id) AS order_count
           FROM customers c
           ORDER BY c.customer_type, c.id"""
    )
    big = [r for r in rows if r["customer_type"] == "big"]
    small = [r for r in rows if r["customer_type"] == "small"]
    return (
        "customers.html",
        {"big": big, "small": small, "total": len(rows), "big_count": len(big), "small_count": len(small)},
        "客户管理",
        "customers",
    )


def _add(form, query):
    name = form.get("name", "").strip()
    if not name:
        raise ValueError("客户名称不能为空")
    ctype = form.get("customer_type", "small")
    if ctype not in ("big", "small"):
        ctype = "small"
    db.execute(
        """INSERT INTO customers (name, customer_type, contact_person, phone, address, payment_terms, notes)
           VALUES (?,?,?,?,?,?,?)""",
        (
            name,
            ctype,
            form.get("contact_person", ""),
            form.get("phone", ""),
            form.get("address", ""),
            form.get("payment_terms", ""),
            form.get("notes", ""),
        ),
    )
    return ("redirect", "/customers")


def _edit(form, query):
    """编辑客户信息 (采购经理/联系人/电话/账期等)"""
    cid = int(query.get("id") or 0)
    c = db.query_one("SELECT * FROM customers WHERE id = ?", (cid,))
    if not c:
        raise ValueError("客户不存在")
    return ("customers_edit.html", {"c": c}, f"编辑客户 - {c['name']}", "customers")


def _update(form, query):
    cid = int(form.get("id") or 0)
    c = db.query_one("SELECT * FROM customers WHERE id = ?", (cid,))
    if not c:
        raise ValueError("客户不存在")
    name = form.get("name", "").strip()
    if not name:
        raise ValueError("客户名称不能为空")
    ctype = form.get("customer_type", "small")
    if ctype not in ("big", "small"):
        ctype = "small"
    db.execute(
        """UPDATE customers
           SET name = ?, customer_type = ?, contact_person = ?, phone = ?, address = ?, payment_terms = ?, notes = ?
           WHERE id = ?""",
        (
            name,
            ctype,
            form.get("contact_person", ""),
            form.get("phone", ""),
            form.get("address", ""),
            form.get("payment_terms", ""),
            form.get("notes", ""),
            cid,
        ),
    )
    return ("redirect", "/customers")


routes = [
    ("GET", "/customers", _list),
    ("POST", "/customers/add", _add),
    ("GET", "/customers/edit", _edit),
    ("POST", "/customers/update", _update),
]
