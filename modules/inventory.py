# -*- coding: utf-8 -*-
"""模块: 库存总览 (成品库存 + 零部件库存 + 出入库流水 + 手动录入 + 表格导入)

到期提醒: 订单到交货时间(含逾期)仍未交货时, 对应的成品与零部件在库存页以淡蓝色标出;
          在「交货」页确认交货后, 自动扣减库存, 淡蓝色随之消失。
"""
import csv
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import date

import db
from util import auto_part_sku, find_item_by_name, fq, name_bag, norm_name, num

_NAME_CACHE = {"product": {}, "part": {}}

XLSX_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _item_name(item_type, item_id):
    cache = _NAME_CACHE[item_type]
    if item_id not in cache:
        table = "products" if item_type == "product" else "parts"
        row = db.query_one(f"SELECT sku, name FROM {table} WHERE id = ?", (item_id,))
        cache[item_id] = f"{row['name']} ({row['sku']})" if row else f"#{item_id}"
    return cache[item_id]


# ---------------------------------------------------------------
# 库存页上下文
# ---------------------------------------------------------------

def _page_ctx(modal_entry=None, modal_import=None):
    # 到期提醒: 有"到交货时间仍未交货"订单的成品与零部件
    today = date.today().isoformat()
    due_products = db.query(
        """SELECT DISTINCT oi.product_id FROM order_items oi
           JOIN sales_orders o ON o.id = oi.order_id
           WHERE o.status != 'delivered' AND o.delivery_date <= ?""",
        (today,),
    )
    due_product_ids = {r["product_id"] for r in due_products}
    due_part_ids = set()
    if due_product_ids:
        ph = ",".join("?" * len(due_product_ids))
        due_parts = db.query(
            f"SELECT DISTINCT part_id FROM bom_items WHERE product_id IN ({ph})",
            tuple(due_product_ids),
        )
        due_part_ids = {r["part_id"] for r in due_parts}

    # 成品按"常用度"排序 (历史订单订购总量越多越靠前), 只显示最常用的 10 项
    products = db.query(
        """SELECT p.*, COALESCE(s.quantity, 0) AS stock,
                  (SELECT COALESCE(SUM(oi.quantity), 0) FROM order_items oi WHERE oi.product_id = p.id) AS usage_qty
           FROM products p
           LEFT JOIN product_stock s ON s.product_id = p.id
           ORDER BY usage_qty DESC, p.id"""
    )
    for i, r in enumerate(products):
        r["stock_f"] = fq(r["stock"])
        r["rank"] = i + 1
        r["beyond_top10"] = r["rank"] > 10
        r["search_text"] = f"{r['sku']} {r['name']} {r['spec'] or ''}"
        r["name_bag"] = name_bag(r["name"])
        r["due"] = r["id"] in due_product_ids
        if r["due"]:
            r["due_orders"] = db.query(
                """SELECT COUNT(*) AS c FROM sales_orders
                   WHERE status != 'delivered' AND delivery_date <= ?
                     AND id IN (SELECT order_id FROM order_items WHERE product_id = ?)""",
                (today, r["id"]),
            )[0]["c"]
        else:
            r["due_orders"] = 0
    parts = db.query(
        """SELECT p.*, COALESCE(s.quantity, 0) AS stock
           FROM parts p LEFT JOIN part_stock s ON s.part_id = p.id
           ORDER BY p.id"""
    )
    for r in parts:
        r["stock_f"] = fq(r["stock"])
        prod_ids = db.query("SELECT product_id FROM bom_items WHERE part_id = ?", (r["id"],))
        r["product_ids"] = ",".join(str(x["product_id"]) for x in prod_ids)
        r["search_text"] = f"{r['sku']} {r['name']} {r['spec'] or ''}"
        r["name_bag"] = name_bag(r["name"])
        r["due"] = r["id"] in due_part_ids
    movements = db.query("SELECT * FROM stock_movements ORDER BY id DESC LIMIT 30")
    for m in movements:
        m["name"] = _item_name(m["item_type"], m["item_id"])
        m["change_f"] = fq(m["change_qty"])
    rest = max(0, len(products) - 10)
    suppliers = db.query("SELECT * FROM suppliers ORDER BY supplier_type, id")
    return {
        "products": products,
        "parts": parts,
        "suppliers": suppliers,
        "movements": movements,
        "product_total": len(products),
        "product_rest": rest,
        "has_due": bool(due_product_ids),
        "due_product_count": len(due_product_ids),
        "due_part_count": len(due_part_ids),
        "modal_entry": modal_entry or {"open": False, "item_type": "product", "product": None, "part": None},
        "modal_import": modal_import or {"open": False, "item_type": "product"},
    }


