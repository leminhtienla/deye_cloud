"""Hằng số cho Deye Cloud Inverter integration."""
from __future__ import annotations

DOMAIN = "deye_cloud"

# Cổng web DeyeCloud
BASE_URL = "https://www.deyecloud.com"
OAUTH_CLIENT_ID = "test"
SYSTEM_NAME = "Deye"
PLATFORM_NAME = "Web"

# Cấu hình tài khoản (Config Entry)
CONF_EMAIL = "email"
CONF_PASSWORD = "password"
CONF_DATA_CENTER = "data_center"
CONF_ORG_ID = "org_id"
CONF_ORG_NAME = "org_name"
CONF_SCAN_INTERVAL = "scan_interval"

# Cấu hình trạm (Config Subentry)
SUBENTRY_TYPE_STATION = "station"
CONF_STATION_ID = "station_id"
CONF_STATION_NAME = "station_name"
CONF_STATIONS = "stations"

DATA_CENTER_AUTO = "auto"
DATA_CENTERS = (DATA_CENTER_AUTO, "eu", "us", "in")
DEFAULT_ORG_ID = "0"

DEFAULT_SCAN_INTERVAL = 60  # giây
MIN_SCAN_INTERVAL = 30
MAX_SCAN_INTERVAL = 600

# Lịch sử & xuất file
SERVICE_EXPORT_HISTORY = "export_history"
SERVICE_SET_TOU_SCHEDULE = "set_tou_schedule"
ATTR_DEVICE_ID = "device_id"
ATTR_START_DATE = "start_date"
ATTR_END_DATE = "end_date"
ATTR_INCLUDE_DATA = "include_data"
MAX_STATION_HISTORY_DAYS = 31
MAX_INVERTER_HISTORY_DAYS = 7
EXPORT_DIR = "deye_export"  # trong thư mục cấu hình HA (không phải www/)

# Cài đặt từ xa (nhóm lệnh G1114 / batchParam)
DEFAULT_CODE_GROUP = "G1114"
SETTINGS_SCAN_INTERVAL = 600  # giây (chỉ đọc cache trên server)
SETTING_ORDER_TIMEOUT = 60  # giây gửi trong orderTimeout
SETTING_POLL_TIMEOUT = 75  # giây chờ phản hồi
SETTING_POLL_INTERVAL = 3  # giây giữa mỗi lần kiểm tra
ORDER_STATUS_DONE = 666
ORDER_STATUS_PENDING = 100
OP_TYPE_READ = 4
OP_TYPE_WRITE = 5

# Nhóm lệnh batchParam
GROUP_BATTERY = "dcsz"
GROUP_WORK_MODE = "cnjgzms"
GROUP_TOU = "cnjgzms2"

CODE_READ_BATTERY = "r_dcsz"
CODE_WRITE_BATTERY = "s_dcsz"
CODE_READ_WORK_MODE = "r_cnjgzms"
CODE_WRITE_WORK_MODE = "s_cnjgzms"
CODE_READ_TOU = "r_cnjgzms2"
CODE_WRITE_TOU = "s_cnjgzms2"

# Khóa đọc/ghi nhóm pin (đối chiếu HAR s_dcsz)
BATTERY_READ_KEYS: tuple[str, ...] = (
    "0062_006F", "0066", "006C", "006D", "0073", "0075", "0074",
    "0076", "0077", "0078", "0070", "00DF", "0065", "0064", "0063",
    "0069", "006A", "0082", "0081", "008C-1", "008C-2", "007E", "007F",
    "0080", "007B", "007C", "007D", "0079", "007A", "0072", "0071",
    "006B", "005D",
)
BATTERY_WRITE_KEYS: tuple[str, ...] = (
    "0062_006F", "0066", "006C", "006D", "0073", "0075", "0074",
    "0070", "00DF", "0082", "0081", "008C-1", "008C-2", "007F", "0080",
    "0079", "007A", "0072", "0071",
)
BATTERY_INT_VALUE_KEYS: frozenset[str] = frozenset({"0079", "007A", "0072"})

# Khóa đọc/ghi nhóm chế độ làm việc (r_cnjgzms / s_cnjgzms)
WORK_MODE_KEYS: tuple[str, ...] = (
    "008E", "0091", "0092-1", "0154", "008F", "008D",
    "0068", "0157-2", "010A", "0092",
)

# Khóa đọc/ghi nhóm TOU 6 khung giờ (đối chiếu HAR r_cnjgzms2 / s_cnjgzms2)
TOU_TIME_REGS: tuple[str, ...] = ("0094", "0095", "0096", "0097", "0098", "0099")
TOU_POWER_REGS: tuple[str, ...] = ("009A", "009B", "009C", "009D", "009E", "009F")
TOU_VOLT_REGS: tuple[str, ...] = ("00A0", "00A1", "00A2", "00A3", "00A4", "00A5")
TOU_SOC_REGS: tuple[str, ...] = ("00A6", "00A7", "00A8", "00A9", "00AA", "00AB")
TOU_ENABLE_REGS: tuple[str, ...] = ("00AC", "00AD", "00AE", "00AF", "00B0", "00B1")

TOU_WRITE_KEYS: tuple[str, ...] = (
    *TOU_ENABLE_REGS,
    "0092", "0092-1", "0092-9", "0075",
    *(f"{reg}-{bit}" for reg in TOU_ENABLE_REGS for bit in range(1, 7)),
    *TOU_TIME_REGS,
    *TOU_POWER_REGS,
    *TOU_VOLT_REGS,
    *TOU_SOC_REGS,
)
TOU_READ_KEYS: tuple[str, ...] = (*TOU_WRITE_KEYS, "0078")

# Thanh ghi pin & chế độ làm việc chính
REG_MAX_CHARGE_CURRENT = "006C"
REG_MAX_DISCHARGE_CURRENT = "006D"
REG_BATT_SHUTDOWN_SOC = "0073"
REG_BATT_RESTART_SOC = "0074"
REG_BATT_LOW_SOC = "0075"
REG_GRID_CHARGE_START_SOC = "007F"
REG_GRID_CHARGE_CURRENT = "0080"
REG_GRID_CHARGE_ENABLE = "0082"

REG_ENERGY_PATTERN = "008D"
REG_WORK_MODE = "008E"
REG_ZERO_EXPORT_POWER = "008F"
REG_SOLAR_SELL = "0091"
REG_TOU_WEEK_MASK = "0092"
REG_TOU_ENABLE = "0092-1"

# Giới hạn an toàn phía integration
MIN_SOC_LIMIT = 5
MAX_SOC_LIMIT = 100
MAX_CURRENT_A = 350
MAX_TOU_POWER_W = 16000
