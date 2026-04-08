from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from .db import execute_db, query_db
from .helpers import common_context
from .utils import md5_text, now_text

auth_bp = Blueprint('auth', __name__)


@auth_bp.route('/', methods=['GET'])
def index():
    return redirect(url_for('customer.dashboard' if session.get('user_id') else 'auth.login'))


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        user = query_db('SELECT * FROM users WHERE username = ?', (username,), one=True)
        if not user or user['password'] != md5_text(password):
            flash('账号或密码错误', 'error')
        elif user['status'] == 0:
            flash('账号已被禁用', 'error')
        else:
            session['user_id'] = user['id']
            flash('登录成功', 'success')
            return redirect(url_for('customer.dashboard'))
    return render_template('login.html', **common_context())


@auth_bp.route('/change-password', methods=['POST'])
def change_password():
    username = request.form.get('username', '').strip()
    old_password = request.form.get('old_password', '').strip()
    new_password = request.form.get('new_password', '').strip()
    confirm_password = request.form.get('confirm_password', '').strip()
    user = query_db('SELECT * FROM users WHERE username = ?', (username,), one=True)
    if not user or user['password'] != md5_text(old_password):
        flash('原始账号或密码错误', 'error')
    elif new_password != confirm_password:
        flash('两次新密码输入不一致', 'error')
    elif not new_password:
        flash('新密码不能为空', 'error')
    else:
        execute_db('UPDATE users SET password = ?, update_time = ? WHERE id = ?', (md5_text(new_password), now_text(), user['id']))
        flash('密码修改成功，请使用新密码登录', 'success')
    return redirect(url_for('auth.login'))


@auth_bp.route('/logout')
def logout():
    session.clear()
    flash('已退出登录', 'logout_success')
    return redirect(url_for('auth.login'))
