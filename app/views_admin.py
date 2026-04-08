from pathlib import Path

from flask import Blueprint, flash, redirect, render_template, request, send_file, url_for

from .config import DATABASE_PATH, ROLES
from .db import execute_db, query_db
from .helpers import backup_database, common_context, current_user, export_excel_xml, mark_notification_read, require_roles
from .utils import md5_text, now_text

admin_bp = Blueprint('admin', __name__)


@admin_bp.route('/admin/users', methods=['GET', 'POST'])
@require_roles('admin')
def user_manage():
    page = max(int(request.args.get('page', '1')), 1)
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'create':
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '').strip() or '123456'
            role = request.form.get('role', '').strip()
            name = request.form.get('name', '').strip()
            group_name = request.form.get('group_name', '').strip()
            if username and role and name:
                exists = query_db('SELECT id FROM users WHERE username = ?', (username,), one=True)
                if exists:
                    return redirect(url_for('admin.user_manage', page=page, create_error='账号已存在', create_username=username, create_name=name, create_role=role, create_group_name=group_name, open_modal='create-user-modal'))
                else:
                    execute_db(
                        'INSERT INTO users (username, password, role, group_name, name, status, create_time, update_time) VALUES (?, ?, ?, ?, ?, 1, ?, ?)',
                        (username, md5_text(password), role, group_name, name, now_text(), now_text()),
                    )
                    flash('账号创建成功', 'success')
        elif action == 'toggle':
            user_id = int(request.form.get('user_id'))
            user = query_db('SELECT * FROM users WHERE id = ?', (user_id,), one=True)
            if user:
                next_status = 0 if user['status'] else 1
                execute_db('UPDATE users SET status = ?, update_time = ? WHERE id = ?', (next_status, now_text(), user_id))
                flash(f"账号已{'启用' if next_status else '禁用'}", 'success')
        elif action == 'toggle_batch':
            ids = request.form.getlist('user_ids')[:10]
            target_status = int(request.form.get('target_status', '0'))
            for user_id in ids:
                execute_db('UPDATE users SET status = ?, update_time = ? WHERE id = ?', (target_status, now_text(), int(user_id)))
            flash(f'已批量更新 {len(ids)} 个账号状态', 'success')
        elif action == 'reset_password':
            user_id = int(request.form.get('user_id'))
            execute_db('UPDATE users SET password = ?, update_time = ? WHERE id = ?', (md5_text('123456'), now_text(), user_id))
            flash('密码已重置为 123456', 'success')
        elif action == 'update_role':
            user_id = int(request.form.get('user_id'))
            role = request.form.get('role', '').strip()
            group_name = request.form.get('group_name', '').strip()
            username = request.form.get('username', '').strip()
            exists = query_db('SELECT id FROM users WHERE username = ? AND id != ?', (username, user_id), one=True)
            if exists:
                return redirect(url_for('admin.user_manage', page=page, edit_error_user_id=user_id, edit_username=username, edit_role=role, edit_group_name=group_name, open_modal=f'user-detail-{user_id}'))
            elif role in ROLES and username:
                execute_db('UPDATE users SET username = ?, role = ?, group_name = ?, update_time = ? WHERE id = ?', (username, role, group_name, now_text(), user_id))
                flash('账号角色已更新', 'success')
    users = query_db('SELECT * FROM users ORDER BY id ASC LIMIT ? OFFSET ?', (10, (page - 1) * 10))
    total = query_db('SELECT COUNT(*) AS total FROM users', one=True)['total']
    return render_template('user_manage.html', users=users, page=page, total_pages=max((total + 9) // 10, 1), create_error=(request.args.get('create_error') or '').strip(), edit_error_user_id=(request.args.get('edit_error_user_id') or '').strip(), create_form={'username': request.args.get('create_username', '').strip(), 'name': request.args.get('create_name', '').strip(), 'role': request.args.get('create_role', 'admin').strip(), 'group_name': request.args.get('create_group_name', '').strip()}, edit_form={'username': request.args.get('edit_username', '').strip(), 'role': request.args.get('edit_role', '').strip(), 'group_name': request.args.get('edit_group_name', '').strip()}, **common_context())


@admin_bp.route('/notifications/<int:notification_id>/read')
@require_roles('admin', 'operation', 'sales', 'sales_leader')
def notification_read(notification_id):
    user = current_user()
    mark_notification_read(notification_id, user['id'])
    return redirect(request.referrer or url_for('customer.dashboard'))


@admin_bp.route('/export/<string:module_name>')
@require_roles('admin')
def export_data(module_name):
    exports = {
        'customers': ('customers_export.xls', 'SELECT id, name, wechat, channel, status, create_time FROM customers ORDER BY id DESC'),
        'follows': ('follows_export.xls', 'SELECT id, customer_id, sales_id, follow_time, follow_content, status_after FROM follows ORDER BY id DESC'),
        'contracts': ('contracts_export.xls', 'SELECT id, customer_id, sales_id, contract_no, amount, status, sign_time FROM contracts ORDER BY id DESC'),
        'refunds': (
            'refunds_export.xls',
            'SELECT c.contract_no AS 合同编号, cu.name AS 客户, u.name AS 销售, c.amount AS 合同金额, r.refund_amount AS 退款金额, r.refund_time AS 时间, r.refund_reason AS 原因 '
            'FROM refunds r '
            'LEFT JOIN contracts c ON r.contract_id = c.id '
            'LEFT JOIN customers cu ON c.customer_id = cu.id '
            'LEFT JOIN users u ON r.sales_id = u.id '
            'ORDER BY r.id DESC'
        ),
        'allocations': ('allocations_export.xls', 'SELECT id, customer_id, sales_id, allocate_type, note, create_time FROM allocations ORDER BY id DESC'),
    }
    if module_name not in exports:
        flash('不支持的导出模块', 'error')
        return redirect(url_for('customer.dashboard'))
    filename, sql = exports[module_name]
    rows = query_db(sql)
    path = Path(__file__).resolve().parent.parent / filename
    headers = list(rows[0].keys()) if rows else []
    data_rows = [[row[key] for key in headers] for row in rows]
    export_excel_xml(headers, data_rows, path)
    return send_file(path, as_attachment=True)


@admin_bp.route('/backup')
@require_roles('admin')
def backup_db():
    target = backup_database(DATABASE_PATH)
    return send_file(target, as_attachment=True)