def _product_card(product):
    """成品信息卡: 库存 + 其他客户件号 + BOM 零部件"""
    stock_row = db.query_one("SELECT quantity FROM product_stock WHERE product_id = ?", (product["id"],))
    card = {"product": {**product, "stock_f": fq(stock_row["quantity"] if stock_row else 0)}}
    card["aliases"] = db.query(
        """SELECT c.name AS customer_name, cpn.customer_part_no
           FROM customer_part_numbers cpn JOIN customers c ON c.id = cpn.customer_id
           WHERE cpn.product_id = ?""",
        (product["id"],),
    )
    card["parts"] = db.query(
        """SELECT p.sku, p.name, p.unit, b.qty_per_unit, COALESCE(s.quantity, 0) AS stock
           FROM bom_items b JOIN parts p ON p.id = b.part_id
           LEFT JOIN part_stock s ON s.part_id = p.id
           WHERE b.product_id = ?
           ORDER BY p.id""",
        (product["id"],),
    )
    for p in card["parts"]:
        p["qty_f"] = fq(p["qty_per_unit"])
        p["stock_f"] = fq(p["stock"])
    return card


def _empty_entry_modal(sku="", quantity="", name=""):
    return {"open": True, "item_type": "product", "msg": "", "msg_type": "ok",
            "product": None, "aliases": [], "parts": [],
            "part": None, "used_in": [],
            "sku": sku, "name": name, "quantity": quantity, "create_needed": False}


def _list(form, query):
    return ("inventory.html", _page_ctx(), "库存总览", "inventory")


def _adjust(form, query):
    """行内入库/出库 (成品表与零部件表每行的 入库/出库 按钮)"""
    itype = form.get("item_type", "")
    item_id = int(form.get("item_id") or 0)
    delta = num(form.get("change_qty"))
    reason = form.get("reason", "").strip() or "库存调整"
    if itype not in ("product", "part"):
        raise ValueError("请选择物料类型")
    if not item_id:
        raise ValueError("请选择物料")
    if delta is None or delta == 0:
        raise ValueError("变动数量不能为 0")
    if form.get("direction") == "out":
        delta = -abs(delta)
    else:
        delta = abs(delta)
    table = "product_stock" if itype == "product" else "part_stock"
    id_col = "product_id" if itype == "product" else "part_id"
    row = db.query_one(f"SELECT quantity FROM {table} WHERE {id_col} = ?", (item_id,))
    cur = row["quantity"] if row else 0
    if cur + delta < 0:
        raise ValueError(f"出库数量超过当前库存 (现有 {fq(cur)})")
    db.upsert_stock(table, id_col, item_id, delta)
    name = _item_name(itype, item_id)
    db.execute(
        "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES (?,?,?,?,?)",
        (itype, item_id, delta, reason, name),
    )
    return ("redirect", "/inventory")


# ---------------------------------------------------------------
# 1) 手动录入成品库存 (弹窗)
# ---------------------------------------------------------------

def _part_card(part):
    """零部件信息卡: 库存 + 所属成品"""
    stock_row = db.query_one("SELECT quantity FROM part_stock WHERE part_id = ?", (part["id"],))
    sup = None
    if part["default_supplier_id"]:
        sup = db.query_one("SELECT name FROM suppliers WHERE id = ?", (part["default_supplier_id"],))
    card = {"part": {**part,
                     "stock_f": fq(stock_row["quantity"] if stock_row else 0),
                     "supplier_name": sup["name"] if sup else ""}}
    card["used_in"] = db.query(
        """SELECT p.id, p.sku, p.name, b.qty_per_unit
           FROM bom_items b JOIN products p ON p.id = b.product_id
           WHERE b.part_id = ?
           ORDER BY p.id""",
        (part["id"],),
    )
    for u in card["used_in"]:
        u["qty_f"] = fq(u["qty_per_unit"])
    return card


