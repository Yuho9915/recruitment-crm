import csv
import json
import os
import random
import shutil
from datetime import datetime, timedelta
from functools import wraps

from flask import flash, redirect, render_template, request, session, url_for

from .config import ALLOWED_CHANNELS, BACKUP_DIR, CONTRACT_STATUSES, PER_PAGE, ROLES, STATUS_OPTIONS, UPLOAD_DIR
from .db import execute_db, query_db
from .utils import fmt_dt, mask_text, md5_text, now_text, parse_dt, period_range


def current_user():
    uid = session.get('user_id')
    return query_db('SELECT * FROM users WHERE id = ?', (uid,), one=True) if uid else None


def add_notification(user_id, content):
    execute_db(
        'INSERT INTO notifications (user_id, content, is_read, create_time) VALUES (?, ?, 0, ?)',
        (user_id, content, now_text()),
    )


def mark_notification_read(notification_id, user_id):
    execute_db('UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?', (notification_id, user_id))


def notifications_for_user(user):
    if not user:
        return []
    return query_db('SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 8', (user['id'],))


def require_login(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            return redirect(url_for('auth.login'))
        return view(*args, **kwargs)

    return wrapped


def require_roles(*roles):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = current_user()
            if not user:
                return redirect(url_for('auth.login'))
            if user['role'] not in roles:
                flash('无权限访问该页面', 'error')
                return redirect(url_for('customer.dashboard'))
            return view(*args, **kwargs)

        return wrapped

    return decorator


def customer_scope_sql(user, alias='c', sales_alias='s'):
    if user['role'] == 'sales':
        return f' WHERE {alias}.sales_id = ? ', [user['id']]
    if user['role'] == 'sales_leader':
        return f" WHERE ({sales_alias}.group_name = ? OR {alias}.status = '公海池待分配') ", [user['group_name']]
    return '', []


def auto_allocate_customer(customer_id, operator_id):
    sales = query_db(
        """
        SELECT u.*, COUNT(c.id) AS customer_count
        FROM users u
        LEFT JOIN customers c ON c.sales_id = u.id AND c.status != '公海池待分配'
        WHERE u.role = 'sales' AND u.status = 1
        GROUP BY u.id
        ORDER BY customer_count ASC, u.id ASC
        """
    )
    if not sales:
        return None
    min_count = sales[0]['customer_count']
    targets = [row for row in sales if row['customer_count'] == min_count]
    target = random.choice(targets)
    execute_db('UPDATE customers SET sales_id = ?, status = ?, update_time = ? WHERE id = ?', (target['id'], '待跟进', now_text(), customer_id))
    execute_db(
        'INSERT INTO allocations (customer_id, sales_id, operator_id, allocate_type, note, create_time) VALUES (?, ?, ?, ?, ?, ?)',
        (customer_id, target['id'], operator_id, '自动分配', '系统按当前客户量最少分配（同量随机）', now_text()),
    )
    add_notification(target['id'], f'你有新的客户被分配，请及时跟进。客户ID：{customer_id}')
    return target


def sync_recycle_pool():
    expired = query_db(
        """
        SELECT c.*, a.create_time AS allocated_at
        FROM customers c
        JOIN allocations a ON a.customer_id = c.id
        WHERE c.status = '待跟进'
          AND c.sales_id IS NOT NULL
          AND a.id = (SELECT MAX(id) FROM allocations WHERE customer_id = c.id)
          AND NOT EXISTS (SELECT 1 FROM follows f WHERE f.customer_id = c.id)
        """
    )
    for row in expired:
        allocated_at = parse_dt(row['allocated_at'])
        if allocated_at and datetime.now() - allocated_at >= timedelta(days=3):
            execute_db(
                'UPDATE customers SET sales_id = NULL, status = ?, recycle_reason = ?, update_time = ? WHERE id = ?',
                ('公海池待分配', '3天未跟进自动回收', now_text(), row['id']),
            )
            execute_db(
                'INSERT INTO allocations (customer_id, sales_id, operator_id, allocate_type, note, create_time) VALUES (?, ?, ?, ?, ?, ?)',
                (row['id'], None, None, '自动回收', '3天未跟进自动回收至公海池', now_text()),
            )
            leaders = query_db("SELECT id FROM users WHERE role = 'sales_leader' AND status = 1")
            for leader in leaders:
                add_notification(leader['id'], f'客户 {row["name"]} 已进入公海池，请及时二次分配。')


def snapshot_customer(customer_id, operator_id):
    row = query_db('SELECT * FROM customers WHERE id = ?', (customer_id,), one=True)
    if row:
        execute_db(
            'INSERT INTO customer_versions (customer_id, operator_id, snapshot, create_time) VALUES (?, ?, ?, ?)',
            (customer_id, operator_id, json.dumps(dict(row), ensure_ascii=False), now_text()),
        )


def generate_contract_no(sales_id):
    prefix = datetime.now().strftime('%Y%m%d')
    count_row = query_db('SELECT COUNT(*) AS total FROM contracts WHERE contract_no LIKE ?', (f'{prefix}%',), one=True)
    seq = (count_row['total'] or 0) + 1
    return f'{prefix}{seq:03d}{sales_id:02d}'


def export_excel_xml(headers, rows, path):
    def cell(value):
        cell_type = 'String'
        if isinstance(value, (int, float)):
            cell_type = 'Number'
        value = '' if value is None else str(value)
        value = value.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        return f'<Cell><Data ss:Type="{cell_type}">{value}</Data></Cell>'

    body = []
    body.append('<?xml version="1.0"?>')
    body.append('<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">')
    body.append('<Worksheet ss:Name="Sheet1"><Table>')
    body.append('<Row>' + ''.join(cell(h) for h in headers) + '</Row>')
    for row in rows:
        body.append('<Row>' + ''.join(cell(v) for v in row) + '</Row>')
    body.append('</Table></Worksheet></Workbook>')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(''.join(body))


def backup_database(database_path):
    target = BACKUP_DIR / f'crm_backup_{datetime.now().strftime("%Y%m%d_%H%M%S")}.db'
    shutil.copy2(database_path, target)
    return target


def common_context():
    user = current_user()
    return {
        'current_user': user,
        'role_labels': ROLES,
        'notifications': notifications_for_user(user),
        'mask_text': mask_text,
        'channels': ALLOWED_CHANNELS,
        'statuses': STATUS_OPTIONS,
        'contract_statuses': CONTRACT_STATUSES,
        'per_page': PER_PAGE,
    }
