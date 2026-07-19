# ============================================================
# app/routes/main.py — Route chính: các trang của hệ thống
# ============================================================
import os
from flask import (Blueprint, render_template, Response,
                   redirect, url_for, jsonify, request, flash)
from flask_login import login_required, current_user
from app.utils.decorators import admin_required

main_bp = Blueprint('main', __name__)

# ─── Lazy-import camera service để tránh khởi động sớm ────
# Camera chỉ khởi động khi có request đầu tiên đến /video_feed
_camera_started = False

def _get_camera():
    """Trả về camera singleton, khởi động nếu chưa chạy."""
    global _camera_started
    from app.services.camera_service import camera

    if not _camera_started:
        # Đường dẫn video fallback (đặt trong thư mục static/sample/)
        fallback = os.path.join(
            os.path.dirname(__file__), '..', '..', 'static', 'sample', 'sample.mp4'
        )
        fallback = os.path.abspath(fallback)
        source = int(os.getenv('CAMERA_SOURCE', 0))
        camera.start(source=source, fallback_video=fallback)
        _camera_started = True

    return camera


# ─────────────────────────────────────────────────────────
# 1. Trang chủ → chuyển về Dashboard
# ─────────────────────────────────────────────────────────
@main_bp.route('/')
def index():
    """Trang gốc — chuyển hướng đến dashboard."""
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    return redirect(url_for('auth.login'))


# ─────────────────────────────────────────────────────────
# Health check — dùng cho login page ping trạng thái server
# ─────────────────────────────────────────────────────────
@main_bp.route('/health')
def health_check():
    """Endpoint kiểm tra server còn sống không (không yêu cầu đăng nhập)."""
    try:
        from app import db
        db.session.execute(db.text('SELECT 1'))
        return jsonify({'status': 'ok', 'db': 'ok'}), 200
    except Exception as e:
        return jsonify({'status': 'degraded', 'error': str(e)}), 503


# ─────────────────────────────────────────────────────────
# 2. Dashboard (trang tổng quan)
# ─────────────────────────────────────────────────────────
@main_bp.route('/dashboard')
@login_required
def dashboard():
    """Trang Dashboard: hiển thị tổng quan thống kê và trạng thái hệ thống."""
    return render_template('dashboard.html', active_page='dashboard')


# ─────────────────────────────────────────────────────────
# 3. Giám sát trực tiếp
# ─────────────────────────────────────────────────────────
@main_bp.route('/monitor')
@login_required
def monitor():
    """Trang Giám sát trực tiếp: hiển thị video từ camera."""
    return render_template('monitor.html', active_page='monitor')


@main_bp.route('/video_feed')
@login_required
def video_feed():
    """
    Route stream video dạng MJPEG.
    Browser liên tục nhận frame từ endpoint này (dùng <img src="/video_feed">).
    MJPEG = gửi nhiều ảnh JPEG liên tiếp qua 1 HTTP response không đóng.
    """
    cam = _get_camera()

    def generate():
        while True:
            frame_bytes = cam.get_frame()
            # Định dạng multipart/x-mixed-replace: mỗi frame là 1 "part"
            yield (b'--frame\r\n'
                   b'Content-Type: image/jpeg\r\n\r\n'
                   + frame_bytes +
                   b'\r\n')

    return Response(
        generate(),
        mimetype='multipart/x-mixed-replace; boundary=frame'
    )


@main_bp.route('/camera_status')
@login_required
def camera_status():
    """
    API trả về trạng thái camera dạng JSON.
    Frontend gọi mỗi giây để cập nhật FPS, thời gian, trạng thái.
    """
    cam = _get_camera()
    return jsonify(cam.get_status())


# ─────────────────────────────────────────────────────────
# 4. Cấu hình ROI
# ─────────────────────────────────────────────────────────
@main_bp.route('/roi')
@login_required
@admin_required
def roi():
    """Trang cấu hình vùng quan sát ROI — chỉ Admin."""
    return render_template('roi.html', active_page='roi')


# ─────────────────────────────────────────────────────────
# 5. Cảnh báo
# ─────────────────────────────────────────────────────────
@main_bp.route('/alerts')
@login_required
def alerts():
    """Trang lịch sử cảnh báo."""
    return render_template('alerts.html', active_page='alerts')


# ─────────────────────────────────────────────────────────
# 6. Thống kê
# ─────────────────────────────────────────────────────────
@main_bp.route('/statistics')
@login_required
def statistics():
    """Trang thống kê."""
    return render_template('statistics.html', active_page='statistics')


# ─────────────────────────────────────────────────────────
# 7. Báo cáo
# ─────────────────────────────────────────────────────────
@main_bp.route('/reports')
@login_required
def reports():
    """Trang xuất báo cáo PDF."""
    return render_template('reports.html', active_page='reports')


# ─────────────────────────────────────────────────────────
# 8. Cấu hình hệ thống
# ─────────────────────────────────────────────────────────
@main_bp.route('/settings')
@login_required
@admin_required
def settings():
    """Trang cấu hình hệ thống — chỉ Admin."""
    return render_template('settings.html', active_page='settings')


# ─────────────────────────────────────────────────────────
# 9. Quản lý tài khoản
# ─────────────────────────────────────────────────────────
@main_bp.route('/accounts')
@login_required
@admin_required
def accounts():
    """Trang quản lý tài khoản người dùng — chỉ Admin."""
    from app.models.user import User
    users = User.query.order_by(User.id.desc()).all()
    return render_template('accounts.html', users=users, active_page='accounts')