# ---------------------------------------------------------------
# 1) 手动录入库存 (弹窗): 成品 / 零部件
# ---------------------------------------------------------------

def _entry(form, query):
    item_type = form.get("item_type", "product")
    if item_type not in ("product", "part"):
        item_type = "product"
    sku = form.get("sku", "").strip()
    quantity = num(form.get("quantity"))
    direction = form.get("direction", "in")
    name = form.get("name", "").strip()
    modal = _empty_entry_modal(sku, form.get("quantity", ""), name)
    modal["item_type"] = item_type
    if item_type == "part":
        _entry_part(form, modal, sku, name, quantity, direction)
    else:
        _entry_product(form, modal, sku, name, quantity, direction)
    return ("inventory.html", _page_ctx(modal_entry=modal), "库存总览", "inventory")


def _entry_product(form, modal, sku, name, quantity, direction):
    product = db.query_one("SELECT * FROM products WHERE sku = ?", (sku,)) if sku else None
    if not sku:
        modal["msg"], modal["msg_type"] = "请填写件号", "err"
    elif not quantity or quantity <= 0:
        modal["msg"], modal["msg_type"] = "数量必须大于 0", "err"
    elif product:
        row = db.query_one("SELECT quantity FROM product_stock WHERE product_id = ?", (product["id"],))
        cur = row["quantity"] if row else 0
        delta = quantity if direction == "in" else -quantity
        if cur + delta < 0:
            modal["msg"], modal["msg_type"] = f"出库数量超过当前库存（现有 {fq(cur)}）", "err"
        else:
            db.upsert_stock("product_stock", "product_id", product["id"], delta)
            db.execute(
                "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES ('product',?,?,?,?)",
                (product["id"], delta, "手动录入-入库" if direction == "in" else "手动录入-出库", sku),
            )
            modal["msg"] = f"录入成功：{product['name']} 库存 {fq(cur)} → {fq(cur + delta)}"
        modal["name"] = product["name"]
    elif name:
        existing, how = find_item_by_name("products", name)
        if existing:
            modal["msg"], modal["msg_type"] = (
                f"名称『{name}』与已有成品『{existing['name']}』（件号 {existing['sku']}）是同一物料（仅文字顺序不同），"
                f"系统已自动纠正。请用件号 {existing['sku']} 录入，或修改名称后重新提交。", "err")
            modal["name"] = existing["name"]
        else:
            pid = db.execute(
                "INSERT INTO products (sku, name, unit, spec, default_price) VALUES (?,?,'件','',NULL)",
                (sku, name),
            )
            db.upsert_stock("product_stock", "product_id", pid, quantity)
            db.execute(
                "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES ('product',?,?,'手动录入-新建成品',?)",
                (pid, quantity, sku),
            )
            product = db.query_one("SELECT * FROM products WHERE id = ?", (pid,))
            modal["msg"] = f"已新建成品 {sku}（{name}），录入库存 {fq(quantity)}"
            modal["name"] = name
    else:
        modal["msg"], modal["msg_type"] = f"件号 {sku} 在成品库中不存在，请在上方『名称』框填写名称后再次提交（将自动新建）", "err"
    if product:
        modal.update(_product_card(product))


