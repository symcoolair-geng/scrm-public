-- ============================================================
-- 制造型企业 订单-库存-出货 系统  数据库结构
-- 技术: SQLite (原型阶段) —— 表结构可平滑迁移到 PostgreSQL/MySQL
--
-- 设计原则:
--   1. 数据通过"单据"驱动: 库存的任何变动都必须记流水, 可追溯
--   2. 五大基础档案: 客户 / 成品 / 零部件 / 供应商 / BOM
--   3. 一期(核心) + 二期(预留)分节: 表先建好, 功能逐步启用
--   4. 一个订单贯穿到底: 订单 -> 明细 -> 交货 -> 扣减, 全程可查
-- ============================================================

PRAGMA foreign_keys = ON;

-- ------------------------------------------------------------
-- 一、基础档案 (一期)
-- ------------------------------------------------------------

-- 客户 (下游主机厂): 区分老客户 / 散客
CREATE TABLE IF NOT EXISTS customers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,                 -- 客户名称
    customer_type   TEXT NOT NULL DEFAULT 'small'
                    CHECK (customer_type IN ('big','small')),   -- big=老客户 small=散客
    contact_person  TEXT,                          -- 联系人
    phone           TEXT,                          -- 电话
    address         TEXT,                          -- 地址
    payment_terms   TEXT,                          -- 账期, 如 "月结30天"
    notes           TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- 成品 (工厂对外销售的物料/产品)
CREATE TABLE IF NOT EXISTS products (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    sku             TEXT NOT NULL UNIQUE,          -- 成品编码, 如 CP-001
    name            TEXT NOT NULL,                 -- 成品名称
    spec            TEXT,                          -- 规格型号
    unit            TEXT NOT NULL DEFAULT '件',    -- 单位
    default_price   REAL,                          -- 默认售价
    safety_stock    REAL NOT NULL DEFAULT 0,       -- 安全库存 (二期预警用)
    notes           TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- 供应商 (上游: 配件供应商 / 加工供应商)
CREATE TABLE IF NOT EXISTS suppliers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,                 -- 供应商名称
    supplier_type   TEXT NOT NULL DEFAULT 'parts'
                    CHECK (supplier_type IN ('parts','processing')),  -- parts=配件供应商 processing=加工供应商
    contact_person  TEXT,
    phone           TEXT,
    address         TEXT,
    notes           TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- 零部件 (组成成品的物料, 含供应周期与默认供应商)
CREATE TABLE IF NOT EXISTS parts (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    sku                 TEXT NOT NULL UNIQUE,      -- 零部件编码, 如 LJ-001
    name                TEXT NOT NULL,
    spec                TEXT,
    unit                TEXT NOT NULL DEFAULT '件',
    part_type           TEXT NOT NULL DEFAULT 'purchased'
                        CHECK (part_type IN ('purchased','processed')), -- purchased=外购件 processed=加工件
    lead_time_days      INTEGER NOT NULL DEFAULT 0,   -- 供应周期(天): 外购=采购周期, 加工=加工周期
    default_supplier_id INTEGER REFERENCES suppliers(id),  -- 默认供应商
    safety_stock        REAL NOT NULL DEFAULT 0,
    notes               TEXT,
    created_at          TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- BOM 物料清单: 一个成品由哪些零部件组成, 每件用量多少
CREATE TABLE IF NOT EXISTS bom_items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id      INTEGER NOT NULL REFERENCES products(id),
    part_id         INTEGER NOT NULL REFERENCES parts(id),
    qty_per_unit    REAL NOT NULL DEFAULT 1,       -- 每 1 件成品需要该零部件数量
    loss_rate       REAL NOT NULL DEFAULT 0,       -- 损耗率 (二期用于多扣)
    UNIQUE (product_id, part_id)
);

-- 客户件号对照表 ★核心规则:
-- 同一物料, 各客户使用不同件号; 以最大客户(厦门金龙)的件号为主件号(权重最高),
-- 成品表 sku 一律登记金龙件号; 其他客户的件号登记在此表,
-- 下订单时自动带出到订单明细的"客户件号"字段。
CREATE TABLE IF NOT EXISTS customer_part_numbers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id      INTEGER NOT NULL REFERENCES products(id),
    customer_id     INTEGER NOT NULL REFERENCES customers(id),
    customer_part_no TEXT NOT NULL,                -- 该客户对此物料的件号
    UNIQUE (product_id, customer_id)
);

-- ------------------------------------------------------------
-- 二、业务单据 (一期)
-- ------------------------------------------------------------

-- 销售订单 (来自下游主机厂)
CREATE TABLE IF NOT EXISTS sales_orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no        TEXT NOT NULL UNIQUE,          -- 订单号, 如 SO-20250101-001
    customer_id     INTEGER NOT NULL REFERENCES customers(id),
    order_date      TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    delivery_date   TEXT NOT NULL,                 -- 要求交货时间 (YYYY-MM-DD)
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','confirmed','delivered')),
                    -- pending=待确认  confirmed=已确认  delivered=已交货
    notes           TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- 订单明细: 一个订单可包含多个成品
CREATE TABLE IF NOT EXISTS order_items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id        INTEGER NOT NULL REFERENCES sales_orders(id),
    product_id      INTEGER NOT NULL REFERENCES products(id),
    quantity        REAL NOT NULL CHECK (quantity > 0),  -- 数量
    price           REAL,                          -- 成交单价
    customer_part_no TEXT,                         -- 客户件号: 登记过客户件号的自动带出, 否则=金龙主件号
    UNIQUE (order_id, product_id)
);

