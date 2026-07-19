# ============================================================
# app/services/esp32_service.py — Điều khiển thiết bị IoT (ESP32)
#
# Quản lý giao tiếp HTTP REST API tới ESP32 (Thật & Giả lập).
# Theo dõi heartbeat trạng thái Online/Offline của thiết bị.
# ============================================================
import os
import time
import logging
import threading
import requests

logger = logging.getLogger(__name__)

# Cache lưu trữ trạng thái thiết bị trong memory để phản hồi nhanh UI
# Cấu trúc: { 'ip': str, 'last_seen': float, 'devices': { 'led': int, 'buzzer': int, 'relay': int } }
_iot_status_cache = {
    'ip': None,
    'last_seen': 0.0,
    'devices': {
        'led': 0,
        'buzzer': 0,
        'relay': 0
    }
}
_cache_lock = threading.Lock()

# ─── Đọc cấu hình từ DB ────────────────────────────────────
def _get_iot_config() -> dict:
    """Lấy cấu hình IoT từ database (bảng system_settings)."""
    try:
        from app.models.setting import SystemSetting
        enabled = SystemSetting.get_bool('iot_enabled', default=False)
        # Nếu chưa cấu hình IP, mặc định trỏ về chính local mock route
        esp32_ip = SystemSetting.get('iot_esp32_ip') or 'http://127.0.0.1:5000/mock_esp32'
        devices = SystemSetting.get('iot_alert_devices') or 'led,buzzer,relay'
        buzzer_dur = SystemSetting.get_int('iot_buzzer_duration', default=10)
    except Exception:
        enabled = False
        esp32_ip = 'http://127.0.0.1:5000/mock_esp32'
        devices = 'led,buzzer,relay'
        buzzer_dur = 10

    return {
        'enabled': enabled,
        'esp32_ip': esp32_ip.strip(),
        'devices': [d.strip() for d in devices.split(',') if d.strip()],
        'buzzer_dur': buzzer_dur
    }

# ─── Ghi nhận Heartbeat từ ESP32 ─────────────────────────
def register_heartbeat(ip: str, device_states: dict):
    """
    Được gọi khi ESP32 (thật hoặc giả lập) gửi heartbeat POST /api/iot/heartbeat.
    Cập nhật thời gian nhìn thấy cuối cùng và trạng thái các relay/led/còi.
    """
    with _cache_lock:
        _iot_status_cache['ip'] = ip
        _iot_status_cache['last_seen'] = time.time()
        if isinstance(device_states, dict):
            for k, v in device_states.items():
                if k in _iot_status_cache['devices']:
                    _iot_status_cache['devices'][k] = int(v)
    logger.debug(f"[IoT] Nhan heartbeat tu {ip}: {device_states}")

# ─── Lấy trạng thái hoạt động hiện tại ────────────────────
def get_iot_status() -> dict:
    """
    Trả về trạng thái hoạt động hiện tại của thiết bị IoT để hiển thị trên UI.
    Nếu quá 25 giây không nhận heartbeat -> Cấu hình thiết bị là Offline.
    """
    cfg = _get_iot_config()
    with _cache_lock:
        last_seen = _iot_status_cache['last_seen']
        time_diff = time.time() - last_seen
        is_online = (last_seen > 0) and (time_diff < 25.0)

        # Nếu offline thì xóa IP cache để UI hiển thị chuẩn
        current_ip = _iot_status_cache['ip'] if is_online else None
        device_states = dict(_iot_status_cache['devices']) if is_online else {'led': 0, 'buzzer': 0, 'relay': 0}

    return {
        'enabled': cfg['enabled'],
        'esp32_ip': cfg['esp32_ip'],
        'is_online': is_online,
        'last_seen_seconds_ago': int(time_diff) if last_seen > 0 else -1,
        'ip': current_ip,
        'devices': device_states
    }

# ─── Gửi lệnh điều khiển HTTP tới ESP32 ──────────────────
def send_iot_command(device_type: str, status: int, duration: int = 0) -> bool:
    """
    Gửi lệnh điều khiển thiết bị tới ESP32 qua HTTP POST.
    Chạy bất đồng bộ trong background thread để không chặn Flask/Camera.

    Args:
        device_type: 'led', 'buzzer', hoặc 'relay'
        status: 1 (bật), 0 (tắt)
        duration: thời gian duy trì giây (chỉ áp dụng với còi/đèn nếu muốn tự tắt)
    """
    cfg = _get_iot_config()
    if not cfg['enabled']:
        logger.debug(f"[IoT] Da tat tinh nang IoT — bo qua lenh {device_type}={status}")
        return False

    endpoint = f"{cfg['esp32_ip']}/control"

    def _post_request():
        payload = {
            'device': device_type,
            'status': status,
            'duration': duration
        }
        try:
            logger.info(f"[IoT] Dang gui lenh den {endpoint}: {payload}")
            resp = requests.post(endpoint, json=payload, timeout=5)
            resp.raise_for_status()
            logger.info(f"[IoT] Gui lenh thanh cong. Phan hoi: {resp.text}")
            
            # Cập nhật tạm trạng thái vào cache để UI đổi trạng thái ngay lập tức
            with _cache_lock:
                if device_type in _iot_status_cache['devices']:
                    _iot_status_cache['devices'][device_type] = status
            return True
        except requests.RequestException as e:
            logger.error(f"[IoT] Loi ket noi toi ESP32 tai {endpoint}: {e}")
            return False

    t = threading.Thread(target=_post_request, daemon=True, name=f"iot-cmd-{device_type}")
    t.start()
    return True

# ─── Kích hoạt cảnh báo tự động khi có sự kiện vi phạm ────
def trigger_alert_hardware(event):
    """
    Được gọi bởi Alert Engine khi phát hiện vi phạm tư thế mới trong ROI.
    Bật còi buzzer kêu 10 giây (hoặc theo cấu hình) và nhấp nháy đèn LED/Relay.
    """
    cfg = _get_iot_config()
    if not cfg['enabled']:
        return

    logger.info(f"[IoT] Kich hoat thiet bi canh bao cho Event #{event.id}")

    # Bật buzzer (kêu trong thời gian cấu hình, ví dụ 10s rồi tự tắt)
    if 'buzzer' in cfg['devices']:
        send_iot_command('buzzer', 1, duration=cfg['buzzer_dur'])

    # Bật LED
    if 'led' in cfg['devices']:
        send_iot_command('led', 1, duration=cfg['buzzer_dur'])

    # Đóng Relay
    if 'relay' in cfg['devices']:
        send_iot_command('relay', 1, duration=0) # Relay bật đến khi có lệnh tắt hoặc hết vi phạm
