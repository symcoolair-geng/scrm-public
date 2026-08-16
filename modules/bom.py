# -*- coding: utf-8 -*-
"""模块: BOM 组成管理 (成品由哪些零部件组成, 单件用量)

支持: 添加映射 / 编辑映射(改用量、换零部件) / 删除映射
同时提供"映射检查": 哪些成品未配置零部件、哪些零部件未映射到成品
"""
import db
from util import fq, num


def _list(form, query):
    products = db.query("SELECT * FROM products ORDER BY id")
    parts = db.query("SELECT * FROM parts ORDER BY id")
    rows = []
    mapped_products = 0
    for p in products:
        items = db.query(
            """SELECT b.*, pt.sku AS part_sku, pt.name AS part_name, pt.spec, pt.unit
               FROM bom_items b
               JOIN parts pt ON pt.id = b.part_id
               WHERE b.product_id = ?
               ORDER BY b.id""",
            (p["id"],),
        )
        for it in items:
            it["qty_f"] = fq(it["qty_per_unit"])
        if items:
            mapped_products += 1
        rows.append({"product": p, "items": items})
    unmapped_products = len(products) - mapped_products
    unmapped_parts = db.query(
        "SELECT COUNT(*) AS c FROM parts WHERE id NOT IN (SELECT part_id FROM bom_items)"
    )[0]["c"]
    return (
        "bom.html",
        {"rows": rows, "products": products, "parts": parts,
         "product_total": len(products), "mapped_products": mapped_products,
         "unmapped_products": unmapped_products, "parts_total": len(parts),
         "unmapped_parts": unmapped_parts},
        "BOM 组成",
        "bom",
    )


def _add(form, query):
    product_id = int(form.get("product_id") or 0)
    part_id = int(form.get("part_id") or 0)
    qty = num(form.get("qty_per_unit")) or 1
    if not product_id or not part_id:
        raise ValueError("请选择成品和零部件")
    if qty <= 0:
        raise ValueError("用量必须大于 0")
    conn = db.get_conn()
    try:
        conn.execute(
            """INSERT INTO bom_items (product_id, part_id, qty_per_unit)
               VALUES (?,?,?)
               ON CONFLICT(product_id, part_id) DO UPDATE SET qty_per_unit = excluded.qty_per_unit""",
            (product_id, part_id, qty),
        )
        conn.commit()
    finally:
        conn.close()
    return ("redirect", "/bom")


def _update(form, query):
    """编辑 BOM 映射: 修改单件用量, 或更换零部件"""
    bom_id = int(form.get("bom_id") or 0)
    part_id = int(form.get("part_id") or 0)
    qty = num(form.get("qty_per_unit")) or 1
    item = db.query_one("SELECT * FROM bom_items WHERE id = ?", (bom_id,))
    if not item:
        raise ValueError("BOM 记录不存在")
    if not part_id:
        raise ValueError("请选择零部件")
    if qty <= 0:
        raise ValueError("用量必须大于 0")

    def do(conn):
        # 删掉旧映射, 再按(成品, 零部件)唯一键写入; 换零部件后若已存在该组合则自动合并
        conn.execute("DELETE FROM bom_items WHERE id = ?", (bom_id,))
        conn.execute(
            """INSERT INTO bom_items (product_id, part_id, qty_per_unit)
               VALUES (?,?,?)
               ON CONFLICT(product_id, part_id) DO UPDATE SET qty_per_unit = excluded.qty_per_unit""",
            (item["product_id"], part_id, qty),
        )

    db.transaction(do)
    return ("redirect", "/bom")


def _delete(form, query):
    item_id = int(form.get("bom_id") or 0)
    if item_id:
        db.execute("DELETE FROM bom_items WHERE id = ?", (item_id,))
    return ("redirect", "/bom")


routes = [
    ("GET", "/bom", _list),
    ("POST", "/bom/add", _add),
    ("POST", "/bom/update", _update),
    ("POST", "/bom/delete", _delete),
]
