# -*- coding: utf-8 -*-
# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
# Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md.
"""migrations.py — 版本化数据库迁移 (替代散落的启动期 ALTER 补丁)

用法:
    import migrations; migrations.apply_all()   # 启动时调用, 幂等
新增变更时: 在 MIGRATIONS 末尾追加 (版本号, 说明, [SQL...])
SQL 使用 SQLite 语法, 由 dbcompat.translate 自动适配 PostgreSQL.
"""
import datetime
import re
import sqlite3
from transfer_cost import TRANSFER_DDL
from inventory_sync import SYNC_DDL
import decimal_sql
from contextlib import closing, contextmanager

TABLE_DDL = ('CREATE TABLE IF NOT EXISTS schema_migrations('
             'version INTEGER PRIMARY KEY, name TEXT, applied_at TEXT)')


def _conn():
    import dbcompat
    return dbcompat.get_db()


@contextmanager
def startup_lock():
    """跨进程保护所有旧版建表函数；独立连接让业务连接可照常提交。"""
    import dbcompat
    if dbcompat._PG:
        with closing(_conn()) as lock:
            lock.execute('SELECT pg_advisory_xact_lock(72872,0)')
            yield
    else:
        # 独立的空锁文件使用 SQLite 本身的跨平台锁，进程退出自动释放。
        with closing(sqlite3.connect(str(dbcompat.SQLITE_PATH) + '.init.lock', timeout=120)) as lock:
            lock.execute('BEGIN EXCLUSIVE')
            yield


def applied_versions(c):
    return {r['version'] for r in c.execute('SELECT version FROM schema_migrations')}


def _legacy_links(kind, party, prefix, done):
    # 只在升级时识别旧版自动生成的唯一关联，运行时不再从可编辑的备注推断。
    return f"""INSERT INTO order_links(order_num,bill_num,kind)
        SELECT o.num, b.num, '{kind}' FROM {kind}_porders o
        JOIN {kind}_orders b ON b.memo='由订单 ' || o.num || ' 转入 | 订单' || o.num
        WHERE o.status='{done}' AND b.num LIKE '{prefix}%' AND o.num LIKE '{prefix}D%'
          AND b.{party}=o.{party} AND b.wid=o.wid AND b.total=o.total
          AND (SELECT COUNT(*) FROM {kind}_orders x WHERE x.memo=b.memo)=1
          AND EXISTS (SELECT 1 FROM {kind}_porder_items i WHERE i.num=o.num)
          AND NOT EXISTS (SELECT pid,qty,price,COUNT(*) FROM {kind}_porder_items WHERE num=o.num GROUP BY pid,qty,price
                          EXCEPT SELECT pid,qty,price,COUNT(*) FROM {kind}_items WHERE num=b.num GROUP BY pid,qty,price)
          AND NOT EXISTS (SELECT pid,qty,price,COUNT(*) FROM {kind}_items WHERE num=b.num GROUP BY pid,qty,price
                          EXCEPT SELECT pid,qty,price,COUNT(*) FROM {kind}_porder_items WHERE num=o.num GROUP BY pid,qty,price)"""


# === 迁移清单(只增不改) =====================================================
PRODUCT_WAREHOUSE_FIELDS = [
    "ALTER TABLE products ADD COLUMN sortcode TEXT DEFAULT '0'",
    "ALTER TABLE products ADD COLUMN discont_yn INTEGER DEFAULT 0",
    "ALTER TABLE warehouses ADD COLUMN code TEXT DEFAULT ''",
    "ALTER TABLE warehouses ADD COLUMN person TEXT DEFAULT ''",
    "ALTER TABLE warehouses ADD COLUMN phone TEXT DEFAULT ''",
]

