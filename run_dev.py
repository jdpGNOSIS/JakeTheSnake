"""Developer entry point — uses Flask's built-in dev server with debug mode."""
import os
import sys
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

os.environ.setdefault("JTS_DEBUG", "1")
os.environ.setdefault("JTS_LOG_LEVEL", "DEBUG")
os.environ.setdefault("JTS_LOG_DIR", str(BASE_DIR / "logs"))
os.environ.setdefault("JTS_LOG_FILE", str(BASE_DIR / "logs" / "jts_dev.log"))

from jts.config import Config
from jts.browser_pool import browser_pool
from jts.util import api_limiter
from jts.app import create_app
from jts import __version__

import logging

os.makedirs(Config.LOG_DIR, exist_ok=True)

browser_pool.configure(Config.BROWSER_POOL_SIZE)
api_limiter.rate = Config.API_RATE_LIMIT
api_limiter.burst = Config.API_RATE_BURST

logging.basicConfig(
    level=getattr(logging, Config.LOG_LEVEL.upper(), logging.DEBUG),
    format="%(asctime)s [JTS] %(levelname)s: %(message)s",
    handlers=[
        logging.FileHandler(Config.LOG_FILE),
        logging.StreamHandler(sys.stdout),
    ],
)

app = create_app()

if __name__ == "__main__":
    logging.getLogger("JakeTheSnake").info(
        "JakeTheSnake v%s starting in DEV mode on http://localhost:%d",
        __version__, Config.PORT,
    )
    app.run(host=Config.HOST, port=Config.PORT, debug=True)
