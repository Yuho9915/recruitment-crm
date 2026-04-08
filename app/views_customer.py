from pathlib import Path
from datetime import datetime, timedelta
from urllib.parse import urlencode
from flask import Blueprint, flash, redirect, render_template, request, send_file, url_for
from werkzeug.utils import secure_filename
from .config import PER_PAGE, UPLOAD_DIR
from .db import execute_db, query_db
from .helpers import add_notification, auto_allocate_customer, common_context, current_user, generate_contract_no, require_login, require_roles, snapshot_customer
from .utils import now_text, period_range

customer_bp = Blueprint('customer', __name__)

def _scope_customer_sql(user):
    if user['role'] == 'sales':
        return ' AND c.sales_id = ? ', [user['id']]
    if user['role'] == 'sales_leader':
        return " AND (s.group_name = ? OR c.status = '公海池待分配') ", [user['group_name']]
    return '', []

def _scope_sales_ids(user):
    if user['role'] == 'sales':
        return ' AND sales_id = ? ', [user['id']]
    if user['role'] == 'sales_leader':
        return ' AND sales_id IN (SELECT id FROM users WHERE group_name = ?) ', [user['group_name']]
    return '', []


def _build_return_anchor(form):
    section = form.get('return_section', '').strip() or 'customer-edit-form'
    payload = {'saved': '1'}
    focus = form.get('focus_name', '').strip()
    if focus:
        payload['focus'] = focus
    return '#' + section + ('?' + urlencode(payload) if payload else '')


def _append_anchor(url, anchor):
    return url + anchor if anchor.startswith('#') else url


def _build_status_rows(rows):
    mapping = {row['status']: row['total'] for row in rows}
    return [
        {'status': name, 'total': mapping.get(name, 0)}
        for name in ['待跟进', '沟通中', '已成交', '已完成', '无意向/流失']
    ]


def _status_stat_field(period, selected_date):
    if selected_date or period == 'today':
        return 'c.update_time'
    return 'c.create_time'


def _project_chart_style(project_rows):
    colors = ['#34c759', '#007aff', '#ff9500', '#ff3b30', '#8e44ad', '#14b8a6', '#f97316', '#2563eb']
    if not project_rows:
        return 'background: conic-gradient(#e5e5e5 0 100%);', []
    total = sum(row['total'] for row in project_rows) or 1
    start = 0
    stops = []
    legends = []
    for idx, row in enumerate(project_rows):
        portion = (row['total'] / total) * 100
        end = start + portion
        color = colors[idx % len(colors)]
        stops.append(f'{color} {start:.2f}% {end:.2f}%')
        legends.append({'name': row['project_content'], 'total': row['total'], 'color': color})
        start = end
    return 'background: conic-gradient(' + ', '.join(stops) + ');', legends


def _shift_period(start, period, direction):
    if not start or period == 'all':
        return None
    if period == 'today':
        return start + timedelta(days=direction)
    if period == 'week':
        return start + timedelta(days=7 * direction)
    if period == 'month':
        year = start.year
        month = start.month + direction
        if month < 1:
            year -= 1
            month = 12
        elif month > 12:
            year += 1
            month = 1
        return datetime(year, month, 1)
    return None


def _resolve_metric_window(period, selected_date):
    if selected_date:
        current_start = datetime.strptime(selected_date, '%Y-%m-%d')
        current_end = current_start + timedelta(days=1)
        previous_start = current_start - timedelta(days=1)
        previous_end = current_start
        return current_start, current_end, previous_start, previous_end
    current_start, _ = period_range(period)
    if not current_start or period == 'all':
        return None, None, None, None
    if period == 'today':
        current_end = current_start + timedelta(days=1)
    elif period == 'week':
        current_end = current_start + timedelta(days=7)
    else:
        if current_start.month == 12:
            current_end = datetime(current_start.year + 1, 1, 1)
        else:
            current_end = datetime(current_start.year, current_start.month + 1, 1)
    previous_start = _shift_period(current_start, period, -1)
    previous_end = current_start
    return current_start, current_end, previous_start, previous_end


def _build_window_clause(field_name, start, end):
    if not start or not end:
        return '', []
    return f' AND {field_name} >= ? AND {field_name} < ? ', [start.strftime('%Y-%m-%d %H:%M:%S'), end.strftime('%Y-%m-%d %H:%M:%S')]


def _save_customer_profile(customer_id, customer, form, user_id):
    snapshot_customer(customer_id, user_id)
    execute_db(
        'UPDATE customers SET name = ?, wechat = ?, phone = ?, gender = ?, age = ?, channel = ?, channel_content = ?, consult_content = ?, graduate_school = ?, graduate_time = ?, major = ?, remark = ?, status = ?, update_time = ? WHERE id = ?',
        (
            form['name'], form['wechat'], form.get('phone'), form.get('gender'), form.get('age') or None,
            form['channel'], form.get('channel_content'), form['consult_content'], form.get('graduate_school'),
            form.get('graduate_time'), form.get('major'), form.get('remark'), form.get('status') or customer['status'],
            now_text(), customer_id,
        ),
    )


