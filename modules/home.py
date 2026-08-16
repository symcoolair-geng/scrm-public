# -*- coding: utf-8 -*-
"""模块: 工作台 (首页汇总 + 到期/逾期交货提醒)"""
from datetime import date

import db
from util import enrich_order
from modules.delivery import check_order


def _home(form, query):
    today = date.today()
    stats = {
        "customers": db.query("SELECT COUNT(*) AS c FROM customers")[0]["c"],
        "orders": db.query("SELECT COUNT(*) AS c FROM sales_orders")[0]["c"],
        "pending": db.query(
            "SELECT COUNT(*) AS c FROM sales_orders WHERE status != 'delivered'"
        )[0]["c"],
        "delivered": db.query(
            "SELECT COUNT(*) AS c FROM sales_orders WHERE status = 'delivered'"
        )[0]["c"],
        "parts": db.query("SELECT COUNT(*) AS c FROM parts")[0]["c"],
    }
    due = db.query(
        """SELECT o.*, c.name AS customer_name
           FROM sales_orders o
           JOIN customers c ON c.id = o.customer_id
           WHERE o.status != 'delivered'
           ORDER BY o.delivery_date"""
    )
    due_rows = []
    for o in due:
        enrich_order(o)
        checks, ok = check_order(o["id"])
        o["can_deliver"] = ok
        try:
            o["overdue"] = date.fromisoformat(o["delivery_date"]) < today
        except (TypeError, ValueError):
            o["overdue"] = False
        due_rows.append(o)
    recent = db.query(
        """SELECT o.*, c.name AS customer_name
           FROM sales_orders o
           JOIN customers c ON c.id = o.customer_id
           ORDER BY o.id DESC
           LIMIT 8"""
    )
    for o in recent:
        enrich_order(o)
    return (
        "index.html",
        {"stats": stats, "due": due_rows, "recent": recent, "today": today.isoformat()},
        "工作台",
        "home",
    )


routes = [
    ("GET", "/", _home),
]