def _entry_part(form, modal, sku, name, quantity, direction):
    # 件号可留空: 有名称时按新规则自动生成
    if not sku:
        if name:
            sku, _ = auto_part_sku(name)
        else:
            modal["msg"], modal["msg_type"] = "请填写件号，或填写『名称』由系统自动生成件号", "err"
            return
    if not quantity or quantity <= 0:
        modal["msg"], modal["msg_type"] = "数量必须大于 0", "err"
        return
    part = db.query_one("SELECT * FROM parts WHERE sku = ?", (sku,)) if sku else None
    if part:
        row = db.query_one("SELECT quantity FROM part_stock WHERE part_id = ?", (part["id"],))
        cur = row["quantity"] if row else 0
        delta = quantity if direction == "in" else -quantity
        if cur + delta < 0:
            modal["msg"], modal["msg_type"] = f"出库数量超过当前库存（现有 {fq(cur)}）", "err"
        else:
            db.upsert_stock("part_stock", "part_id", part["id"], delta)
            db.execute(
                "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES ('part',?,?,?,?)",
                (part["id"], delta, "手动录入-入库" if direction == "in" else "手动录入-出库", sku),
            )
            modal["msg"] = f"录入成功：{part['name']} 库存 {fq(cur)} → {fq(cur + delta)}"
        modal["name"] = part["name"]
    elif name:
        existing, _ = find_item_by_name("parts", name)
        if existing:
            modal["msg"], modal["msg_type"] = (
                f"名称『{name}』已存在（件号 {existing['sku']}），请直接使用该件号录入。", "err")
            modal["name"] = existing["name"]
        else:
            pid = db.execute(
                "INSERT INTO parts (sku, name, unit, part_type, lead_time_days, default_supplier_id) VALUES (?,?,'件','purchased',0,NULL)",
                (sku, name),
            )
            db.upsert_stock("part_stock", "part_id", pid, quantity)
            db.execute(
                "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES ('part',?,?,'手动录入-新建成品',?)",
                (pid, quantity, sku),
            )
            part = db.query_one("SELECT * FROM parts WHERE id = ?", (pid,))
            modal["msg"] = f"已新建零部件 {sku}（{name}），录入库存 {fq(quantity)}。默认外购件/供应周期0天，可到『零部件』页完善类型、周期与供应商。"
            modal["name"] = name
    else:
        modal["msg"], modal["msg_type"] = "请填写『名称』以新建零部件（件号可留空自动生成）", "err"
    if part:
        modal.update(_part_card(part))


def _addpart(form, query):
    """在录入弹窗里添加 BOM 映射: 成品↔零部件 (双向可用)"""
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
            """INSERT INTO bom_items (product_id, part_id, qty_per_unit) VALUES (?,?,?)
               ON CONFLICT(product_id, part_id) DO UPDATE SET qty_per_unit = excluded.qty_per_unit""",
            (product_id, part_id, qty),
        )
        conn.commit()
    finally:
        conn.close()
    if form.get("item_type") == "part":
        part = db.query_one("SELECT * FROM parts WHERE id = ?", (part_id,))
        modal = _empty_entry_modal(part["sku"], "")
        modal["item_type"] = "part"
        modal["msg"] = f"已把 {part['name']} 映射到成品（单件用量 {fq(qty)}）"
        modal.update(_part_card(part))
    else:
        product = db.query_one("SELECT * FROM products WHERE id = ?", (product_id,))
        modal = _empty_entry_modal(product["sku"], "")
        modal["msg"] = f"已为 {product['name']} 添加零部件映射"
        modal.update(_product_card(product))
    return ("inventory.html", _page_ctx(modal_entry=modal), "库存总览", "inventory")


# ---------------------------------------------------------------
# 2) 从表格文件导入成品库存 (弹窗)
# ---------------------------------------------------------------

def _decode_text(content):
    for enc in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", "replace")


def _read_xlsx(content):
    """用标准库(zipfile + xml)读取 .xlsx 第一个工作表 -> 二维字符串列表"""
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.iter(f"{{{XLSX_NS}}}si"):
                texts = [t.text or "" for t in si.iter(f"{{{XLSX_NS}}}t")]
                shared.append("".join(texts))
        sheets = sorted(
            n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)
        )
        if not sheets:
            raise ValueError("xlsx 文件中没有找到工作表")
        root = ET.fromstring(z.read(sheets[0]))
    rows_out = []
    for row in root.iter(f"{{{XLSX_NS}}}row"):
        cells = {}
        max_col = 0
        seq = 0
        for c in row.findall(f"{{{XLSX_NS}}}c"):
            ref = c.get("r", "")
            m = re.match(r"([A-Z]+)", ref)
            if m:
                col = 0
                for ch in m.group(1):
                    col = col * 26 + (ord(ch) - 64)
                col -= 1
            else:
                col = seq
            seq += 1
            t = c.get("t", "n")
            v_el = c.find(f"{{{XLSX_NS}}}v")
            is_el = c.find(f"{{{XLSX_NS}}}is")
            val = ""
            if t == "s" and v_el is not None:
                try:
                    val = shared[int(v_el.text)]
                except (ValueError, IndexError):
                    val = ""
            elif t == "inlineStr" and is_el is not None:
                val = "".join(x.text or "" for x in is_el.iter(f"{{{XLSX_NS}}}t"))
            elif v_el is not None:
                val = v_el.text or ""
            cells[col] = val
            max_col = max(max_col, col)
        rows_out.append([cells.get(i, "") for i in range(max_col + 1)])
    return rows_out