def _customer_form_error(customer_id, form, customer, mode, message, template_name='customer_form.html'):
    flash(message, 'error')
    return render_template(
        template_name,
        form=form,
        mode=mode,
        customer=customer,
        tags=query_db('SELECT * FROM tags WHERE customer_id = ? ORDER BY id DESC', (customer_id,)),
        follows=query_db('SELECT * FROM follows WHERE customer_id = ? ORDER BY id DESC', (customer_id,)) if template_name == 'customer_detail.html' else None,
        allocations=query_db('SELECT a.*, u.name AS sales_name, op.name AS operator_name FROM allocations a LEFT JOIN users u ON a.sales_id = u.id LEFT JOIN users op ON a.operator_id = op.id WHERE a.customer_id = ? ORDER BY a.id DESC', (customer_id,)) if template_name == 'customer_detail.html' else None,
        contract=query_db('SELECT * FROM contracts WHERE customer_id = ?', (customer_id,), one=True) if template_name == 'customer_detail.html' else None,
        auto_contract_no=generate_contract_no(customer['sales_id'] or current_user()['id']) if template_name == 'customer_detail.html' else None,
        refund_form={'contract_keyword': '', 'refund_amount': '', 'refund_time': '', 'refund_reason': '', 'error': ''} if template_name == 'customer_detail.html' else None,
        **common_context(),
    )


def _customer_edit_context(customer_id, customer, template_name='customer_form.html'):
    payload = {
        'customer': customer,
        'tags': query_db('SELECT * FROM tags WHERE customer_id = ? ORDER BY id DESC', (customer_id,)),
        **common_context(),
    }
    if template_name == 'customer_form.html':
        payload.update({'form': dict(customer), 'mode': 'edit'})
    else:
        payload.update({
            'form': dict(customer),
            'follows': query_db('SELECT * FROM follows WHERE customer_id = ? ORDER BY id DESC', (customer_id,)),
            'allocations': query_db('SELECT a.*, u.name AS sales_name, op.name AS operator_name FROM allocations a LEFT JOIN users u ON a.sales_id = u.id LEFT JOIN users op ON a.operator_id = op.id WHERE a.customer_id = ? ORDER BY a.id DESC', (customer_id,)),
            'contract': query_db('SELECT * FROM contracts WHERE customer_id = ?', (customer_id,), one=True),
            'auto_contract_no': generate_contract_no(customer['sales_id'] or current_user()['id']),
            'refund_form': {'contract_keyword': '', 'refund_amount': '', 'refund_time': '', 'refund_reason': '', 'error': ''},
        })
    return payload


def _handle_customer_edit(customer_id, customer, user_id, form, success_redirect, mode, template_name='customer_form.html'):
    if any(not form.get(k) for k in ['name', 'wechat', 'channel', 'consult_content']):
        return _customer_form_error(customer_id, form, customer, mode, '请填写所有必填字段', template_name)
    duplicate = query_db('SELECT id FROM customers WHERE wechat = ? AND id != ?', (form['wechat'], customer_id), one=True)
    if duplicate:
        return _customer_form_error(customer_id, form, customer, mode, '微信账号已存在，不能重复录入', template_name)
    _save_customer_profile(customer_id, customer, form, user_id)
    flash('客户信息已更新，并保留历史版本', 'success')
    return redirect(success_redirect)


def _calc_metric_trend(current_value, previous_value):
    current_num = float(current_value or 0)
    previous_num = float(previous_value or 0)
    if current_num == previous_num:
        return {'direction': 'flat', 'rate': None, 'show_rate': False}
    if previous_num == 0:
        if current_num == 0:
            return {'direction': 'flat', 'rate': None, 'show_rate': False}
        return {
            'direction': 'up' if current_num > 0 else 'down',
            'rate': 100.0,
            'show_rate': True,
        }
    rate = ((current_num - previous_num) / previous_num) * 100
    if rate > 0:
        return {'direction': 'up', 'rate': round(abs(rate), 1), 'show_rate': True}
    if rate < 0:
        return {'direction': 'down', 'rate': round(abs(rate), 1), 'show_rate': True}
    return {'direction': 'flat', 'rate': None, 'show_rate': False}


def _can_access_customer(user, customer):
    if user['role'] == 'admin':
        return True
    if user['role'] == 'operation':
        return customer['source_user_id'] == user['id']
    if user['role'] == 'sales':
        return customer['sales_id'] == user['id']
    if user['role'] == 'sales_leader':
        return customer['status'] == '公海池待分配' or customer['sales_group_name'] == user['group_name']
    return False


def _customer_form_values(form):
    return {
        'name': form.get('name', '').strip(),
        'wechat': form.get('wechat', '').strip(),
        'phone': form.get('phone', '').strip(),
        'gender': form.get('gender', '').strip(),
        'age': form.get('age', '').strip(),
        'channel': form.get('channel', '').strip(),
        'channel_content': form.get('channel_content', '').strip(),
        'consult_content': form.get('consult_content', '').strip(),
        'graduate_school': form.get('graduate_school', '').strip(),
        'graduate_time': form.get('graduate_time', '').strip(),
        'major': form.get('major', '').strip(),
        'remark': form.get('remark', '').strip(),
        'status': form.get('status', '').strip(),
    }