MIGRATIONS = [
    (1, 'baseline: 既有业务表结构(由 init_db/_ensure_* 建立)',
     []),  # 基线: 空操作, 仅登记
    (2, 'B1 信用额度 + 审核留痕',
     ["ALTER TABLE customers ADD COLUMN credit_limit REAL DEFAULT 0",
      'CREATE TABLE IF NOT EXISTS approval_logs(id INTEGER PRIMARY KEY AUTOINCREMENT, billnum TEXT, btype TEXT, action TEXT, level INTEGER DEFAULT 1, username TEXT, remark TEXT, ts TEXT)']),
    (3, 'B2 审批流',
     ['CREATE TABLE IF NOT EXISTS approval_flows(id INTEGER PRIMARY KEY AUTOINCREMENT, btype TEXT, level INTEGER, approver TEXT, UNIQUE(btype, level))',
      'CREATE TABLE IF NOT EXISTS bill_approvals(id INTEGER PRIMARY KEY AUTOINCREMENT, billnum TEXT, btype TEXT, level INTEGER, status TEXT, approver TEXT, ts TEXT)']),
    (4, 'B3 成本核算: FIFO批次层 + 销售成本列',
     ['CREATE TABLE IF NOT EXISTS cost_layers(id INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER, wid INTEGER, mdate TEXT, billnum TEXT, qty_remain REAL DEFAULT 0, unit_cost REAL DEFAULT 0)',
      'ALTER TABLE sale_items ADD COLUMN cost REAL DEFAULT 0']),
    (5, 'B4 批次管理',
     ['CREATE TABLE IF NOT EXISTS inv_batches(id INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER, wid INTEGER, batchno TEXT, mdate TEXT, qty_in REAL DEFAULT 0, qty_remain REAL DEFAULT 0, price REAL DEFAULT 0, billnum TEXT)',
      'CREATE TABLE IF NOT EXISTS batch_moves(id INTEGER PRIMARY KEY AUTOINCREMENT, billnum TEXT, batch_id INTEGER, pid INTEGER, qty REAL, ts TEXT)']),
    (6, 'B5 多级BOM 子件字段',
     ["ALTER TABLE boms ADD COLUMN version TEXT DEFAULT 'V1'",
      'ALTER TABLE boms ADD COLUMN scrap REAL DEFAULT 0',
      "ALTER TABLE boms ADD COLUMN substitute TEXT DEFAULT ''"]),
    (7, 'B6 阶梯价格',
     ['CREATE TABLE IF NOT EXISTS price_tiers(id INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER, min_qty REAL DEFAULT 1, price REAL DEFAULT 0)']),
    (8, 'B7 月结与凭证',
     ['CREATE TABLE IF NOT EXISTS vouchers(id INTEGER PRIMARY KEY AUTOINCREMENT, period TEXT, vno TEXT, vdate TEXT, summary TEXT, debit_acct TEXT, credit_acct TEXT, amount REAL, source TEXT, srcnum TEXT, ts TEXT)',
      'CREATE TABLE IF NOT EXISTS periods(period TEXT PRIMARY KEY, status TEXT, closed_at TEXT)']),
    (9, '序列号台账',
     ["CREATE TABLE IF NOT EXISTS serials(id INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER, wid INTEGER, sn TEXT, status TEXT DEFAULT '在库', billnum_in TEXT, mdate_in TEXT, billnum_out TEXT, mdate_out TEXT, UNIQUE(sn))"]),
    (10, '持久化令牌会话',
     ['CREATE TABLE IF NOT EXISTS auth_tokens(token TEXT PRIMARY KEY, username TEXT, realname TEXT, is_admin INTEGER DEFAULT 0, perms TEXT, created_at TEXT, expires_at TEXT)']),
    (11, '生产领料: 领料人字段',
     ["ALTER TABLE productions ADD COLUMN receiver TEXT DEFAULT ''"]),
    (12, '产品资料: CAS号字段',
     ["ALTER TABLE products ADD COLUMN cas TEXT DEFAULT ''"]),
    (13, '生产领料: 审核/反审库存回冲标记',
     ["ALTER TABLE productions ADD COLUMN stock_applied INTEGER DEFAULT 1"]),
    (14, '生产单据: 经手人字段',
     ["ALTER TABLE productions ADD COLUMN keyman TEXT DEFAULT ''"]),
    (15, '其它入库: 审核状态与库存执行标记',
     ["ALTER TABLE misc_stock ADD COLUMN audit TEXT DEFAULT '已审核'",
      "ALTER TABLE misc_stock ADD COLUMN auditor TEXT DEFAULT ''",
      "ALTER TABLE misc_stock ADD COLUMN stock_applied INTEGER DEFAULT 1"]),
    (16, '历史其它入库单: 已执行库存的标记为已审核',
     ["UPDATE misc_stock SET audit='已审核' WHERE COALESCE(stock_applied,1)=1 AND (audit IS NULL OR audit='待审核')"]),
    (17, '移动领料申请流程',
     ['CREATE TABLE IF NOT EXISTS material_requisitions(num TEXT PRIMARY KEY, work_order TEXT, dept TEXT, applicant TEXT, warehouse TEXT, status TEXT, memo TEXT, production_num TEXT, created_at TEXT, updated_at TEXT)',
      'CREATE TABLE IF NOT EXISTS material_requisition_items(id INTEGER PRIMARY KEY AUTOINCREMENT, num TEXT, pid INTEGER, pcode TEXT, pname TEXT, unit TEXT, spec TEXT, qty REAL, picked_qty REAL DEFAULT 0, price REAL DEFAULT 0, memo TEXT)',
      'CREATE TABLE IF NOT EXISTS material_requisition_logs(id INTEGER PRIMARY KEY AUTOINCREMENT, num TEXT, action TEXT, status TEXT, username TEXT, memo TEXT, created_at TEXT)']),
    (18, '移动领料审批角色与退回审计',
     ["ALTER TABLE material_requisitions ADD COLUMN dept_id INTEGER DEFAULT 0",
      "ALTER TABLE material_requisitions ADD COLUMN applicant_username TEXT DEFAULT ''",
      "ALTER TABLE material_requisitions ADD COLUMN warehouse_id INTEGER DEFAULT 0",
      "ALTER TABLE material_requisition_logs ADD COLUMN from_status TEXT DEFAULT ''",
      "ALTER TABLE material_requisition_logs ADD COLUMN to_status TEXT DEFAULT ''",
      "ALTER TABLE material_requisition_logs ADD COLUMN realname TEXT DEFAULT ''",
      'CREATE TABLE IF NOT EXISTS mobile_user_roles(id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, role_code TEXT, dept_id INTEGER DEFAULT 0, warehouse_id INTEGER DEFAULT 0)',
      "INSERT INTO mobile_user_roles(username,role_code,dept_id,warehouse_id) SELECT 'admin','admin',0,0 WHERE NOT EXISTS (SELECT 1 FROM mobile_user_roles WHERE username='admin' AND role_code='admin')"]),
    (19, '生产单据审核/反审日志',
     ['CREATE TABLE IF NOT EXISTS production_audit_logs(id INTEGER PRIMARY KEY AUTOINCREMENT, num TEXT, action TEXT, from_status TEXT, to_status TEXT, username TEXT, realname TEXT, memo TEXT, created_at TEXT)']),
    (20, '用户个人偏好',
     ['CREATE TABLE IF NOT EXISTS user_prefs(username TEXT NOT NULL, pkey TEXT NOT NULL, pvalue TEXT, PRIMARY KEY(username,pkey))']),
    (21, '生产单据与移动领料共享每日流水号',
     ['CREATE TABLE IF NOT EXISTS production_sequences(series TEXT PRIMARY KEY, last_seq BIGINT NOT NULL)',
      'CREATE INDEX IF NOT EXISTS idx_requisition_production_num ON material_requisitions(production_num)',
      'CREATE INDEX IF NOT EXISTS idx_production_audit_num ON production_audit_logs(num)']),
    (22, '生产入库实际库存流水校验值',
     ['ALTER TABLE productions ADD COLUMN receipt_moves_hash TEXT']),
    (23, '按业务类型归集销售、采购和退货，不改写历史单据',
     ["""CREATE VIEW trade_sales AS
         SELECT num,mdate,customer,wid,keyman,total,paid,paytype,memo,operator,makedate,
                custom_num,pay_account,freight,misc_fee,discount,auditor,audit
         FROM sale_orders WHERE num NOT LIKE 'CT%'
         UNION ALL
         SELECT num,mdate,CASE WHEN supplier LIKE '销售退货:%' THEN substr(supplier,6) ELSE supplier END,
                wid,keyman,-total,0,paytype,memo,operator,makedate,custom_num,pay_account,0,0,0,auditor,audit
         FROM purchase_orders WHERE num LIKE 'XT%'""",
      """CREATE VIEW trade_purchases AS
         SELECT num,mdate,supplier,wid,keyman,total,paid,paytype,memo,operator,makedate,
                custom_num,pay_account,freight,misc_fee,discount,auditor,audit
         FROM purchase_orders WHERE num NOT LIKE 'XT%' AND num NOT LIKE 'PD%' AND num NOT LIKE 'CGD%'
         UNION ALL
         SELECT num,mdate,CASE WHEN customer LIKE '采购退货:%' THEN substr(customer,6) ELSE customer END,
                wid,keyman,-total,0,paytype,memo,operator,makedate,custom_num,pay_account,0,0,0,auditor,audit
         FROM sale_orders WHERE num LIKE 'CT%'""",
      """CREATE VIEW trade_sale_items AS
         SELECT num,pid,pcode,pname,qty,price,total FROM sale_items WHERE num NOT LIKE 'CT%'
         UNION ALL SELECT num,pid,pcode,pname,-qty,price,-total FROM purchase_items WHERE num LIKE 'XT%'"""]),
    (24, '记录出库的原始成本层和批次号',
     ['CREATE TABLE IF NOT EXISTS cost_moves(billnum TEXT NOT NULL, layer_id BIGINT NOT NULL, pid INTEGER NOT NULL, wid INTEGER NOT NULL, qty REAL NOT NULL)',
      'CREATE INDEX IF NOT EXISTS idx_cost_moves_bill ON cost_moves(billnum)',
      'ALTER TABLE sale_items ADD COLUMN batchno TEXT',
      'ALTER TABLE purchase_items ADD COLUMN batchno TEXT']),
    (25, '订单与入库、出库单的唯一关联',
     ['CREATE TABLE order_links(order_num TEXT PRIMARY KEY, bill_num TEXT UNIQUE NOT NULL, kind TEXT NOT NULL)',
      _legacy_links('purchase', 'supplier', 'CG', '已入库'),
      _legacy_links('sale', 'customer', 'XS', '已出库')]),
    (26, '领料、退料与成品入库关联材料领用计划',
     ["ALTER TABLE productions ADD COLUMN plan_num TEXT DEFAULT ''",
      "ALTER TABLE misc_stock ADD COLUMN plan_num TEXT DEFAULT ''",
      "CREATE INDEX idx_production_plan ON productions(plan_num,ptype)",
      "CREATE INDEX idx_return_plan ON misc_stock(plan_num,btype)",
      "CREATE INDEX IF NOT EXISTS idx_plan_items_num ON material_plan_items(num)"]),
    (27, '补齐商品和仓库业务字段，兼容旧版容器已补列的数据库', PRODUCT_WAREHOUSE_FIELDS),
    (28, '调拨成本与批次快照，优化成本层检索', TRANSFER_DDL),
    (29, '统一库存和销售成本字段精度，兼容 PostgreSQL 原 REAL 列', []),
    (30, '补齐采购订单、销售订单和报价单报表字段',
     ["ALTER TABLE purchase_porders ADD COLUMN custom_num TEXT DEFAULT ''",
      "ALTER TABLE purchase_porders ADD COLUMN auditor TEXT DEFAULT ''",
      "ALTER TABLE sale_porders ADD COLUMN custom_num TEXT DEFAULT ''",
      "ALTER TABLE sale_porders ADD COLUMN auditor TEXT DEFAULT ''",
      "ALTER TABLE quote_orders ADD COLUMN custom_num TEXT DEFAULT ''"]),
    (31, '盘点及退货回冲凭据，库存与销售结转总成本', [
        *SYNC_DDL,
        'ALTER TABLE stock ADD COLUMN cost_amount REAL',
        'ALTER TABLE sale_items ADD COLUMN cost_amount REAL',
        'ALTER TABLE purchase_items ADD COLUMN cost_amount REAL',
        'ALTER TABLE cost_layers ADD COLUMN cost_amount REAL',
        'ALTER TABLE cost_moves ADD COLUMN cost_amount REAL',
     ]),
    (32, '兼容两种 v27 结构，标识需要库存回冲凭据的新单', [
        *PRODUCT_WAREHOUSE_FIELDS,
        'CREATE TABLE IF NOT EXISTS issue_requests(username TEXT NOT NULL, request_id TEXT NOT NULL, '
        'payload_hash TEXT NOT NULL, result TEXT, PRIMARY KEY(username,request_id))',
        'CREATE INDEX IF NOT EXISTS idx_recent_issue ON productions(ptype,mdate,wid,makedate)',
        'ALTER TABLE productions ADD COLUMN inventory_tracked INTEGER NOT NULL DEFAULT 0',
        'ALTER TABLE misc_stock ADD COLUMN inventory_tracked INTEGER NOT NULL DEFAULT 0',
        'ALTER TABLE stock_moves ADD COLUMN legacy_opening INTEGER NOT NULL DEFAULT 0',
        # 2.9.0 新建商品的期初只写流水。仅标识来源唯一、实存一致且未形成批次的原始记录。
        """UPDATE stock_moves SET legacy_opening=1
           WHERE EXISTS (SELECT 1 FROM schema_migrations WHERE version=27 AND name='生产领料请求去重及近期单据查询')
             AND btype='期初库存' AND billnum='QC'||CAST(pid AS TEXT) AND direction=1 AND qty>0 AND price>=0
             AND EXISTS (SELECT 1 FROM stock s WHERE s.pid=stock_moves.pid AND s.wid=stock_moves.wid
                         AND s.qty=stock_moves.qty AND s.price=stock_moves.price)
             AND NOT EXISTS (SELECT 1 FROM stock_moves m WHERE m.pid=stock_moves.pid AND m.wid=stock_moves.wid
                             AND m.id<>stock_moves.id)
             AND NOT EXISTS (SELECT 1 FROM inv_batches b WHERE b.pid=stock_moves.pid AND b.wid=stock_moves.wid)
             AND NOT EXISTS (SELECT 1 FROM cost_layers l WHERE l.pid=stock_moves.pid AND l.wid=stock_moves.wid)""",
     ]),
    (33, '后台月结校验期间修订号', [
        'ALTER TABLE periods ADD COLUMN revision BIGINT NOT NULL DEFAULT 0',
     ]),
    (34, '采购入库及销售出库开单请求回执', [
        'CREATE TABLE trade_requests(user_id BIGINT NOT NULL, kind TEXT NOT NULL, request_id TEXT NOT NULL, '
        'payload_hash TEXT NOT NULL, billnum TEXT UNIQUE, PRIMARY KEY(user_id,kind,request_id))',
     ]),
]