def _parse_table(filename, content):
    """读取表格 -> [{sku, name, qty}] (只取 件号/名称/库存 三列)"""
    low_name = filename.lower()
    if low_name.endswith((".csv", ".txt")):
        reader = list(csv.reader(io.StringIO(_decode_text(content))))
    elif low_name.endswith(".xlsx"):
        try:
            import openpyxl  # 若安装了官方库则优先使用

            wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            ws = wb.active
            reader = [[("" if c is None else str(c)) for c in row] for row in ws.iter_rows(values_only=True)]
        except ImportError:
            reader = _read_xlsx(content)
    else:
        raise ValueError("不支持的文件格式，请使用 CSV、文本(.txt) 或 Excel(.xlsx)")

    def find_col(keys):
        for j, c in enumerate(row_low):
            if any(k in c for k in keys):
                return j
        return None

    header_idx = sku_col = name_col = qty_col = None
    for i, row in enumerate(reader[:10]):
        row_low = [str(c).strip().lower() for c in row]
        sc = find_col(["件号", "编码", "编号", "sku", "物料号", "图号", "part no"])
        nc = find_col(["名称", "品名", "物料名称", "name"])
        qc = find_col(["库存", "数量", "现有", "结存", "qty", "stock"])
        if sc is not None and (nc is not None or qc is not None):
            header_idx, sku_col, name_col, qty_col = i, sc, nc, qc
            break
    if header_idx is None:
        raise ValueError("未在表格前 10 行找到表头（需包含『件号』『名称』『库存数量』等列名）")

    data = []
    for row in reader[header_idx + 1:]:
        width = max(sku_col, name_col if name_col is not None else 0, qty_col if qty_col is not None else 0)
        if len(row) <= width:
            continue
        sku = str(row[sku_col]).strip()
        name = str(row[name_col]).strip() if name_col is not None and len(row) > name_col else ""
        if not sku and not name:
            continue  # 件号和名称都为空才跳过 (零部件导入时件号可留空, 按名称自动生成)
        qty = None
        if qty_col is not None and len(row) > qty_col:
            try:
                qty = float(str(row[qty_col]).replace(",", "").strip())
            except ValueError:
                qty = None
        data.append({"sku": sku, "name": name, "qty": qty})
    return data


