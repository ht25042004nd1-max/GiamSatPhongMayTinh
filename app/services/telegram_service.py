# ============================================================
# app/services/telegram_service.py — Gửi cảnh báo qua Telegram Bot API
#
# Sử dụng thư viện `requests` thuần (không dùng python-telegram-bot)
# để tránh phụ thuộc vào asyncio và đơn giản hóa tích hợp.
#
# Pipeline gửi cảnh báo:
#   AlertEngine tạo Event → _send_alert() → telegram_service.send_alert()
#   → sendMessage + sendPhoto (Telegram Bot API)
# ============================================================
import os
import time
import logging
import threading
import requests
from datetime import datetime, time as dtime
from io import BytesIO

logger = logging.getLogger(__name__)

# Base URL của Telegram Bot API
TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"

# Timeout cho mỗi request gửi Telegram (giây)
REQUEST_TIMEOUT = 10

# ─── Emoji theo mức độ cảnh báo ───────────────────────────
LEVEL_EMOJI = {
    'high':   '🔴',
    'medium': '🟠',
    'low':    '🟡',
}
POSE_VN = {
    'Quy':       'Quỳ',
    'Ngoi':      'Ngồi',
    'Cui nguoi': 'Cúi người',
    'Dung':      'Đứng',
}


# ─── Hàm phụ trợ ──────────────────────────────────────────
def _clean_token(token: str) -> str:
    """Xóa khoảng trắng, ký tự đặc biệt ẩn và tiền tố 'bot' nếu người dùng lỡ nhập vào."""
    if not token:
        return ""
    # Loại bỏ tất cả khoảng trắng (gồm cả khoảng trắng giữa, tab, xuống dòng)
    token = "".join(token.split())
    # Loại bỏ các ký tự đặc biệt ẩn như Zero-width space nếu có
    token = token.replace('\u200b', '').replace('\u200c', '').replace('\u200d', '').replace('\ufeff', '')
    
    if token.lower().startswith('bot'):
        token = token[3:]
    return token


# ─── Đọc cấu hình từ DB (ưu tiên) hoặc .env (fallback) ──
def _get_config() -> dict:
    """
    Đọc cấu hình Telegram từ database, fallback sang .env nếu chưa có.

    Ưu tiên: DB (SystemSetting) > .env > None
    """
    try:
        from app.models.setting import SystemSetting
        token   = SystemSetting.get('telegram_token') or os.getenv('TELEGRAM_BOT_TOKEN', '')
        chat_id = SystemSetting.get('telegram_chat_id') or os.getenv('TELEGRAM_CHAT_ID', '')
        enabled = SystemSetting.get_bool('telegram_enabled', default=False)
        hour_from = SystemSetting.get_int('telegram_hour_from', default=0)
        hour_to   = SystemSetting.get_int('telegram_hour_to',   default=23)
    except Exception:
        # Trường hợp DB chưa có bảng (lần chạy đầu)
        token     = os.getenv('TELEGRAM_BOT_TOKEN', '')
        chat_id   = os.getenv('TELEGRAM_CHAT_ID', '')
        enabled   = False
        hour_from = 0
        hour_to   = 23

    return {
        'token':      _clean_token(token),
        'chat_id':    chat_id.strip() if chat_id else '',
        'enabled':    enabled,
        'hour_from':  hour_from,
        'hour_to':    hour_to,
    }


# ─── Kiểm tra khung giờ hoạt động ────────────────────────
def _in_active_hours(hour_from: int, hour_to: int) -> bool:
    """
    Kiểm tra giờ hiện tại có trong khung giờ gửi cảnh báo không.
    Ví dụ: hour_from=7, hour_to=17 → chỉ gửi 07:00–17:59.
    """
    now_hour = datetime.now().hour
    if hour_from <= hour_to:
        return hour_from <= now_hour <= hour_to
    else:
        # Qua đêm (VD: 22–06): từ 22 đến 06 sáng hôm sau
        return now_hour >= hour_from or now_hour <= hour_to