def _scoped_contract(contract_id, user):
    contract = query_db(
        'SELECT ct.*, c.source_user_id, s.group_name AS sales_group_name FROM contracts ct '
        'LEFT JOIN customers c ON ct.customer_id = c.id '
        'LEFT JOIN users s ON ct.sales_id = s.id WHERE ct.id = ?',
        (contract_id,),
        one=True,
    )
    if not contract:
        return None
    if user['role'] == 'sales' and contract['sales_id'] != user['id']:
        return None
    if user['role'] == 'sales_leader' and contract['sales_group_name'] != user['group_name']:
        return None
    if user['role'] == 'operation' and contract['source_user_id'] != user['id']:
        return None
    return contract


@customer_bp.route('/dashboard')
@require_login
def dashboard():
    user = current_user()
    period = request.args.get('period', 'today')
    channel = request.args.get('channel', '').strip()
    selected_date = request.args.get('selected_date', '').strip()
    current_start, current_end, previous_start, previous_end = _resolve_metric_window(period, selected_date)
    where = ' FROM customers c LEFT JOIN users s ON c.sales_id = s.id WHERE 1=1 '
    status_time_field = _status_stat_field(period, selected_date)
    role_sql, params = _scope_customer_sql(user)
    where += role_sql
    current_clause, current_clause_params = _build_window_clause('c.create_time', current_start, current_end)
    if current_clause:
        where += current_clause
        params += current_clause_params
    if channel:
        where += ' AND c.channel = ? '
        params.append(channel)
    total_customers = query_db('SELECT COUNT(*) AS total' + where, params, one=True)['total']
    conversion = query_db('SELECT COUNT(*) AS total, SUM(CASE WHEN c.status = "已成交" THEN 1 ELSE 0 END) AS deal_count' + where, params, one=True)
    pending_follow = query_db('SELECT COUNT(*) AS total' + where + ' AND c.status = ?', params + ['待跟进'], one=True)['total']
    lost_customers = query_db('SELECT COUNT(*) AS total' + where + ' AND c.status = ?', params + ['无意向/流失'], one=True)['total']

    sales_sql, sales_params = _scope_sales_ids(user)
    sales_current_clause, sales_current_params = _build_window_clause('create_time', current_start, current_end)
    total_amount = query_db('SELECT COALESCE(SUM(amount), 0) AS amount FROM contracts WHERE 1=1' + sales_sql + sales_current_clause, sales_params + sales_current_params, one=True)['amount']
    refund_total = query_db('SELECT COALESCE(SUM(refund_amount), 0) AS total FROM refunds WHERE 1=1' + sales_sql + sales_current_clause, sales_params + sales_current_params, one=True)['total']

    status_where = ' FROM customers c LEFT JOIN users s ON c.sales_id = s.id WHERE 1=1 ' + role_sql
    status_params = list(_scope_customer_sql(user)[1])
    status_clause, status_clause_params = _build_window_clause(status_time_field, current_start, current_end)
    if status_clause:
        status_where += status_clause
        status_params += status_clause_params
    if channel:
        status_where += ' AND c.channel = ? '
        status_params.append(channel)
    raw_status_rows = query_db('SELECT c.status, COUNT(*) AS total' + status_where + ' GROUP BY c.status', status_params)

    project_where = ' WHERE 1=1' + sales_sql + sales_current_clause
    project_rows = query_db('SELECT project_content, COUNT(*) AS total FROM contracts' + project_where + ' GROUP BY project_content ORDER BY total DESC LIMIT 8', sales_params + sales_current_params)
    pie_chart_style, project_legends = _project_chart_style(project_rows)

    prev_where = ' FROM customers c LEFT JOIN users s ON c.sales_id = s.id WHERE 1=1 '
    prev_role_sql, prev_params = _scope_customer_sql(user)
    prev_where += prev_role_sql
    prev_clause, prev_clause_params = _build_window_clause('c.create_time', previous_start, previous_end)
    if prev_clause:
        prev_where += prev_clause
        prev_params += prev_clause_params
    if channel:
        prev_where += ' AND c.channel = ? '
        prev_params.append(channel)
    prev_total_customers = query_db('SELECT COUNT(*) AS total' + prev_where, prev_params, one=True)['total']
    prev_conversion = query_db('SELECT COUNT(*) AS total, SUM(CASE WHEN c.status = "已成交" THEN 1 ELSE 0 END) AS deal_count' + prev_where, prev_params, one=True)
    prev_pending_follow = query_db('SELECT COUNT(*) AS total' + prev_where + ' AND c.status = ?', prev_params + ['待跟进'], one=True)['total']
    prev_lost_customers = query_db('SELECT COUNT(*) AS total' + prev_where + ' AND c.status = ?', prev_params + ['无意向/流失'], one=True)['total']

    sales_prev_clause, sales_prev_params = _build_window_clause('create_time', previous_start, previous_end)
    prev_total_amount = query_db('SELECT COALESCE(SUM(amount), 0) AS amount FROM contracts WHERE 1=1' + sales_sql + sales_prev_clause, sales_params + sales_prev_params, one=True)['amount']
    prev_refund_total = query_db('SELECT COALESCE(SUM(refund_amount), 0) AS total FROM refunds WHERE 1=1' + sales_sql + sales_prev_clause, sales_params + sales_prev_params, one=True)['total']

    current_conversion_rate = round(((conversion['deal_count'] or 0) / conversion['total']) * 100, 2) if conversion['total'] else 0
    prev_conversion_rate = round(((prev_conversion['deal_count'] or 0) / prev_conversion['total']) * 100, 2) if prev_conversion['total'] else 0
    metric_trends = {
        'total_customers': _calc_metric_trend(total_customers, prev_total_customers),
        'conversion_rate': _calc_metric_trend(current_conversion_rate, prev_conversion_rate),
        'total_amount': _calc_metric_trend(total_amount, prev_total_amount),
        'refund_total': _calc_metric_trend(refund_total, prev_refund_total),
        'pending_follow': _calc_metric_trend(pending_follow, prev_pending_follow),
        'lost_customers': _calc_metric_trend(lost_customers, prev_lost_customers),
    }

    return render_template('dashboard.html', total_customers=total_customers, status_rows=_build_status_rows(raw_status_rows), channel_rows=query_db('SELECT c.channel, COUNT(*) AS total' + where + ' GROUP BY c.channel ORDER BY total DESC', params), conversion_rate=current_conversion_rate, total_amount=total_amount, refund_total=refund_total, pending_follow=pending_follow, lost_customers=lost_customers, metric_trends=metric_trends, pie_chart_style=pie_chart_style, project_legends=project_legends, selected_period=period, selected_channel=channel, selected_date=selected_date, **common_context())