-- 成品库存
CREATE TABLE IF NOT EXISTS product_stock (
    product_id      INTEGER PRIMARY KEY REFERENCES products(id),
    quantity        REAL NOT NULL DEFAULT 0
);

-- 零部件库存
CREATE TABLE IF NOT EXISTS part_stock (
    part_id         INTEGER PRIMARY KEY REFERENCES parts(id),
    quantity        REAL NOT NULL DEFAULT 0
);

-- 库存流水: 所有出入库变动都必须记录 (可追溯, 防篡改)
CREATE TABLE IF NOT EXISTS stock_movements (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    item_type       TEXT NOT NULL CHECK (item_type IN ('product','part')), -- product=成品 part=零部件
    item_id         INTEGER NOT NULL,
    change_qty      REAL NOT NULL,                 -- 正数=入库, 负数=出库
    reason          TEXT NOT NULL,                 -- 如: 期初入库 / 交货出库 / 手工调整
    ref_no          TEXT,                          -- 关联单据号 (如订单号)
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- 发货单: 交货记录
CREATE TABLE IF NOT EXISTS shipments (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    shipment_no     TEXT NOT NULL UNIQUE,          -- 发货单号
    order_id        INTEGER NOT NULL REFERENCES sales_orders(id),
    shipped_date    TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    logistics_no    TEXT,                          -- 物流/快递单号
    notes           TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- 系统参数 (交期测算用): 装配周期、缓冲天数等
CREATE TABLE IF NOT EXISTS settings (
    key             TEXT PRIMARY KEY,
    value           TEXT
);

-- ------------------------------------------------------------
-- 三、二期预留表 (表已建好, 功能以后逐步启用)
--    批次/保质期、采购、外协加工、生产工单、应收款、客户跟进
-- ------------------------------------------------------------

-- 批次 (二期): 库存按批次管理, 支持保质期与先进先出(FIFO)
CREATE TABLE IF NOT EXISTS batches (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    item_type       TEXT NOT NULL CHECK (item_type IN ('product','part')),
    item_id         INTEGER NOT NULL,
    batch_no        TEXT NOT NULL,
    quantity        REAL NOT NULL DEFAULT 0,
    production_date TEXT,
    expiry_date     TEXT,
    UNIQUE (item_type, item_id, batch_no)
);

-- 采购单 (一期): 对配件供应商
CREATE TABLE IF NOT EXISTS purchase_orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    po_no           TEXT NOT NULL UNIQUE,
    supplier_id     INTEGER NOT NULL REFERENCES suppliers(id),
    part_id         INTEGER NOT NULL REFERENCES parts(id),
    quantity        REAL NOT NULL,
    price           REAL,
    order_date      TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    promise_date    TEXT,                          -- 承诺到货日
    status          TEXT NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open','partial','received','closed')),
    notes           TEXT,                          -- 备注/来源 (如 缺料自动生成)
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- 外协加工单 (一期): 对加工供应商
CREATE TABLE IF NOT EXISTS outsource_orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    os_no           TEXT NOT NULL UNIQUE,
    supplier_id     INTEGER NOT NULL REFERENCES suppliers(id),
    part_id         INTEGER NOT NULL REFERENCES parts(id),
    quantity        REAL NOT NULL,
    process_desc    TEXT,                          -- 工序说明, 如 热处理/表面处理
    promise_date    TEXT,
    status          TEXT NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open','partial','received','closed')),
    notes           TEXT,                          -- 备注/来源 (如 缺料自动生成)
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- 生产工单 (二期): 领料装配 -> 成品完工入库
CREATE TABLE IF NOT EXISTS production_orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    wo_no           TEXT NOT NULL UNIQUE,
    product_id      INTEGER NOT NULL REFERENCES products(id),
    quantity        REAL NOT NULL,
    plan_start      TEXT,
    plan_finish     TEXT,
    status          TEXT NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open','in_progress','done')),
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- 应收款 (二期): 收款与欠款管理
CREATE TABLE IF NOT EXISTS receivables (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id        INTEGER NOT NULL REFERENCES sales_orders(id),
    amount          REAL NOT NULL,                 -- 应收金额
    received        REAL NOT NULL DEFAULT 0,       -- 已收金额
    due_date        TEXT,
    status          TEXT NOT NULL DEFAULT 'unpaid'
                    CHECK (status IN ('unpaid','partial','paid')),
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- 客户跟进 (二期): SCRM 跟进记录
CREATE TABLE IF NOT EXISTS follow_ups (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id     INTEGER NOT NULL REFERENCES customers(id),
    content         TEXT NOT NULL,
    next_follow_date TEXT,
    owner           TEXT,                          -- 跟进人
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- ------------------------------------------------------------
-- 四、索引 (常用查询加速)
-- ------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_order_items_order   ON order_items(order_id);
CREATE INDEX IF NOT EXISTS idx_bom_items_product   ON bom_items(product_id);
CREATE INDEX IF NOT EXISTS idx_movements_item      ON stock_movements(item_type, item_id);
CREATE INDEX IF NOT EXISTS idx_orders_customer     ON sales_orders(customer_id);
CREATE INDEX IF NOT EXISTS idx_orders_status       ON sales_orders(status);
