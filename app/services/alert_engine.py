# ============================================================
# app/services/alert_engine.py — Engine xử lý logic cảnh báo
#
# Pipeline mỗi frame:
#   1. Nhận keypoint hông từ PoseAnalyzer
#   2. Kiểm tra keypoint có trong ROI nào không (point-in-polygon)
#   3. Nếu tư thế ∈ {Quỳ, Ngồi, Cúi} VÀ trong ROI → bắt đầu đếm thời gian
#   4. Khi thời gian ≥ threshold → tạo Event trong database
#   5. Cooldown 60s: không tạo event trùng trong khi sự kiện đang diễn ra
# ============================================================
import time
import threading
from datetime import datetime
from typing import Optional


# Tư thế nào kích hoạt cảnh báo (không phải "Đứng")
ALERT_POSES = {'Quy', 'Ngoi', 'Cui nguoi'}

# Mức độ cảnh báo theo tư thế
POSE_LEVEL = {
    'Quy':       'high',
    'Ngoi':      'high',
    'Cui nguoi': 'medium',
    'Dung':      'low',
}

# Cooldown chống spam (giây)
COOLDOWN_SECONDS = 60


# ─── Thuật toán Point-In-Polygon (Ray Casting) ────────────
def point_in_polygon(px: float, py: float, polygon: list) -> bool:
    """
    Kiểm tra điểm (px, py) có nằm trong polygon không.
    Dùng thuật toán Ray Casting (tia ngang từ điểm sang phải).

    Giải thích (để trả lời hội đồng):
    - Phóng 1 tia nằm ngang từ điểm P sang phải vô cùng.
    - Đếm số lần tia cắt cạnh polygon.
    - Số lần cắt lẻ → trong polygon; chẵn → ngoài polygon.
    - Phức tạp O(n) với n = số cạnh polygon.

    Args:
        px, py:  tọa độ điểm cần kiểm tra (đã chuẩn hóa 0.0–1.0)
        polygon: [[x1,y1],[x2,y2],...] (tọa độ chuẩn hóa 0.0–1.0)
    """
    if len(polygon) < 3:
        return False

    n = len(polygon)
    inside = False
    j = n - 1

    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]

        # Tia ngang từ P cắt cạnh (xi,yi)→(xj,yj)?
        if ((yi > py) != (yj > py)) and \
           (px < (xj - xi) * (py - yi) / (yj - yi + 1e-10) + xi):
            inside = not inside
        j = i

    return inside


# ─── Trạng thái theo dõi từng ROI ─────────────────────────
class ROITracker:
    """
    Theo dõi trạng thái một ROI: thời gian bắt đầu vi phạm,
    cooldown, event đang mở.
    """
    def __init__(self, roi_id: int, roi_name: str, threshold: int, level: str):
        self.roi_id     = roi_id
        self.roi_name   = roi_name
        self.threshold  = threshold   # giây
        self.level      = level

        self.violation_start: Optional[float] = None  # timestamp bắt đầu vi phạm
        self.current_pose: str = ''
        self.cooldown_until: float = 0.0              # timestamp hết cooldown
        self.active_event_id: Optional[int] = None    # event đang mở trong DB

    def is_in_cooldown(self) -> bool:
        return time.time() < self.cooldown_until

    def reset(self):
        """Khi không còn vi phạm → reset timer."""
        self.violation_start = None
        self.current_pose    = ''

    def start_tracking(self, pose: str):
        """Bắt đầu đếm thời gian vi phạm."""
        if self.current_pose != pose:
            # Đổi tư thế → reset timer
            self.violation_start = time.time()
            self.current_pose    = pose
        elif self.violation_start is None:
            self.violation_start = time.time()

    def elapsed(self) -> float:
        if self.violation_start is None:
            return 0.0
        return time.time() - self.violation_start


