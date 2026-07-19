# ============================================================
# app/services/camera_service.py — Module quản lý camera / video stream
# (Cập nhật Giai đoạn 3: tích hợp MediaPipe Pose Analyzer)
#
# Pipeline xử lý mỗi frame:
#   Đọc frame từ webcam/video
#     → PoseAnalyzer.process_frame() (MediaPipe + vẽ skeleton)
#     → Encode JPEG
#     → Stream qua HTTP MJPEG
# ============================================================
import cv2
import os
import time
import threading
import numpy as np
from datetime import datetime


class CameraService:
    """
    Singleton quản lý luồng camera + tích hợp AI pose detection.
    Chạy trong thread riêng để không chặn Flask.
    """

    def __init__(self):
        self.cap          = None
        self.frame        = None          # Frame gốc (chưa xử lý AI)
        self.processed    = None          # Frame đã vẽ skeleton
        self.lock         = threading.Lock()
        self.running      = False
        self.fps          = 0.0
        self.source_name  = "Khong xac dinh"
        self.is_online    = False
        self._thread      = None

        # AI Pose Analyzer (khởi tạo lazy khi camera bắt đầu)
        self._pose        = None
        self.pose_enabled = False         # Bật/tắt AI processing
        self.pose_result  = {             # Kết quả pose mới nhất
            "pose":        "Khong phat hien",
            "confidence":  0.0,
            "is_detected": False,
        }

    # ─── Khởi động camera ──────────────────────────────────
    def start(self, source=0, fallback_video=None, enable_pose=True):
        """
        Khởi động luồng đọc camera.
        - source:        index webcam hoặc đường dẫn video
        - fallback_video: file .mp4 dự phòng
        - enable_pose:   True = bật MediaPipe AI
        """
        if self.running:
            return

        # Khởi tạo PoseAnalyzer
        if enable_pose:
            try:
                from app.services.pose_analyzer import PoseAnalyzer
                self._pose = PoseAnalyzer()
                self.pose_enabled = True
                print("[Camera] MediaPipe Pose: DA BAT")
            except Exception as e:
                print(f"[Camera] MediaPipe khoi tao that bai: {e}")
                self.pose_enabled = False

        opened = self._try_open(source)

        if not opened and fallback_video and os.path.exists(fallback_video):
            print(f"[Camera] Webcam khong mo duoc, dung video: {fallback_video}")
            opened = self._try_open(fallback_video)
            if opened:
                self.source_name = f"Video: {os.path.basename(fallback_video)}"

        if not opened:
            print("[Camera] Khong tim thay nguon video — Offline mode.")
            self.is_online   = False
            self.source_name = "Offline"
            self.running     = True
            self._thread = threading.Thread(target=self._loop_offline, daemon=True)
        else:
            self.is_online = True
            self.running   = True
            self._thread = threading.Thread(target=self._loop_read, daemon=True)

        self._thread.start()
        print(f"[Camera] Nguon: {self.source_name} | Online: {self.is_online} | AI: {self.pose_enabled}")

    def _try_open(self, source):
        cap = cv2.VideoCapture(source)
        if cap.isOpened():
            self.cap = cap
            if isinstance(source, int):
                cap.set(cv2.CAP_PROP_FRAME_WIDTH,  1280)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT,  720)
                self.source_name = f"Webcam #{source}"
            return True
        cap.release()
        return False

    # ─── Vòng lặp đọc frame ────────────────────────────────
    def _loop_read(self):
        """Thread chính: đọc frame → xử lý AI → lưu vào bộ nhớ."""
        t_prev     = time.time()
        frame_cnt  = 0

        consecutive_failures = 0
        while self.running:
            ret, frame = self.cap.read()

            if not ret:
                consecutive_failures += 1
                if consecutive_failures > 30:
                    print("[Camera] Mất kết nối camera liên tục. Chuyển sang Offline mode.")
                    self.is_online = False
                    self.source_name = "Offline"
                    if self.cap:
                        self.cap.release()
                    self._loop_offline()
                    break
                
                # Thử tua lại video (nếu là file)
                try:
                    self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                except Exception:
                    pass
                time.sleep(0.1)
                continue

            consecutive_failures = 0

            frame_cnt += 1
            t_now = time.time()
            if t_now - t_prev >= 1.0:
                self.fps   = round(frame_cnt / (t_now - t_prev), 1)
                frame_cnt  = 0
                t_prev     = t_now

            # ── Xử lý AI Pose trên frame ──
            if self.pose_enabled and self._pose:
                # process_frame() vẽ skeleton và nhãn lên frame (in-place)
                processed = self._pose.process_frame(frame.copy())
                result    = self._pose.get_result()

                # ── Gửi kết quả sang AlertEngine ──
                try:
                    from app.services.alert_engine import alert_engine
                    hip_norm = result.get('hip_norm')
                    alert_engine.process_frame(result, hip_norm)
                except Exception:
                    pass
            else:
                processed = frame.copy()
                result    = {"pose": "AI off", "confidence": 0.0, "is_detected": False}

            with self.lock:
                self.frame       = frame
                self.processed   = processed
                self.pose_result = result

            time.sleep(0.01)

        if self.cap:
            self.cap.release()

    def _loop_offline(self):
        """Thread tạo frame đen khi không có camera."""
        while self.running:
            frame = np.zeros((720, 1280, 3), dtype=np.uint8)
            text = "Camera Offline"
            font = cv2.FONT_HERSHEY_SIMPLEX
            sz, _ = cv2.getTextSize(text, font, 1.5, 2)
            x = (1280 - sz[0]) // 2
            y = (720  + sz[1]) // 2
            cv2.putText(frame, text, (x, y), font, 1.5, (80, 80, 80), 2)
            with self.lock:
                self.frame     = frame
                self.processed = frame
            self.fps = 0.0
            time.sleep(0.5)

    # ─── Dừng ───────────────────────────────────────────────
    def stop(self):
        self.running = False

    # ─── Lấy frame để stream ───────────────────────────────
    def get_frame(self):
        """
        Trả về frame đã xử lý AI (có skeleton) dạng bytes JPEG.
        Nếu AI tắt, trả về frame gốc.
        """
        with self.lock:
            src = self.processed if self.processed is not None else self.frame
            if src is None:
                blank = np.zeros((480, 640, 3), dtype=np.uint8)
                _, buf = cv2.imencode('.jpg', blank)
                return buf.tobytes()
            _, buf = cv2.imencode('.jpg', src, [cv2.IMWRITE_JPEG_QUALITY, 80])
            return buf.tobytes()

    # ─── Trạng thái ─────────────────────────────────────────
    def get_status(self):
        """Trả về dict trạng thái camera + kết quả pose."""
        with self.lock:
            pose = dict(self.pose_result)  # copy tránh race condition
        return {
            'source_name':  self.source_name,
            'fps':          self.fps,
            'is_online':    self.is_online,
            'timestamp':    datetime.now().strftime('%d/%m/%Y %H:%M:%S'),
            'pose_enabled': self.pose_enabled,
            'pose':         pose,
        }


# Singleton toàn cục
camera = CameraService()
