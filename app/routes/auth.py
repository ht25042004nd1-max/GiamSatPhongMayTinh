# ============================================================
# app/routes/auth.py — Route xác thực: đăng nhập / đăng xuất
# ============================================================
from flask import (Blueprint, render_template, redirect,
                   url_for, request, flash, session)
from flask_login import login_user, logout_user, login_required, current_user
from datetime import datetime, timedelta

from app import db
from app.models.user import User
from app.models.login_log import LoginLog

# Số lần đăng nhập sai tối đa trước khi bị khóa
MAX_FAILED_ATTEMPTS = 5

# Thời gian khóa tạm (phút)
LOCKOUT_MINUTES = 5

# Tạo Blueprint "auth"
auth_bp = Blueprint('auth', __name__)


def _ghi_log_dang_nhap(user_id, username_input, status, note=None):
    """
    Hàm nội bộ: ghi 1 bản ghi vào bảng login_logs.
    Lấy IP và User-Agent từ request HTTP hiện tại.
    """
    log = LoginLog(
        user_id        = user_id,
        username_input = username_input,
        ip_address     = request.remote_addr,        # IP của client
        user_agent     = request.headers.get('User-Agent', '')[:300],  # Trình duyệt
        status         = status,  # 'success' hoặc 'failed'
        note           = note
    )
    db.session.add(log)
    db.session.commit()


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    """
    Trang đăng nhập.
    GET  → Hiển thị form.
    POST → Xử lý thông tin đăng nhập.
    """
    # Nếu đã đăng nhập rồi, chuyển thẳng vào dashboard
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

        # --- Tìm user trong database ---
        user = User.query.filter_by(username=username).first()

        # Trường hợp 1: Username không tồn tại
        if user is None:
            _ghi_log_dang_nhap(None, username, 'failed', 'Tên đăng nhập không tồn tại')
            flash('Tên đăng nhập hoặc mật khẩu không đúng.', 'danger')
            return render_template('auth/login.html')

        # Trường hợp 2: Tài khoản đang bị khóa
        if user.is_locked():
            # Tính thời gian còn lại bị khóa
            con_lai = (user.locked_until - datetime.utcnow()).seconds // 60 + 1
            _ghi_log_dang_nhap(user.id, username, 'failed', 'Đăng nhập khi tài khoản đang bị khóa')
            flash(f'Tài khoản bị khóa tạm {LOCKOUT_MINUTES} phút do nhập sai quá nhiều lần. '
                  f'Vui lòng thử lại sau {con_lai} phút.', 'warning')
            return render_template('auth/login.html')

        # Trường hợp 3: Sai mật khẩu
        if not user.check_password(password):
            user.failed_attempts += 1

            if user.failed_attempts >= MAX_FAILED_ATTEMPTS:
                # Khóa tài khoản LOCKOUT_MINUTES phút
                user.locked_until = datetime.utcnow() + timedelta(minutes=LOCKOUT_MINUTES)
                db.session.commit()
                _ghi_log_dang_nhap(user.id, username, 'failed',
                                   f'Sai mật khẩu lần {user.failed_attempts} → Khóa tài khoản')
                flash(f'Sai mật khẩu {MAX_FAILED_ATTEMPTS} lần liên tiếp. '
                      f'Tài khoản bị khóa {LOCKOUT_MINUTES} phút.', 'danger')
            else:
                db.session.commit()
                con_lai_lan = MAX_FAILED_ATTEMPTS - user.failed_attempts
                _ghi_log_dang_nhap(user.id, username, 'failed',
                                   f'Sai mật khẩu lần {user.failed_attempts}')
                flash(f'Mật khẩu không đúng. Còn {con_lai_lan} lần thử trước khi tài khoản bị khóa.', 'danger')

            return render_template('auth/login.html')

        # Trường hợp 4: Đăng nhập THÀNH CÔNG
        # Reset bộ đếm sai và xóa thời gian khóa
        user.failed_attempts = 0
        user.locked_until    = None
        db.session.commit()

        # Tùy chọn "Ghi nhớ đăng nhập" (remember me)
        remember = request.form.get('remember') == 'on'
        login_user(user, remember=remember)

        _ghi_log_dang_nhap(user.id, username, 'success', 'Đăng nhập thành công')
        flash(f'Chào mừng, {user.display_name or user.username}!', 'success')

        # Chuyển đến trang yêu cầu ban đầu (nếu có), hoặc về dashboard
        next_page = request.args.get('next')
        return redirect(next_page or url_for('main.dashboard'))

    # GET request → Hiển thị form trống
    return render_template('auth/login.html')


@auth_bp.route('/logout')
@login_required
def logout():
    """Đăng xuất và chuyển về trang login."""
    logout_user()
    flash('Bạn đã đăng xuất thành công.', 'info')
    return redirect(url_for('auth.login'))