def _upgrade_cost_precision(c):
    if not c._is_pg:
        return
    for table in ('stock', 'sale_items'):
        # SQLite REAL 已是双精度，PostgreSQL 旧版 ALTER ADD COLUMN REAL 则只有单精度。
        row = c.execute("SELECT data_type FROM information_schema.columns "
                        "WHERE table_schema=current_schema() AND table_name=? AND column_name='cost'", (table,)).fetchone()
        if not row:
            raise RuntimeError(f'{table} 缺少成本字段，请核对原库结构')
        if row[0] == 'real':
            c.execute(f'ALTER TABLE {table} ALTER COLUMN cost TYPE DOUBLE PRECISION')



def _upgrade_legacy_numbers(c):
    """早期 PG 仅在建表时翻译 REAL，后补的金额和数量列可能仍为单精度。"""
    columns = {
        'products': {'price_maxin','price_sale2','price_sale3','price_sale4','price_member','lowqty','maxqty','safeqty'},
        'sale_orders': {'freight','misc_fee','discount'},
        'purchase_orders': {'freight','misc_fee','discount'},
        'customers': {'credit','credit_limit'}, 'productions': {'price'},
        'staff': {'ticheng'}, 'boms': {'scrap'},
    }
    changes = {}
    for row in c.execute("SELECT table_name,column_name FROM information_schema.columns "
                         "WHERE table_schema=current_schema() AND data_type='real'"):
        table, col = row[0], row[1]
        if col in columns.get(table, ()):
            changes.setdefault(table, []).append(col)
    views = []
    if 'sale_orders' in changes or 'purchase_orders' in changes:
        views = next(stmts for version, _, stmts in MIGRATIONS if version == 23)[:2]
        # 不级联删除。自建依赖视图阻止变更时，整个升级事务回滚。
        c.execute("DROP VIEW trade_sales, trade_purchases")
    for table, names in changes.items():
        clauses = [f'ALTER COLUMN {col} TYPE DOUBLE PRECISION USING {col}::text::double precision' for col in names]
        c.execute(f"ALTER TABLE {table} " + ", ".join(clauses))
    for view in views:
        c.execute(view)