# ─── Alert Engine ─────────────────────────────────────────
class AlertEngine:
    """
    Engine trung tâm xử lý logic cảnh báo.
    Được gọi từ CameraService sau mỗi frame xử lý AI.
    """

    def __init__(self):
        self._trackers: dict[int, ROITracker] = {}   # roi_id → ROITracker
        self._lock = threading.Lock()
        self._rois_cache = []         # Cache danh sách ROI đang active
        self._cache_ts   = 0.0        # Timestamp lần refresh cache gần nhất
        self._CACHE_TTL  = 5.0        # Refresh cache mỗi 5 giây

    # ─── Load ROI từ DB (có cache) ────────────────────────
    def _get_active_rois(self):
        """Load ROI active từ DB, cache lại 5 giây để tránh query quá nhiều."""
        now = time.time()
        if now - self._cache_ts > self._CACHE_TTL:
            try:
                from app.models.roi import ROI
                self._rois_cache = ROI.query.filter_by(is_active=True).all()
                self._cache_ts   = now
            except Exception:
                pass
        return self._rois_cache

    def invalidate_cache(self):
        """Gọi khi thêm/sửa/xóa ROI để buộc refresh ngay."""
        self._cache_ts = 0.0

    # ─── Hàm chính: xử lý mỗi frame ──────────────────────
    def process_frame(self, pose_result: dict, hip_norm: Optional[tuple]):
        """
        Gọi sau mỗi frame với:
        - pose_result: {'pose': str, 'confidence': float, 'is_detected': bool}
        - hip_norm:    (x_norm, y_norm) tọa độ hông đã chuẩn hóa 0–1, hoặc None
        """
        if not pose_result.get('is_detected') or hip_norm is None:
            # Không có người → reset tất cả tracker
            with self._lock:
                for t in self._trackers.values():
                    t.reset()
            return

        pose = pose_result.get('pose', '')
        rois = self._get_active_rois()

        px, py = hip_norm

        with self._lock:
            for roi in rois:
                roi_id = roi.id
                tracker = self._trackers.get(roi_id)
                if tracker is None:
                    tracker = ROITracker(roi_id, roi.name,
                                         roi.duration_threshold, roi.level)
                    self._trackers[roi_id] = tracker

                in_roi = point_in_polygon(px, py, roi.points)

                if in_roi and pose in ALERT_POSES:
                    if tracker.is_in_cooldown():
                        continue
                    tracker.start_tracking(pose)

                    if tracker.elapsed() >= roi.duration_threshold:
                        # Đủ điều kiện → tạo event
                        confidence = pose_result.get('confidence', 0.0)
                        self._create_event(tracker, roi, pose, confidence)
                else:
                    # Ra khỏi ROI hoặc tư thế bình thường → đóng event mở
                    if tracker.active_event_id is not None:
                        self._close_event(tracker)
                    tracker.reset()

    # ─── Tạo Event mới ───────────────────────────────────
    def _create_event(self, tracker: ROITracker, roi, pose: str, confidence: float = 0.0):
        """Tạo bản ghi Event mới trong database."""
        try:
            from app import db
            from app.models.event import Event

            level = POSE_LEVEL.get(pose, roi.level)

            ev = Event(
                roi_id       = roi.id,
                roi_name     = roi.name,
                pose         = pose,
                level        = level,
                person_count = 1,
                started_at   = datetime.utcnow(),
                status       = 'pending',
                confidence_score = confidence
            )
            db.session.add(ev)
            db.session.commit()

            tracker.active_event_id = ev.id
            # Đặt cooldown: sự kiện đang mở không tạo mới thêm nữa
            tracker.cooldown_until = time.time() + COOLDOWN_SECONDS
            tracker.violation_start = None  # Reset timer sau khi tạo event

            print(f"[Alert] Event #{ev.id} | ROI: {roi.name} | Pose: {pose} | Level: {level}")

            # ── Gửi cảnh báo Telegram (kèm ảnh frame hiện tại) ──
            try:
                import os
                from app.services.telegram_service import send_alert
                from app.services.camera_service import camera
                frame_bytes = camera.get_frame()   # JPEG bytes frame hiện tại

                # Lưu ảnh minh chứng cục bộ để xuất PDF sau này
                try:
                    upload_dir = os.path.join('static', 'uploads', 'events')
                    os.makedirs(upload_dir, exist_ok=True)
                    filepath = os.path.join(upload_dir, f"{ev.id}.jpg")
                    with open(filepath, 'wb') as f:
                        f.write(frame_bytes)
                except Exception as img_err:
                    print(f"[Alert] Khong the luu anh minh chung: {img_err}")

                send_alert(ev, frame_bytes=frame_bytes)
            except Exception as tg_err:
                print(f"[Alert] Telegram: {tg_err}")  # log nhưng KHÔNG crash

            # ── Kích hoạt thiết bị IoT (Đèn/Relay/Còi) ──
            try:
                from app.services.esp32_service import trigger_alert_hardware
                trigger_alert_hardware(ev)
            except Exception as iot_err:
                print(f"[Alert] IoT: {iot_err}")  # log nhưng KHÔNG crash


        except Exception as e:
            print(f"[Alert] Loi tao event: {e}")

    # ─── Đóng Event khi kết thúc ──────────────────────────
    def _close_event(self, tracker: ROITracker):
        """Cập nhật ended_at cho event đang mở."""
        try:
            from app import db
            from app.models.event import Event

            ev = Event.query.get(tracker.active_event_id)
            if ev and ev.ended_at is None:
                ev.ended_at = datetime.utcnow()
                db.session.commit()

            tracker.active_event_id = None

            # Tắt Relay khi hết vi phạm
            try:
                from app.services.esp32_service import send_iot_command
                send_iot_command('relay', 0)
            except Exception as iot_err:
                print(f"[Alert] IoT Turn Off Relay: {iot_err}")
        except Exception as e:
            print(f"[Alert] Loi dong event: {e}")

    def get_recent_events_count(self) -> int:
        """Đếm số event 'pending' (dùng cho badge sidebar)."""
        try:
            from app.models.event import Event
            return Event.query.filter_by(status='pending').count()
        except Exception:
            return 0


# Singleton toàn cục
alert_engine = AlertEngine()
