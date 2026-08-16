# -*- coding: utf-8 -*-
"""模块: 交货管理 (核心!)

需求4的实现:
    到了交货时间, 系统自动检查:
      1. 成品库存是否足够发货;
      2. 组成成品的零部件库存是否足够 (按 BOM 汇总)。
    若都充足 -> 确认交货: 成品库存扣减 + 零部件库存扣减 + 记流水 + 生成发货单。
    若不足   -> 明确提示缺什么、缺多少, 阻止交货。
"""
from datetime import date, timedelta

import db
from util import enrich_order, fq, get_settings


def order_delivery_estimate(order_id):
    """交期测算: 用零部件供应周期 + BOM 计算最早可交货日

    规则:
      成品全部有库存 -> 今天即可发货 (只加缓冲天数);
      成品有缺口     -> 需要生产: 装配周期 + 缺口零部件的最长供应周期 + 缓冲天数
    """
    s = get_settings()
    today = date.today()
    required = db.query_one("SELECT delivery_date FROM sales_orders WHERE id = ?", (order_id,))
    req_date = None
    if required and required["delivery_date"]:
        try:
            req_date = date.fromisoformat(required["delivery_date"])
        except ValueError:
            pass
    items = db.query(
        """SELECT oi.product_id, oi.quantity AS need, p.name, p.sku
           FROM order_items oi JOIN products p ON p.id = oi.product_id
           WHERE oi.order_id = ?""",
        (order_id,),
    )
    product_short = False
    for it in items:
        row = db.query_one("SELECT quantity FROM product_stock WHERE product_id = ?", (it["product_id"],))
        stock = row["quantity"] if row else 0
        if stock < it["need"]:
            product_short = True
    missing_parts = []
    parts = db.query(
        """SELECT pt.id, pt.sku, pt.name, pt.part_type, pt.lead_time_days,
                  SUM(b.qty_per_unit * oi.quantity) AS need
           FROM bom_items b
           JOIN parts pt ON pt.id = b.part_id
           JOIN order_items oi ON oi.product_id = b.product_id
           WHERE oi.order_id = ?
           GROUP BY pt.id""",
        (order_id,),
    )
    for r in parts:
        row = db.query_one("SELECT quantity FROM part_stock WHERE part_id = ?", (r["id"],))
        stock = row["quantity"] if row else 0
        if stock < r["need"]:
            missing_parts.append(
                {
                    "sku": r["sku"],
                    "name": r["name"],
                    "part_type": r["part_type"],
                    "need": r["need"],
                    "have": stock,
                    "missing": r["need"] - stock,
                    "missing_f": fq(r["need"] - stock),
                    "lead": r["lead_time_days"] or 0,
                }
            )
    days = s["buffer_days"]
    if product_short:
        days += s["assembly_days"]
        if missing_parts:
            days += max(p["lead"] for p in missing_parts)
    estimate = today + timedelta(days=days)
    can_meet = req_date is not None and estimate <= req_date
    delay_days = (estimate - req_date).days if (req_date and not can_meet) else 0
    return {
        "estimate_date": estimate.isoformat(),
        "days": days,
        "product_short": product_short,
        "assembly_days": s["assembly_days"],
        "buffer_days": s["buffer_days"],
        "missing_parts": missing_parts,
        "required_date": req_date.isoformat() if req_date else "",
        "can_meet": can_meet,
        "delay_days": delay_days,
    }


def check_order(order_id):
    """检查一个订单能否交货 -> (checks, ok)
    checks: [{kind, name, need, need_f, have, have_f, enough}, ...]
    """
    checks = []
    ok = True
    items = db.query(
        """SELECT oi.product_id, oi.quantity AS need, p.name, p.sku, p.unit
           FROM order_items oi
           JOIN products p ON p.id = oi.product_id
           WHERE oi.order_id = ?""",
        (order_id,),
    )
    for it in items:
        row = db.query_one(
            "SELECT quantity FROM product_stock WHERE product_id = ?", (it["product_id"],)
        )
        have = row["quantity"] if row else 0
        enough = have >= it["need"]
        ok = ok and enough
        checks.append(
            {
                "kind": "成品",
                "name": f"{it['name']} ({it['sku']})",
                "need": it["need"],
                "need_f": fq(it["need"]),
                "have": have,
                "have_f": fq(have),
                "enough": enough,
                "short_f": fq(it["need"] - have),
            }
        )
    parts = db.query(
        """SELECT pt.id, pt.name, pt.sku, pt.unit, SUM(b.qty_per_unit * oi.quantity) AS need
           FROM bom_items b
           JOIN parts pt ON pt.id = b.part_id
           JOIN order_items oi ON oi.product_id = b.product_id
           WHERE oi.order_id = ?
           GROUP BY pt.id""",
        (order_id,),
    )
    for r in parts:
        row = db.query_one("SELECT quantity FROM part_stock WHERE part_id = ?", (r["id"],))
        have = row["quantity"] if row else 0
        enough = have >= r["need"]
        ok = ok and enough
        checks.append(
            {
                "kind": "零部件",
                "name": f"{r['name']} ({r['sku']})",
                "need": r["need"],
                "need_f": fq(r["need"]),
                "have": have,
                "have_f": fq(have),
                "enough": enough,
                "short_f": fq(r["need"] - have),
            }
        )
    return checks, ok