def _apply_import(rows, item_type, zero_out):
    """把表格数据覆盖写入成品或零部件库存, 返回 (created, updated, skipped, cleared)
    成品: 以表格件号为键; 零部件: 以名称为键(件号自动生成), 同名复用/跳过
    """
    is_product = item_type == "product"
    table = "products" if is_product else "parts"
    stock_table = "product_stock" if is_product else "part_stock"
    id_col = "product_id" if is_product else "part_id"
    itype = "product" if is_product else "part"
    kind_cn = "成品" if is_product else "零部件"
    created = updated = skipped = cleared = 0
    for r in rows:
        if r["qty"] is None or r["qty"] < 0:
            skipped += 1
            continue
        if is_product:
            row = db.query_one("SELECT * FROM products WHERE sku = ?", (r["sku"],))
        else:
            row = None
            if r["name"]:
                row, _ = find_item_by_name("parts", r["name"])
        if row:
            stock_row = db.query_one(f"SELECT quantity FROM {stock_table} WHERE {id_col} = ?", (row["id"],))
            cur = stock_row["quantity"] if stock_row else 0
            delta = r["qty"] - cur  # 覆盖: 直接改成表格数量
            if delta != 0:
                db.upsert_stock(stock_table, id_col, row["id"], delta)
                db.execute(
                    "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES (?,?,?,'表格导入-覆盖库存',?)",
                    (itype, row["id"], delta, row["sku"]),
                )
            updated += 1
        else:
            if not r["name"]:
                skipped += 1
                continue
            if is_product:
                existing, _ = find_item_by_name("products", r["name"])
                if existing:
                    skipped += 1  # 名称与已有成品相同(仅文字顺序不同), 不重复建档
                    continue
                pid = db.execute(
                    "INSERT INTO products (sku, name, unit, spec, default_price) VALUES (?,?,'件','',NULL)",
                    (r["sku"], r["name"]),
                )
                new_sku = r["sku"]
            else:
                new_sku, _ = auto_part_sku(r["name"])  # 零部件件号按名称自动生成
                pid = db.execute(
                    "INSERT INTO parts (sku, name, unit, part_type, lead_time_days, default_supplier_id) VALUES (?,?,'件','purchased',0,NULL)",
                    (new_sku, r["name"]),
                )
            db.upsert_stock(stock_table, id_col, pid, r["qty"])
            db.execute(
                "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES (?,?,?,'表格导入-新建成品',?)",
                (itype, pid, r["qty"], new_sku),
            )
            created += 1
    if zero_out:
        if is_product:
            file_keys = {r["sku"] for r in rows}
            items = db.query(
                """SELECT p.id, p.sku, COALESCE(s.quantity, 0) AS qty
                   FROM products p LEFT JOIN product_stock s ON s.product_id = p.id"""
            )
            for p in items:
                if p["sku"] not in file_keys and p["qty"] != 0:
                    db.upsert_stock(stock_table, id_col, p["id"], -p["qty"])
                    db.execute(
                        "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES (?,?,?,'表格导入-清零(文件外物料)',?)",
                        (itype, p["id"], -p["qty"], p["sku"]),
                    )
                    cleared += 1
        else:
            file_keys = {norm_name(r["name"]) for r in rows if r["name"]}
            items = db.query(
                """SELECT p.id, p.sku, p.name, COALESCE(s.quantity, 0) AS qty
                   FROM parts p LEFT JOIN part_stock s ON s.part_id = p.id"""
            )
            for p in items:
                if norm_name(p["name"]) not in file_keys and p["qty"] != 0:
                    db.upsert_stock(stock_table, id_col, p["id"], -p["qty"])
                    db.execute(
                        "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES (?,?,?,'表格导入-清零(文件外物料)',?)",
                        (itype, p["id"], -p["qty"], p["sku"]),
                    )
                    cleared += 1
    return created, updated, skipped, cleared


def _import(form, query):
    """表格导入 (覆盖模式): 成品或零部件, 以文件为准更新库存"""
    item_type = form.get("item_type", "product")
    if item_type not in ("product", "part"):
        item_type = "product"
    modal = {"open": True, "item_type": item_type, "error": "", "result": None}
    f = form.get("file")
    if not f or not f.get("filename"):
        modal["error"] = "请选择要导入的表格文件"
    else:
        try:
            rows = _parse_table(f["filename"], f["content"])
        except Exception as e:
            modal["error"] = f"读取表格失败：{e}"
            rows = []
        if modal["error"] == "":
            zero_out = form.get("zero_out") == "1"  # 只有勾选"覆盖模式清零"才生效
            created, updated, skipped, cleared = _apply_import(rows, item_type, zero_out)
            modal["result"] = {"total": len(rows), "created": created,
                               "updated": updated, "skipped": skipped, "cleared": cleared}
    return ("inventory.html", _page_ctx(modal_import=modal), "库存总览", "inventory")


routes = [
    ("GET", "/inventory", _list),
    ("POST", "/stock/adjust", _adjust),
    ("POST", "/stock/entry", _entry),
    ("POST", "/stock/entry/addpart", _addpart),
    ("POST", "/stock/import", _import),
]
