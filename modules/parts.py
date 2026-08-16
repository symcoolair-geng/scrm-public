# -*- coding: utf-8 -*-
"""模块: 零部件与供应商管理 (零部件档案/库存 + 供应商档案)"""
import db
from util import auto_part_sku, find_item_by_name, fq, num


def _list(form, query):
    rows = db.query(
        """SELECT p.*, COALESCE(s.quantity, 0) AS stock,
                  su.name AS supplier_name, su.supplier_type AS supplier_type
           FROM parts p
           LEFT JOIN part_stock s ON s.part_id = p.id
           LEFT JOIN suppliers su ON su.id = p.default_supplier_id
           ORDER BY p.id"""
    )
    for r in rows:
        r["stock_f"] = fq(r["stock"])
    suppliers = db.query("SELECT * FROM suppliers ORDER BY supplier_type, id")
    return ("parts.html", {"rows": rows, "suppliers": suppliers}, "零部件管理", "parts")


def _add(form, query):
    name = form.get("name", "").strip()
    if not name:
        raise ValueError("零部件名称不能为空")
    existing, _ = find_item_by_name("parts", name)
    if existing:
        raise ValueError(
            f"名称『{name}』与已有零部件『{existing['name']}』（件号 {existing['sku']}）是同一物料（仅文字顺序不同）。"
            f"系统已自动纠正，请使用件号 {existing['sku']}，不要重复建档。"
        )
    sku = form.get("sku", "").strip()
    if not sku:
        sku, _ = auto_part_sku(name)  # 按新规则自动生成: 开头组首字母+末尾组拼音缩写+序号
    else:
        dup = db.query_one("SELECT id FROM parts WHERE sku = ?", (sku,))
        if dup:
            raise ValueError(f"件号 {sku} 已被其他零部件使用，请更换或留空自动生成")
    ptype = form.get("part_type", "purchased")
    if ptype not in ("purchased", "processed"):
        ptype = "purchased"
    try:
        lead = int(form.get("lead_time_days") or 0)
    except ValueError:
        lead = 0
    supplier = form.get("default_supplier_id") or None
    pid = db.execute(
        """INSERT INTO parts (sku, name, spec, unit, part_type, lead_time_days, default_supplier_id, notes)
           VALUES (?,?,?,?,?,?,?,?)""",
        (
            sku,
            name,
            form.get("spec", ""),
            form.get("unit", "").strip() or "件",
            ptype,
            lead,
            supplier,
            form.get("notes", ""),
        ),
    )
    initial = num(form.get("initial_stock")) or 0
    if initial > 0:
        db.upsert_stock("part_stock", "part_id", pid, initial)
        db.execute(
            "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES ('part',?,?,'期初入库',?)",
            (pid, initial, sku),
        )
    return ("redirect", "/parts")


def _suppliers(form, query):
    rows = db.query("SELECT * FROM suppliers ORDER BY supplier_type, id")
    return ("suppliers.html", {"rows": rows}, "供应商管理", "parts")


def _add_supplier(form, query):
    name = form.get("name", "").strip()
    if not name:
        raise ValueError("供应商名称不能为空")
    stype = form.get("supplier_type", "parts")
    if stype not in ("parts", "processing"):
        stype = "parts"
    db.execute(
        """INSERT INTO suppliers (name, supplier_type, contact_person, phone, address, notes)
           VALUES (?,?,?,?,?,?)""",
        (
            name,
            stype,
            form.get("contact_person", ""),
            form.get("phone", ""),
            form.get("address", ""),
            form.get("notes", ""),
        ),
    )
    return ("redirect", "/suppliers")


routes = [
    ("GET", "/parts", _list),
    ("POST", "/parts/add", _add),
    ("GET", "/suppliers", _suppliers),
    ("POST", "/suppliers/add", _add_supplier),
]
