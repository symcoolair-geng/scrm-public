# -*- coding: utf-8 -*-
"""模块: 缺料分析与采购/外协管理

- 缺料分析: 汇总所有未交货订单的零部件需求, 对比"库存 + 在途采购/外协", 算出缺口
- 一键生成: 外购件 -> 采购单(对配件供应商); 加工件 -> 外协单(对加工供应商)
- 到货入库: 采购到货 / 外协完工 -> 零部件库存增加, 记流水, 订单自动可交货
"""
from datetime import date
from urllib.parse import quote

import db
from util import after_days, fq, num


def _status_cn(s):
    return {"open": "在途", "received": "已到货"}.get(s, s)


def _gen_no(prefix):
    """生成单号: PO-YYYYMMDD-XXX / OS-YYYYMMDD-XXX"""
    table = "purchase_orders" if prefix == "PO" else "outsource_orders"
    col = "po_no" if prefix == "PO" else "os_no"
    today = date.today().strftime("%Y%m%d")
    n = db.query(f"SELECT COUNT(*) AS c FROM {table} WHERE {col} LIKE ?", (f"{prefix}-{today}-%",))[0]["c"] + 1
    return f"{prefix}-{today}-{n:03d}"


def compute_shortages():
    """所有未交货订单的零部件缺口汇总 (考虑库存 + 在途)"""
    rows = db.query(
        """SELECT pt.id AS part_id, pt.sku, pt.name, pt.unit, pt.part_type,
                  pt.lead_time_days, pt.default_supplier_id,
                  su.name AS supplier_name,
                  SUM(b.qty_per_unit * oi.quantity) AS need
           FROM bom_items b
           JOIN parts pt ON pt.id = b.part_id
           JOIN order_items oi ON oi.product_id = b.product_id
           JOIN sales_orders o ON o.id = oi.order_id
           LEFT JOIN suppliers su ON su.id = pt.default_supplier_id
           WHERE o.status != 'delivered'
           GROUP BY pt.id"""
    )
    shorts = []
    for r in rows:
        stock = db.query_one("SELECT quantity FROM part_stock WHERE part_id = ?", (r["part_id"],))
        have = stock["quantity"] if stock else 0
        on_po = db.query_one(
            "SELECT COALESCE(SUM(quantity),0) AS q FROM purchase_orders WHERE part_id = ? AND status = 'open'",
            (r["part_id"],),
        )["q"]
        on_os = db.query_one(
            "SELECT COALESCE(SUM(quantity),0) AS q FROM outsource_orders WHERE part_id = ? AND status = 'open'",
            (r["part_id"],),
        )["q"]
        on_order = on_po + on_os
        missing = r["need"] - have - on_order
        if missing > 0.0001:
            r["need_f"] = fq(r["need"])
            r["have"] = have
            r["have_f"] = fq(have)
            r["on_order"] = on_order
            r["on_order_f"] = fq(on_order)
            r["missing"] = missing
            r["missing_f"] = fq(missing)
            shorts.append(r)
    return shorts


def _list(form, query):
    shortages = compute_shortages()
    purchases = db.query(
        """SELECT po.*, s.name AS supplier_name, p.sku AS part_sku, p.name AS part_name
           FROM purchase_orders po
           JOIN suppliers s ON s.id = po.supplier_id
           JOIN parts p ON p.id = po.part_id
           ORDER BY po.id DESC"""
    )
    outsource = db.query(
        """SELECT os.*, s.name AS supplier_name, p.sku AS part_sku, p.name AS part_name
           FROM outsource_orders os
           JOIN suppliers s ON s.id = os.supplier_id
           JOIN parts p ON p.id = os.part_id
           ORDER BY os.id DESC"""
    )
    for r in purchases:
        r["qty_f"] = fq(r["quantity"])
        r["status_cn"] = _status_cn(r["status"])
    for r in outsource:
        r["qty_f"] = fq(r["quantity"])
        r["status_cn"] = _status_cn(r["status"])
    suppliers = db.query("SELECT * FROM suppliers ORDER BY supplier_type, id")
    parts = db.query("SELECT * FROM parts ORDER BY id")
    return (
        "procurement.html",
        {
            "shortages": shortages,
            "purchases": purchases,
            "outsource": outsource,
            "suppliers": suppliers,
            "parts": parts,
            "msg": query.get("msg", ""),
        },
        "采购与缺料",
        "procurement",
    )


