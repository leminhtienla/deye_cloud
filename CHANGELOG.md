# Changelog

## v0.1.1 (2026-12-30)

### Sửa lỗi & cải tiến
- Lọc giá trị `NaN`/`Inf` trong `_to_float` ở `sensor.py` để tránh lỗi ghi nhận trạng thái cảm biến số trên Home Assistant.
- Chuyển liên kết thiết bị biến tần sang `via_device_id` (tương thích `DeviceInfo` dạng dataclass trên Home Assistant 2026.x, bỏ cảnh báo `via_device` cũ).
- Đồng bộ thông tin tài khoản/trạm khi khởi tạo `DeyeSettingsCoordinator` và cập nhật phiên bản `0.1.1`.

## v0.1.0 (2026-12-29)

### Tính năng mới
- Xác thực OAuth 2 bước qua cổng web DeyeCloud (SHA-256 mật khẩu, tự phát hiện trung tâm dữ liệu `eu`/`us`/`in`, `switch_org`, tự động `refresh_token` và đăng nhập lại khi gặp 401).
- Config Flow hiện đại với Subentry `station` (thêm nhiều trạm trong 1 tài khoản), hỗ trợ `reconfigure`, `reauth` và `OptionsFlow` chỉnh chu kỳ quét (30–600 giây, mặc định 60 giây).
- 35 cảm biến cấp Trạm (26 bật mặc định; tổng hợp tự động cho hệ nhiều biến tần song song) và 98 cảm biến cấp từng Biến tần (42 bật mặc định; 3 pha, 4 MPPT, CT ngoài, UPS, BMS, bộ đếm kWh `TOTAL_INCREASING`, chẩn đoán `M1`/`S2`).
- Service `deye_cloud.export_history`: xuất lịch sử CSV + JSON vào `deye_export/` cho cả Trạm (5 phút/điểm, tối đa 31 ngày) và Biến tần (3 phút/điểm, ~131 cột, tối đa 7 ngày).
- Cài đặt từ xa nhóm `G1114` (mặc định tắt toàn bộ entity để an toàn, đọc sống trước khi ghi): cài đặt pin (`r_dcsz`/`s_dcsz`), chế độ làm việc (`r_cnjgzms`/`s_cnjgzms`), lịch TOU 6 khung giờ (`r_cnjgzms2`/`s_cnjgzms2`) kèm service `deye_cloud.set_tou_schedule` ghi đồng bộ 1 lần.
