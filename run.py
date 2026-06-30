import os
import sys
import subprocess
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

try:
    from dotenv import load_dotenv
    dotenv_path = BASE_DIR / ".env"
    if dotenv_path.exists():
        load_dotenv(dotenv_path, override=False)
except ImportError:
    pass

os.environ.setdefault("JTS_LOG_DIR", str(BASE_DIR / "logs"))
os.environ.setdefault("JTS_LOG_FILE", str(BASE_DIR / "logs" / "jts.log"))

from jts.config import Config
from jts.app import create_app
from jts import __version__
from jts.browser_pool import browser_pool
from jts.util import api_limiter

import threading
import logging
import logging.handlers

os.makedirs(Config.LOG_DIR, exist_ok=True)

browser_pool.configure(Config.BROWSER_POOL_SIZE)
api_limiter.rate = Config.API_RATE_LIMIT
api_limiter.burst = Config.API_RATE_BURST

root_logger = logging.getLogger("JakeTheSnake")
root_logger.propagate = False
root_logger.setLevel(getattr(logging, Config.LOG_LEVEL.upper(), logging.INFO))

fmt = logging.Formatter("%(asctime)s [JTS] %(levelname)s: %(message)s")

fh = logging.handlers.RotatingFileHandler(
    Config.LOG_FILE,
    maxBytes=Config.LOG_MAX_BYTES,
    backupCount=Config.LOG_BACKUP_COUNT,
)
fh.setFormatter(fmt)
root_logger.addHandler(fh)

sh = logging.StreamHandler(sys.stdout)
sh.setFormatter(fmt)
sh.setStream(open(sys.stdout.fileno(), mode='w', encoding='utf-8', errors='replace'))
root_logger.addHandler(sh)


def _find_playwright_browsers():
    """Check if Playwright Chromium is installed."""
    possible_dirs = []
    if os.name == "nt":
        base = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
        if base:
            possible_dirs.append(base)
        possible_dirs.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright"))
        possible_dirs.append(os.path.join(os.environ.get("USERPROFILE", ""), "AppData", "Local", "ms-playwright"))
    else:
        possible_dirs.append(os.path.expanduser("~/.cache/ms-playwright"))
    for d in possible_dirs:
        if os.path.isdir(d):
            for entry in os.listdir(d):
                if "chromium" in entry.lower():
                    return os.path.join(d, entry)
    return None


def ensure_playwright():
    """Check Playwright in background — don't block server start."""
    found = _find_playwright_browsers()
    if found:
        root_logger.info("Playwright Chromium ready: %s", found)
        return

    root_logger.info("Playwright Chromium not found — installing in background...")

    def _install():
        try:
            result = subprocess.run(
                [sys.executable, "-m", "playwright", "install", "chromium"],
                capture_output=True, text=True, timeout=180,
            )
            if result.returncode == 0:
                root_logger.info("Playwright Chromium installed (background)")
            else:
                root_logger.warning("Playwright install: %s", (result.stderr or result.stdout)[:300])
        except subprocess.TimeoutExpired:
            root_logger.warning("Playwright install timed out. Run manually: playwright install chromium")
        except Exception as e:
            root_logger.warning("Playwright install failed: %s", e)

    t = threading.Thread(target=_install, daemon=True)
    t.start()


def init_proxies():
    from jts.proxy import proxy_pool
    sources = [s.strip() for s in Config.PROXY_SOURCES.split(",") if s.strip()]
    auto_scrape = os.environ.get("JTS_AUTO_SCRAPE_PROXIES", "1") == "1"
    proxy_pool.load(sources if sources else None, auto_scrape=auto_scrape)
    if sources and Config.PROXY_VALIDATE_ON_START:
        root_logger.info("Validating proxies on startup...")
        proxy_pool.validate_all()


app = create_app()

if __name__ == "__main__":
    root_logger.info("JakeTheSnake v%s starting in REAL mode on http://localhost:%d", __version__, Config.PORT)
    LOG = root_logger

    ensure_playwright()
    init_proxies()
    try:
        browser_pool.start()
    except Exception as e:
        root_logger.warning("Browser pool start failed (will create browsers on demand): %s", e)
    # Start account health monitor
    try:
        from jts.models import AccountHealthMonitor
        _health_monitor = AccountHealthMonitor()
        _health_monitor.start()
    except Exception as e:
        root_logger.warning("Account health monitor failed to start: %s", e)
    # Start cookie health monitor (auto-refresh before expiry)
    try:
        from jts.models import cookie_monitor
        cookie_monitor.start()
    except Exception as e:
        root_logger.debug("Cookie health monitor: %s", e)
    try:
        from waitress import serve
        serve(app, host=Config.HOST, port=Config.PORT)
    except ImportError:
        root_logger.warning("waitress not installed, falling back to Flask dev server")
        app.run(host=Config.HOST, port=Config.PORT, debug=False)
