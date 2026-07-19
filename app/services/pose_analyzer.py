# ============================================================
# app/services/pose_analyzer.py — Phân tích tư thế bằng MediaPipe Tasks API (>=0.10)
#
# Sử dụng PoseLandmarker (API mới thay cho mp.solutions.pose cũ)
# Cần file model: models/pose_landmarker_lite.task
# Tải model bằng: python download_model.py
# ============================================================
import numpy as np
import cv2
import os
from collections import deque

import mediapipe as mp
from mediapipe.tasks.python import BaseOptions
from mediapipe.tasks.python.vision import (
    PoseLandmarker,
    PoseLandmarkerOptions,
    RunningMode,
)

# ─── Hằng số ngưỡng góc (dễ tinh chỉnh) ──────────────────
ANGLE_STANDING_MIN = 160   # Góc hông > 160° → Đứng
ANGLE_SITTING_MIN  =  80   # Góc hông 80–160° → Ngồi
ANGLE_BOWING_MAX   =  50   # Góc nghiêng thân < 50° → Cúi
ANGLE_KNEELING_MAX =  90   # Góc gối < 90° → Quỳ

MIN_VISIBILITY     = 0.50  # Confidence tối thiểu của keypoint
SMOOTH_FRAMES      =    5  # Số frame liên tiếp cùng kết quả → chốt tư thế

# ─── Màu sắc (BGR — OpenCV) ───────────────────────────────
C_LANDMARK  = (0, 212, 255)    # Cyan
C_CONNECT   = (100, 180, 255)  # Xanh nhạt
C_STAND     = (118, 230,   0)  # Xanh lá  — Đứng
C_SIT       = (255, 212,   0)  # Cyan     — Ngồi
C_BOW       = (  7, 193, 255)  # Vàng     — Cúi
C_KNEEL     = ( 87,  61, 255)  # Đỏ       — Quỳ
C_UNKNOWN   = (100, 100, 100)  # Xám

# Đường dẫn đến file model (tuyệt đối)
_MODEL_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), '..', '..', 'models', 'pose_landmarker_lite.task')
)

# ─── Chỉ số keypoint theo MediaPipe Pose (33 điểm) ────────
# Tham khảo: https://developers.google.com/mediapipe/solutions/vision/pose_landmarker
IDX_NOSE           = 0
IDX_LEFT_SHOULDER  = 11
IDX_RIGHT_SHOULDER = 12
IDX_LEFT_HIP       = 23
IDX_RIGHT_HIP      = 24
IDX_LEFT_KNEE      = 25
IDX_RIGHT_KNEE     = 26
IDX_LEFT_ANKLE     = 27
IDX_RIGHT_ANKLE    = 28
IDX_LEFT_ELBOW     = 13
IDX_RIGHT_ELBOW    = 14
IDX_LEFT_WRIST     = 15
IDX_RIGHT_WRIST    = 16


