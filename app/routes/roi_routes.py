# ============================================================
# app/routes/roi_routes.py — CRUD API cho ROI và Events
# ============================================================
from flask import Blueprint, request, jsonify, render_template
from flask_login import login_required, current_user
from app import db
from app.models.roi import ROI
from app.models.event import Event
from app.utils.decorators import admin_required

roi_bp = Blueprint('roi_api', __name__, url_prefix='/api')


# ══════════════════════════════════════════════════════════
# ROI CRUD
# ══════════════════════════════════════════════════════════

@roi_bp.route('/rois', methods=['GET'])
@login_required
def get_rois():
    """Lấy danh sách tất cả ROI."""
    rois = ROI.query.order_by(ROI.created_at.desc()).all()
    return jsonify([r.to_dict() for r in rois])


@roi_bp.route('/rois', methods=['POST'])
@login_required
@admin_required
def create_roi():
    """Tạo ROI mới."""
    data = request.get_json()
    if not data:
        return jsonify({'error': 'Thiếu dữ liệu'}), 400

    points = data.get('points', [])
    if len(points) < 3:
        return jsonify({'error': 'Polygon cần ít nhất 3 điểm'}), 400

    roi = ROI(
        name               = data.get('name', 'ROI mới'),
        level              = data.get('level', 'medium'),
        is_active          = data.get('is_active', True),
        duration_threshold = int(data.get('duration_threshold', 5)),
    )
    roi.points = points  # dùng setter để serialize JSON

    db.session.add(roi)
    db.session.commit()

    # Buộc AlertEngine refresh cache
    try:
        from app.services.alert_engine import alert_engine
        alert_engine.invalidate_cache()
    except Exception:
        pass

    return jsonify(roi.to_dict()), 201


@roi_bp.route('/rois/<int:roi_id>', methods=['PUT'])
@login_required
@admin_required
def update_roi(roi_id):
    """Sửa ROI (tên, level, threshold, bật/tắt, points)."""
    roi  = ROI.query.get_or_404(roi_id)
    data = request.get_json()

    if 'name' in data:
        roi.name = data['name']
    if 'level' in data:
        roi.level = data['level']
    if 'is_active' in data:
        roi.is_active = bool(data['is_active'])
    if 'duration_threshold' in data:
        val = int(data['duration_threshold'])
        roi.duration_threshold = max(3, min(30, val))  # clamp 3–30
    if 'points' in data:
        if len(data['points']) < 3:
            return jsonify({'error': 'Polygon cần ít nhất 3 điểm'}), 400
        roi.points = data['points']

    db.session.commit()

    try:
        from app.services.alert_engine import alert_engine
        alert_engine.invalidate_cache()
    except Exception:
        pass

    return jsonify(roi.to_dict())


@roi_bp.route('/rois/<int:roi_id>', methods=['DELETE'])
@login_required
@admin_required
def delete_roi(roi_id):
    """Xóa ROI."""
    roi = ROI.query.get_or_404(roi_id)
    db.session.delete(roi)
    db.session.commit()

    try:
        from app.services.alert_engine import alert_engine
        alert_engine.invalidate_cache()
    except Exception:
        pass

    return jsonify({'message': f'Đã xóa ROI #{roi_id}'})


@roi_bp.route('/rois/<int:roi_id>/toggle', methods=['POST'])
@login_required
@admin_required
def toggle_roi(roi_id):
    """Bật/tắt nhanh ROI."""
    roi = ROI.query.get_or_404(roi_id)
    roi.is_active = not roi.is_active
    db.session.commit()

    try:
        from app.services.alert_engine import alert_engine
        alert_engine.invalidate_cache()
    except Exception:
        pass

    return jsonify({'is_active': roi.is_active, 'roi': roi.to_dict()})


# ══════════════════════════════════════════════════════════
# EVENTS (cảnh báo)
# ══════════════════════════════════════════════════════════

@roi_bp.route('/events', methods=['GET'])
@login_required
def get_events():
    """
    Lấy danh sách events với bộ lọc.
    Query params: status, level, limit (mặc định 100)
    """
    status = request.args.get('status')
    level  = request.args.get('level')
    limit  = min(int(request.args.get('limit', 100)), 500)

    q = Event.query.order_by(Event.started_at.desc())
    if status:
        q = q.filter_by(status=status)
    if level:
        q = q.filter_by(level=level)

    events = q.limit(limit).all()
    return jsonify([e.to_dict() for e in events])


@roi_bp.route('/events/count', methods=['GET'])
@login_required
def get_events_count():
    """Đếm số event chưa duyệt (pending) để cập nhật badge sidebar."""
    pending_count = Event.query.filter_by(status='pending').count()
    total          = Event.query.count()
    return jsonify({'new': pending_count, 'total': total})


@roi_bp.route('/events/<int:event_id>', methods=['PATCH'])
@login_required
def update_event_status(event_id):
    """Cập nhật trạng thái event: pending -> confirmed / ignored."""
    from datetime import datetime
    ev   = Event.query.get_or_404(event_id)
    data = request.get_json()

    allowed_statuses = {'pending', 'confirmed', 'ignored'}
    new_status = data.get('status')
    if new_status not in allowed_statuses:
        return jsonify({'error': f'Status không hợp lệ. Chọn: {allowed_statuses}'}), 400

    ev.status = new_status
    if new_status in {'confirmed', 'ignored'}:
        ev.handled_by = current_user.id
        ev.handled_at = datetime.utcnow()

    if 'note' in data:
        ev.note = data['note']
    db.session.commit()
    return jsonify(ev.to_dict())


@roi_bp.route('/events/mark_all_seen', methods=['POST'])
@login_required
def mark_all_seen():
    """Đánh dấu tất cả event 'pending' thành 'ignored'."""
    from datetime import datetime
    Event.query.filter_by(status='pending').update({
        'status': 'ignored',
        'handled_by': current_user.id,
        'handled_at': datetime.utcnow()
    })
    db.session.commit()
    return jsonify({'message': 'Đã đánh dấu tất cả là đã bỏ qua'})


# ══════════════════════════════════════════════════════════
# Snapshot camera (dùng cho canvas vẽ ROI)
# ══════════════════════════════════════════════════════════

@roi_bp.route('/camera_snapshot')
@login_required
def camera_snapshot():
    """
    Trả về 1 frame JPEG tĩnh để làm nền canvas vẽ ROI.
    Dùng cùng singleton camera với /video_feed.
    """
    import io, os
    from flask import send_file
    try:
        from app.routes.main import _get_camera
        cam = _get_camera()          # đảm bảo camera đã start
        frame_bytes = cam.get_frame()
        resp = send_file(io.BytesIO(frame_bytes), mimetype='image/jpeg')
        # Không cache: mỗi lần gọi phải là frame mới nhất
        resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate'
        resp.headers['Pragma'] = 'no-cache'
        return resp
    except Exception as e:
        return jsonify({'error': str(e)}), 500