def _create(form, query):
    """一键为缺料生成采购单/外协单"""
    shorts = compute_shortages()
    created_po = created_os = 0
    warnings = []
    for s in shorts:
        supplier = s["default_supplier_id"]
        if not supplier:
            warnings.append(f"{s['sku']} {s['name']} 未设置默认供应商, 请手工下单")
            continue
        qty = s["missing"]
        promise = after_days(s["lead_time_days"] or 0)
        if s["part_type"] == "purchased":
            no = _gen_no("PO")
            db.execute(
                "INSERT INTO purchase_orders (po_no, supplier_id, part_id, quantity, promise_date, notes) VALUES (?,?,?,?,?,?)",
                (no, supplier, s["part_id"], qty, promise, "缺料自动生成"),
            )
            created_po += 1
        else:
            no = _gen_no("OS")
            db.execute(
                "INSERT INTO outsource_orders (os_no, supplier_id, part_id, quantity, process_desc, promise_date, notes) VALUES (?,?,?,?,?,?,?)",
                (no, supplier, s["part_id"], qty, "", promise, "缺料自动生成"),
            )
            created_os += 1
    msg = f"已生成采购单 {created_po} 张、外协单 {created_os} 张"
    if warnings:
        msg += "；" + "；".join(warnings)
    return ("redirect", f"/procurement?msg={quote(msg)}")


def _receive_po(form, query):
    po_id = int(form.get("po_id") or 0)
    po = db.query_one("SELECT * FROM purchase_orders WHERE id = ?", (po_id,))
    if not po:
        raise ValueError("采购单不存在")
    if po["status"] != "open":
        raise ValueError("该采购单已到货入库")
    db.upsert_stock("part_stock", "part_id", po["part_id"], po["quantity"])
    db.execute(
        "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES ('part',?,?,'采购到货入库',?)",
        (po["part_id"], po["quantity"], po["po_no"]),
    )
    db.execute("UPDATE purchase_orders SET status = 'received' WHERE id = ?", (po_id,))
    return ("redirect", "/procurement")


def _receive_os(form, query):
    os_id = int(form.get("os_id") or 0)
    os_ = db.query_one("SELECT * FROM outsource_orders WHERE id = ?", (os_id,))
    if not os_:
        raise ValueError("外协单不存在")
    if os_["status"] != "open":
        raise ValueError("该外协单已完工入库")
    db.upsert_stock("part_stock", "part_id", os_["part_id"], os_["quantity"])
    db.execute(
        "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES ('part',?,?,'外协完工入库',?)",
        (os_["part_id"], os_["quantity"], os_["os_no"]),
    )
    db.execute("UPDATE outsource_orders SET status = 'received' WHERE id = ?", (os_id,))
    return ("redirect", "/procurement")


def _add(form, query):
    """手工下单 (采购或外协)"""
    otype = form.get("otype", "po")
    supplier_id = int(form.get("supplier_id") or 0)
    part_id = int(form.get("part_id") or 0)
    qty = num(form.get("quantity"))
    promise = form.get("promise_date", "").strip() or None
    notes = form.get("notes", "").strip()
    if not supplier_id or not part_id:
        raise ValueError("请选择供应商和零部件")
    if not qty or qty <= 0:
        raise ValueError("数量必须大于 0")
    if otype == "po":
        no = _gen_no("PO")
        db.execute(
            "INSERT INTO purchase_orders (po_no, supplier_id, part_id, quantity, promise_date, notes) VALUES (?,?,?,?,?,?)",
            (no, supplier_id, part_id, qty, promise, notes),
        )
    else:
        no = _gen_no("OS")
        db.execute(
            "INSERT INTO outsource_orders (os_no, supplier_id, part_id, quantity, process_desc, promise_date, notes) VALUES (?,?,?,?,?,?,?)",
            (no, supplier_id, part_id, qty, "", promise, notes),
        )
    return ("redirect", "/procurement")


routes = [
    ("GET", "/procurement", _list),
    ("POST", "/procurement/create", _create),
    ("POST", "/procurement/receive_po", _receive_po),
    ("POST", "/procurement/receive_os", _receive_os),
    ("POST", "/procurement/add", _add),
]
