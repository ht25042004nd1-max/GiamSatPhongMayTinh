# ============================================================
# app/__init__.py — Khởi tạo ứng dụng Flask (Application Factory)
# Pattern "Application Factory" giúp dễ test và mở rộng sau này
# ============================================================
import os
from flask import Flask, render_template
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from dotenv import load_dotenv

# Khởi tạo các extension dùng chung (chưa gắn vào flask_app)
db = SQLAlchemy()
login_manager = LoginManager()


def create_app():
    """
    Hàm factory tạo và cấu hình ứng dụng Flask.
    Trả về instance flask_app đã sẵn sàng chạy.
    """
    load_dotenv()

    # Đặt tên biến là flask_app (tránh trùng tên với package 'app')
    flask_app = Flask(__name__,
                      template_folder='../templates',  # thư mục chứa file HTML
                      static_folder='../static')       # thư mục chứa CSS, JS, ảnh

    # --- Cấu hình cơ bản ---
    flask_app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'dev-key-fallback')

    # Đường dẫn database SQLite (tạo tự động nếu chưa có)
    db_path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), '..', 'database', 'lab_monitor.db')
    )
    flask_app.config['SQLALCHEMY_DATABASE_URI'] = f'sqlite:///{db_path}'
    flask_app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False  # Tắt để tránh cảnh báo

    # --- Gắn extension vào flask_app ---
    db.init_app(flask_app)
    login_manager.init_app(flask_app)

    # Trang login mặc định khi chưa đăng nhập
    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'Vui lòng đăng nhập để tiếp tục.'
    login_manager.login_message_category = 'warning'

    # --- Đăng ký các Blueprint (nhóm route) ---
    from app.routes.main import main_bp
    from app.routes.auth import auth_bp
    from app.routes.roi_routes import roi_bp
    from app.routes.settings_routes import settings_bp
    from app.routes.iot_routes import iot_bp
    from app.routes.statistics_routes import stats_bp
    from app.routes.reports_routes import reports_bp

    flask_app.register_blueprint(main_bp)
    flask_app.register_blueprint(auth_bp, url_prefix='/auth')
    flask_app.register_blueprint(roi_bp)
    flask_app.register_blueprint(settings_bp)
    flask_app.register_blueprint(iot_bp)
    flask_app.register_blueprint(stats_bp)
    flask_app.register_blueprint(reports_bp)

    # --- Cấu hình Flask-Login: hàm load user theo ID từ session ---
    from app.models.user import User

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    # --- Xử lý lỗi HTTP ---
    @flask_app.errorhandler(403)
    def forbidden(e):
        return render_template('errors/403.html'), 403

    @flask_app.errorhandler(404)
    def not_found(e):
        return render_template('errors/404.html'), 404

    # --- Tạo bảng database nếu chưa tồn tại ---
    with flask_app.app_context():
        # Import models để SQLAlchemy nhận diện và tạo bảng
        import app.models

        # Đảm bảo thư mục database tồn tại
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        db.create_all()

    return flask_app
