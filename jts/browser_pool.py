import logging
import queue
import threading

LOG = logging.getLogger("JakeTheSnake")

BROWSER_ARGS = [
    "--no-sandbox",
    "--disable-blink-features=AutomationControlled",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--window-size=1280,800",
]


class BrowserPool:
    def __init__(self):
        self._playwright = None
        self._browsers = queue.Queue()
        self._all_browsers = []
        self._lock = threading.Lock()
        self._started = False
        self.size = 10

    def configure(self, size):
        self.size = size
        self._browsers = queue.Queue(maxsize=size)

    def start(self):
        if self._started:
            return
        with self._lock:
            if self._started:
                return
            try:
                from playwright.sync_api import sync_playwright
                self._playwright = sync_playwright().start()
                for i in range(self.size):
                    b = self._playwright.chromium.launch(
                        headless=True, args=list(BROWSER_ARGS),
                    )
                    self._browsers.put(b)
                    self._all_browsers.append(b)
                self._started = True
                LOG.info("BrowserPool: %d browsers ready", self.size)
            except Exception as e:
                LOG.error("BrowserPool: start failed: %s", e)
                raise

    def acquire(self, timeout=600):
        browser = self._browsers.get(timeout=timeout)
        if not browser.is_connected():
            LOG.warning("BrowserPool: replacing dead browser")
            browser = self._playwright.chromium.launch(
                headless=True, args=list(BROWSER_ARGS),
            )
            with self._lock:
                self._all_browsers.append(browser)
        return browser

    def release(self, browser):
        self._browsers.put(browser)

    @property
    def started(self):
        return self._started

    @property
    def available(self):
        return self._browsers.qsize()

    def stop(self):
        if not self._started:
            return
        LOG.info("BrowserPool: stopping %d browsers", len(self._all_browsers))
        for b in self._all_browsers:
            try:
                b.close()
            except Exception:
                pass
        if self._playwright:
            try:
                self._playwright.stop()
            except Exception:
                pass
        self._started = False


browser_pool = BrowserPool()
