import json
import logging
import random
import re
import threading
import time
import os

import requests
from html.parser import HTMLParser

LOG = logging.getLogger("JakeTheSnake")


class ProxyTableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self._in_td = False
        self._cells = []
        self._row = []
        self._rows = []
        self._skip_row = False

    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            self._row = []
            self._skip_row = False
        if tag == 'td':
            self._in_td = True
            self._cells = []

    def handle_endtag(self, tag):
        if tag == 'td':
            self._in_td = False
        if tag == 'tr' and not self._skip_row and len(self._row) >= 2:
            self._rows.append(self._row)

    def handle_data(self, data):
        if self._in_td:
            stripped = data.strip()
            if stripped:
                self._cells.append(stripped)
                self._row.append(stripped)


class FreeProxyScraper:
    SOURCES = [
        {
            "url": "https://free-proxy-list.net/",
            "table": 0,
            "ip_col": 0,
            "port_col": 1,
        },
        {
            "url": "https://www.sslproxies.org/",
            "table": 0,
            "ip_col": 0,
            "port_col": 1,
        },
        {
            "url": "https://www.us-proxy.org/",
            "table": 0,
            "ip_col": 0,
            "port_col": 1,
        },
        {
            "url": "https://api.proxyscrape.com/?request=getproxies&proxytype=http&timeout=10000&country=all",
            "type": "plain",
        },
        {
            "url": "https://api.proxyscrape.com/?request=getproxies&proxytype=socks4&timeout=10000&country=all",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/TheSpeedX/SOCKS-List/master/http.txt",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/http.txt",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/socks4.txt",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/socks5.txt",
            "type": "plain",
        },
        {
            "url": "https://www.proxy-list.download/api/v1/get?type=http",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/clarketm/proxy-list/master/proxy-list-raw.txt",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/roosterkid/openproxylist/main/HTTPS_RAW.txt",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/roosterkid/openproxylist/main/SOCKS4_RAW.txt",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/roosterkid/openproxylist/main/SOCKS5_RAW.txt",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/mertguvencli/http-proxy-list/main/proxy-list.txt",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/opsxcq/proxy-list/master/list.txt",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/sunny9577/proxy-scraper/master/proxies.txt",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/vakhov/fresh-proxy-list/master/http.txt",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/vakhov/fresh-proxy-list/master/socks4.txt",
            "type": "plain",
        },
        {
            "url": "https://raw.githubusercontent.com/vakhov/fresh-proxy-list/master/socks5.txt",
            "type": "plain",
        },
        {
            "url": "https://proxylist.geonode.com/api/proxy-list?limit=100&page=1&sort_by=lastChecked&sort_type=desc&protocols=http%2Chttps",
            "type": "json",
            "path": ["data", "ip", "port"],
            "protocols": ["http", "https"],
        },
        {
            "url": "https://proxylist.geonode.com/api/proxy-list?limit=100&page=1&sort_by=lastChecked&sort_type=desc&protocols=socks4%2Csocks5",
            "type": "json",
            "path": ["data", "ip", "port"],
            "protocols": ["socks4", "socks5"],
        },
    ]

    def __init__(self):
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        })

    def scrape(self, max_sources=0):
        found = set()
        sources = list(self.SOURCES)
        random.shuffle(sources)
        if max_sources > 0:
            sources = sources[:max_sources]

        for src in sources:
            try:
                r = self._session.get(src["url"], timeout=20)
                if r.status_code != 200:
                    continue
                src_type = src.get("type", "table")
                if src_type == "plain":
                    for line in r.text.splitlines():
                        line = line.strip()
                        if line and ":" in line and not line.startswith("<!") and not line.startswith("//"):
                            ip, port = line.split(":", 1)
                            port = port.split()[0] if port.split() else port
                            if self._valid_ip(ip) and port.isdigit():
                                found.add(f"{ip}:{port}")
                elif src_type == "json":
                    try:
                        data = r.json()
                        path = src.get("path", ["data", "ip", "port"])
                        items = data
                        for key in path[:-2]:
                            if isinstance(items, dict):
                                items = items.get(key, [])
                            elif isinstance(items, list):
                                items = items[int(key)] if key.isdigit() else items
                        ip_key = path[-2]
                        port_key = path[-1]
                        entries = items if isinstance(items, list) else []
                        for entry in entries:
                            ip_val = entry.get(ip_key, "") if isinstance(entry, dict) else ""
                            port_val = entry.get(port_key, "") if isinstance(entry, dict) else ""
                            port_str = re.sub(r'[^0-9]', '', str(port_val))
                            if self._valid_ip(str(ip_val)) and port_str.isdigit():
                                found.add(f"{ip_val}:{port_str}")
                    except Exception:
                        pass
                else:
                    parser = ProxyTableParser()
                    try:
                        parser.feed(r.text)
                    except Exception:
                        continue
                    for row in parser._rows:
                        ip = row[src.get("ip_col", 0)] if len(row) > src.get("ip_col", 0) else ""
                        port = row[src.get("port_col", 1)] if len(row) > src.get("port_col", 1) else ""
                        ip = re.sub(r'[^0-9.]', '', ip)
                        port = re.sub(r'[^0-9]', '', port)
                        if self._valid_ip(ip) and port.isdigit():
                            found.add(f"{ip}:{port}")
                LOG.info("FreeProxyScraper: %s found %d proxies from %s", src.get("url"), len(found), src["url"])
            except Exception as e:
                LOG.debug("FreeProxyScraper: %s failed: %s", src["url"], e)

        LOG.info("FreeProxyScraper: total %d unique proxies scraped", len(found))
        return list(found)

    @staticmethod
    def _valid_ip(ip):
        try:
            parts = ip.split(".")
            if len(parts) != 4:
                return False
            return all(0 <= int(p) <= 255 for p in parts)
        except (ValueError, AttributeError):
            return False