def _delivery_list(form, query):
    today = date.today()
    orders = db.query(
        """SELECT o.*, c.name AS customer_name
           FROM sales_orders o
           JOIN customers c ON c.id = o.customer_id
           WHERE o.status IN ('pending', 'confirmed')
           ORDER BY o.delivery_date, o.id"""
    )
    rows = []
    for o in orders:
        enrich_order(o)
        checks, ok = check_order(o["id"])
        d = None
        try:
            d = date.fromisoformat(o["delivery_date"])
        except (TypeError, ValueError):
            pass
        rows.append(
            {
                "order": o,
                "checks": checks,
                "ok": ok,
                "overdue": d is not None and d < today,
                "today": today.isoformat(),
                "estimate": order_delivery_estimate(o["id"]),
            }
        )
    return ("delivery.html", {"rows": rows}, "交货管理", "delivery")


def _confirm_page(form, query):
    oid = int(query.get("id") or 0)
    order = db.query_one(
        """SELECT o.*, c.name AS customer_name
           FROM sales_orders o JOIN customers c ON c.id = o.customer_id
           WHERE o.id = ?""",
        (oid,),
    )
    if not order:
        raise ValueError("订单不存在")
    enrich_order(order)
    checks, ok = check_order(oid)
    return (
        "delivery_confirm.html",
        {"order": order, "checks": checks, "ok": ok, "estimate": order_delivery_estimate(oid)},
        f"交货确认 - {order['order_no']}",
        "delivery",
    )


def _do_confirm(form, query):
    order_id = int(form.get("order_id") or 0)
    order = db.query_one("SELECT * FROM sales_orders WHERE id = ?", (order_id,))
    if not order:
        raise ValueError("订单不存在")
    if order["status"] == "delivered":
        raise ValueError("该订单已交货, 不能重复交货")
    checks, ok = check_order(order_id)
    if not ok:
        shortage = "、".join(
            f"{c['name']} 缺 {fq(c['need'] - c['have'])}" for c in checks if not c["enough"]
        )
        raise ValueError(f"库存不足, 无法交货: {shortage}。请先到「库存」页面补充库存。")

    def do(conn):
        # 1) 扣减成品库存
        items = conn.execute(
            "SELECT product_id, quantity FROM order_items WHERE order_id = ?", (order_id,)
        ).fetchall()
        for it in items:
            conn.execute(
                "UPDATE product_stock SET quantity = quantity - ? WHERE product_id = ?",
                (it["quantity"], it["product_id"]),
            )
            conn.execute(
                "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES ('product',?,?,'交货出库',?)",
                (it["product_id"], -it["quantity"], order["order_no"]),
            )
        # 2) 按 BOM 扣减零部件库存
        parts = conn.execute(
            """SELECT pt.id, SUM(b.qty_per_unit * oi.quantity) AS need
               FROM bom_items b
               JOIN parts pt ON pt.id = b.part_id
               JOIN order_items oi ON oi.product_id = b.product_id
               WHERE oi.order_id = ?
               GROUP BY pt.id""",
            (order_id,),
        ).fetchall()
        for r in parts:
            conn.execute(
                "UPDATE part_stock SET quantity = quantity - ? WHERE part_id = ?",
                (r["need"], r["id"]),
            )
            conn.execute(
                "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES ('part',?,?,'交货扣减-零部件',?)",
                (r["id"], -r["need"], order["order_no"]),
            )
        # 3) 生成发货单
        conn.execute(
            "INSERT INTO shipments (shipment_no, order_id, logistics_no, notes) VALUES (?,?,?,?)",
            (
                f"SHIP-{order['order_no']}",
                order_id,
                form.get("logistics_no", ""),
                form.get("notes", ""),
            ),
        )
        # 4) 订单状态 -> 已交货
        conn.execute("UPDATE sales_orders SET status = 'delivered' WHERE id = ?", (order_id,))

    db.transaction(do)
    return (
        "delivery_ok.html",
        {"order": order, "checks": checks},
        "交货成功",
        "delivery",
    )


routes = [
    ("GET", "/delivery", _delivery_list),
    ("GET", "/delivery/confirm", _confirm_page),
    ("POST", "/delivery/confirm", _do_confirm),
]
