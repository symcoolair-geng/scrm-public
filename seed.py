# -*- coding: utf-8 -*-
"""示例数据: 首次运行时自动导入 (公开版: 全部为虚构数据, 不含任何真实业务信息)

件号规则演示:
    - 成品一律以主件号(最大客户的标准件号)登记 (如 10001);
    - 其他客户件号登记在 customer_part_numbers 对照表 (如 客户B -> 20001);
    - 下订单时系统自动带出客户件号;
    - 零部件件号按名称自动生成 (拼音缩写+序号, 如 djp01)。

重置方法: 删除 data/scrm.db 后重新启动系统即可。
"""
import db
from util import after_days, auto_part_sku


def seed_if_empty():
    # 系统参数 (幂等, 每次都确保存在): 装配周期 2 天, 缓冲 0 天
    db.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('assembly_days','2')")
    db.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('buffer_days','0')")

    n = db.query("SELECT COUNT(*) AS c FROM customers")[0]["c"]
    if n > 0:
        return
    print("首次运行: 正在导入虚构示例数据 (公开版, 可放心体验) ...")

    # ---------- 客户 (虚构) ----------
    db.execute(
        "INSERT INTO customers (name, customer_type, contact_person, phone, payment_terms) VALUES (?,?,?,?,?)",
        ("客户A公司", "big", "王经理", "13800000001", "月结30天"),
    )
    db.execute(
        "INSERT INTO customers (name, customer_type, contact_person, phone, payment_terms) VALUES (?,?,?,?,?)",
        ("客户B公司", "big", "李经理", "13800000002", "月结60天"),
    )
    db.execute(
        "INSERT INTO customers (name, customer_type, contact_person, phone) VALUES (?,?,?,?)",
        ("示例维修店甲", "small", "陈老板", "13911110001"),
    )
    db.execute(
        "INSERT INTO customers (name, customer_type, contact_person, phone) VALUES (?,?,?,?)",
        ("示例汽配门店乙", "small", "刘姐", "13911110002"),
    )
    db.execute(
        "INSERT INTO customers (name, customer_type, contact_person, phone) VALUES (?,?,?,?)",
        ("示例维修点丙", "small", "周师傅", "13911110003"),
    )

    # ---------- 供应商 (虚构) ----------
    db.execute(
        "INSERT INTO suppliers (name, supplier_type, contact_person, phone) VALUES (?,?,?,?)",
        ("示例镜片配件厂", "parts", "孙厂长", "13722220001"),
    )
    db.execute(
        "INSERT INTO suppliers (name, supplier_type, contact_person, phone) VALUES (?,?,?,?)",
        ("示例电机配件厂", "parts", "赵工", "13722220002"),
    )
    db.execute(
        "INSERT INTO suppliers (name, supplier_type, contact_person, phone) VALUES (?,?,?,?)",
        ("示例表面处理厂", "processing", "钱师傅", "13722220003"),
    )

    # ---------- 成品 (主件号 = 最大客户标准件号, 虚构) ----------
    db.execute(
        "INSERT INTO products (sku, name, spec, unit, default_price) VALUES (?,?,?,?,?)",
        ("10001", "示例电动外后视镜总成(左侧)", "示例车型 电动电镀", "个", 350),
    )
    db.execute(
        "INSERT INTO products (sku, name, spec, unit, default_price) VALUES (?,?,?,?,?)",
        ("10002", "示例电动外后视镜总成(右侧)", "示例车型 电动电镀", "个", 350),
    )

    # ---------- 零部件 (件号按新规则自动生成: 开头词组首字母+末尾词组拼音缩写+序号) ----------
    part_defs = [
        ("电动外后视镜镜片(左)", "示例 左", "片", "purchased", 5, 1),
        ("电动外后视镜壳体(左)", "示例 左 电镀", "件", "processed", 10, 3),
        ("电动调节电机(左)", "示例 左", "台", "purchased", 7, 2),
        ("电动外后视镜镜片(右)", "示例 右", "片", "purchased", 5, 1),
        ("电动外后视镜壳体(右)", "示例 右 电镀", "件", "processed", 10, 3),
        ("电动调节电机(右)", "示例 右", "台", "purchased", 7, 2),
    ]
    for name, spec, unit, ptype, lead, supplier in part_defs:
        sku, _ = auto_part_sku(name)
        db.execute(
            "INSERT INTO parts (sku, name, spec, unit, part_type, lead_time_days, default_supplier_id) VALUES (?,?,?,?,?,?,?)",
            (sku, name, spec, unit, ptype, lead, supplier),
        )

    # ---------- BOM: 1 个总成 = 镜片1 + 壳体1 + 电机1 ----------
    db.execute("INSERT INTO bom_items (product_id, part_id, qty_per_unit) VALUES (1,1,1)")
    db.execute("INSERT INTO bom_items (product_id, part_id, qty_per_unit) VALUES (1,2,1)")
    db.execute("INSERT INTO bom_items (product_id, part_id, qty_per_unit) VALUES (1,3,1)")
    db.execute("INSERT INTO bom_items (product_id, part_id, qty_per_unit) VALUES (2,4,1)")
    db.execute("INSERT INTO bom_items (product_id, part_id, qty_per_unit) VALUES (2,5,1)")
    db.execute("INSERT INTO bom_items (product_id, part_id, qty_per_unit) VALUES (2,6,1)")

    # ---------- 客户件号对照 (以主件号为基准) ----------
    db.execute(
        "INSERT INTO customer_part_numbers (product_id, customer_id, customer_part_no) VALUES (1,2,'20001')"
    )
    db.execute(
        "INSERT INTO customer_part_numbers (product_id, customer_id, customer_part_no) VALUES (2,2,'20002')"
    )
    db.execute(
        "INSERT INTO customer_part_numbers (product_id, customer_id, customer_part_no) VALUES (1,3,'XM-A1')"
    )

    # ---------- 期初库存 (虚构) ----------
    # 成品: 左侧 1500; 右侧只有 100 (演示"库存不足" -> 需生产)
    for pid, qty in ((1, 1500), (2, 100)):
        db.upsert_stock("product_stock", "product_id", pid, qty)
        db.execute(
            "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES ('product',?,?,'期初入库',?)",
            (pid, qty, "期初"),
        )
    # 零部件: 右侧镜片只 400、壳体只 300 (演示"零部件缺料" -> 生成采购/外协单)
    for pid, qty in ((1, 3000), (2, 2500), (3, 2600), (4, 400), (5, 300), (6, 2200)):
        db.upsert_stock("part_stock", "part_id", pid, qty)
        db.execute(
            "INSERT INTO stock_movements (item_type, item_id, change_qty, reason, ref_no) VALUES ('part',?,?,'期初入库',?)",
            (pid, qty, "期初"),
        )

    # ---------- 订单 (虚构) ----------
    # 订单1 (客户A): 左侧600 + 右侧600, 14天后交货 -> 右侧库存不足(只100) 演示拦截
    oid = db.execute(
        "INSERT INTO sales_orders (order_no, customer_id, delivery_date, status) VALUES (?,?,?,?)",
        ("SO-DEMO-001", 1, after_days(14), "confirmed"),
    )
    db.execute(
        "INSERT INTO order_items (order_id, product_id, quantity, price, customer_part_no) VALUES (?,?,?,?,?)",
        (oid, 1, 600, 350, "10001"),
    )
    db.execute(
        "INSERT INTO order_items (order_id, product_id, quantity, price, customer_part_no) VALUES (?,?,?,?,?)",
        (oid, 2, 600, 350, "10002"),
    )
    # 订单2 (客户B): 左侧200, 14天后交货 -> 客户件号自动带出 20001
    oid = db.execute(
        "INSERT INTO sales_orders (order_no, customer_id, delivery_date, status) VALUES (?,?,?,?)",
        ("SO-DEMO-002", 2, after_days(14), "confirmed"),
    )
    db.execute(
        "INSERT INTO order_items (order_id, product_id, quantity, price, customer_part_no) VALUES (?,?,?,?,?)",
        (oid, 1, 200, 355, "20001"),
    )
    # 订单3 (示例汽配门店乙): 右侧10, 2天后交货 -> 库存充足
    oid = db.execute(
        "INSERT INTO sales_orders (order_no, customer_id, delivery_date, status) VALUES (?,?,?,?)",
        ("SO-DEMO-003", 4, after_days(2), "confirmed"),
    )
    db.execute(
        "INSERT INTO order_items (order_id, product_id, quantity, price, customer_part_no) VALUES (?,?,?,?,?)",
        (oid, 2, 10, 370, "10002"),
    )
    # 订单4 (示例维修店甲): 左侧5, 已逾期2天 -> 演示逾期提醒 + 可交货
    oid = db.execute(
        "INSERT INTO sales_orders (order_no, customer_id, delivery_date, status) VALUES (?,?,?,?)",
        ("SO-DEMO-004", 3, after_days(-2), "pending"),
    )
    db.execute(
        "INSERT INTO order_items (order_id, product_id, quantity, price, customer_part_no) VALUES (?,?,?,?,?)",
        (oid, 1, 5, 380, "XM-A1"),
    )

    print("示例数据导入完成。")
