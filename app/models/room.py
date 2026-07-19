from app import db

class Room(db.Model):
    """
    Model quản lý thông tin các phòng máy tính đang được giám sát.
    Relationship với Event sẽ được thêm lại ở giai đoạn sau khi Event
    có cột room_id (hiện tại Event chỉ liên kết với ROI).
    """
    __tablename__ = 'rooms'

    id = db.Column(db.Integer, primary_key=True)

    # Tên phòng máy, ví dụ: "Phòng Thực hành 1", "Lab A1"
    name = db.Column(db.String(100), unique=True, nullable=False)

    # Vị trí (VD: Tầng 1 Khu A)
    location = db.Column(db.String(200), nullable=True)

    # Trạng thái phòng: True (Đang hoạt động), False (Đóng cửa)
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    # NOTE: Relationship với Event tạm thời bị xóa vì Event hiện chỉ
    # liên kết với ROI. Sẽ khôi phục khi Event có room_id FK.

    def __repr__(self):
        return f'<Room {self.name}>'
