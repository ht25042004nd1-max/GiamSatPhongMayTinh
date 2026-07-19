# ============================================================
# app/routes/settings_routes.py — Routes cho trang Cấu hình
# ============================================================
from flask import Blueprint, request, jsonify, render_template
from flask_login import login_required
from app.utils.decorators import admin_required

settings_bp = Blueprint('settings_api', __name__, url_prefix='/api/settings')


# ── Lấy tất cả settings hiện tại ──────────────────────────
@settings_bp.route('', methods=['GET'])
@login_required
@admin_required
def get_settings():
    """Lấy toàn bộ settings hiện tại (không trả về token thật)."""
    from app.models.setting import SystemSetting
    import os

    token   = SystemSetting.get('telegram_token') or os.getenv('TELEGRAM_BOT_TOKEN', '')
    chat_id = SystemSetting.get('telegram_chat_id') or os.getenv('TELEGRAM_CHAT_ID', '')

    return jsonify({
        # Token: chỉ trả về dạng masked để tránh lộ
        'telegram_token':    ('*' * (len(token) - 6) + token[-6:]) if len(token) > 6 else ('*' * len(token)),
        'telegram_chat_id':  chat_id,
        'telegram_enabled':  SystemSetting.get_bool('telegram_enabled', False),
        'telegram_hour_from': SystemSetting.get_int('telegram_hour_from', 0),
        'telegram_hour_to':   SystemSetting.get_int('telegram_hour_to',   23),
        'has_token':         bool(token),
        
        # Cấu hình IoT
        'iot_enabled':         SystemSetting.get_bool('iot_enabled', False),
        'iot_esp32_ip':        SystemSetting.get('iot_esp32_ip') or 'http://127.0.0.1:5000/mock_esp32',
        'iot_alert_devices':   SystemSetting.get('iot_alert_devices') or 'led,buzzer,relay',
        'iot_buzzer_duration': SystemSetting.get_int('iot_buzzer_duration', 10),
    })


# ── Lưu settings ──────────────────────────────────────────
@settings_bp.route('', methods=['POST'])
@login_required
@admin_required
def save_settings():
    """Lưu cài đặt Telegram và IoT vào database."""
    from app.models.setting import SystemSetting

    data = request.get_json()
    if not data:
        return jsonify({'error': 'Thiếu dữ liệu'}), 400

    saved = []

    # Telegram Token — chỉ lưu nếu không phải masked value
    if 'telegram_token' in data:
        val = data['telegram_token'].strip()
        if val and not val.startswith('*'):   # không lưu giá trị masked
            SystemSetting.set('telegram_token', val)
            saved.append('token')

    # Chat ID
    if 'telegram_chat_id' in data:
        SystemSetting.set('telegram_chat_id', data['telegram_chat_id'].strip())
        saved.append('chat_id')

    # Bật/tắt gửi Telegram
    if 'telegram_enabled' in data:
        SystemSetting.set('telegram_enabled', '1' if data['telegram_enabled'] else '0')
        saved.append('enabled')

    # Khung giờ hoạt động
    if 'telegram_hour_from' in data:
        h = max(0, min(23, int(data['telegram_hour_from'])))
        SystemSetting.set('telegram_hour_from', h)
        saved.append('hour_from')

    if 'telegram_hour_to' in data:
        h = max(0, min(23, int(data['telegram_hour_to'])))
        SystemSetting.set('telegram_hour_to', h)
        saved.append('hour_to')

    # ── Cấu hình IoT ──
    if 'iot_enabled' in data:
        SystemSetting.set('iot_enabled', '1' if data['iot_enabled'] else '0')
        saved.append('iot_enabled')

    if 'iot_esp32_ip' in data:
        SystemSetting.set('iot_esp32_ip', data['iot_esp32_ip'].strip())
        saved.append('iot_esp32_ip')

    if 'iot_alert_devices' in data:
        SystemSetting.set('iot_alert_devices', data['iot_alert_devices'].strip())
        saved.append('iot_alert_devices')

    if 'iot_buzzer_duration' in data:
        d_val = max(1, min(60, int(data['iot_buzzer_duration'])))
        SystemSetting.set('iot_buzzer_duration', d_val)
        saved.append('iot_buzzer_duration')

    return jsonify({'message': f'Đã lưu: {", ".join(saved)}', 'saved': saved})


# ── Test kết nối Telegram ─────────────────────────────────
@settings_bp.route('/test_telegram', methods=['POST'])
@login_required
@admin_required
def test_telegram():
    """Gửi tin nhắn test để kiểm tra Token và Chat ID."""
    from app.models.setting import SystemSetting
    from app.services.telegram_service import test_connection
    import os

    # Ưu tiên token trong request, nếu không có thì lấy từ DB/env
    data    = request.get_json() or {}
    token   = data.get('token',   '').strip()
    chat_id = data.get('chat_id', '').strip()

    if not token or token.startswith('*'):
        token = SystemSetting.get('telegram_token') or os.getenv('TELEGRAM_BOT_TOKEN', '')
    if not chat_id:
        chat_id = SystemSetting.get('telegram_chat_id') or os.getenv('TELEGRAM_CHAT_ID', '')

    if not token:
        return jsonify({'success': False, 'message': 'Chưa có Bot Token'}), 400
    if not chat_id:
        return jsonify({'success': False, 'message': 'Chưa có Chat ID'}), 400

    ok, msg = test_connection(token, chat_id)
    return jsonify({'success': ok, 'message': msg})
