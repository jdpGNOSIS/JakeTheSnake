import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent


def _bool(val):
    return str(val).lower() in ("1", "true", "yes")


class Config:
    SECRET_KEY = os.environ.get("JTS_SECRET_KEY", os.urandom(24).hex())
    PORT = int(os.environ.get("JTS_PORT", 5000))
    HOST = os.environ.get("JTS_HOST", "0.0.0.0")
    DEBUG = _bool(os.environ.get("JTS_DEBUG", "0"))

    DB_PATH = os.environ.get("JTS_DB_PATH", str(BASE_DIR / "snake_pit.db"))

    LOG_DIR = os.environ.get("JTS_LOG_DIR", str(BASE_DIR / "logs"))
    LOG_LEVEL = os.environ.get("JTS_LOG_LEVEL", "INFO")
    LOG_FILE = os.environ.get("JTS_LOG_FILE", str(Path(LOG_DIR) / "jts.log"))
    LOG_MAX_BYTES = int(os.environ.get("JTS_LOG_MAX_BYTES", 10 * 1024 * 1024))
    LOG_BACKUP_COUNT = int(os.environ.get("JTS_LOG_BACKUP_COUNT", 5))

    MAX_WORKERS = int(os.environ.get("JTS_MAX_WORKERS", 5))
    REQUEST_TIMEOUT = int(os.environ.get("JTS_REQUEST_TIMEOUT", 30))

    EMAIL_RATE = float(os.environ.get("JTS_EMAIL_RATE", "0.3"))
    EMAIL_BURST = int(os.environ.get("JTS_EMAIL_BURST", "4"))
    EMAIL_RETRY_MAX = int(os.environ.get("JTS_EMAIL_RETRY_MAX", "5"))

    BATCH_SIZE = int(os.environ.get("JTS_BATCH_SIZE", "10"))
    JOB_MAX = int(os.environ.get("JTS_JOB_MAX", "10000"))

    BROWSER_POOL_SIZE = int(os.environ.get("JTS_BROWSER_POOL_SIZE", "20"))
    BROWSER_TIMEOUT = int(os.environ.get("JTS_BROWSER_TIMEOUT", "30000"))

    API_RATE_LIMIT = int(os.environ.get("JTS_API_RATE_LIMIT", "20"))
    API_RATE_BURST = int(os.environ.get("JTS_API_RATE_BURST", "30"))

    NOTIFY_METHOD = os.environ.get("JTS_NOTIFY_METHOD", "log")
    NOTIFY_WEBHOOK_URL = os.environ.get("JTS_NOTIFY_WEBHOOK_URL", "")
    NOTIFY_EMAIL_TO = os.environ.get("JTS_NOTIFY_EMAIL_TO", "")
    NOTIFY_EMAIL_FROM = os.environ.get("JTS_NOTIFY_EMAIL_FROM", "jake@snakemail.com")
    NOTIFY_SMTP_HOST = os.environ.get("JTS_NOTIFY_SMTP_HOST", "localhost")
    NOTIFY_SMTP_PORT = int(os.environ.get("JTS_NOTIFY_SMTP_PORT", 25))
    NOTIFY_SMTP_USER = os.environ.get("JTS_NOTIFY_SMTP_USER", "")
    NOTIFY_SMTP_PASS = os.environ.get("JTS_NOTIFY_SMTP_PASS", "")
    NOTIFY_SMTP_TLS = _bool(os.environ.get("JTS_NOTIFY_SMTP_TLS", "0"))
    NOTIFY_WEBHOOK_TOKEN = os.environ.get("JTS_NOTIFY_WEBHOOK_TOKEN", "")

    PROXY_SOURCES = os.environ.get("JTS_PROXY_SOURCES", "")
    PROXY_VALIDATE_ON_START = _bool(os.environ.get("JTS_PROXY_VALIDATE_ON_START", "0"))

    CAPTCHA_KEY = os.environ.get("JTS_CAPTCHA_KEY", "")
    CAPTCHA_SERVICE = os.environ.get("JTS_CAPTCHA_SERVICE", "2captcha")

    SMS_API_KEY = os.environ.get("JTS_SMS_API_KEY", "")
    SMS_SERVICE = os.environ.get("JTS_SMS_SERVICE", "free")
    SMS_COUNTRY = os.environ.get("JTS_SMS_COUNTRY", "12")
    SMS_MAX_RETRY = int(os.environ.get("JTS_SMS_MAX_RETRY", 3))

    EMAIL_FALLBACK_DOMAINS = os.environ.get("JTS_EMAIL_FALLBACK_DOMAINS", "mail.tm,guerrillamail.com,tempmail.net")
    SIGNUP_RETRY_MAX = int(os.environ.get("JTS_SIGNUP_RETRY_MAX", 3))
    AUTO_SCRAPE_PROXIES = os.environ.get("JTS_AUTO_SCRAPE_PROXIES", "1")

    EMAIL_PROVIDER = os.environ.get("JTS_EMAIL_PROVIDER", "mailtm")
    EMAIL_IMAP_HOST = os.environ.get("JTS_EMAIL_IMAP_HOST", "")
    EMAIL_IMAP_PORT = int(os.environ.get("JTS_EMAIL_IMAP_PORT", "993"))
    EMAIL_IMAP_USER = os.environ.get("JTS_EMAIL_IMAP_USER", "")
    EMAIL_IMAP_PASS = os.environ.get("JTS_EMAIL_IMAP_PASS", "")
    EMAIL_BASE_ADDRESS = os.environ.get("JTS_EMAIL_BASE_ADDRESS", "")
    EMAIL_CUSTOM_DOMAIN = os.environ.get("JTS_EMAIL_CUSTOM_DOMAIN", "")

    TEMPLATE_DIR = os.environ.get("JTS_TEMPLATE_DIR", str(BASE_DIR / "templates"))
    STATIC_DIR = os.environ.get("JTS_STATIC_DIR", str(BASE_DIR / "static"))