class ProxyPool:
    def __init__(self):
        self._proxies = []
        self._lock = threading.Lock()
        self._test_url = "http://httpbin.org/ip"
        self._test_timeout = 10

    def load(self, sources=None, auto_scrape=True):
        if sources is None:
            sources = []
        for src in sources:
            src = src.strip()
            if not src:
                continue
            if src.startswith("http"):
                self._load_from_url(src)
            elif os.path.isfile(src):
                self._load_from_file(src)
            else:
                self.add(src)

        if auto_scrape and len(self._proxies) < 10:
            LOG.info("ProxyPool: few proxies (%d), scraping free sources...", len(self._proxies))
            try:
                scraper = FreeProxyScraper()
                scraped = scraper.scrape(max_sources=5)
                for p in scraped:
                    self.add(p)
                LOG.info("ProxyPool: added %d free proxies", len(scraped))
            except Exception as e:
                LOG.warning("ProxyPool: auto-scrape failed: %s", e)

    def _load_from_url(self, url):
        try:
            resp = requests.get(url, timeout=15)
            text = resp.text.strip()
            for line in text.splitlines():
                line = line.strip()
                if line and ":" in line:
                    self.add(line)
            LOG.info("ProxyPool: loaded %d proxies from %s", len(self._proxies), url)
        except Exception as e:
            LOG.error("ProxyPool: failed to load from %s: %s", url, e)

    def _load_from_file(self, path):
        try:
            with open(path) as f:
                for line in f:
                    line = line.strip()
                    if line and ":" in line:
                        self.add(line)
            LOG.info("ProxyPool: loaded %d proxies from %s", len(self._proxies), path)
        except Exception as e:
            LOG.error("ProxyPool: failed to load from %s: %s", path, e)

    def add(self, proxy_str, validate=False):
        if validate:
            try:
                from jts.models import ProxyValidator
                if not ProxyValidator.validate(proxy_str):
                    return
            except Exception:
                pass
        with self._lock:
            entry = {
                "raw": proxy_str,
                "http": f"http://{proxy_str}",
                "https": f"http://{proxy_str}",
                "score": 100,
                "last_checked": 0,
                "failures": 0,
            }
            if "@" in proxy_str:
                auth, hostport = proxy_str.rsplit("@", 1)
                entry["auth"] = auth
            self._proxies.append(entry)

    def get(self):
        with self._lock:
            alive = [p for p in self._proxies if p["score"] > 0]
            if not alive:
                return None
            weights = [p["score"] for p in alive]
            total = sum(weights)
            if total == 0:
                return random.choice(alive) if alive else None
            r = random.uniform(0, total)
            upto = 0
            chosen = alive[0]
            for p in alive:
                upto += p["score"]
                if upto >= r:
                    chosen = p
                    break
            return chosen

    def report_failure(self, proxy_entry):
        with self._lock:
            proxy_entry["failures"] += 1
            penalty = max(10, 30 // (proxy_entry["failures"] + 1))
            proxy_entry["score"] = max(0, proxy_entry["score"] - penalty)

    def report_success(self, proxy_entry):
        with self._lock:
            proxy_entry["failures"] = 0
            proxy_entry["score"] = min(100, proxy_entry["score"] + 5)
            proxy_entry["last_checked"] = time.time()

    def validate_all(self, concurrency=10):
        from concurrent.futures import ThreadPoolExecutor, as_completed
        def _test(p):
            try:
                r = requests.get(
                    self._test_url,
                    proxies={"http": p["http"], "https": p["https"]},
                    timeout=self._test_timeout,
                )
                if r.status_code == 200:
                    self.report_success(p)
                    return True
            except Exception:
                pass
            self.report_failure(p)
            return False
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            with self._lock:
                snap = list(self._proxies)
            futures = {pool.submit(_test, p): p for p in snap}
            results = []
            for fut in as_completed(futures):
                results.append(fut.result())
        LOG.info("ProxyPool: validated %d proxies, %d alive", len(results), sum(1 for r in results if r))

    def stats(self):
        with self._lock:
            total = len(self._proxies)
            alive = sum(1 for p in self._proxies if p["score"] > 0)
            return {"total": total, "alive": alive, "dead": total - alive}


proxy_pool = ProxyPool()
