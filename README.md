# Deye Cloud Inverter cho Home Assistant

Custom integration (HACS / Marketplace) kết nối trực tiếp cổng web **DeyeCloud** bằng tài khoản người dùng (không cần đăng ký Developer AppId/AppSecret), hỗ trợ:

- **Tự động xác thực OAuth 2 bước**: tự băm mật khẩu SHA-256, tự nhận diện trung tâm dữ liệu (`eu` / `us` / `in`), hỗ trợ cả tài khoản cá nhân (`org_id=0`) lẫn tài khoản tổ chức và tự làm mới token (`refresh_token` / re-login khi hết hạn).
- **Mô hình Hub + Subentry trạm điện**: đăng nhập 1 lần, chọn một hoặc nhiều trạm ngay khi thêm, có thể bấm **Thêm trạm điện** bất cứ lúc nào.
- **Tối ưu cho hệ nhiều máy chạy song song (Master/Slave)**:
  - **1 thiết bị cấp Trạm** (`Deye <Tên trạm>`): 35 cảm biến tổng hợp công suất PV, Tải tổng / Tải thường / UPS, Lưới (mua/bán), Pin (SOC, áp, sạc/xả), sản lượng ngày/tháng/năm/tổng — sẵn sàng gắn trực tiếp vào `sunsynk-power-flow-card` và Energy Dashboard.
  - **Mỗi biến tần 1 thiết bị riêng** (`Deye <Tên trạm> M1/S2 <SN>`): 98 cảm biến chi tiết 3 pha (`L1/L2/L3`), PV1–PV4, CT ngoài, tải UPS, BMS, nhiệt độ AC/DC, vai trò song song (`M1`/`S2`) và firmware (42 cảm biến chính bật mặc định, 56 cảm biến phụ tắt sẵn để giữ nhẹ SQLite Recorder).
- **Xuất dữ liệu lịch sử (`deye_cloud.export_history`)**:
  - Thiết bị **Trạm**: 5 phút/điểm, tối đa 31 ngày/lần.
  - Thiết bị **Biến tần**: 3 phút/điểm với đủ ~131 thông số 3 pha & BMS, tối đa 7 ngày/lần.
  - Xuất CSV (UTF-8) + file JSON mô tả cột vào `/config/deye_export/`.
- **Cài đặt từ xa & Lịch TOU 6 khung giờ** (nhóm lệnh `G1114`):
  - Tất cả entity điều khiển (`select`, `switch`, `number`, `text`, `button`) đều **mặc định TẮT** để đảm bảo an toàn; chỉ bật ở máy **Master (`M1`)**.
  - Trước mọi lệnh ghi, integration luôn đọc trực tiếp thanh ghi hiện hành từ biến tần rồi mới ghép phần thay đổi và ghi lại.
  - Hỗ trợ service `deye_cloud.set_tou_schedule` ghi đồng bộ nhiều khung giờ TOU (1–6) trong 1 lệnh duy nhất.

## Quy ước dấu (đã đối chiếu số đo thực tế)

| Đại lượng | Dấu dương (`> 0`) | Dấu âm (`< 0`) |
| --- | --- | --- |
| Công suất pin (`battery_power` / `B_P1`) | Đang **xả** pin | Đang **sạc** vào pin |
| Dòng pin (`battery_current` / `B_CT`) | Đang **xả** pin | Đang **sạc** vào pin |
| Công suất lưới (`grid_power` / `wirePower` / `PG_Pt1`) | Đang **mua** từ lưới | Đang **bán** lên lưới |

Ngoài ra integration có sẵn các sensor không âm riêng: **Công suất sạc pin**, **Công suất xả pin**, **Công suất mua lưới**, **Công suất bán lưới**.

## Cài đặt

### Qua HACS / HA Marketplace (Custom Repository)
1. Mở **HACS / Marketplace** → **Custom repositories** → thêm URL kho này, chọn loại **Integration**.
2. Tải **Deye Cloud Inverter** và khởi động lại Home Assistant.
3. Vào **Settings → Devices & Services → Add Integration → Deye Cloud Inverter**, đăng nhập bằng email và mật khẩu DeyeCloud.

### Cài thủ công
Chép thư mục `custom_components/deye_cloud` vào `/config/custom_components/deye_cloud` rồi khởi động lại Home Assistant.

## Yêu cầu
- Home Assistant **2026.2** trở lên (khuyên dùng 2026.12+).
- Không cần thư viện ngoài bổ sung (`requirements: []`).