def _apply_statement(c, sql):
    # 旧版容器、基线建表函数可能已添加部分列，先按名称核实，其他错误一律上抛。
    match = re.match(r'ALTER TABLE (\w+) ADD COLUMN (\w+) ', sql, re.I)
    if match:
        table, column = match.groups()
        if column in {r[1] for r in c.execute(f'PRAGMA table_info({table})')}:
            return
    c.execute(sql)


def apply_all():
    """DDL、业务更新与版本登记在同一事务中完成，任何错误均中止启动。"""
    with closing(_conn()) as c:
        try:
            if c._is_pg:
                c.execute('SELECT pg_advisory_xact_lock(72872,1)')
            else:
                c.execute('BEGIN IMMEDIATE')
            c.execute(TABLE_DDL)
            if c._is_pg:
                decimal_sql.install_pg(c)
            done = applied_versions(c)
            applied = []
            for ver, name, stmts in MIGRATIONS:
                if ver in done:
                    # 旧版可能把失败的补丁登记为成功。仅修复幂等的结构，不能重复变更业务数据。
                    if ver <= 22 and 27 not in done:
                        for sql in stmts:
                            if sql.startswith(('ALTER TABLE ', 'CREATE TABLE IF NOT EXISTS ', 'CREATE INDEX IF NOT EXISTS ')):
                                _apply_statement(c, sql)
                    continue
                if ver == 31 and c._is_pg:
                    _upgrade_legacy_numbers(c)
                if ver == 29:
                    _upgrade_cost_precision(c)
                for sql in stmts:
                    _apply_statement(c, sql)
                c.execute('INSERT INTO schema_migrations(version,name,applied_at) VALUES(?,?,?)',
                          (ver, name, datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
                applied.append(ver)
            c.commit()
            return applied
        except Exception:
            c.rollback()
            raise
