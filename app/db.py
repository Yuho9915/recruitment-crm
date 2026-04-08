import sqlite3
from contextlib import closing

from flask import g

from .config import DATABASE_PATH
from .utils import md5_text, now_text

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password TEXT NOT NULL,
    role TEXT NOT NULL,
    group_name TEXT,
    name TEXT NOT NULL,
    status INTEGER NOT NULL DEFAULT 1,
    create_time TEXT NOT NULL,
    update_time TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    wechat TEXT UNIQUE NOT NULL,
    phone TEXT,
    gender TEXT,
    age INTEGER,
    channel TEXT NOT NULL,
    channel_content TEXT,
    consult_content TEXT NOT NULL,
    graduate_school TEXT,
    graduate_time TEXT,
    major TEXT,
    remark TEXT,
    status TEXT NOT NULL DEFAULT '待跟进',
    sales_id INTEGER,
    source_user_id INTEGER,
    recycle_reason TEXT,
    create_time TEXT NOT NULL,
    update_time TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS customer_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL,
    operator_id INTEGER NOT NULL,
    snapshot TEXT NOT NULL,
    create_time TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS allocations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL,
    sales_id INTEGER,
    operator_id INTEGER,
    allocate_type TEXT NOT NULL,
    note TEXT,
    create_time TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS follows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL,
    sales_id INTEGER NOT NULL,
    follow_time TEXT NOT NULL,
    follow_content TEXT NOT NULL,
    next_follow_time TEXT,
    status_after TEXT,
    loss_reason TEXT,
    create_time TEXT NOT NULL,
    update_time TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contracts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER UNIQUE NOT NULL,
    sales_id INTEGER NOT NULL,
    contract_no TEXT UNIQUE NOT NULL,
    project_content TEXT NOT NULL,
    sign_time TEXT NOT NULL,
    amount REAL NOT NULL,
    service_period TEXT,
    status TEXT NOT NULL,
    file_path TEXT,
    create_time TEXT NOT NULL,
    update_time TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS refunds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER UNIQUE NOT NULL,
    sales_id INTEGER NOT NULL,
    refund_amount REAL NOT NULL,
    refund_reason TEXT,
    refund_time TEXT NOT NULL,
    create_time TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL,
    tag_name TEXT NOT NULL,
    create_time TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    content TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0,
    create_time TEXT NOT NULL
);
"""


def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DATABASE_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


def query_db(query, params=(), one=False):
    cur = get_db().execute(query, params)
    rows = cur.fetchall()
    cur.close()
    return (rows[0] if rows else None) if one else rows


def execute_db(query, params=()):
    db = get_db()
    cur = db.execute(query, params)
    db.commit()
    lastrowid = cur.lastrowid
    cur.close()
    return lastrowid


def init_db():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATABASE_PATH)) as conn:
        conn.executescript(SCHEMA)
        conn.commit()
        created = now_text()
        existing = conn.execute('SELECT COUNT(*) FROM users').fetchone()[0]
        if existing == 0:
            seed_users = [
                ('admin', md5_text('123456'), 'admin', '', '系统管理员', 1, created, created),
                ('operation1', md5_text('123456'), 'operation', '', '运营专员', 1, created, created),
                ('leader1', md5_text('123456'), 'sales_leader', '一组', '销售组长', 1, created, created),
                ('sales1', md5_text('123456'), 'sales', '一组', '销售顾问A', 1, created, created),
                ('sales2', md5_text('123456'), 'sales', '一组', '销售顾问B', 1, created, created),
            ]
            conn.executemany(
                'INSERT INTO users (username, password, role, group_name, name, status, create_time, update_time) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                seed_users,
            )
        # 公海池演示数据固定补齐 pool_mock_01 ~ pool_mock_20，保证分页与分配演示稳定。
        # 这里不能按现有数量直接续号；若中间编号已存在但数量不足，继续追加会命中同名 wechat 唯一约束。
        existing_pool_wechats = {
            row[0]
            for row in conn.execute("SELECT wechat FROM customers WHERE wechat LIKE 'pool_mock_%'").fetchall()
        }
        missing_indexes = [
            i for i in range(1, 21)
            if f'pool_mock_{i:02d}' not in existing_pool_wechats
        ]
        if missing_indexes:
            seed_customers = [
                (f'公海测试客户{i:02d}', f'pool_mock_{i:02d}', f'1380000{i:04d}', '女' if i % 2 else '男', 22 + i % 5, '小红书' if i % 2 else '抖音', f'模拟来源内容{i}', f'公海池模拟咨询内容{i}', '测试大学', '2024-06-01', '市场营销', '用于分页与展示测试', '公海池待分配', None, 1, '系统初始化测试数据', created, created)
                for i in missing_indexes
            ]
            conn.executemany(
                'INSERT INTO customers (name,wechat,phone,gender,age,channel,channel_content,consult_content,graduate_school,graduate_time,major,remark,status,sales_id,source_user_id,recycle_reason,create_time,update_time) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                seed_customers,
            )
        conn.commit()


def close_db(exception=None):
    db = g.pop('db', None)
    if db is not None:
        db.close()
