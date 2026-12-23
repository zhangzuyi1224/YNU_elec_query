"""配置与常量。"""

from __future__ import annotations

from pathlib import Path

BASE_URL = "https://ecard.ynu.edu.cn"
LOGIN_PAGE_URL = f"{BASE_URL}/epay/person/index"
LOGIN_FORM_ACTION_FALLBACK = "/epay/j_spring_security_check"
ELECTRIC_QUERY_URL = f"{BASE_URL}/epay/electric/load4electricbill"
ELECTRIC_API_BASE = f"{BASE_URL}/epay/electric"
ELECTRIC_AREA_API = f"{ELECTRIC_API_BASE}/queryelectricarea"
ELECTRIC_DISTRICT_API = f"{ELECTRIC_API_BASE}/queryelectricdistricts"
ELECTRIC_BUILDING_API = f"{ELECTRIC_API_BASE}/queryelectricbuis"
ELECTRIC_FLOOR_API = f"{ELECTRIC_API_BASE}/queryelectricfloors"
ELECTRIC_ROOM_API = f"{ELECTRIC_API_BASE}/queryelectricrooms"
ELECTRIC_BILL_API = f"{ELECTRIC_API_BASE}/queryelectricbill"

# 抓取页面可确认的默认字段名
FIELD_USERNAME = "j_username"
FIELD_PASSWORD = "j_password"
FIELD_CAPTCHA = "imageCodeName"
FIELD_CSRF = "_csrf"
FIELD_ELCSYS_ID = "elcsysid"

BASE_DIR = Path(__file__).resolve().parent

APP_VERSION = "v2.2.0"
GITHUB_REPO = "zhangzuyi1224/YNU_elec_query"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_REPO}"
GITHUB_RELEASES_URL = f"{GITHUB_REPO_URL}/releases"

APP_CONFIG_FILE = BASE_DIR / "query_config.json"
LOG_FILE = BASE_DIR / "query.log"
ALERT_STATE_FILE = BASE_DIR / ".alert_state.json"
DAEMON_PID_FILE = BASE_DIR / ".daemon.pid"

UI_HOST = "127.0.0.1"
UI_DEFAULT_PORT = 18765

REQUEST_TIMEOUT = 15
LOGIN_MAX_ATTEMPTS = 3
NETWORK_RETRY_TOTAL = 3

# 通过页面源码可确认的验证码路径前缀
CAPTCHA_SRC_HINT = "/epay/codeimage"

DEBUG_LOG_HTTP = True

SMTP_PRESETS: dict[str, dict[str, object]] = {
    "qq": {"label": "QQ 邮箱", "smtpHost": "smtp.qq.com", "smtpPort": 465, "useSsl": True},
    "163": {"label": "网易 163 邮箱", "smtpHost": "smtp.163.com", "smtpPort": 465, "useSsl": True},
    "126": {"label": "网易 126 邮箱", "smtpHost": "smtp.126.com", "smtpPort": 465, "useSsl": True},
    "gmail": {"label": "Gmail", "smtpHost": "smtp.gmail.com", "smtpPort": 465, "useSsl": True},
    "outlook": {"label": "Outlook / Hotmail", "smtpHost": "smtp.office365.com", "smtpPort": 587, "useSsl": False},
    "custom": {"label": "自定义 SMTP", "smtpHost": "", "smtpPort": 465, "useSsl": True},
}