class PoseAnalyzer:
    """
    Phân tích tư thế cơ thể từ video frame dùng MediaPipe Tasks API.

    Thiết kế dễ mở rộng sang multi-person:
    - PoseLandmarkerResult.pose_landmarks trả về List[List[Landmark]]
    - Hiện tại chỉ lấy phần tử đầu (người đầu tiên): [0]
    - Để multi-person: lặp qua tất cả phần tử trong list đó
    """

    def __init__(self):
        if not os.path.exists(_MODEL_PATH):
            raise FileNotFoundError(
                f"Khong tim thay model MediaPipe tai: {_MODEL_PATH}\n"
                "Hay chay: python download_model.py"
            )

        # Khởi tạo PoseLandmarker ở chế độ VIDEO (tối ưu cho stream liên tục)
        options = PoseLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=_MODEL_PATH),
            running_mode=RunningMode.VIDEO,  # VIDEO nhanh hơn IMAGE cho stream
            num_poses=1,                     # Số người tối đa (chỉ 1 người giai đoạn này)
            min_pose_detection_confidence=MIN_VISIBILITY,
            min_pose_presence_confidence=MIN_VISIBILITY,
            min_tracking_confidence=MIN_VISIBILITY,
            output_segmentation_masks=False,
        )
        self.landmarker = PoseLandmarker.create_from_options(options)

        # Bộ đếm timestamp giả (VIDEO mode cần timestamp tăng dần đơn điệu, đơn vị ms)
        self._timestamp_ms = 0

        # Lịch sử nhãn tư thế để làm mượt
        self._label_history = deque(maxlen=SMOOTH_FRAMES)

        # Kết quả hiện tại
        self.current_pose  = "Khong phat hien"
        self.confidence    = 0.0
        self.is_detected   = False

    # ─── Công thức tính góc ──────────────────────────────
    def _calc_angle(self, a, b, c):
        """
        Tính góc tại điểm B trong tam giác A–B–C bằng tích vô hướng.

        Giải thích (để trả lời hội đồng):
        - Vector BA = A - B, vector BC = C - B
        - cos(θ) = (BA · BC) / (|BA| × |BC|)
        - θ = arccos(cos(θ)) → chuyển sang độ
        - Kết quả từ 0° đến 180°; không phụ thuộc chiều tọa độ.
        """
        a, b, c = np.array(a, dtype=float), np.array(b, dtype=float), np.array(c, dtype=float)
        ba = a - b
        bc = c - b
        cos_val = np.dot(ba, bc) / (np.linalg.norm(ba) * np.linalg.norm(bc) + 1e-7)
        return np.degrees(np.arccos(np.clip(cos_val, -1.0, 1.0)))

    def _lm_xy(self, landmarks, idx, w, h):
        """Tọa độ pixel (x, y) của keypoint."""
        lm = landmarks[idx]
        return int(lm.x * w), int(lm.y * h)

    def _lm_vis(self, landmarks, idx):
        """Visibility (độ tin cậy) của keypoint, 0.0–1.0."""
        return getattr(landmarks[idx], 'visibility', 1.0)

    # ─── Phân loại tư thế ────────────────────────────────
    def _classify(self, landmarks, w, h):
        """
        Phân loại tư thế. Thứ tự ưu tiên kiểm tra:
          1. Quỳ  (góc gối < ANGLE_KNEELING_MAX)
          2. Cúi  (góc nghiêng thân < ANGLE_BOWING_MAX)
          3. Ngồi (góc hông 80–160°)
          4. Đứng (còn lại)

        Trả về (nhãn, confidence 0–100.0)
        """
        # Lấy bên nào thấy rõ hơn
        vis_hl = self._lm_vis(landmarks, IDX_LEFT_HIP)
        vis_hr = self._lm_vis(landmarks, IDX_RIGHT_HIP)
        side = 'L' if vis_hl >= vis_hr else 'R'

        def xy(idx): return self._lm_xy(landmarks, idx, w, h)
        def vis(idx): return self._lm_vis(landmarks, idx)

        if side == 'L':
            sh, hp, kn, ank = xy(IDX_LEFT_SHOULDER), xy(IDX_LEFT_HIP), xy(IDX_LEFT_KNEE), xy(IDX_LEFT_ANKLE)
        else:
            sh, hp, kn, ank = xy(IDX_RIGHT_SHOULDER), xy(IDX_RIGHT_HIP), xy(IDX_RIGHT_KNEE), xy(IDX_RIGHT_ANKLE)

        # Kiểm tra đủ visibility không
        hp_vis = max(vis_hl, vis_hr)
        if hp_vis < MIN_VISIBILITY:
            return "Khong xac dinh", 0.0

        # ── Góc gối (hông–gối–cổ chân) ──
        angle_knee = self._calc_angle(hp, kn, ank)

        # ── Góc hông (vai–hông–gối) ──
        angle_hip = self._calc_angle(sh, hp, kn)

        # ── Góc nghiêng thân (vai–hông so với trục đứng) ──
        sh_l = xy(IDX_LEFT_SHOULDER);  sh_r = xy(IDX_RIGHT_SHOULDER)
        hp_l = xy(IDX_LEFT_HIP);       hp_r = xy(IDX_RIGHT_HIP)
        sh_mid = ((sh_l[0]+sh_r[0])//2, (sh_l[1]+sh_r[1])//2)
        hp_mid = ((hp_l[0]+hp_r[0])//2, (hp_l[1]+hp_r[1])//2)
        trunk  = np.array([sh_mid[0]-hp_mid[0], sh_mid[1]-hp_mid[1]], dtype=float)
        vert   = np.array([0.0, -1.0])
        cos_t  = np.dot(trunk, vert) / (np.linalg.norm(trunk) + 1e-7)
        angle_trunk = np.degrees(np.arccos(np.clip(cos_t, -1.0, 1.0)))

        # ── Phân loại ──
        if angle_knee < ANGLE_KNEELING_MAX:
            conf = min(1.0, (ANGLE_KNEELING_MAX - angle_knee) / ANGLE_KNEELING_MAX)
            return "Quy", round(conf * 100, 1)

        if angle_trunk < ANGLE_BOWING_MAX:
            conf = min(1.0, (ANGLE_BOWING_MAX - angle_trunk) / ANGLE_BOWING_MAX)
            return "Cui nguoi", round(conf * 100, 1)

        if ANGLE_SITTING_MIN <= angle_hip <= ANGLE_STANDING_MIN:
            dist = abs(angle_hip - 110)
            conf = max(0.3, 1.0 - dist / 50)
            return "Ngoi", round(conf * 100, 1)

        conf = min(1.0, max(0.5, (angle_hip - ANGLE_STANDING_MIN) / 40 + 0.5))
        return "Dung", round(conf * 100, 1)

    # ─── Làm mượt ────────────────────────────────────────
    def _smooth(self, label):
        """Chỉ chốt tư thế khi SMOOTH_FRAMES frame liên tiếp cho cùng kết quả."""
        self._label_history.append(label)
        if len(self._label_history) == SMOOTH_FRAMES and len(set(self._label_history)) == 1:
            self.current_pose = label

    # ─── Xử lý frame chính ───────────────────────────────
    def process_frame(self, frame):
        """
        Nhận frame BGR từ OpenCV.
        Trả về frame đã vẽ skeleton + nhãn tư thế.
        """
        h, w = frame.shape[:2]

        # Tăng timestamp đơn điệu (VIDEO mode yêu cầu)
        self._timestamp_ms += 33  # ~30 FPS

        # Chuyển BGR → RGB, tạo MediaPipe Image
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

        # Chạy pose detection
        result = self.landmarker.detect_for_video(mp_image, self._timestamp_ms)

        self.is_detected = False

        if result.pose_landmarks and len(result.pose_landmarks) > 0:
            self.is_detected = True

            # Lấy người đầu tiên
            landmarks = result.pose_landmarks[0]

            # Lưu tọa độ hông chuẩn hóa để AlertEngine dùng (point-in-polygon)
            lm = landmarks
            hl = lm[IDX_LEFT_HIP];  hr = lm[IDX_RIGHT_HIP]
            self.hip_norm = ((hl.x + hr.x) / 2, (hl.y + hr.y) / 2)

            # Phân loại + làm mượt
            raw_label, conf = self._classify(landmarks, w, h)
            self._smooth(raw_label)
            self.confidence = conf

            # Vẽ lên frame
            self._draw_skeleton(frame, landmarks, w, h)
            self._draw_label(frame, self.current_pose, conf)
        else:
            self._label_history.clear()
            self.current_pose = "Khong phat hien"
            self.confidence   = 0.0
            self.hip_norm     = None

        return frame

    # ─── Vẽ skeleton ─────────────────────────────────────
    def _draw_skeleton(self, frame, landmarks, w, h):
        """Vẽ các đường nối keypoint lên frame."""
        connections = [
            (IDX_LEFT_SHOULDER,  IDX_RIGHT_SHOULDER),
            (IDX_LEFT_SHOULDER,  IDX_LEFT_HIP),
            (IDX_RIGHT_SHOULDER, IDX_RIGHT_HIP),
            (IDX_LEFT_HIP,       IDX_RIGHT_HIP),
            (IDX_LEFT_HIP,       IDX_LEFT_KNEE),
            (IDX_LEFT_KNEE,      IDX_LEFT_ANKLE),
            (IDX_RIGHT_HIP,      IDX_RIGHT_KNEE),
            (IDX_RIGHT_KNEE,     IDX_RIGHT_ANKLE),
            (IDX_LEFT_SHOULDER,  IDX_LEFT_ELBOW),
            (IDX_LEFT_ELBOW,     IDX_LEFT_WRIST),
            (IDX_RIGHT_SHOULDER, IDX_RIGHT_ELBOW),
            (IDX_RIGHT_ELBOW,    IDX_RIGHT_WRIST),
        ]

        for a_idx, b_idx in connections:
            va = self._lm_vis(landmarks, a_idx)
            vb = self._lm_vis(landmarks, b_idx)
            if va >= MIN_VISIBILITY and vb >= MIN_VISIBILITY:
                pt_a = self._lm_xy(landmarks, a_idx, w, h)
                pt_b = self._lm_xy(landmarks, b_idx, w, h)
                cv2.line(frame,   pt_a, pt_b, C_CONNECT, 2, cv2.LINE_AA)
                cv2.circle(frame, pt_a, 5,    C_LANDMARK, -1, cv2.LINE_AA)
                cv2.circle(frame, pt_b, 5,    C_LANDMARK, -1, cv2.LINE_AA)

    # ─── Vẽ nhãn tư thế ──────────────────────────────────
    def _draw_label(self, frame, label, conf):
        """Vẽ box nhãn tư thế + confidence lên góc trên trái frame."""
        color_map = {
            "Dung":          C_STAND,
            "Ngoi":          C_SIT,
            "Cui nguoi":     C_BOW,
            "Quy":           C_KNEEL,
        }
        color = color_map.get(label, C_UNKNOWN)

        label_vn = {
            "Dung":          "DUNG",
            "Ngoi":          "NGOI",
            "Cui nguoi":     "CUI NGUOI",
            "Quy":           "QUY",
            "Khong phat hien": "KHONG PHAT HIEN",
        }.get(label, label.upper())

        # Nền bán trong suốt
        ov = frame.copy()
        cv2.rectangle(ov, (10, 10), (290, 85), (0, 0, 0), -1)
        cv2.addWeighted(ov, 0.5, frame, 0.5, 0, frame)
        cv2.rectangle(frame, (10, 10), (290, 85), color, 2)

        font = cv2.FONT_HERSHEY_SIMPLEX
        cv2.putText(frame, f"Tu the: {label_vn}",   (18, 40), font, 0.65, color,       2, cv2.LINE_AA)
        cv2.putText(frame, f"Confidence: {conf:.0f}%", (18, 70), font, 0.60, (180,180,180), 1, cv2.LINE_AA)

    def get_result(self):
        return {
            "pose":        self.current_pose,
            "confidence":  self.confidence,
            "is_detected": self.is_detected,
            "hip_norm":    getattr(self, 'hip_norm', None),
        }