@customer_bp.route('/customers/new', methods=['GET', 'POST'])
@require_roles('operation', 'admin')
def customer_new():
    if request.method == 'POST':
        return redirect(url_for('customer.customer_list'))
    return redirect(url_for('customer.customer_list', open_create=1))


@customer_bp.route('/customers/<int:customer_id>/edit', methods=['GET', 'POST'])
@require_login
def customer_edit(customer_id):
    user = current_user()
    customer = query_db('SELECT c.*, s.group_name AS sales_group_name FROM customers c LEFT JOIN users s ON c.sales_id = s.id WHERE c.id = ?', (customer_id,), one=True)
    if not customer:
        flash('客户不存在', 'error')
        return redirect(url_for('customer.customer_list'))
    if not _can_access_customer(user, customer):
        flash('无权限访问该页面', 'error')
        return redirect(url_for('customer.customer_list'))
    if request.method == 'POST':
        form = _customer_form_values(request.form)
        return _handle_customer_edit(
            customer_id,
            customer,
            user['id'],
            form,
            url_for('customer.customer_detail', customer_id=customer_id),
            'edit',
            'customer_form.html',
        )
    return render_template('customer_form.html', **_customer_edit_context(customer_id, customer, 'customer_form.html'))

def _customer_list_context(user, keyword, status, channel, page, customer_create_form=None, open_create_modal=False, customer_create_errors=None):
    sql = "SELECT c.*, u.name AS sales_name, (SELECT GROUP_CONCAT(tag_name, ' / ') FROM tags t WHERE t.customer_id = c.id) AS tags FROM customers c LEFT JOIN users u ON c.sales_id = u.id LEFT JOIN users s ON c.sales_id = s.id WHERE 1=1 "
    role_sql, params = _scope_customer_sql(user)
    sql += role_sql
    if keyword:
        sql += ' AND (c.wechat LIKE ? OR c.name LIKE ?) '
        params.extend([f'%{keyword}%', f'%{keyword}%'])
    if status:
        sql += ' AND c.status = ? '
        params.append(status)
    if channel:
        sql += ' AND c.channel = ? '
        params.append(channel)
    total = query_db('SELECT COUNT(*) AS total FROM (' + sql + ') t', params, one=True)['total']
    customers = query_db(sql + ' ORDER BY c.update_time DESC, c.id DESC LIMIT ? OFFSET ?', params + [PER_PAGE, (page - 1) * PER_PAGE])
    return {
        'customers': customers,
        'filters': {'keyword': keyword, 'status': status, 'channel': channel, 'page': page},
        'total_pages': max((total + PER_PAGE - 1) // PER_PAGE, 1),
        'customer_create_form': customer_create_form or {},
        'open_create_modal': open_create_modal,
        'customer_create_errors': customer_create_errors or {},
        **common_context(),
    }


def _quick_create_errors(form):
    errors = {}
    if not form.get('name'):
        errors['name'] = '请输入姓名'
    if not form.get('wechat'):
        errors['wechat'] = '请输入微信号'
    if not form.get('channel'):
        errors['channel_create'] = '请输入获客渠道'
    if not form.get('phone'):
        errors['phone'] = '请输入手机号'
    elif not form['phone'].isdigit() or len(form['phone']) != 11:
        errors['phone'] = '手机号必须为11位数字'
    return errors


@customer_bp.route('/customers', methods=['GET', 'POST'])
@require_login
def customer_list():
    user = current_user()
    keyword = request.values.get('keyword', '').strip()
    status = request.values.get('status', '').strip()
    channel = request.values.get('channel', '').strip()
    page = max(int(request.values.get('page', '1')), 1)
    open_create_modal = request.args.get('open_create') == '1'
    if request.method == 'POST':
        if user['role'] not in ['operation', 'admin']:
            flash('无权限执行该操作', 'error')
            return redirect(url_for('customer.customer_list'))
        form = {
            'name': request.form.get('name', '').strip(),
            'wechat': request.form.get('wechat', '').strip(),
            'channel': request.form.get('channel_create', '').strip(),
            'phone': request.form.get('phone', '').strip(),
        }
        errors = _quick_create_errors(form)
        if query_db('SELECT id FROM customers WHERE wechat = ?', (form['wechat'],), one=True):
            errors['wechat'] = '微信账号已存在，不能重复录入'
        if errors:
            return render_template('customer_list.html', **_customer_list_context(user, keyword, status, channel, page, form, True, errors))
        cid = execute_db(
            'INSERT INTO customers (name,wechat,phone,channel,consult_content,status,source_user_id,create_time,update_time) VALUES (?,?,?,?,?,?,?,?,?)',
            (form['name'], form['wechat'], form['phone'], form['channel'], '客户列表快捷新增', '待跟进', user['id'], now_text(), now_text()),
        )
        auto_allocate_customer(cid, user['id'])
        flash('客户录入成功，并已自动分配销售', 'success')
        return redirect(url_for('customer.customer_list', keyword=keyword, status=status, channel=channel, page=page))
    return render_template('customer_list.html', **_customer_list_context(user, keyword, status, channel, page, open_create_modal=open_create_modal))

@customer_bp.route('/customers/<int:customer_id>', methods=['GET', 'POST'])
@require_login
def customer_detail(customer_id):
    user = current_user()
    customer = query_db('SELECT c.*, u.name AS sales_name, s.group_name AS sales_group_name FROM customers c LEFT JOIN users u ON c.sales_id = u.id LEFT JOIN users s ON c.sales_id = s.id WHERE c.id = ?', (customer_id,), one=True)
    if not customer:
        flash('客户不存在', 'error')
        return redirect(url_for('customer.customer_list'))
    if not _can_access_customer(user, customer):
        flash('无权限访问该页面', 'error')
        return render_template('customer_list.html', customers=[], filters={'keyword': '', 'status': '', 'channel': '', 'page': 1}, total_pages=1, **common_context())
    if request.method == 'POST':
        form = _customer_form_values(request.form)
        anchor = _build_return_anchor(request.form)
        return _handle_customer_edit(
            customer_id,
            customer,
            user['id'],
            form,
            _append_anchor(url_for('customer.customer_detail', customer_id=customer_id), anchor),
            'edit',
            'customer_detail.html',
        )
    return render_template('customer_detail.html', **_customer_edit_context(customer_id, customer, 'customer_detail.html'))

@customer_bp.route('/customers/<int:customer_id>/follow', methods=['POST'])
@require_roles('sales', 'admin')
def add_follow(customer_id):
    customer = query_db('SELECT status FROM customers WHERE id = ?', (customer_id,), one=True)
    next_status = request.form.get('status_after', '').strip() or (customer['status'] if customer else '待跟进')
    execute_db('INSERT INTO follows (customer_id,sales_id,follow_time,follow_content,next_follow_time,status_after,loss_reason,create_time,update_time) VALUES (?,?,?,?,?,?,?,?,?)', (customer_id, current_user()['id'], request.form.get('follow_time', '').strip(), request.form.get('follow_content', '').strip(), request.form.get('next_follow_time', '').strip(), next_status, request.form.get('loss_reason', '').strip(), now_text(), now_text()))
    execute_db('UPDATE customers SET status = ?, update_time = ?, recycle_reason = NULL WHERE id = ?', (next_status, now_text(), customer_id))
    flash('跟进记录已保存', 'success')
    return redirect(_append_anchor(url_for('customer.customer_detail', customer_id=customer_id), '#follow-records?saved=1'))


@customer_bp.route('/follows/<int:follow_id>/edit', methods=['POST'])
@require_roles('sales', 'admin')
def edit_follow(follow_id):
    follow = query_db('SELECT * FROM follows WHERE id = ?', (follow_id,), one=True)
    user = current_user()
    if not follow:
        flash('跟进记录不存在', 'error')
        return redirect(url_for('customer.customer_list'))
    if user['role'] == 'sales' and follow['sales_id'] != user['id']:
        flash('无权限编辑该跟进记录', 'error')
        return render_template('customer_detail.html', customer=query_db('SELECT c.*, u.name AS sales_name, s.group_name AS sales_group_name FROM customers c LEFT JOIN users u ON c.sales_id = u.id LEFT JOIN users s ON c.sales_id = s.id WHERE c.id = ?', (follow['customer_id'],), one=True), follows=query_db('SELECT * FROM follows WHERE customer_id = ? ORDER BY id DESC', (follow['customer_id'],)), allocations=query_db('SELECT a.*, u.name AS sales_name, op.name AS operator_name FROM allocations a LEFT JOIN users u ON a.sales_id = u.id LEFT JOIN users op ON a.operator_id = op.id WHERE a.customer_id = ? ORDER BY a.id DESC', (follow['customer_id'],)), tags=query_db('SELECT * FROM tags WHERE customer_id = ? ORDER BY id DESC', (follow['customer_id'],)), contract=query_db('SELECT * FROM contracts WHERE customer_id = ?', (follow['customer_id'],), one=True), auto_contract_no=generate_contract_no(user['id']), **common_context())
    execute_db('UPDATE follows SET follow_time = ?, follow_content = ?, next_follow_time = ?, status_after = ?, loss_reason = ?, update_time = ? WHERE id = ?', (request.form.get('follow_time', '').strip(), request.form.get('follow_content', '').strip(), request.form.get('next_follow_time', '').strip(), request.form.get('status_after', '').strip() or follow['status_after'], request.form.get('loss_reason', '').strip(), now_text(), follow_id))
    execute_db('UPDATE customers SET status = ?, update_time = ? WHERE id = ?', (request.form.get('status_after', '').strip() or follow['status_after'], now_text(), follow['customer_id']))
    flash('跟进记录已更新', 'success')
    return redirect(_append_anchor(url_for('customer.customer_detail', customer_id=follow['customer_id']), '#follow-records?saved=1'))

@customer_bp.route('/customers/<int:customer_id>/tag', methods=['POST'])
@require_roles('sales', 'admin')
def add_tag(customer_id):
    for tag_name in [x.strip() for x in request.form.get('tag_name', '').replace('，', ',').split(',') if x.strip()]:
        execute_db('INSERT INTO tags (customer_id, tag_name, create_time) VALUES (?, ?, ?)', (customer_id, tag_name, now_text()))
    flash('标签已添加', 'success')
    return redirect(url_for('customer.customer_detail', customer_id=customer_id))


@customer_bp.route('/tags/<int:tag_id>/update', methods=['POST'])
@require_roles('sales', 'admin')
def update_tag(tag_id):
    tag = query_db('SELECT * FROM tags WHERE id = ?', (tag_id,), one=True)
    if not tag:
        flash('标签不存在', 'error')
        return redirect(url_for('customer.customer_list'))
    tag_name = request.form.get('tag_name', '').strip()
    if not tag_name:
        flash('标签内容不能为空', 'error')
    else:
        execute_db('UPDATE tags SET tag_name = ? WHERE id = ?', (tag_name, tag_id))
        flash('标签已更新', 'success')
    return redirect(url_for('customer.customer_detail', customer_id=tag['customer_id']))


@customer_bp.route('/tags/<int:tag_id>/delete', methods=['POST'])
@require_roles('sales', 'admin')
def delete_tag(tag_id):
    tag = query_db('SELECT * FROM tags WHERE id = ?', (tag_id,), one=True)
    if not tag:
        flash('标签不存在', 'error')
        return redirect(url_for('customer.customer_list'))
    execute_db('DELETE FROM tags WHERE id = ?', (tag_id,))
    flash('标签已删除', 'success')
    return redirect(url_for('customer.customer_detail', customer_id=tag['customer_id']))

@customer_bp.route('/pool', methods=['GET', 'POST'])
@require_roles('sales_leader', 'admin')
def public_pool():
    page = max(int(request.args.get('page', '1')), 1)
    if request.method == 'POST':
        sales_id = int(request.form.get('sales_id'))
        customer_ids = request.form.getlist('customer_ids')[:5]
        if not customer_ids and request.form.get('customer_id'):
            customer_ids = [request.form.get('customer_id')]
        if not customer_ids:
            flash('请至少选择一位客户', 'error')
            return redirect(url_for('customer.public_pool'))
        for customer_id in customer_ids:
            execute_db('UPDATE customers SET sales_id = ?, status = ?, update_time = ?, recycle_reason = NULL WHERE id = ?', (sales_id, '待跟进', now_text(), int(customer_id)))
            execute_db('INSERT INTO allocations (customer_id, sales_id, operator_id, allocate_type, note, create_time) VALUES (?, ?, ?, ?, ?, ?)', (int(customer_id), sales_id, current_user()['id'], '手动分配', '销售组长二次分配', now_text()))
        add_notification(sales_id, f'你有 {len(customer_ids)} 位来自公海池的新客户，请及时跟进。')
        flash(f'已完成 {len(customer_ids)} 位客户的二次分配', 'success')
        return redirect(url_for('customer.public_pool'))
    sales_users = query_db("SELECT u.*, COUNT(c.id) AS customer_count FROM users u LEFT JOIN customers c ON c.sales_id = u.id AND c.status != '公海池待分配' WHERE u.role = 'sales' AND u.status = 1 GROUP BY u.id ORDER BY customer_count ASC, u.id ASC")
    pool_customers = query_db('SELECT * FROM customers WHERE status = ? ORDER BY update_time DESC, id DESC LIMIT ? OFFSET ?', ('公海池待分配', PER_PAGE, (page - 1) * PER_PAGE))
    total = query_db('SELECT COUNT(*) AS total FROM customers WHERE status = ?', ('公海池待分配',), one=True)['total']
    return render_template('public_pool.html', pool_customers=pool_customers, sales_users=sales_users, page=page, total_pages=max((total + PER_PAGE - 1) // PER_PAGE, 1), **common_context())

@customer_bp.route('/customers/<int:customer_id>/contract', methods=['POST'])
@require_roles('sales', 'admin')
def save_contract(customer_id):
    user = current_user()
    customer = query_db('SELECT * FROM customers WHERE id = ?', (customer_id,), one=True)
    existing = query_db('SELECT * FROM contracts WHERE customer_id = ?', (customer_id,), one=True)
    file_path = existing['file_path'] if existing else None
    pdf = request.files.get('pdf_file')
    delete_file = request.form.get('delete_file') == '1'
    if delete_file and file_path:
        try:
            Path(file_path).unlink(missing_ok=True)
        except Exception:
            pass
        file_path = None
    if pdf and pdf.filename:
        filename = secure_filename(pdf.filename)
        if not filename.lower().endswith('.pdf'):
            flash('仅支持上传 PDF 文件', 'error')
            return redirect(_append_anchor(url_for('customer.customer_detail', customer_id=customer_id), '#contract-attachment'))
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        file_path = str(UPLOAD_DIR / f'{customer_id}_{filename}')
        pdf.save(file_path)
    contract_no = request.form.get('contract_no', '').strip() or generate_contract_no(customer['sales_id'] or user['id'])
    duplicate = query_db('SELECT id FROM contracts WHERE contract_no = ? AND customer_id != ?', (contract_no, customer_id), one=True)
    if duplicate:
        flash('合同编号已存在', 'error')
        return redirect(_append_anchor(url_for('customer.customer_detail', customer_id=customer_id), '#contract-attachment'))
    contract_status = request.form.get('contract_status', '').strip() or ('已签' if file_path else '未签')
    if not file_path:
        contract_status = '未签'
    values = (contract_no, request.form.get('project_content', '').strip(), request.form.get('sign_time', '').strip(), request.form.get('amount', '0').strip(), request.form.get('service_period', '').strip(), contract_status, file_path)
    if existing:
        execute_db('UPDATE contracts SET contract_no = ?, project_content = ?, sign_time = ?, amount = ?, service_period = ?, status = ?, file_path = ?, update_time = ? WHERE customer_id = ?', values + (now_text(), customer_id))
    else:
        execute_db('INSERT INTO contracts (customer_id, sales_id, contract_no, project_content, sign_time, amount, service_period, status, file_path, create_time, update_time) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (customer_id, customer['sales_id'] or user['id']) + values + (now_text(), now_text()))
    execute_db('UPDATE customers SET status = ?, update_time = ? WHERE id = ?', ('已成交', now_text(), customer_id))
    flash('合同信息已保存', 'success')
    return redirect(_append_anchor(url_for('customer.customer_detail', customer_id=customer_id), '#contract-attachment?saved=1'))

@customer_bp.route('/contracts')
@require_login
def contract_list():
    user = current_user()
    contract_no = request.args.get('contract_no', '').strip()
    project_content = request.args.get('project_content', '').strip()
    sign_time = request.args.get('sign_time', '').strip()
    page = max(int(request.args.get('page', '1')), 1)
    sql = 'SELECT ct.*, c.name AS customer_name, c.wechat, u.name AS sales_name FROM contracts ct LEFT JOIN customers c ON ct.customer_id = c.id LEFT JOIN users u ON ct.sales_id = u.id LEFT JOIN users s ON ct.sales_id = s.id WHERE 1 = 1 '
    params = []
    if user['role'] == 'sales':
        sql += ' AND ct.sales_id = ? '
        params.append(user['id'])
    elif user['role'] == 'sales_leader':
        sql += ' AND s.group_name = ? '
        params.append(user['group_name'])
    elif user['role'] == 'operation':
        sql += ' AND c.source_user_id = ? '
        params.append(user['id'])
    if contract_no:
        sql += ' AND ct.contract_no LIKE ? '
        params.append(f'%{contract_no}%')
    if project_content:
        sql += ' AND ct.project_content LIKE ? '
        params.append(f'%{project_content}%')
    total = query_db('SELECT COUNT(*) AS total FROM (' + sql + ') t', params, one=True)['total']
    contracts = query_db(sql + ' ORDER BY ct.id DESC LIMIT ? OFFSET ?', params + [PER_PAGE, (page - 1) * PER_PAGE])
    return render_template('contract_list.html', contracts=contracts, filters={'contract_no': contract_no, 'project_content': project_content, 'sign_time': sign_time, 'page': page}, total_pages=max((total + PER_PAGE - 1) // PER_PAGE, 1), **common_context())


@customer_bp.route('/contracts/<int:contract_id>/download')
@require_login
def contract_download(contract_id):
    contract = _scoped_contract(contract_id, current_user())
    if not contract:
        flash('无权限下载该合同', 'error')
        return redirect(url_for('customer.contract_list'))
    if not contract['file_path'] or not Path(contract['file_path']).exists():
        flash('合同附件不存在', 'error')
        return redirect(url_for('customer.contract_list'))
    return send_file(contract['file_path'], as_attachment=True)


@customer_bp.route('/contracts/<int:contract_id>/preview')
@require_login
def contract_preview(contract_id):
    contract = _scoped_contract(contract_id, current_user())
    if not contract:
        flash('无权限预览该合同', 'error')
        return redirect(url_for('customer.contract_list'))
    if not contract['file_path'] or not Path(contract['file_path']).exists():
        flash('合同附件不存在', 'error')
        return redirect(url_for('customer.contract_list'))
    return send_file(contract['file_path'], mimetype='application/pdf', as_attachment=False)


@customer_bp.route('/refunds', methods=['GET', 'POST'])
@require_roles('admin', 'sales_leader', 'sales')
def refund_list():
    user = current_user()
    contract_keyword = request.form.get('contract_keyword', '').strip() if request.method == 'POST' else request.args.get('contract_keyword', '').strip()
    refund_form = {
        'contract_keyword': contract_keyword,
        'refund_amount': request.form.get('refund_amount', '').strip() if request.method == 'POST' else '',
        'refund_time': request.form.get('refund_time', '').strip() if request.method == 'POST' else '',
        'refund_reason': request.form.get('refund_reason', '').strip() if request.method == 'POST' else '',
        'error': '',
        'show_modal': request.method == 'POST' or request.args.get('open_modal') == '1',
    }
    if request.method == 'POST':
        contract = query_db('SELECT * FROM contracts WHERE contract_no = ?', (contract_keyword,), one=True)
        if not contract:
            refund_form['error'] = '未匹配到对应合同编号'
        else:
            refund_amount = float(request.form.get('refund_amount', '0') or 0)
            if refund_amount > float(contract['amount']):
                refund_form['error'] = '退款金额不能大于合同金额'
            else:
                values = (refund_amount, request.form.get('refund_reason', '').strip(), request.form.get('refund_time', '').strip() or now_text())
                if query_db('SELECT id FROM refunds WHERE contract_id = ?', (contract['id'],), one=True):
                    execute_db('UPDATE refunds SET refund_amount = ?, refund_reason = ?, refund_time = ? WHERE contract_id = ?', values + (contract['id'],))
                else:
                    execute_db('INSERT INTO refunds (contract_id, sales_id, refund_amount, refund_reason, refund_time, create_time) VALUES (?, ?, ?, ?, ?, ?)', (contract['id'], contract['sales_id']) + values + (now_text(),))
                leader = query_db('SELECT id FROM users WHERE role = ? AND group_name = (SELECT group_name FROM users WHERE id = ?) LIMIT 1', ('sales_leader', contract['sales_id']), one=True)
                if leader:
                    add_notification(leader['id'], f'合同 {contract["contract_no"]} 已录入退款，请及时关注。')
                flash('退款信息已保存', 'success')
                return redirect(url_for('customer.refund_list'))
    refunds_sql = 'SELECT r.*, c.contract_no, c.amount AS contract_amount, cu.name AS customer_name, u.name AS sales_name FROM refunds r LEFT JOIN contracts c ON r.contract_id = c.id LEFT JOIN customers cu ON c.customer_id = cu.id LEFT JOIN users u ON r.sales_id = u.id LEFT JOIN users s ON r.sales_id = s.id WHERE 1 = 1 '
    page = max(int(request.args.get('page', '1')), 1)
    params = []
    if user['role'] == 'sales':
        refunds_sql += ' AND r.sales_id = ? '
        params.append(user['id'])
    elif user['role'] == 'sales_leader':
        refunds_sql += ' AND s.group_name = ? '
        params.append(user['group_name'])
    matched_contract = query_db('SELECT ct.*, c.name AS customer_name FROM contracts ct LEFT JOIN customers c ON ct.customer_id = c.id WHERE ct.contract_no = ?', (contract_keyword,), one=True) if contract_keyword else None
    total = query_db('SELECT COUNT(*) AS total FROM (' + refunds_sql + ') t', params, one=True)['total']
    refunds = query_db(refunds_sql + ' ORDER BY r.id DESC LIMIT ? OFFSET ?', params + [PER_PAGE, (page - 1) * PER_PAGE])
    return render_template('refund_list.html', refunds=refunds, matched_contract=matched_contract, contract_keyword=contract_keyword, refund_form=refund_form, page=page, total_pages=max((total + PER_PAGE - 1) // PER_PAGE, 1), **common_context())