@main_bp.route('/accounts/create', methods=['POST'])
@login_required
@admin_required
def create_account():
    """Tạo tài khoản người dùng mới."""
    from app import db
    from app.models.user import User

    username = request.form.get('username', '').strip().lower()
    password = request.form.get('password', '')
    display_name = request.form.get('display_name', '').strip()
    email = request.form.get('email', '').strip()
    phone = request.form.get('phone', '').strip()
    role = request.form.get('role', 'monitor')

    if not username or not password:
        flash('Tên đăng nhập và mật khẩu không được để trống.', 'danger')
        return redirect(url_for('main.accounts'))

    # Kiểm tra trùng tên đăng nhập
    existing_user = User.query.filter_by(username=username).first()
    if existing_user:
        flash(f'Tên đăng nhập "{username}" đã tồn tại.', 'danger')
        return redirect(url_for('main.accounts'))

    # Kiểm tra trùng email (nếu có nhập)
    if email:
        existing_email = User.query.filter_by(email=email).first()
        if existing_email:
            flash(f'Email "{email}" đã được sử dụng.', 'danger')
            return redirect(url_for('main.accounts'))

    # Tạo user mới
    user = User(
        username=username,
        display_name=display_name or None,
        email=email or None,
        phone=phone or None,
        role=role
    )
    user.set_password(password)

    try:
        db.session.add(user)
        db.session.commit()
        flash(f'Tạo tài khoản "{username}" thành công!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Lỗi tạo tài khoản: {str(e)}', 'danger')

    return redirect(url_for('main.accounts'))


@main_bp.route('/accounts/edit/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def edit_account(user_id):
    """Chỉnh sửa thông tin tài khoản."""
    from app import db
    from app.models.user import User

    user = User.query.get_or_404(user_id)

    # Không cho phép tự đổi vai trò của mình từ admin sang monitor
    role = request.form.get('role', user.role)
    if user.id == current_user.id and role != 'admin' and user.role == 'admin':
        flash('Bạn không thể tự hạ quyền giám sát (role) của chính mình.', 'warning')
        role = 'admin'

    display_name = request.form.get('display_name', '').strip()
    email = request.form.get('email', '').strip()
    phone = request.form.get('phone', '').strip()

    # Kiểm tra email trùng
    if email and email != user.email:
        existing_email = User.query.filter_by(email=email).first()
        if existing_email:
            flash(f'Email "{email}" đã được sử dụng bởi tài khoản khác.', 'danger')
            return redirect(url_for('main.accounts'))

    user.display_name = display_name or None
    user.email = email or None
    user.phone = phone or None
    user.role = role

    try:
        db.session.commit()
        flash(f'Cập nhật tài khoản "{user.username}" thành công!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Lỗi cập nhật: {str(e)}', 'danger')

    return redirect(url_for('main.accounts'))


@main_bp.route('/accounts/reset_password/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def reset_password(user_id):
    """Đặt lại mật khẩu cho tài khoản."""
    from app import db
    from app.models.user import User

    user = User.query.get_or_404(user_id)
    password = request.form.get('password', '')

    if not password:
        flash('Mật khẩu mới không được để trống.', 'danger')
        return redirect(url_for('main.accounts'))

    user.set_password(password)

    try:
        db.session.commit()
        flash(f'Đã đặt lại mật khẩu cho tài khoản "{user.username}" thành công!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Lỗi đặt lại mật khẩu: {str(e)}', 'danger')

    return redirect(url_for('main.accounts'))


@main_bp.route('/accounts/unlock/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def unlock_account(user_id):
    """Mở khóa tài khoản bị khóa tạm."""
    from app import db
    from app.models.user import User

    user = User.query.get_or_404(user_id)
    user.failed_attempts = 0
    user.locked_until = None

    try:
        db.session.commit()
        flash(f'Đã mở khóa thành công cho tài khoản "{user.username}"!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Lỗi mở khóa: {str(e)}', 'danger')

    return redirect(url_for('main.accounts'))


@main_bp.route('/accounts/delete/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def delete_account(user_id):
    """Xóa tài khoản người dùng."""
    from app import db
    from app.models.user import User

    user = User.query.get_or_404(user_id)

    # Chặn tự xóa chính mình
    if user.id == current_user.id:
        flash('Bạn không thể tự xóa tài khoản của chính mình khi đang đăng nhập.', 'danger')
        return redirect(url_for('main.accounts'))

    # Chặn xóa tài khoản admin mặc định để tránh mất quyền quản trị hoàn toàn
    if user.username == 'admin':
        flash('Không được phép xóa tài khoản admin mặc định hệ thống.', 'danger')
        return redirect(url_for('main.accounts'))

    try:
        db.session.delete(user)
        db.session.commit()
        flash(f'Đã xóa tài khoản "{user.username}" khỏi hệ thống.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Lỗi xóa tài khoản: {str(e)}', 'danger')

    return redirect(url_for('main.accounts'))


# ─────────────────────────────────────────────────────────
# 10. Quản lý thiết bị IoT
# ─────────────────────────────────────────────────────────
@main_bp.route('/iot')
@login_required
@admin_required
def iot():
    """Trang quản lý thiết bị IoT — chỉ Admin."""
    return render_template('iot.html', active_page='iot')