# ─── Gửi text message ─────────────────────────────────────
def send_message(token: str, chat_id: str, text: str) -> bool:
    """
    Gửi tin nhắn văn bản qua Telegram Bot API.
    Trả về True nếu thành công.
    """
    token = _clean_token(token)
    url = TELEGRAM_API.format(token=token, method='sendMessage')
    try:
        resp = requests.post(url, json={
            'chat_id':    chat_id,
            'text':       text,
            'parse_mode': 'HTML',
        }, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        if not data.get('ok'):
            logger.error(f"[Telegram] sendMessage that bai: {data}")
            return False
        return True
    except requests.RequestException as e:
        logger.error(f"[Telegram] Loi ket noi sendMessage: {e}")
        return False


# ─── Gửi ảnh kèm caption ─────────────────────────────────
def send_photo(token: str, chat_id: str, photo_bytes: bytes, caption: str) -> bool:
    """
    Gửi ảnh JPEG kèm caption qua Telegram Bot API.
    Trả về True nếu thành công.
    """
    token = _clean_token(token)
    url = TELEGRAM_API.format(token=token, method='sendPhoto')
    try:
        resp = requests.post(url, data={
            'chat_id':    chat_id,
            'caption':    caption,
            'parse_mode': 'HTML',
        }, files={
            'photo': ('alert.jpg', BytesIO(photo_bytes), 'image/jpeg'),
        }, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        if not data.get('ok'):
            logger.error(f"[Telegram] sendPhoto that bai: {data}")
            return False
        return True
    except requests.RequestException as e:
        logger.error(f"[Telegram] Loi ket noi sendPhoto: {e}")
        return False


# ─── Test kết nối ─────────────────────────────────────────
def test_connection(token: str, chat_id: str) -> tuple[bool, str]:
    """
    Gửi tin nhắn test để xác nhận Token và Chat ID đúng.
    Trả về (True, 'OK') hoặc (False, 'thông báo lỗi').
    """
    token = _clean_token(token)
    # In thông tin debug ra console để người dùng kiểm tra trên Terminal
    masked_token = f"{token[:4]}...{token[-4:]}" if len(token) > 8 else token
    print(f"\n[TELEGRAM DEBUG] Đang test kết nối. Token sử dụng: '{masked_token}' (độ dài: {len(token)}) | Chat ID: '{chat_id}'")
    
    url = TELEGRAM_API.format(token=token, method='getMe')
    try:
        resp = requests.get(url, timeout=REQUEST_TIMEOUT)
        if resp.status_code == 404:
            return False, f"Lỗi 404 từ Telegram API (Không tìm thấy URL). Token đang kiểm thử: '{masked_token}' (Độ dài: {len(token)} ký tự). Hãy chắc chắn bạn đã nhập đúng định dạng Token từ @BotFather (ví dụ: '123456789:ABCdef...')."
        elif resp.status_code == 401:
            return False, f"Lỗi 401: Token không hợp lệ hoặc đã hết hạn (Unauthorized). Token đang kiểm thử: '{masked_token}' (Độ dài: {len(token)} ký tự). Vui lòng kiểm tra lại cấu hình."
        
        resp.raise_for_status()
        bot_data = resp.json()
        if not bot_data.get('ok'):
            return False, f"Lỗi từ Telegram: {bot_data.get('description', bot_data)} | Token: '{masked_token}'"

        bot_name = bot_data['result'].get('username', '?')
        ok = send_message(token, chat_id,
            f"✅ <b>Lab Monitor — Kết nối thành công!</b>\n"
            f"Bot: @{bot_name}\n"
            f"Thời gian: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}")
        if ok:
            return True, f"Kết nối thành công với @{bot_name}"
        return False, "Token OK nhưng không gửi được tới Chat ID. Kiểm tra Chat ID và quyền bot trong group."
    except requests.RequestException as e:
        return False, f"Lỗi kết nối: {str(e)}"


# ─── Hàm chính: gửi cảnh báo Event ───────────────────────
def send_alert(event, frame_bytes: bytes = None):
    """
    Gửi cảnh báo Telegram khi có Event mới.

    Args:
        event:       Instance của models.Event (đã có trong DB)
        frame_bytes: Ảnh JPEG của frame lúc vi phạm (bytes), có thể None
    """
    cfg = _get_config()

    # Kiểm tra các điều kiện bật/cho phép gửi
    if not cfg['enabled']:
        logger.debug("[Telegram] Da tat — bo qua gui canh bao")
        return

    if not cfg['token'] or not cfg['chat_id']:
        logger.warning("[Telegram] Chua cau hinh Token/Chat ID")
        return

    if not _in_active_hours(cfg['hour_from'], cfg['hour_to']):
        logger.info(f"[Telegram] Ngoai khung gio {cfg['hour_from']}h-{cfg['hour_to']}h — bo qua")
        return

    # Tạo nội dung tin nhắn
    emoji     = LEVEL_EMOJI.get(event.level, '⚠️')
    pose_vn   = POSE_VN.get(event.pose, event.pose)
    dur_str   = f"{event.duration_seconds}s" if event.duration_seconds < 60 \
                else f"{event.duration_seconds // 60}p{event.duration_seconds % 60}s"
    timestamp = event.started_at.strftime('%d/%m/%Y %H:%M:%S') if event.started_at else '?'

    caption = (
        f"{emoji} <b>CẢNH BÁO — {event.level_label.upper()}</b>\n\n"
        f"📍 <b>ROI:</b> {event.roi_name or 'N/A'}\n"
        f"🤸 <b>Tư thế:</b> {pose_vn}\n"
        f"⏱ <b>Duy trì:</b> {dur_str}\n"
        f"🕐 <b>Thời gian:</b> {timestamp}\n"
        f"👥 <b>Số người:</b> {event.person_count}\n"
        f"🔖 <b>Mã sự kiện:</b> #{event.id}"
    )

    # Gửi trong thread riêng để không block pipeline camera
    def _do_send():
        try:
            if frame_bytes:
                ok = send_photo(cfg['token'], cfg['chat_id'], frame_bytes, caption)
            else:
                ok = send_message(cfg['token'], cfg['chat_id'], caption)

            if ok:
                logger.info(f"[Telegram] Da gui canh bao Event #{event.id}")
            else:
                logger.warning(f"[Telegram] Gui that bai cho Event #{event.id}")
        except Exception as e:
            logger.error(f"[Telegram] Loi khi gui Event #{event.id}: {e}")

    t = threading.Thread(target=_do_send, daemon=True, name=f"tg-alert-{event.id}")
    t.start()
