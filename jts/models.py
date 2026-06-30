import asyncio
import hashlib
import json
import logging
import os
import queue
import random
import re
import socket
import sqlite3
import string
import threading
import time
import secrets
import math
import urllib.parse
import urllib.request
import http.cookiejar
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser

import requests

from .bot import Webbot
from .proxy import proxy_pool
from .util import mailtm_limiter
from .config import Config
from .persona import PersonaGenerator, persona_generator, FIRST_NAMES_MALE, LAST_NAMES
from .browser_pool import browser_pool

LOG = logging.getLogger("JakeTheSnake")

_domains_cache = {"domains": None, "expires": 0}
_domains_cache_lock = threading.Lock()

_cookie_storage = {}
_cookie_lock = threading.Lock()

PLATFORM_CONFIGS = {
    "instagram": {
        "name": "Instagram",
        "signup_url": "https://www.instagram.com/accounts/signup/",
        "follow_url": "https://www.instagram.com/{}/",
        "icon": "🐍",
    },
    "youtube": {
        "name": "YouTube",
        "signup_url": "https://accounts.google.com/SignUp",
        "follow_url": "https://www.youtube.com/@{}",
        "icon": "🐍",
    },
    "soundcloud": {
        "name": "SoundCloud",
        "signup_url": "https://soundcloud.com/signup",
        "follow_url": "https://soundcloud.com/{}",
        "icon": "🐍",
    },
}


class MailTMClient:
    BASE = "https://api.mail.tm"
    FALLBACK_DOMAINS = ["mail.tm", "guerrillamail.com"]

    def __init__(self):
        self._session = requests.Session()
        self._session.headers["Accept"] = "application/json"
        self._session.headers["Content-Type"] = "application/json"
        self._token = None
        self._account = None

    def _domains(self):
        now = time.time()
        with _domains_cache_lock:
            if _domains_cache["domains"] and _domains_cache["expires"] > now:
                return _domains_cache["domains"]
        try:
            r = self._session.get(f"{self.BASE}/domains", timeout=15)
            r.raise_for_status()
            data = r.json()
            if isinstance(data, list):
                raw = data
            elif isinstance(data, dict):
                raw = data.get("hydra:member", data.get("member", []))
            else:
                raw = []
            domains = [d["domain"] for d in raw if isinstance(d, dict) and d.get("domain")]
            if domains:
                with _domains_cache_lock:
                    _domains_cache["domains"] = domains
                    _domains_cache["expires"] = now + 3600
                return domains
        except Exception as e:
            LOG.warning("MailTM: domains API failed (%s), using fallback", e)
        return list(self.FALLBACK_DOMAINS)

    def create_account(self):
        domains = self._domains()
        if not domains:
            LOG.error("MailTM: no domains available")
            return None
        domain = random.choice(domains)
        local = f"jts_{self._random_word()}_{random.randint(100, 999)}"
        addr = f"{local}@{domain}"
        password = self._random_pass()
        max_retries = Config.EMAIL_RETRY_MAX
        for attempt in range(max_retries):
            mailtm_limiter.acquire()
            try:
                r = self._session.post(
                    f"{self.BASE}/accounts",
                    json={"address": addr, "password": password},
                    timeout=15,
                )
                if r.status_code == 201:
                    self._account = r.json()
                    self._login(addr, password)
                    LOG.info("MailTM: created %s", addr)
                    return {"email": addr, "password": password, "id": self._account.get("id")}
                if r.status_code == 429:
                    delay = 2 ** attempt + random.uniform(0, 2)
                    LOG.warning("MailTM: rate limited (attempt %d/%d), retrying in %.1fs", attempt + 1, max_retries, delay)
                    time.sleep(delay)
                    continue
                LOG.warning("MailTM: failed to create account (HTTP %d): %s", r.status_code, r.text[:200])
            except requests.exceptions.ConnectionError as e:
                delay = 2 ** attempt + random.uniform(0, 2)
                LOG.warning("MailTM: connection error (attempt %d/%d), retrying in %.1fs: %s", attempt + 1, max_retries, delay, e)
                time.sleep(delay)
                continue
            except Exception as e:
                LOG.error("MailTM: account creation failed: %s", e)
            return None
        LOG.error("MailTM: exhausted retries for %s", addr)
        return None

    def _login(self, addr, password):
        r = self._session.post(
            f"{self.BASE}/token",
            json={"address": addr, "password": password},
            timeout=15,
        )
        if r.status_code == 200:
            self._token = r.json().get("token")
            self._session.headers["Authorization"] = f"Bearer {self._token}"
            LOG.info("MailTM: logged in as %s", addr)
            return True
        return False

    def wait_for_message(self, timeout=120, poll=3):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = self._session.get(f"{self.BASE}/messages", timeout=15)
                if r.status_code == 200:
                    msgs = r.json().get("hydra:member", [])
                    if msgs:
                        msg = msgs[0]
                        full = self._session.get(
                            f"{self.BASE}/messages/{msg['id']}", timeout=15
                        )
                        if full.status_code == 200:
                            return full.json()
            except Exception:
                pass
            time.sleep(poll)
        return None

    def extract_verification_code(self, msg, patterns=None):
        if patterns is None:
            patterns = [
                r"(?:\bcode\s*[:\-]?\s*)(\d{4,8})",
                r"(?:\bverification\s*code\s*[:\-]?\s*)(\w{4,12})",
                r"(\d{6})\b",
            ]
        text = ""
        if isinstance(msg, dict):
            text = msg.get("text", "") or msg.get("html", "") or ""
            for part in msg.get("parts", []):
                text += part.get("body", "")
        for pat in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                return m.group(1)
        return None

    def delete_account(self):
        if self._account and self._token:
            try:
                self._session.delete(
                    f"{self.BASE}/accounts/{self._account['id']}", timeout=10
                )
                LOG.info("MailTM: deleted account")
            except Exception:
                pass

    @staticmethod
    def _random_word():
        animals = [
            "viper", "cobra", "python", "mamba", "boa", "adder",
            "fangs", "scale", "slither", "venom", "coil", "hiss",
        ]
        return random.choice(animals)

    @staticmethod
    def _random_pass():
        alphabet = string.ascii_letters + string.digits + "!@#"
        return "".join(secrets.choice(alphabet) for _ in range(16))


class CaptchaSolver:
    def __init__(self):
        self.api_key = os.environ.get("JTS_CAPTCHA_KEY", "")
        self.service = os.environ.get("JTS_CAPTCHA_SERVICE", "2captcha")

    def solve(self, site_key, page_url):
        if not self.api_key:
            LOG.warning("CaptchaSolver: no API key configured")
            return None
        if self.service == "2captcha":
            return self._solve_2captcha(site_key, page_url)
        return None

    def _solve_2captcha(self, site_key, page_url):
        try:
            r = requests.post(
                "http://2captcha.com/in.php",
                data={"key": self.api_key, "method": "userrecaptcha",
                       "googlekey": site_key, "pageurl": page_url},
                timeout=15,
            )
            if "OK" not in r.text:
                return None
            captcha_id = r.text.split("|")[1]
            for _ in range(60):
                time.sleep(5)
                r2 = requests.get(
                    "http://2captcha.com/res.php",
                    params={"key": self.api_key, "action": "get", "id": captcha_id},
                    timeout=15,
                )
                if r2.text == "CAPCHA_NOT_READY":
                    continue
                if "OK" in r2.text:
                    return r2.text.split("|")[1]
            return None
        except Exception as e:
            LOG.error("CaptchaSolver: 2captcha error: %s", e)
            return None


class SMSActivationClient:
    def __init__(self):
        self.api_key = Config.SMS_API_KEY
        self.service = Config.SMS_SERVICE
        self._activation_id = None
        self._phone_number = None

    def get_balance(self):
        if not self.api_key:
            return 0.0
        try:
            r = requests.get(
                f"https://api.sms-activate.org/stubs/handler_api.php",
                params={"api_key": self.api_key, "action": "getBalance"},
                timeout=15,
            )
            if r.text.startswith("ACCESS_BALANCE:"):
                return float(r.text.split(":")[1])
        except Exception as e:
            LOG.debug("SMS balance check failed: %s", e)
        return 0.0

    def get_number(self, service="ig"):
        if not self.api_key:
            return None
        country = Config.SMS_COUNTRY
        try:
            r = requests.get(
                "https://api.sms-activate.org/stubs/handler_api.php",
                params={
                    "api_key": self.api_key,
                    "action": "getNumber",
                    "service": service,
                    "country": country,
                },
                timeout=20,
            )
            if r.text.startswith("ACCESS_NUMBER:"):
                parts = r.text.split(":")
                self._activation_id = parts[1]
                self._phone_number = f"+{parts[2]}"
                LOG.info("SMS: got number %s (id=%s)", self._phone_number, self._activation_id)
                return self._phone_number
            LOG.warning("SMS getNumber response: %s", r.text[:100])
        except Exception as e:
            LOG.warning("SMS getNumber failed: %s", e)
        return None

    def wait_for_code(self, timeout=180, poll=5):
        if not self._activation_id:
            return None
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = requests.get(
                    "https://api.sms-activate.org/stubs/handler_api.php",
                    params={
                        "api_key": self.api_key,
                        "action": "getStatus",
                        "id": self._activation_id,
                    },
                    timeout=15,
                )
                if r.text.startswith("STATUS_OK:"):
                    code = r.text.split(":")[1]
                    LOG.info("SMS: received code %s", code)
                    return code
            except Exception:
                pass
            time.sleep(poll)
        return None

    def set_status(self, status):
        if not self._activation_id:
            return
        try:
            requests.get(
                "https://api.sms-activate.org/stubs/handler_api.php",
                params={
                    "api_key": self.api_key,
                    "action": "setStatus",
                    "id": self._activation_id,
                    "status": str(status),
                },
                timeout=10,
            )
        except Exception:
            pass

    @property
    def ready(self):
        return bool(self.api_key)


class FreeSMSHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self._capture = False
        self._tag_stack = []

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        self._tag_stack.append(tag)
        if tag == 'a':
            href = attrs_dict.get('href', '')
            if re.search(r'/sms/\d+', href):
                self.links.append(href)


class FreeSMSReceiver:
    PROVIDERS = [
        {
            "name": "receive-smss.com",
            "base": "https://receive-smss.com",
            "number_path": "/",
            "sms_path": "/sms/{number}/",
            "number_re": r'/sms/(\d+)/',
            "sms_re": r'([A-Z0-9\-\s]{4,10})',
            "number_container": "a[href*='/sms/']",
        },
        {
            "name": "smsreceivefree.com",
            "base": "https://smsreceivefree.com",
            "number_path": "/",
            "sms_path": "/number/{number}/",
            "number_re": r'/number/(\d+)/',
            "sms_re": r'([A-Z0-9]{4,10})',
            "number_container": "a[href*='/number/']",
        },
        {
            "name": "receive-sms-free.cc",
            "base": "https://receive-sms-free.cc",
            "number_path": "/",
            "sms_path": "/sms/{number}/",
            "number_re": r'/sms/(\d+)/',
            "sms_re": r'([A-Z0-9]{4,10})',
            "number_container": "a[href*='/sms/']",
        },
        {
            "name": "temp-number.org",
            "base": "https://temp-number.org",
            "number_path": "/",
            "sms_path": "/{number}/",
            "number_re": r'/(\d{6,15})/',
            "sms_re": r'([A-Z0-9]{4,10})',
            "number_container": "a[href*='tel:']",
        },
        {
            "name": "sms-activate.guru",
            "base": "https://sms-activate.guru",
            "number_path": "/en/free",
            "sms_path": "/en/sms/{number}/",
            "number_re": r'/en/sms/(\d+)/',
            "sms_re": r'([A-Z0-9\-\s]{4,10})',
            "number_container": "a[href*='/en/sms/']",
        },
        {
            "name": "getfreesmsnumber.com",
            "base": "https://getfreesmsnumber.com",
            "number_path": "/",
            "sms_path": "/sms/{number}/",
            "number_re": r'/sms/(\d+)/',
            "sms_re": r'([A-Z0-9\-\s]{4,8})',
            "number_container": "a[href*='/sms/']",
        },
        {
            "name": "freesmscenter.com",
            "base": "https://freesmscenter.com",
            "number_path": "/",
            "sms_path": "/sms/{number}/",
            "number_re": r'/sms/(\d+)/',
            "sms_re": r'([A-Z0-9\-\s]{4,10})',
            "number_container": "a[href*='/sms/']",
        },
        {
            "name": "smsnumbersonline.com",
            "base": "https://smsnumbersonline.com",
            "number_path": "/",
            "sms_path": "/{number}/",
            "number_re": r'/(\d{6,15})/',
            "sms_re": r'([A-Z0-9\-\s]{4,8})',
            "number_container": "a[href*='sms']",
        },
        {
            "name": "receivesmsonline.co",
            "base": "https://receivesmsonline.co",
            "number_path": "/",
            "sms_path": "/sms/{number}/",
            "number_re": r'/sms/(\d+)/',
            "sms_re": r'([A-Z0-9\-\s]{4,8})',
            "number_container": "a[href*='/sms/']",
        },
        {
            "name": "receivesmsonline.me",
            "base": "https://receivesmsonline.me",
            "number_path": "/",
            "sms_path": "/{number}/",
            "number_re": r'/(\d{6,15})/',
            "sms_re": r'([A-Z0-9\-\s]{4,10})',
            "number_container": "a[href*='sms']",
        },
        {
            "name": "freesmsverification.com",
            "base": "https://freesmsverification.com",
            "number_path": "/",
            "sms_path": "/sms/{number}/",
            "number_re": r'/sms/(\d+)/',
            "sms_re": r'([A-Z0-9\-\s]{4,8})',
            "number_container": "a[href*='/sms/']",
        },
        {
            "name": "receivesms.cc",
            "base": "https://receivesms.cc",
            "number_path": "/",
            "sms_path": "/sms/{number}/",
            "number_re": r'/sms/(\d+)/',
            "sms_re": r'([A-Z0-9\-\s]{4,10})',
            "number_container": "a[href*='/sms/']",
        },
        {
            "name": "sms-online.co",
            "base": "https://sms-online.co",
            "number_path": "/",
            "sms_path": "/receive-sms/{number}/",
            "number_re": r'/receive-sms/(\d+)/',
            "sms_re": r'([A-Z0-9\-\s]{4,8})',
            "number_container": "a[href*='receive-sms']",
        },
        {
            "name": "temporary-phone-number.com",
            "base": "https://temporary-phone-number.com",
            "number_path": "/",
            "sms_path": "/{number}/",
            "number_re": r'/(\d{7,15})/',
            "sms_re": r'([A-Z0-9\-\s]{4,10})',
            "number_container": "a[href*='tel:']",
        },
        {
            "name": "sms24.me",
            "base": "https://sms24.me",
            "number_path": "/",
            "sms_path": "/en/numbers/{number}/",
            "number_re": r'/en/numbers/(\d+)/',
            "sms_re": r'([A-Z0-9\-\s]{4,8})',
            "number_container": "a[href*='/en/numbers/']",
        },
        {
            "name": "receive-sms-online.com",
            "base": "https://receive-sms-online.com",
            "number_path": "/",
            "sms_path": "/sms/{number}/",
            "number_re": r'/sms/(\d+)/',
            "sms_re": r'([A-Z0-9\-\s]{4,10})',
            "number_container": "a[href*='/sms/']",
        },
        {
            "name": "smsreceiving.com",
            "base": "https://smsreceiving.com",
            "number_path": "/",
            "sms_path": "/{number}/",
            "number_re": r'/(\d{6,15})/',
            "sms_re": r'([A-Z0-9\-\s]{4,8})',
            "number_container": "a[href*='sms']",
        },
        {
            "name": "freesmsnumber.org",
            "base": "https://freesmsnumber.org",
            "number_path": "/",
            "sms_path": "/sms/{number}/",
            "number_re": r'/sms/(\d+)/',
            "sms_re": r'([A-Z0-9\-\s]{4,10})',
            "number_container": "a[href*='/sms/']",
        },
        {
            "name": "receive-sms-free.net",
            "base": "https://receive-sms-free.net",
            "number_path": "/",
            "sms_path": "/{number}/",
            "number_re": r'/(\d{6,15})/',
            "sms_re": r'([A-Z0-9\-\s]{4,8})',
            "number_container": "a[href*='sms']",
        },
        {
            "name": "sms-free.online",
            "base": "https://sms-free.online",
            "number_path": "/",
            "sms_path": "/sms/{number}/",
            "number_re": r'/sms/(\d+)/',
            "sms_re": r'([A-Z0-9\-\s]{4,10})',
            "number_container": "a[href*='/sms/']",
        },
    ]

    def __init__(self):
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
        })
        self._current_number = None
        self._current_provider = None

    def get_number(self, country_code="1"):
        providers = list(self.PROVIDERS)
        random.shuffle(providers)
        for provider in providers:
            try:
                url = provider["base"] + provider["number_path"]
                r = self._session.get(url, timeout=20)
                if r.status_code != 200:
                    continue
                parser = FreeSMSHTMLParser()
                parser.feed(r.text)
                seen = set()
                for link in parser.links:
                    m = re.search(provider["number_re"], link)
                    if m:
                        num = m.group(1)
                        if num not in seen and len(num) >= 10:
                            seen.add(num)
                            if len(seen) >= 3:
                                break
                if seen:
                    chosen = random.choice(list(seen))
                    self._current_number = chosen
                    self._current_provider = provider
                    LOG.info("FreeSMS: got number +%s from %s", chosen, provider["name"])
                    return f"+{chosen}"
            except Exception as e:
                LOG.warning("FreeSMS: provider %s failed: %s", provider["name"], e)
                continue
        LOG.error("FreeSMS: all providers exhausted, no number available")
        return None

    def wait_for_code(self, timeout=180, poll=5):
        if not self._current_number or not self._current_provider:
            return None
        provider = self._current_provider
        number = self._current_number
        sms_url = provider["base"] + provider["sms_path"].format(number=number)
        deadline = time.time() + timeout
        seen_codes = set()
        while time.time() < deadline:
            try:
                r = self._session.get(sms_url, timeout=20)
                if r.status_code == 200:
                    codes = re.findall(provider["sms_re"], r.text)
                    for code in codes:
                        clean = code.strip().replace("-", "").replace(" ", "")
                        if clean not in seen_codes and len(clean) >= 4 and len(clean) <= 10:
                            seen_codes.add(clean)
                            LOG.info("FreeSMS: found potential code %s from %s", clean, provider["name"])
                            return clean
            except Exception as e:
                LOG.debug("FreeSMS: poll error: %s", e)
            time.sleep(poll)
        LOG.warning("FreeSMS: no code received within %ds", timeout)
        return None

    @property
    def ready(self):
        return True

    def set_status(self, status):
        pass


class DiskCookieJar:
    def __init__(self, cookie_dir=None):
        if cookie_dir is None:
            cookie_dir = os.path.join(Config.LOG_DIR, "cookies")
        self.cookie_dir = cookie_dir
        os.makedirs(self.cookie_dir, exist_ok=True)

    def _path(self, platform, target):
        safe = re.sub(r'[^a-zA-Z0-9_-]', '_', f"{platform}_{target}")
        return os.path.join(self.cookie_dir, f"{safe}.json")

    def save(self, platform, target, cookies):
        if not cookies:
            return
        path = self._path(platform, target)
        data = {
            "cookies": [{"name": c["name"], "value": c["value"],
                         "domain": c.get("domain", ""), "path": c.get("path", "/"),
                         "httpOnly": c.get("httpOnly", False),
                         "secure": c.get("secure", False),
                         "sameSite": c.get("sameSite", "Lax")} for c in cookies],
            "saved_at": datetime.utcnow().isoformat(),
        }
        try:
            with open(path, "w") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            LOG.warning("DiskCookieJar: save failed: %s", e)

    def load(self, platform, target):
        path = self._path(platform, target)
        if not os.path.exists(path):
            return None
        try:
            with open(path) as f:
                data = json.load(f)
            return data.get("cookies", [])
        except Exception as e:
            LOG.warning("DiskCookieJar: load failed: %s", e)
            return None

    def list(self):
        results = []
        if not os.path.isdir(self.cookie_dir):
            return results
        for fname in os.listdir(self.cookie_dir):
            if fname.endswith(".json"):
                results.append(fname.replace(".json", ""))
        return results


class EmailProviderFallback:
    PROVIDERS = []

    @classmethod
    def create_account(cls):
        for provider_cls in cls.PROVIDERS:
            try:
                instance = provider_cls()
                account = instance.create_account()
                if account:
                    return {**account, "client": instance}
                LOG.warning("Email provider %s returned None", provider_cls.__name__)
            except Exception as e:
                LOG.warning("Email provider %s failed: %s", provider_cls.__name__, e)
                continue
        LOG.error("All email providers exhausted")
        return None

    @classmethod
    def register(cls, provider_cls):
        cls.PROVIDERS.append(provider_cls)


class MailTMProvider(MailTMClient):
    def create_account(self):
        return MailTMClient.create_account(self)


class GuerrillaMailProvider:
    BASE = "https://api.guerrillamail.com/ajax.php"

    def __init__(self):
        self._session = requests.Session()
        self._email_addr = None
        self._sid_token = None

    def create_account(self):
        try:
            r = self._session.post(
                self.BASE,
                data={"f": "get_email_address", "ip": "127.0.0.1", "agent": "JTS"},
                timeout=15,
            )
            data = r.json()
            self._email_addr = data.get("email_addr")
            self._sid_token = data.get("sid_token")
            if self._email_addr:
                LOG.info("GuerrillaMail: created %s", self._email_addr)
                return {"email": self._email_addr, "password": "", "id": self._sid_token}
        except Exception as e:
            LOG.warning("GuerrillaMail: failed: %s", e)
        return None

    def wait_for_message(self, timeout=120, poll=3):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = self._session.post(
                    self.BASE,
                    data={"f": "fetch_email", "sid_token": self._sid_token},
                    timeout=15,
                )
                data = r.json()
                msgs = data.get("list", [])
                if msgs:
                    msg = msgs[0]
                    body = msg.get("mail_body", "") or msg.get("mail_text_only", "")
                    return {"text": body, "html": msg.get("mail_body", ""), "parts": [{"body": body}]}
            except Exception:
                pass
            time.sleep(poll)
        return None

    def extract_verification_code(self, msg, patterns=None):
        if patterns is None:
            patterns = [
                r"(?:\bcode\s*[:\-]?\s*)(\d{4,8})",
                r"(?:\bverification\s*code\s*[:\-]?\s*)(\w{4,12})",
                r"(\d{6})\b",
            ]
        text = (msg or {}).get("text", "") or (msg or {}).get("html", "") or ""
        for pat in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                return m.group(1)
        return None


class TempMailIOProvider:
    """Temp-mail.io provider as third fallback for email creation."""
    BASE = "https://api.temp-mail.io/api/v3/email"

    def __init__(self):
        self._session = requests.Session()
        self._session.headers["Accept"] = "application/json"
        self._session.headers["Content-Type"] = "application/json"

    def create_account(self):
        import uuid
        sid = str(uuid.uuid4())
        try:
            r = self._session.post(f"{self.BASE}/create", json={"email_id": sid}, timeout=15)
            if r.status_code in (200, 201):
                data = r.json()
                if isinstance(data, dict) and data.get("email"):
                    LOG.info("TempMailIO: created %s", data["email"])
                    return {"email": data["email"], "password": sid, "id": data.get("email_id", sid)}
        except Exception as e:
            LOG.warning("TempMailIO: failed: %s", e)
        return None

    def wait_for_message(self, timeout=120, poll=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = self._session.get(f"{self.BASE}/{self._email_addr}", timeout=15) if hasattr(self, '_email_addr') else None
                if r and r.status_code == 200:
                    msgs = r.json() if isinstance(r.json(), list) else r.json().get("emails", [])
                    if msgs:
                        msg = msgs[0]
                        body = msg.get("body_text", "") or msg.get("body_html", "") or ""
                        return {"text": body, "html": msg.get("body_html", ""), "parts": [{"body": body}]}
            except Exception:
                pass
            time.sleep(poll)
        return None

    def extract_verification_code(self, msg, patterns=None):
        if patterns is None:
            patterns = [r"(?:\bcode\s*[:\-]?\s*)(\d{4,8})", r"(\d{6})\b"]
        text = (msg or {}).get("text", "") or (msg or {}).get("html", "") or ""
        for pat in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                return m.group(1)
        return None


EmailProviderFallback.register(MailTMProvider)
EmailProviderFallback.register(GuerrillaMailProvider)
EmailProviderFallback.register(TempMailIOProvider)


class IMAPEmailReader:
    def __init__(self, host, port, username, password, base_address):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.base_address = base_address
        self._session = requests.Session()

    def create_alias(self, tag):
        if "+" in self.base_address.split("@")[0]:
            return self.base_address
        local, domain = self.base_address.split("@", 1)
        return f"{local}+{tag}@{domain}"

    def wait_for_message(self, timeout=180, poll=5):
        import imaplib
        import email as eml
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                mail = imaplib.IMAP4_SSL(self.host, self.port)
                mail.login(self.username, self.password)
                mail.select("INBOX")
                status, messages = mail.search(None, "UNSEEN")
                if status == "OK":
                    for num in reversed(messages[0].split()):
                        status, data = mail.fetch(num, "(RFC822)")
                        if status != "OK":
                            continue
                        msg = eml.message_from_bytes(data[0][1])
                        body = ""
                        if msg.is_multipart():
                            for part in msg.walk():
                                if part.get_content_type() == "text/plain":
                                    body = part.get_payload(decode=True).decode(errors="replace")
                                    break
                        else:
                            body = msg.get_payload(decode=True).decode(errors="replace")
                        full_msg = {"text": body, "html": body, "parts": [{"body": body}]}
                        return full_msg
                mail.logout()
            except Exception:
                pass
            time.sleep(poll)
        return None

    def extract_verification_code(self, msg, patterns=None):
        if patterns is None:
            patterns = [
                r"(?:\bcode\s*[:\-]?\s*)(\d{4,8})",
                r"(?:\bverification\s*code\s*[:\-]?\s*)(\w{4,12})",
                r"(\d{6})\b",
            ]
        text = (msg or {}).get("text", "") or (msg or {}).get("html", "") or ""
        for pat in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                return m.group(1)
        return None


class RealEmailFactory:
    def __init__(self, db_path=None):
        if db_path is None:
            db_path = os.path.join(os.path.dirname(__file__), "snake_pit.db")
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS real_emails (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT UNIQUE NOT NULL,
                    password TEXT NOT NULL,
                    api_id TEXT,
                    created_at TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    username TEXT NOT NULL,
                    status TEXT DEFAULT 'active'
                )
            """)
            conn.commit()

    def create(self, platform, username):
        provider = Config.EMAIL_PROVIDER
        if provider == "mailtm":
            account = EmailProviderFallback.create_account()
            if not account:
                return None
        elif provider in ("gmail", "yahoo", "custom") and Config.EMAIL_IMAP_HOST:
            imap = IMAPEmailReader(
                Config.EMAIL_IMAP_HOST, Config.EMAIL_IMAP_PORT,
                Config.EMAIL_IMAP_USER, Config.EMAIL_IMAP_PASS,
                Config.EMAIL_BASE_ADDRESS,
            )
            tag = f"jts{random.randint(1000,99999)}"
            email = imap.create_alias(tag)
            account = {"email": email, "password": "", "id": tag}
            client = imap
        elif provider == "custom_domain" and Config.EMAIL_CUSTOM_DOMAIN:
            local = f"jts{random.randint(1000,99999)}"
            email = f"{local}@{Config.EMAIL_CUSTOM_DOMAIN}"
            account = {"email": email, "password": "", "id": local}
            if Config.EMAIL_IMAP_HOST:
                client = IMAPEmailReader(
                    Config.EMAIL_IMAP_HOST, Config.EMAIL_IMAP_PORT,
                    Config.EMAIL_IMAP_USER, Config.EMAIL_IMAP_PASS,
                    email,
                )
            else:
                client = None
        else:
            LOG.warning("Unknown EMAIL_PROVIDER=%s, falling back to email chain", provider)
            account = EmailProviderFallback.create_account()
            if not account:
                return None
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO real_emails (email, password, api_id, created_at, platform, username) VALUES (?, ?, ?, ?, ?, ?)",
                (account["email"], account.get("password", ""), account.get("id"),
                 datetime.utcnow().isoformat(), platform, username),
            )
            conn.commit()
        return {**account, "client": client}


class VenomGenerator:
    def __init__(self, db_path=None):
        if db_path is None:
            db_path = os.path.join(os.path.dirname(__file__), "snake_pit.db")
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS generated_emails (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT UNIQUE NOT NULL,
                    created_at TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    username TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS job_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT UNIQUE NOT NULL,
                    platform TEXT NOT NULL,
                    target_username TEXT NOT NULL,
                    count INTEGER NOT NULL,
                    priority TEXT DEFAULT 'medium',
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    completed_at TEXT,
                    notification_channel TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS credentials (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    platform TEXT NOT NULL,
                    username TEXT NOT NULL,
                    password TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(platform, username)
                )
            """)
            conn.commit()

    def generate(self, platform, username):
        return RealEmailFactory(self.db_path).create(platform, username)

    def generate_with_persona(self, platform, username):
        email_info = self.generate(platform, username)
        persona = persona_generator.generate(platform=platform)
        return email_info, persona

    def persist(self, email, platform, username):
        with sqlite3.connect(self.db_path) as conn:
            try:
                conn.execute(
                    "INSERT INTO generated_emails (email, created_at, platform, username) VALUES (?, ?, ?, ?)",
                    (email, datetime.utcnow().isoformat(), platform, username),
                )
                conn.commit()
            except sqlite3.IntegrityError:
                LOG.warning("Email %s already in snake pit", email)

    def save_job(self, job_id, platform, username, count, priority, status, channel=None):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO job_history (job_id, platform, target_username, count, priority, status, created_at, notification_channel) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (job_id, platform, username, count, priority, status,
                 datetime.utcnow().isoformat(), channel),
            )
            conn.commit()

    def update_job_status(self, job_id, status):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "UPDATE job_history SET status=?, completed_at=? WHERE job_id=?",
                (status, datetime.utcnow().isoformat(), job_id),
            )
            conn.commit()

    def get_job_history(self, limit=50):
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                "SELECT * FROM job_history ORDER BY created_at DESC LIMIT ?",
                (limit,),
            )
            return cur.fetchall()


STEALTH_SCRIPT = """
(function() {
    // ========== WEBDRIVER DETECTION ==========
    Object.defineProperty(navigator, 'webdriver', { get: () => false });

    // ========== PLUGINS ==========
    const PLUGIN_NAMES = [
        'Chrome PDF Plugin','Chrome PDF Viewer','Native Client',
        'Widevine Content Decryption Module','Shockwave Flash'
    ];
    const makePluginArr = () => {
        const arr = PLUGIN_NAMES.map((n,i) => ({
            name: n, filename: 'internal-pdf-viewer',
            description: 'Portable Document Format', length: 1,
            item: (j) => arr[j] || null,
            namedItem: () => null,
            refresh: () => {},
        }));
        arr.item = i => arr[i] || null;
        arr.namedItem = () => null;
        arr.refresh = () => {};
        return arr;
    };
    Object.defineProperty(navigator, 'plugins', { get: makePluginArr });

    // ========== LANGUAGES ==========
    Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });

    // ========== MIME TYPES ==========
    const makeMimeArr = () => {
        const arr = [
            { type: 'application/pdf', suffixes: 'pdf', description: 'PDF' },
            { type: 'text/pdf', suffixes: 'pdf', description: 'PDF' },
        ];
        arr.item = i => arr[i] || null;
        arr.namedItem = () => null;
        arr.refresh = () => {};
        return arr;
    };
    Object.defineProperty(navigator, 'mimeTypes', { get: makeMimeArr });

    // ========== CHROME OBJECT ==========
    if (window.chrome) {
        window.chrome.runtime = window.chrome.runtime || {};
        window.chrome.loadTimes = () => {};
        window.chrome.csi = () => {};
        window.chrome.app = window.chrome.app || {};
        window.chrome.app.isInstalled = false;
        window.chrome.runtime.connect = () => {};
        window.chrome.runtime.sendMessage = () => {};
    }

    // ========== PERMISSIONS ==========
    const origQuery = navigator.permissions.query;
    navigator.permissions.query = (p) => {
        const denied = ['notifications','clipboard','camera','microphone','background-sync',
                        'ambient-light-sensor','accelerometer','gyroscope','magnetometer'];
        if (denied.includes(p.name)) return Promise.resolve({ state: 'denied', onchange: null });
        return origQuery(p);
    };

    // ========== WEBGL ==========
    const origGetParam = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function(p) {
        const WEBGL_VENDORS = [
            ['Intel Inc.','Intel Iris OpenGL Engine'],
            ['Google Inc.','ANGLE (Intel, Intel(R) UHD Graphics, OpenGL 4.1)'],
            ['NVIDIA Corporation','NVIDIA GeForce RTX 3060 OpenGL Engine'],
        ];
        const pair = WEBGL_VENDORS[Math.floor(Math.random() * WEBGL_VENDORS.length)];
        if (p === 37445) return pair[0];
        if (p === 37446) return pair[1];
        if (p === 3415) return -1; // UNMASKED_VENDOR_WEBGL
        if (p === 3414) return -1; // UNMASKED_RENDERER_WEBGL
        return origGetParam.call(this, p);
    };
    const origGetExt = WebGLRenderingContext.prototype.getExtension;
    WebGLRenderingContext.prototype.getExtension = function(name) {
        const blocked = ['WEBGL_debug_renderer_info','WEBGL_debug_shaders'];
        if (blocked.includes(name)) return null;
        return origGetExt.call(this, name);
    };

    // ========== CANVAS NOISE (every 3rd pixel, XOR by 1-2) ==========
    const origGetImageData = CanvasRenderingContext2D.prototype.getImageData;
    CanvasRenderingContext2D.prototype.getImageData = function(x, y, w, h) {
        const imageData = origGetImageData.call(this, x, y, w, h);
        const pixels = imageData.data;
        for (let i = 0; i < pixels.length; i += 4) {
            if ((i / 4) % 3 === 0) {
                pixels[i] = pixels[i] ^ 1;
                pixels[i+1] = pixels[i+1] ^ 1;
                if (pixels[i+2] > 0) pixels[i+2] = pixels[i+2] ^ 1;
            }
        }
        return imageData;
    };

    // ========== AUDIO CONTEXT ==========
    if (window.AudioContext || window.webkitAudioContext) {
        const AC = window.AudioContext || window.webkitAudioContext;
        const origGetChan = AC.prototype.getChannelData;
        AC.prototype.getChannelData = function() {
            const buf = origGetChan.apply(this, arguments);
            for (let i = 0; i < buf.length; i += 100) {
                buf[i] = buf[i] + (Math.random() - 0.5) * 0.0002;
            }
            return buf;
        };
    }

    // ========== HARDWARE CONCURRENCY ==========
    Object.defineProperty(navigator, 'hardwareConcurrency', {
        get: () => [4,6,8,12,16][Math.floor(Math.random() * 5)]
    });

    // ========== DEVICE MEMORY ==========
    Object.defineProperty(navigator, 'deviceMemory', {
        get: () => [4,8,16][Math.floor(Math.random() * 3)]
    });

    // ========== CONNECTION ==========
    if (!navigator.connection) {
        Object.defineProperty(navigator, 'connection', {
            get: () => ({
                effectiveType: ['3g','4g','4g','4g'][Math.floor(Math.random() * 4)],
                rtt: 30 + Math.floor(Math.random() * 120),
                downlink: 3 + Math.random() * 7,
                saveData: false,
                onchange: null,
                addEventListener: () => {},
                removeEventListener: () => {},
            })
        });
    }

    // ========== SCREEN ==========
    Object.defineProperty(screen, 'colorDepth', { get: () => 24 });
    Object.defineProperty(screen, 'pixelDepth', { get: () => 24 });
    Object.defineProperty(screen, 'availWidth', { get: () => screen.width });
    Object.defineProperty(screen, 'availHeight', { get: () => screen.height });
    try {
        screen.orientation = Object.freeze({
            type: 'landscape-primary',
            angle: 0,
            addEventListener: () => {},
            removeEventListener: () => {},
            dispatchEvent: () => {},
        });
    } catch(e) {}

    // ========== MEDIA DEVICES ==========
    if (navigator.mediaDevices) {
        const origEnumerate = navigator.mediaDevices.enumerateDevices;
        navigator.mediaDevices.enumerateDevices = () => {
            return (origEnumerate ? origEnumerate() : Promise.resolve([])).then(devices => {
                const filtered = devices.filter(d => d.kind !== 'videoinput' && d.kind !== 'audioinput');
                if (filtered.length === 0) {
                    filtered.push({
                        deviceId: '', kind: 'audiooutput',
                        label: '', groupId: '', toJSON: () => {},
                    });
                }
                return filtered;
            });
        };
    }

    // ========== WEBRTC LEAK PREVENTION ==========
    if (window.RTCPeerConnection) {
        const origCreateDataChannel = RTCPeerConnection.prototype.createDataChannel;
        RTCPeerConnection.prototype.createDataChannel = function() {
            return null;
        };
        const origSetLocalDesc = RTCPeerConnection.prototype.setLocalDescription;
        RTCPeerConnection.prototype.setLocalDescription = function() {
            return Promise.resolve();
        };
    }

    // ========== STORAGE ==========
    Object.defineProperty(navigator, 'storage', {
        get: () => ({
            persist: () => Promise.resolve(true),
            persisted: () => Promise.resolve(true),
            estimate: () => Promise.resolve({ quota: 1073741824, usage: 0 }),
        })
    });
})();
"""

VIEWPORT_SIZES = [
    (1280, 720), (1366, 768), (1440, 900), (1536, 864), (1920, 1080),
]


def _save_credential(platform, username, password, db_path=None):
    if db_path is None:
        db_path = Config.DB_PATH
    try:
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO credentials (platform, username, password, updated_at) VALUES (?, ?, ?, ?)",
                (platform, username, password, datetime.utcnow().isoformat()),
            )
            conn.commit()
    except Exception as e:
        LOG.warning("Failed to save credential: %s", e)


def _save_cookies(platform, target_username, context):
    try:
        cookies = context.cookies()
        if not cookies:
            return
        key = f"{platform}:{target_username}"
        with _cookie_lock:
            _cookie_storage[key] = {
                "cookies": cookies,
                "saved_at": datetime.utcnow().isoformat(),
            }
    except Exception:
        pass


def _load_cookies(platform, target_username, context):
    with _cookie_lock:
        key = f"{platform}:{target_username}"
        entry = _cookie_storage.get(key)
        if not entry:
            return False
        try:
            context.add_cookies(entry["cookies"])
            return True
        except Exception:
            return False


_verification_codes = {}
_verification_lock = threading.Lock()


def _poll_email_background(email_info, agent_id, timeout=120):
    client = (email_info or {}).get("client")
    if not client or not hasattr(client, "wait_for_message"):
        return
    try:
        msg = client.wait_for_message(timeout=timeout, poll=2)
        if not msg:
            return
        code = client.extract_verification_code(msg)
        if code:
            with _verification_lock:
                _verification_codes[agent_id] = code
    except Exception:
        pass


def _get_verification_code(agent_id):
    with _verification_lock:
        return _verification_codes.pop(agent_id, None)


class SnakeAccount(Webbot):
    def __init__(self, agent_id, platform, target_username, email_info, persona=None, proxy=None, priority="medium", profile=None):
        super().__init__(agent_id)
        self.platform = platform
        self.target_username = target_username
        self.email_info = email_info or {}
        self.email = (email_info or {}).get("email", "unknown@unknown.com")
        self.persona = persona
        self.proxy = proxy
        self.captcha = CaptchaSolver()
        self.profile = profile
        self.set_priority(priority)
        self.password = self._random_pass()
        self.cookies_from_signup = None

    @staticmethod
    def _check_playwright_browser():
        search_paths = []
        if os.name == "nt":
            base = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
            if base:
                search_paths.append(base)
            search_paths.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright"))
            search_paths.append(os.path.join(os.environ.get("USERPROFILE", ""), "AppData", "Local", "ms-playwright"))
        else:
            search_paths.append(os.path.expanduser("~/.cache/ms-playwright"))
        for d in search_paths:
            if os.path.isdir(d):
                for entry in os.listdir(d):
                    if "chromium" in entry.lower():
                        return True
        return False

    def _context_kwargs(self):
        # Use AccountFingerprintStore for per-account variety
        acct_id = self.profile.account_id if self.profile else None
        locale = "en-US"
        if acct_id:
            v2_fp = AccountFingerprintStore.get(acct_id)
            ua = v2_fp["user_agent"]
            vp = v2_fp["viewport"]
            tz = v2_fp["timezone"]
            pr = random.choice([1, 1.25, 1.5, 2])
            arch = v2_fp.get("architecture", "x64")
            locale = v2_fp.get("locale", "en-US")
        else:
            fp = self.profile.fingerprint if self.profile else None
            if fp:
                ua = fp["user_agent"]
                vp = fp["viewport"]
                tz = fp["timezone"]
                pr = fp["pixel_ratio"]
                arch = fp["ua_architecture"]
            else:
                v2_def = AccountFingerprintStore.generate()
                ua = v2_def["user_agent"]
                vp = v2_def["viewport"]
                tz = v2_def["timezone"]
                pr = random.choice([1, 1.25, 1.5, 2])
                arch = random.choice(["x86", "x64"])
        m = re.search(r'Chrome/(\d+)\.', ua)
        major_version = m.group(1) if m else "124"
        user_agent_meta = {
            "architecture": arch,
            "model": "",
            "platform": "Windows",
            "platformVersion": f"10.0.{random.randint(10000, 26000)}",
            "fullVersion": major_version,
        }
        kwargs = {
            "user_agent": ua,
            "viewport": vp,
            "locale": locale,
            "timezone_id": tz,
            "device_scale_factor": pr,
            "is_mobile": False,
            "has_touch": False,
            "color_scheme": random.choice(["light", "light", "dark"]),
            "user_agent_meta": user_agent_meta,
        }
        if self.profile:
            state = self.profile.load_state()
            if state:
                kwargs["storage_state"] = state
        proxy_chain_args = ProxyChain().get_proxy_args()
        if self.proxy:
            proxy_str = self.proxy.get("http", self.proxy["raw"])
            if proxy_str:
                kwargs["proxy"] = {"server": f"http://{proxy_str}"}
            elif proxy_chain_args:
                for a in proxy_chain_args:
                    if a.startswith("--proxy-server="):
                        server = a.split("=", 1)[1]
                        kwargs["proxy"] = {"server": server}
                        break
        elif proxy_chain_args:
            for a in proxy_chain_args:
                if a.startswith("--proxy-server="):
                    server = a.split("=", 1)[1]
                    kwargs["proxy"] = {"server": server}
                    break
        return kwargs

    def _save_debug(self, page, step, agent_id):
        try:
            debug_dir = os.path.join(Config.LOG_DIR, "debug")
            os.makedirs(debug_dir, exist_ok=True)
            ts = int(time.time())
            page.screenshot(path=os.path.join(debug_dir, f"{agent_id}_{step}_{ts}.png"))
            html = page.content()
            with open(os.path.join(debug_dir, f"{agent_id}_{step}_{ts}.html"), "w", encoding="utf-8") as f:
                f.write(html[:50000])
        except Exception:
            pass

    def _inject_stealth(self, page):
        seed = None
        if self.profile and self.profile.fingerprint:
            factory = FingerprintFactory(self.profile.fingerprint.get("seed"))
            script = factory.make_stealth_script(self.profile.fingerprint)
            page.add_init_script(script)
            seed = self.profile.fingerprint.get("seed")
        else:
            page.add_init_script(STEALTH_SCRIPT)
            seed = random.randint(1, 1000000)
        # Layer v2 anti-detection on top
        v2_script = AntiDetectionV2.make_script(seed or random.randint(1, 1000000))
        page.add_init_script(v2_script)

    def _human_type(self, page, selector, text):
        try:
            el = page.locator(selector).first
            if not el.is_visible(timeout=3000):
                return None
            el.click()
            page.wait_for_timeout(random.randint(200, 600))
            el.fill("")
            text_len = len(text)
            for i, char in enumerate(text):
                if char.isupper():
                    d = random.randint(80, 200)
                elif char in "!@#$%^&*()_+{}:<>?":
                    d = random.randint(100, 250)
                elif char.isdigit():
                    d = random.randint(50, 150)
                elif char in "., ":
                    d = random.randint(120, 300)
                else:
                    d = random.randint(40, 120)
                if i > 0 and text[i-1] == char:
                    d += random.randint(100, 300)
                pos_ratio = i / max(text_len, 1)
                if 0.3 < pos_ratio < 0.7:
                    d = int(d * random.uniform(0.8, 1.2))
                else:
                    d = int(d * random.uniform(0.9, 1.5))
                el.type(char, delay=d)
            return el
        except Exception:
            return None

    def _human_scroll(self, page, direction="down", distance=None):
        try:
            if not distance:
                distance = random.randint(150, 600)
            steps = random.randint(3, 8)
            y = random.randint(100, 400)
            for _ in range(steps):
                delta = random.randint(30, 150) if direction == "down" else -random.randint(30, 150)
                page.mouse.wheel(0, delta)
                page.wait_for_timeout(random.randint(50, 200))
                if direction == "down":
                    y += delta
                else:
                    y -= delta
        except Exception:
            pass

    def _human_wander(self, page, count=1):
        try:
            vp = page.viewport_size
            if not vp:
                return
            w, h = vp["width"], vp["height"]
            for _ in range(count):
                tx = random.randint(50, w - 50)
                ty = random.randint(50, h - 50)
                page.mouse.move(
                    random.randint(0, w),
                    random.randint(0, h),
                    steps=random.randint(5, 15),
                )
                page.wait_for_timeout(random.randint(80, 300))
                page.mouse.move(tx, ty, steps=random.randint(3, 10))
                page.wait_for_timeout(random.randint(100, 500))
        except Exception:
            pass

    def _human_warmup(self, page):
        warmup_urls = [
            "https://www.google.com/search?q=instagram",
            "https://www.google.com/search?q=social+media",
            "https://www.bing.com/search?q=instagram",
            "https://www.google.com/search?q=trending+photos+2026",
            "https://www.google.com/search?q=digital+photography",
            "https://en.wikipedia.org/wiki/Instagram",
        ]
        try:
            start_url = random.choice(warmup_urls)
            page.goto(start_url, timeout=30000, wait_until="domcontentloaded")
            SmartTiming.sleep_gaussian(3, 1.5, 1.5, 6)
            self._human_scroll(page, "down", random.randint(200, 500))
            SmartTiming.sleep_gaussian(2, 1, 0.5, 4)
            self._human_wander(page, random.randint(1, 3))
            SmartTiming.sleep_gaussian(2, 1, 0.5, 4)
            # Second warmup page for more natural browsing
            if random.random() < 0.5:
                page.goto(random.choice(warmup_urls), timeout=30000, wait_until="domcontentloaded")
                SmartTiming.sleep_gaussian(2, 1, 0.5, 4)
                self._human_scroll(page, "down", random.randint(100, 300))
                SmartTiming.sleep_gaussian(1.5, 0.8, 0.5, 3)
        except Exception:
            pass

    def _human_click(self, page, selector, timeout=3000):
        try:
            el = page.locator(selector).first
            if not el.is_visible(timeout=timeout):
                return None
            bx = el.bounding_box()
            if bx:
                tx = bx["x"] + bx["width"] * random.uniform(0.2, 0.8)
                ty = bx["y"] + bx["height"] * random.uniform(0.3, 0.7)
                page.mouse.move(
                    bx["x"] + random.uniform(-10, bx["width"] + 10),
                    bx["y"] + random.uniform(-10, bx["height"] + 10),
                    steps=random.randint(5, 12),
                )
                page.wait_for_timeout(random.randint(50, 200))
                page.mouse.move(tx, ty, steps=random.randint(3, 8))
                page.wait_for_timeout(random.randint(80, 250))
                page.mouse.click(tx, ty)
            else:
                el.click()
            return el
        except Exception:
            return None

    def _do_follow(self, page):
        follow_url = PLATFORM_CONFIGS[self.platform]["follow_url"].format(self.target_username)
        LOG.info("Snake %s navigating to follow: %s", self.agent_id, follow_url)
        try:
            event_bus.publish(self.agent_id, "follow_start", {
                "target": self.target_username,
                "url": follow_url,
                "message": f"Navigating to follow {self.target_username}",
            })
        except Exception:
            pass

        for attempt in range(3):
            try:
                page.goto(follow_url, timeout=60000, wait_until="domcontentloaded")
                page.wait_for_timeout(random.randint(3000, 5000))
                break
            except Exception:
                if attempt == 2:
                    return False
                page.wait_for_timeout(2000)

        follow_selectors = [
            "button[type='button']:has-text('Follow')",
            "button._acan._acap._acas:has-text('Follow')",
            "button._acan._acap._acas",
            "div[role='button']:has-text('Follow')",
            "button:has-text('Follow')",
            "span:has-text('Follow')",
            "[aria-label='Follow']",
            "button:has-text('Follow Back')",
        ]

        btn = None
        for sel in follow_selectors:
            try:
                el = page.locator(sel).first
                if el.is_visible(timeout=2000):
                    txt = el.inner_text().strip().lower()
                    if txt in ("follow", "follow back"):
                        btn = el
                        LOG.info("Snake %s follow btn via: %s", self.agent_id, sel)
                        break
            except Exception:
                continue

        if btn is None:
            try:
                buttons = page.locator("button[type='button'], button:not([type])")
                for i in range(buttons.count()):
                    txt = buttons.nth(i).inner_text().strip().lower()
                    if txt in ("follow", "follow back"):
                        btn = buttons.nth(i)
                        LOG.info("Snake %s follow btn via text scan", self.agent_id)
                        break
            except Exception:
                pass

        if btn is None:
            LOG.warning("Snake %s follow button not found", self.agent_id)
            try:
                event_bus.publish(self.agent_id, "follow_error", {
                    "target": self.target_username,
                    "reason": "follow_button_not_found",
                    "message": f"Follow button not found for {self.target_username}",
                })
            except Exception:
                pass
            return False

        for click_attempt in range(2):
            try:
                bx = btn.bounding_box()
                if bx:
                    tx = bx["x"] + bx["width"] * random.uniform(0.3, 0.7)
                    ty = bx["y"] + bx["height"] * random.uniform(0.3, 0.7)
                    page.mouse.move(
                        bx["x"] + random.uniform(-5, bx["width"] + 5),
                        bx["y"] + random.uniform(-5, bx["height"] + 5),
                        steps=random.randint(3, 8),
                    )
                    page.wait_for_timeout(random.randint(100, 300))
                    page.mouse.move(tx, ty, steps=random.randint(2, 5))
                    page.wait_for_timeout(random.randint(100, 300))
                    page.mouse.click(tx, ty)
                else:
                    btn.click()
                LOG.info("Snake %s clicked follow (attempt %d)", self.agent_id, click_attempt + 1)
                break
            except Exception as e:
                LOG.warning("Snake %s follow click attempt %d failed: %s", self.agent_id, click_attempt + 1, e)
                page.wait_for_timeout(1000)
                if click_attempt == 1:
                    return False

        page.wait_for_timeout(random.randint(2000, 4000))

        confirm_selectors = [
            "button:has-text('Following')",
            "button:has-text('Requested')",
            "button:has-text('Unfollow')",
            "span:has-text('Following')",
            "[aria-label='Following']",
            "svg[aria-label='Following']",
        ]
        for sel in confirm_selectors:
            try:
                if page.locator(sel).first.is_visible(timeout=1000):
                    LOG.info("Snake %s follow confirmed via: %s", self.agent_id, sel)
                    try:
                        event_bus.publish(self.agent_id, "follow_ok", {
                            "target": self.target_username,
                            "message": f"✓ Followed {self.target_username}",
                        })
                    except Exception:
                        pass
                    return True
            except Exception:
                continue

        LOG.warning("Snake %s clicked follow but confirmation uncertain", self.agent_id)
        try:
            event_bus.publish(self.agent_id, "follow_uncertain", {
                "target": self.target_username,
                "message": f"Clicked follow for {self.target_username} but confirmation unclear",
            })
        except Exception:
            pass
        return True

    def _regenerate(self):
        ven = VenomGenerator()
        new_email_info, new_persona = ven.generate_with_persona(self.platform, self.target_username)
        self.email_info = new_email_info or self.email_info
        self.email = (new_email_info or {}).get("email", self.email)
        self.persona = new_persona or self.persona
        proxy_entry = proxy_pool.get()
        if proxy_entry:
            self.proxy = proxy_entry

    def _run_slither_attempt(self, attempt):
        context = None
        page = None
        browser = None
        step = "init"
        account_created = False
        follow_confirmed = False

        has_pool = browser_pool.started

        browser = None
        _pw = None
        try:
            if has_pool:
                step = "acquire_browser"
                browser = browser_pool.acquire(timeout=600)
            else:
                from playwright.sync_api import sync_playwright
                _pw = sync_playwright().start()
                # Try Chromium first, fall back to Firefox, then WebKit
                browser_engines = [
                    ("chromium", _pw.chromium),
                    ("firefox", _pw.firefox),
                    ("webkit", _pw.webkit),
                ]
                # Randomize engine order for diversity
                if random.random() < 0.1:
                    browser_engines = [browser_engines[1], browser_engines[0], browser_engines[2]]
                browser = None
                last_error = None
                for engine_name, engine in browser_engines:
                    try:
                        browser = engine.launch(
                            headless=True,
                            args=AntiDetectionV2.enhance_browser_args(),
                        )
                        LOG.info("Snake %s using %s engine", self.agent_id, engine_name)
                        break
                    except Exception as e:
                        last_error = e
                        LOG.warning("Snake %s %s not available: %s", self.agent_id, engine_name, e)
                        continue
                if not browser:
                    raise RuntimeError(f"No browser engine available: {last_error}")

            step = "context"
            context = browser.new_context(**self._context_kwargs())
            page = context.new_page()
            self._inject_stealth(page)

            try:
                disk_jar = DiskCookieJar()
                disk_cookies = disk_jar.load(self.platform, self.target_username)
                if disk_cookies:
                    context.add_cookies(disk_cookies)
                    LOG.info("Loaded %d disk cookies for %s/%s", len(disk_cookies), self.platform, self.target_username)
            except Exception:
                pass

            step = "warmup"
            LOG.info("Snake %s warming up with human-like browsing...", self.agent_id)
            self._human_warmup(page)

            # Clean browser state to prevent cross-session tracking
            try:
                from playwright.sync_api import sync_playwright
                context.pages[0].evaluate("""
                    (() => {
                        try { localStorage.clear(); } catch(e) {}
                        try { sessionStorage.clear(); } catch(e) {}
                    })();
                """)
                context.clear_cookies()
            except Exception:
                pass

            step = "signup"
            signup_url = PLATFORM_CONFIGS[self.platform]["signup_url"]
            LOG.info("Snake %s (attempt %d) navigating to signup: %s", self.agent_id, attempt, signup_url)
            page.goto(signup_url, timeout=60000, wait_until="domcontentloaded")
            page.wait_for_timeout(random.randint(2000, 4000))
            self._human_scroll(page, "down", random.randint(100, 300))
            page.wait_for_timeout(random.randint(1000, 2000))

            step = "verification_email"
            LOG.info("Snake %s starting email poller...", self.agent_id)
            poller = threading.Thread(
                target=_poll_email_background,
                args=(self.email_info, self.agent_id, 180),
                daemon=True,
            )
            poller.start()

            if self.platform == "instagram":
                sm = InstagramStateMachine(page, self, self.agent_id)
                success = sm.run()
                account_created = success
                follow_confirmed = success
                if success:
                    self.todos[0]["done"] = True
                    self.todos[1]["done"] = True
            elif self.platform == "youtube":
                from .youtube_module import YouTubeStateMachine
                sm = YouTubeStateMachine(page, self, self.agent_id)
                success = sm.run()
                account_created = success
                follow_confirmed = success
                if success:
                    self.todos[0]["done"] = True
                    self.todos[1]["done"] = True
            elif self.platform == "soundcloud":
                self._fill_soundcloud_signup(page)
                account_created = True
                self.todos[0]["done"] = True
                step = "follow"
                follow_confirmed = self._do_follow(page)
                if follow_confirmed:
                    self.todos[1]["done"] = True
            else:
                account_created = False
                follow_confirmed = False

            if follow_confirmed or account_created:
                _save_cookies(self.platform, self.target_username, context)
                all_cookies = []
                try:
                    disk_jar = DiskCookieJar()
                    all_cookies = context.cookies()
                    disk_jar.save(self.platform, self.target_username, all_cookies)
                except Exception:
                    pass
                try:
                    if all_cookies:
                        self.cookies_from_signup = {c["name"]: c["value"] for c in all_cookies}
                except Exception:
                    pass
                if self.profile:
                    self.profile.save_state(context)
                    self.profile.record_action("signup_follow")
            else:
                self._save_debug(page, "follow_failed", self.agent_id)
                try:
                    event_bus.publish(self.agent_id, "error", {
                        "step": step,
                        "message": f"Follow failed at step: {step}, target: {self.target_username}",
                    })
                except Exception:
                    pass

            result_status = "followed" if follow_confirmed else ("account_created" if account_created else "failed")
            try:
                event_bus.publish(self.agent_id, "complete", {
                    "status": result_status,
                    "platform": self.platform,
                    "target": self.target_username,
                    "follow_confirmed": follow_confirmed,
                    "account_created": account_created,
                    "message": (
                        f"✓ Followed {self.target_username}" if follow_confirmed else
                        f"✓ Account created (follow unconfirmed)" if account_created else
                        f"✗ Failed at {step}"
                    ),
                })
            except Exception:
                pass

            if context:
                try:
                    context.close()
                except Exception:
                    pass
                context = None

            return {
                "agent_id": self.agent_id,
                "platform": self.platform,
                "status": result_status,
                "follow_confirmed": follow_confirmed,
                "account_created": account_created,
                "email": self.email,
                "step": step,
            }

        except Exception as exc:
            LOG.error("Snake %s (attempt %d) failed at step '%s': %s", self.agent_id, attempt, step, exc)
            if page:
                self._save_debug(page, step, self.agent_id)
            try:
                event_bus.publish(self.agent_id, "error", {
                    "step": step,
                    "error": str(exc),
                    "message": f"✗ CRASH at {step}: {exc}",
                })
            except Exception:
                pass
            return {
                "agent_id": self.agent_id,
                "platform": self.platform,
                "status": "failed",
                "step": step,
                "error": str(exc),
                "email": self.email,
            }

        finally:
            if context:
                try:
                    context.close()
                except Exception:
                    pass
            if has_pool and browser is not None:
                try:
                    browser_pool.release(browser)
                except Exception:
                    pass
            elif browser and _pw:
                try:
                    browser.close()
                    _pw.stop()
                except Exception:
                    pass

    def slither(self):
        self.change_status('in_progress')
        self.add_todo(f'Create account on {self.platform}')
        self.add_todo(f'Follow {self.target_username} on {self.platform}')
        LOG.info("Snake %s slithering to %s to follow %s (%s)",
                 self.agent_id, self.platform, self.target_username, self.email)
        try:
            event_bus.publish(self.agent_id, "start", {
                "platform": self.platform, "target": self.target_username,
                "email": self.email, "message": f"Deploying {self.platform} bot → {self.target_username}"
            })
        except Exception:
            pass

        if not self._check_playwright_browser():
            self.change_status("failed")
            try:
                event_bus.publish(self.agent_id, "error", {
                    "message": "Playwright browser not installed",
                    "fatal": True,
                })
            except Exception:
                pass
            return {"agent_id": self.agent_id, "platform": self.platform, "status": "failed",
                    "error": "Chromium browser not installed"}

        max_attempts = Config.SIGNUP_RETRY_MAX
        last_result = None

        for attempt in range(1, max_attempts + 1):
            if attempt > 1:
                self._regenerate()
                LOG.info("Snake %s retry attempt %d/%d with new persona/proxy", self.agent_id, attempt, max_attempts)
                time.sleep(random.uniform(2, 5))

            result = self._run_slither_attempt(attempt)
            last_result = result

            if result.get("status") in ("followed", "account_created"):
                break

            LOG.warning("Snake %s attempt %d/%d failed: %s", self.agent_id, attempt, max_attempts,
                        result.get("error", "unknown"))

        if not last_result:
            last_result = {"agent_id": self.agent_id, "platform": self.platform, "status": "failed",
                           "error": "All attempts failed"}

        status = last_result.get("status", "failed")
        self.change_status(status if status in ("followed", "account_created") else "failed")
        return last_result

    def _fill_field(self, page, selectors, value):
        for sel in selectors:
            try:
                el = page.locator(sel).first
                if el.is_visible(timeout=2000):
                    el.click()
                    page.wait_for_timeout(random.randint(100, 300))
                    el.fill("")
                    el.type(value, delay=random.randint(30, 80))
                    return el
            except Exception:
                continue
        return None

    def _click_first_visible(self, page, selectors):
        for sel in selectors:
            try:
                el = page.locator(sel).first
                if el.is_visible(timeout=2000):
                    bx = el.bounding_box()
                    if bx:
                        tx = bx["x"] + bx["width"] * random.uniform(0.3, 0.7)
                        ty = bx["y"] + bx["height"] * random.uniform(0.3, 0.7)
                        page.mouse.move(bx["x"] + random.uniform(-5, bx["width"] + 5),
                                        bx["y"] + random.uniform(-5, bx["height"] + 5), steps=random.randint(4, 10))
                        page.wait_for_timeout(random.randint(80, 250))
                        page.mouse.move(tx, ty, steps=random.randint(2, 6))
                        page.wait_for_timeout(random.randint(80, 250))
                        page.mouse.click(tx, ty)
                    else:
                        el.click()
                    page.wait_for_timeout(random.randint(1500, 3000))
                    return True
            except Exception:
                continue
        return False

    def _detect_and_solve_captcha(self, page):
        captcha_selectors = [
            "iframe[src*='recaptcha']", "iframe[src*='hcaptcha']",
            "iframe[title*='captcha']", "div.g-recaptcha",
            "div.h-captcha", "iframe[src*='challenge']",
            "[data-sitekey]", "iframe[title*='challenge']",
            "div[data-testid='captcha']", "div.recaptcha",
            "iframe[src*='turnstile']", "div.cf-turnstile",
        ]
        found = None
        for sel in captcha_selectors:
            try:
                if page.locator(sel).first.is_visible(timeout=1000):
                    found = sel
                    break
            except Exception:
                continue
        if not found:
            return False
        LOG.info("Captcha detected via: %s", found)
        # Rotate proxy on captcha
        try:
            from jts.models import proxy_chain_ultimate, tor_ctrl
            if hasattr(proxy_chain_ultimate, 'multi_warp'):
                _ = proxy_chain_ultimate.multi_warp.next_proxy_args()
            if tor_ctrl and tor_ctrl.available:
                tor_ctrl.new_identity()
        except Exception:
            pass
        if not self.captcha.api_key:
            LOG.warning("Captcha solver not configured — rotating proxy and retrying")
            return True  # Signal caller to retry with new IP
        try:
            site_key = page.evaluate("""() => {
                const el = document.querySelector('[data-sitekey]');
                return el ? el.getAttribute('data-sitekey') : null;
            }""")
            if not site_key:
                site_key = page.evaluate("""() => {
                    const iframe = document.querySelector('iframe[src*="recaptcha"]');
                    if (iframe) {
                        const m = iframe.src.match(/[&?]k=([^&]+)/);
                        return m ? m[1] : null;
                    }
                    return null;
                }""")
            if site_key:
                token = self.captcha.solve(site_key, page.url)
                if token:
                    page.evaluate("document.getElementById('g-recaptcha-response').innerHTML = arguments[0]", token)
                    LOG.info("Captcha solved")
                    return True
        except Exception as e:
            LOG.warning("Captcha solving error: %s", e)
        return False

    def _dismiss_interstitials(self, page, max_screens=10):
        dismissed = 0
        dismiss_actions = [
            self._click_skip_or_not_now,
            self._handle_notification_prompt,
            self._handle_save_login,
            self._handle_facebook_connect,
            self._handle_profile_pic_skip,
            self._handle_find_people_skip,
            self._handle_welcome_flow,
        ]
        for step in range(max_screens):
            any_action = False
            for action in dismiss_actions:
                try:
                    if action(page):
                        any_action = True
                        page.wait_for_timeout(random.randint(1000, 2000))
                        break
                except Exception:
                    continue
            if not any_action:
                break
            dismissed += 1
        return dismissed

    def _click_skip_or_not_now(self, page):
        skip_selectors = [
            "button:has-text('Skip')", "button:has-text('Not Now')",
            "button:has-text('Skip All')", "button:has-text('Next')",
            "div[role='button']:has-text('Skip')", "div[role='button']:has-text('Not Now')",
            "a:has-text('Skip')", "span:has-text('Skip')",
            "button._acan._acap._acas:has-text('Skip')",
            "button._acan._acap._acas:has-text('Not Now')",
            "[aria-label='Skip']", "[aria-label='Close']",
            "button[aria-label='Close']", "svg[aria-label='Close']",
            "button:has-text('Maybe later')",
        ]
        return self._click_first_visible(page, skip_selectors)

    def _handle_notification_prompt(self, page):
        notif_selectors = [
            "button:has-text('Not Now')", "button:has-text('Turn Off')",
            "button:has-text('Don't Allow')", "button:has-text('Deny')",
            "div[role='button']:has-text('Not Now')",
            "button._a9--._a9_1",
        ]
        return self._click_first_visible(page, notif_selectors)

    def _handle_save_login(self, page):
        save_selectors = [
            "button:has-text('Skip')", "button:has-text('Not Now')",
            "button:has-text('Save Info')",
            "div[role='button']:has-text('Skip')",
            "button:has-text('Close')",
        ]
        return self._click_first_visible(page, save_selectors)

    def _handle_facebook_connect(self, page):
        fb_selectors = [
            "button:has-text('Skip')", "button:has-text('Not Now')",
            "div[role='button']:has-text('Skip')",
            "button:has-text('No Thanks')",
        ]
        return self._click_first_visible(page, fb_selectors)

    def _handle_profile_pic_skip(self, page):
        pic_selectors = [
            "button:has-text('Skip')", "button:has-text('Next')",
            "button:has-text('Maybe Later')",
        ]
        return self._click_first_visible(page, pic_selectors)

    def _handle_find_people_skip(self, page):
        find_selectors = [
            "button:has-text('Skip')", "button:has-text('Next')",
            "button:has-text('Not Now')",
        ]
        return self._click_first_visible(page, find_selectors)

    def _handle_welcome_flow(self, page):
        welcome_selectors = [
            "button:has-text('Next')", "button:has-text('Continue')",
            "button:has-text('Get Started')", "button:has-text('Start')",
            "button:has-text('Let's Go')",
        ]
        return self._click_first_visible(page, welcome_selectors)

    def _wait_and_submit_email_code(self, page, poller):
        for _ in range(90):
            code = _get_verification_code(self.agent_id)
            if code:
                LOG.info("Snake %s got verification code: %s", self.agent_id, code)
                self._submit_verification(page, code)
                page.wait_for_timeout(random.randint(2000, 4000))
                return True
            page.wait_for_timeout(2000)
        return False

    def _fill_instagram_signup(self, page, poller=None):
        p = self.persona
        pw = self.password
        ig_username = None
        try:
            has_captcha = self._detect_and_solve_captcha(page)
            if has_captcha:
                page.wait_for_timeout(random.randint(1000, 2000))

            email_sel = "input[name='emailOrPhone'], input[type='email'], input[name='email']"
            self._fill_field(page, [email_sel], self.email)
            page.wait_for_timeout(random.randint(300, 700))
            display_name = p.full_name if p else f"{random.choice(FIRST_NAMES_MALE)} {random.choice(LAST_NAMES)}"
            name_sel = "input[name='fullName'], input[name='name'], input[autocomplete='name']"
            self._fill_field(page, [name_sel], display_name)
            page.wait_for_timeout(random.randint(300, 700))
            ig_username = p.username if p else f"{random.choice(FIRST_NAMES_MALE).lower()}_{random.choice(LAST_NAMES).lower()}_{random.randint(10,999)}"
            user_sel = "input[name='username'], input[name='usernameOrEmail'], input[autocomplete='username']"
            self._fill_field(page, [user_sel], ig_username)
            page.wait_for_timeout(random.randint(300, 700))
            pass_sel = "input[name='password'], input[type='password'], input[autocomplete='new-password']"
            self._fill_field(page, [pass_sel], pw)
            page.wait_for_timeout(random.randint(500, 1000))

            self._click_first_visible(page, [
                "button[type='submit']", "button:has-text('Sign up')",
                "button:has-text('Next')", "button._acan._acap._acas",
            ])
            page.wait_for_timeout(random.randint(2000, 4000))

            month_sel = "select[title='Month:*'], select[aria-label*='Month'], select[name='birthday_month']"
            month_el = page.locator(month_sel).first
            if month_el.is_visible(timeout=2000):
                month_el.select_option(str(random.randint(1, 12)))
                page.wait_for_timeout(random.randint(200, 500))
                day_sel = "select[title='Day:*'], select[aria-label*='Day'], select[name='birthday_day']"
                day_el = page.locator(day_sel).first
                if day_el.is_visible(timeout=2000):
                    day_el.select_option(str(random.randint(1, 28)))
                    page.wait_for_timeout(random.randint(200, 500))
                year_sel = "select[title='Year:*'], select[aria-label*='Year'], select[name='birthday_year']"
                year_el = page.locator(year_sel).first
                if year_el.is_visible(timeout=2000):
                    year_el.select_option(str(random.randint(1985, 2005)))
                    page.wait_for_timeout(random.randint(300, 700))
                self._click_first_visible(page, [
                    "button[type='submit']", "button:has-text('Sign up')",
                    "button:has-text('Next')",
                ])
                page.wait_for_timeout(random.randint(2000, 4000))

            phone_heading = page.locator("h2:has-text('Add Phone Number'), h1:has-text('Phone'), h2:has-text('Confirm Phone')").first
            if phone_heading.is_visible(timeout=3000):
                LOG.info("Instagram requires phone number, trying free SMS receiver...")
                sms = FreeSMSReceiver()
                number = sms.get_number()
                if number:
                    phone_inp_sel = "input[type='tel'], input[name='phone_number'], input[placeholder*='phone']"
                    self._fill_field(page, [phone_inp_sel], number.lstrip("+"))
                    page.wait_for_timeout(random.randint(500, 1000))
                    self._click_first_visible(page, [
                        "button[type='submit']", "button:has-text('Next')",
                        "button:has-text('Send code')",
                    ])
                    sms_code = sms.wait_for_code(timeout=150)
                    if sms_code:
                        code_inp_sel = "input[type='text'], input[inputmode='numeric'], input[placeholder*='code']"
                        self._fill_field(page, [code_inp_sel], sms_code)
                        page.wait_for_timeout(random.randint(500, 1000))
                        self._click_first_visible(page, [
                            "button[type='submit']", "button:has-text('Next')",
                            "button:has-text('Verify')",
                        ])
                        page.wait_for_timeout(random.randint(2000, 4000))
                    else:
                        LOG.warning("Free SMS: no code arrived, trying skip")
                        self._click_skip_or_not_now(page)
                else:
                    LOG.warning("Free SMS: no number available, trying skip")
                    self._click_skip_or_not_now(page)
            page.wait_for_timeout(random.randint(2000, 4000))

            email_confirm_sels = [
                "h2:has-text('Enter confirmation code')", "h2:has-text('check your email')",
                "h2:has-text('Confirm your email')", "h1:has-text('Code')",
                "h2:has-text('verification code')", "input[aria-label*='code']",
            ]
            needs_email_code = False
            for sel in email_confirm_sels:
                try:
                    if page.locator(sel).first.is_visible(timeout=1500):
                        needs_email_code = True
                        break
                except Exception:
                    continue
            if needs_email_code:
                LOG.info("Instagram email verification screen detected")
                if poller:
                    self._wait_and_submit_email_code(page, poller)
                else:
                    LOG.warning("No email poller available for verification")
                    self._click_skip_or_not_now(page)
                page.wait_for_timeout(random.randint(2000, 4000))

            LOG.info("Instagram dismissing post-signup interstitials...")
            dismissed = self._dismiss_interstitials(page, max_screens=12)
            LOG.info("Dismissed %d interstitial screens", dismissed)

            _save_credential(self.platform, ig_username, pw)
            return ig_username, pw
        except Exception as e:
            LOG.warning("Instagram signup fill warning: %s", e)
            if ig_username:
                _save_credential(self.platform, ig_username, pw)
            return ig_username or "unknown", pw

    def _fill_youtube_signup(self, page):
        p = self.persona
        pw = self.password
        try:
            self._detect_and_solve_captcha(page)

            first = p.first_name() if p else f"Jake{random.randint(100,999)}"
            last = p.last_name() if p else random.choice(LAST_NAMES)
            self._fill_field(page, ["input[name='firstName']", "input[autocomplete='given-name']"], first)
            page.wait_for_timeout(random.randint(200, 500))
            self._fill_field(page, ["input[name='lastName']", "input[autocomplete='family-name']"], last)
            page.wait_for_timeout(random.randint(200, 500))
            self._fill_field(page, ["input[name='Email']", "input[type='email']", "input[autocomplete='email']"], self.email)
            page.wait_for_timeout(random.randint(200, 500))
            self._click_first_visible(page, ["button[type='submit']", "button:has-text('Next')", "span:has-text('Next')"])
            page.wait_for_timeout(random.randint(3000, 5000))

            phone_sel = "input[type='tel'], input[name='phoneNumber'], input[id*='phone']"
            if page.locator(phone_sel).first.is_visible(timeout=3000):
                LOG.info("Google/YouTube requires phone verification, trying SMS activation...")
                sms = SMSActivationClient()
                if sms.ready:
                    number = sms.get_number(service="go")
                    if number:
                        self._fill_field(page, [phone_sel], number.strip("+"))
                        page.wait_for_timeout(random.randint(500, 1000))
                        self._click_first_visible(page, [
                            "button[type='submit']", "button:has-text('Next')",
                            "span:has-text('Next')",
                        ])
                        sms_code = sms.wait_for_code(timeout=120)
                        if sms_code:
                            code_sel = "input[type='text'], input[inputmode='numeric'], input[aria-label*='code']"
                            self._fill_field(page, [code_sel], sms_code)
                            page.wait_for_timeout(random.randint(500, 1000))
                            self._click_first_visible(page, [
                                "button[type='submit']", "button:has-text('Next')",
                                "button:has-text('Verify')",
                            ])
                            page.wait_for_timeout(random.randint(3000, 5000))

            pw_sel = "input[name='Passwd'], input[type='password'], input[autocomplete='new-password']"
            if page.locator(pw_sel).first.is_visible(timeout=3000):
                self._fill_field(page, [pw_sel], pw)
                page.wait_for_timeout(random.randint(300, 700))
                self._click_first_visible(page, [
                    "button[type='submit']", "button:has-text('Next')",
                    "span:has-text('Next')",
                ])
                page.wait_for_timeout(random.randint(3000, 5000))

            self._dismiss_interstitials(page, max_screens=5)
        except Exception as e:
            LOG.warning("YouTube signup fill warning: %s", e)

    def _fill_soundcloud_signup(self, page):
        pw = self.password
        un = self.persona.username if self.persona else f"jake_{self._random_word()}_{random.randint(10,999)}"
        try:
            self._detect_and_solve_captcha(page)

            self._fill_field(page, ["input[type='email']", "input[name='email']"], self.email)
            page.wait_for_timeout(random.randint(200, 500))
            self._fill_field(page, ["input[type='password']", "input[name='password']"], pw)
            page.wait_for_timeout(random.randint(200, 500))
            self._fill_field(page, ["input[name='username']", "input[name='display_name']"], un)
            page.wait_for_timeout(random.randint(200, 500))

            terms_sel = "input[type='checkbox'], label:has-text('agree'), label:has-text('terms'), label:has-text('accept')"
            try:
                if page.locator(terms_sel).first.is_visible(timeout=1500):
                    page.locator(terms_sel).first.click()
                    page.wait_for_timeout(random.randint(200, 500))
            except Exception:
                pass

            self._click_first_visible(page, [
                "button[type='submit']", "button:has-text('Submit')",
                "button:has-text('Create account')", "button:has-text('Sign up')",
            ])
            page.wait_for_timeout(random.randint(2000, 4000))

            self._dismiss_interstitials(page, max_screens=5)
            _save_credential(self.platform, un, pw)
        except Exception as e:
            LOG.warning("SoundCloud signup fill warning: %s", e)
            _save_credential(self.platform, un, pw)

    def _submit_verification(self, page, code):
        try:
            code_selectors = [
                "input[type='text']", "input[name*='code']",
                "input[placeholder*='code']", "input[inputmode='numeric']",
                "input[autocomplete='one-time-code']",
            ]
            for sel in code_selectors:
                try:
                    inp = page.locator(sel).first
                    if inp.is_visible(timeout=2000):
                        inp.fill(code)
                        break
                except Exception:
                    continue

            page.wait_for_timeout(1500)

            for btn_sel in [
                "button[type='submit']", "button:has-text('Next')",
                "button:has-text('Verify')", "button:has-text('Confirm')",
            ]:
                try:
                    btn = page.locator(btn_sel).first
                    if btn.is_visible(timeout=2000):
                        btn.click()
                        page.wait_for_timeout(3000)
                        break
                except Exception:
                    continue
        except Exception:
            pass

    @staticmethod
    def _random_word():
        words = [
            "viper", "cobra", "python", "mamba", "boa", "adder",
            "fangs", "scale", "slither", "venom", "coil", "hiss",
        ]
        return random.choice(words)

    @staticmethod
    def _random_pass():
        return "".join(
            random.choices(string.ascii_letters + string.digits + "!@#", k=16)
        )

    @staticmethod
    def _random_ua():
        chrome_versions = ["120", "121", "122", "123", "124", "125"]
        major = random.choice(chrome_versions)
        minor = random.randint(1000, 9999)
        return f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.{minor}.0 Safari/537.36"


class FingerprintFactory:
    PROPERTIES = [
        "chrome_version", "webgl_vendor", "webgl_renderer",
        "canvas_noise_seed", "audio_noise_seed", "hw_concurrency",
        "device_memory", "screen_width", "screen_height",
        "color_depth", "pixel_ratio", "timezone",
        "platform", "ua_architecture",
    ]

    CHROME_VERSIONS = ["120", "121", "122", "123", "124", "125"]
    WEBGL_VENDORS = [
        ["Intel Inc.", "Intel Iris OpenGL Engine"],
        ["Google Inc.", "ANGLE (Intel, Intel(R) UHD Graphics, OpenGL 4.1)"],
        ["NVIDIA Corporation", "NVIDIA GeForce RTX 3060"],
        ["Apple", "Apple M1"],
        ["Intel Inc.", "Intel(R) UHD Graphics 620"],
    ]
    TIMEZONES = [
        "America/New_York", "America/Chicago", "America/Denver",
        "America/Los_Angeles", "America/Phoenix", "Europe/London",
        "Europe/Paris", "Europe/Berlin", "Asia/Tokyo",
        "Asia/Seoul", "Australia/Sydney", "Pacific/Auckland",
    ]
    SCREEN_SIZES = [
        (1366, 768), (1440, 900), (1536, 864),
        (1920, 1080), (1280, 720), (1600, 900),
        (2560, 1440), (3440, 1440),
    ]

    def __init__(self, seed=None):
        if seed is None:
            seed = secrets.randbits(64)
        self.seed = seed
        self._rng = random.Random(seed)

    def generate(self):
        chrome_ver = self._rng.choice(self.CHROME_VERSIONS)
        webgl = self._rng.choice(self.WEBGL_VENDORS)
        sw, sh = self._rng.choice(self.SCREEN_SIZES)
        tz = self._rng.choice(self.TIMEZONES)
        pixel_ratio = self._rng.choice([1.0, 1.25, 1.5, 2.0])
        concurrency = self._rng.choice([4, 6, 8, 12, 16])
        memory = self._rng.choice([4, 8, 16])
        arch = self._rng.choice(["x86", "x64"])

        return {
            "seed": self.seed,
            "chrome_version": chrome_ver,
            "user_agent": self._make_ua(chrome_ver),
            "webgl_vendor": webgl[0],
            "webgl_renderer": webgl[1],
            "canvas_noise_seed": self._rng.randint(1, 255),
            "audio_noise_seed": self._rng.random(),
            "hw_concurrency": concurrency,
            "device_memory": memory,
            "screen_width": sw,
            "screen_height": sh,
            "color_depth": self._rng.choice([24, 32]),
            "pixel_ratio": pixel_ratio,
            "timezone": tz,
            "platform": "Win32",
            "ua_architecture": arch,
            "viewport": {"width": sw, "height": sh},
            "locale": "en-US",
        }

    def _make_ua(self, chrome_ver):
        minor = self._rng.randint(1000, 9999)
        build = self._rng.randint(0, 999)
        return (f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                f"AppleWebKit/537.36 (KHTML, like Gecko) "
                f"Chrome/{chrome_ver}.0.{minor}.{build} Safari/537.36")

    def make_stealth_script(self, fp):
        hw = fp["hw_concurrency"]
        mem = fp["device_memory"]
        wv = fp["webgl_vendor"]
        wr = fp["webgl_renderer"]
        cs = fp["canvas_noise_seed"]
        an = fp["audio_noise_seed"]
        cd = fp["color_depth"]
        return f"""
(function() {{
    Object.defineProperty(navigator, 'webdriver', {{ get: () => false }});

    const PLUGIN_NAMES = ['Chrome PDF Plugin','Chrome PDF Viewer','Native Client',
        'Widevine Content Decryption Module','Shockwave Flash'];
    const makePluginArr = () => {{
        const arr = PLUGIN_NAMES.map((n,i) => ({{
            name: n, filename: 'internal-pdf-viewer',
            description: 'Portable Document Format', length: 1,
        }}));
        arr.item = i => arr[i] || null;
        arr.namedItem = () => null;
        arr.refresh = () => {{}};
        return arr;
    }};
    Object.defineProperty(navigator, 'plugins', {{ get: makePluginArr }});
    Object.defineProperty(navigator, 'languages', {{ get: () => ['en-US', 'en'] }});

    const makeMimeArr = () => {{
        const arr = [
            {{ type: 'application/pdf', suffixes: 'pdf', description: 'PDF' }},
            {{ type: 'text/pdf', suffixes: 'pdf', description: 'PDF' }},
        ];
        arr.item = i => arr[i] || null;
        arr.namedItem = () => null;
        arr.refresh = () => {{}};
        return arr;
    }};
    Object.defineProperty(navigator, 'mimeTypes', {{ get: makeMimeArr }});

    if (window.chrome) {{
        window.chrome.runtime = window.chrome.runtime || {{}};
        window.chrome.loadTimes = () => {{}};
        window.chrome.csi = () => {{}};
        window.chrome.app = window.chrome.app || {{}};
        window.chrome.app.isInstalled = false;
    }}

    const origQuery = navigator.permissions.query;
    navigator.permissions.query = (p) => {{
        const denied = ['notifications','clipboard','camera','microphone','background-sync'];
        if (denied.includes(p.name)) return Promise.resolve({{ state: 'denied', onchange: null }});
        return origQuery(p);
    }};

    const origGetParam = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function(p) {{
        if (p === 37445) return '{wv}';
        if (p === 37446) return '{wr}';
        if (p === 3415) return '{wv}';
        if (p === 3414) return '{wr}';
        return origGetParam.call(this, p);
    }};

    const origGetImageData = CanvasRenderingContext2D.prototype.getImageData;
    CanvasRenderingContext2D.prototype.getImageData = function(x, y, w, h) {{
        const imageData = origGetImageData.call(this, x, y, w, h);
        const pixels = imageData.data;
        for (let i = 0; i < pixels.length; i += 4) {{
            if ((i / 4) % 3 === 0) {{
                pixels[i] = pixels[i] ^ {cs & 1};
                pixels[i+1] = pixels[i+1] ^ {(cs >> 1) & 1};
            }}
        }}
        return imageData;
    }};

    if (window.AudioContext || window.webkitAudioContext) {{
        const AC = window.AudioContext || window.webkitAudioContext;
        const origGetChan = AC.prototype.getChannelData;
        AC.prototype.getChannelData = function() {{
            const buf = origGetChan.apply(this, arguments);
            for (let i = 0; i < buf.length; i += 100) {{
                buf[i] = buf[i] + ({an:.4f} - 0.5) * 0.0002;
            }}
            return buf;
        }};
    }}

    Object.defineProperty(navigator, 'hardwareConcurrency', {{ get: () => {hw} }});
    Object.defineProperty(navigator, 'deviceMemory', {{ get: () => {mem} }});
    Object.defineProperty(screen, 'colorDepth', {{ get: () => {cd} }});
    Object.defineProperty(screen, 'pixelDepth', {{ get: () => {cd} }});

    try {{
        screen.orientation = Object.freeze({{
            type: 'landscape-primary', angle: 0,
            addEventListener: () => {{}}, removeEventListener: () => {{}},
            dispatchEvent: () => {{}},
        }});
    }} catch(e) {{}}

    if (navigator.mediaDevices) {{
        const origEnumerate = navigator.mediaDevices.enumerateDevices;
        navigator.mediaDevices.enumerateDevices = () => {{
            return (origEnumerate ? origEnumerate() : Promise.resolve([])).then(devices => {{
                return devices.filter(d => d.kind !== 'videoinput' && d.kind !== 'audioinput');
            }});
        }};
    }}

    Object.defineProperty(navigator, 'storage', {{
        get: () => ({{
            persist: () => Promise.resolve(true),
            persisted: () => Promise.resolve(true),
            estimate: () => Promise.resolve({{ quota: 1073741824, usage: 0 }}),
        }})
    }});
}})();
"""


class BrowserProfile:
    def __init__(self, platform, account_id, base_dir=None):
        if base_dir is None:
            base_dir = os.path.join(Config.LOG_DIR, "profiles")
        self.platform = platform
        self.account_id = account_id
        self.profile_dir = os.path.join(base_dir, platform, account_id)
        self.fingerprint_path = os.path.join(self.profile_dir, "fingerprint.json")
        self.state_path = os.path.join(self.profile_dir, "state.json")
        self.meta_path = os.path.join(self.profile_dir, "meta.json")
        self._fingerprint = None
        self._load_or_create()

    def _load_or_create(self):
        os.makedirs(self.profile_dir, exist_ok=True)
        if os.path.exists(self.fingerprint_path):
            try:
                with open(self.fingerprint_path) as f:
                    self._fingerprint = json.load(f)
                LOG.debug("Profile %s: loaded fingerprint (seed=%s)", self.account_id, self._fingerprint.get("seed"))
                return
            except Exception:
                pass
        seed = secrets.randbits(64)
        factory = FingerprintFactory(seed)
        self._fingerprint = factory.generate()
        self._save_fingerprint()
        LOG.info("Profile %s: created new fingerprint (seed=%s)", self.account_id, seed)
        meta = {
            "created_at": datetime.utcnow().isoformat(),
            "platform": self.platform,
            "account_id": self.account_id,
            "trust_score": 0.0,
            "usage_count": 0,
            "last_used": None,
            "warmup_phase": 0,
            "total_actions": 0,
        }
        self._save_meta(meta)

    def _save_fingerprint(self):
        if self._fingerprint:
            with open(self.fingerprint_path, "w") as f:
                json.dump(self._fingerprint, f, indent=2)

    def _save_meta(self, meta):
        with open(self.meta_path, "w") as f:
            json.dump(meta, f, indent=2)

    def _load_meta(self):
        try:
            if os.path.exists(self.meta_path):
                with open(self.meta_path) as f:
                    return json.load(f)
        except Exception:
            pass
        return {"trust_score": 0, "usage_count": 0, "warmup_phase": 0, "total_actions": 0}

    def save_state(self, context):
        try:
            state = context.storage_state()
            with open(self.state_path, "w") as f:
                json.dump(state, f, indent=2)
        except Exception as e:
            LOG.warning("Profile %s: save state failed: %s", self.account_id, e)

    def load_state(self):
        if os.path.exists(self.state_path):
            try:
                with open(self.state_path) as f:
                    return json.load(f)
            except Exception as e:
                LOG.warning("Profile %s: load state failed: %s", self.account_id, e)
        return None

    @property
    def fingerprint(self):
        return self._fingerprint

    def record_action(self, action_type):
        meta = self._load_meta()
        meta["usage_count"] = meta.get("usage_count", 0) + 1
        meta["last_used"] = datetime.utcnow().isoformat()
        meta["total_actions"] = meta.get("total_actions", 0) + 1
        age_hours = meta.get("warmup_phase", 0)
        meta["trust_score"] = min(1.0, 0.1 + (meta["total_actions"] * 0.02) + (age_hours * 0.01))
        meta["warmup_phase"] = min(4, age_hours + 1)
        self._save_meta(meta)

    def warmup_phase(self):
        meta = self._load_meta()
        return meta.get("warmup_phase", 0)


class ActionChain:
    def __init__(self, page, agent_id):
        self.page = page
        self.agent_id = agent_id
        self.actions = []
        self._setup_defaults()

    def _setup_defaults(self):
        self.actions = [
            {"type": "SCROLL", "weight": 30, "fn": self._action_scroll},
            {"type": "PAUSE", "weight": 20, "fn": self._action_pause},
            {"type": "BROWSE", "weight": 20, "fn": self._action_browse},
            {"type": "LIKE", "weight": 15, "fn": self._action_like},
            {"type": "SEARCH", "weight": 10, "fn": self._action_search},
            {"type": "STORY", "weight": 5, "fn": self._action_story},
        ]

    def execute(self, min_actions=2, max_actions=6):
        count = random.randint(min_actions, max_actions)
        LOG.info("ActionChain %s: executing %d actions", self.agent_id, count)
        for i in range(count):
            chosen = random.choices(self.actions, weights=[a["weight"] for a in self.actions])[0]
            try:
                chosen["fn"]()
            except Exception as e:
                LOG.debug("ActionChain %s: action %s failed: %s", self.agent_id, chosen["type"], e)
            delay = random.uniform(2, 8)
            time.sleep(delay)
        LOG.info("ActionChain %s: completed %d actions", self.agent_id, count)

    def _action_scroll(self):
        direction = random.choice(["down", "down", "down", "up"])
        steps = random.randint(2, 6)
        for _ in range(steps):
            delta = random.randint(100, 400) if direction == "down" else -random.randint(50, 200)
            self.page.mouse.wheel(0, delta)
            time.sleep(random.uniform(0.3, 1.5))

    def _action_pause(self):
        duration = random.uniform(3, 12)
        time.sleep(duration)

    def _action_browse(self):
        try:
            links = self.page.locator("a[href]")
            count = links.count()
            if count > 5:
                idx = random.randint(0, min(count - 1, 20))
                link = links.nth(idx)
                href = link.get_attribute("href", timeout=2000)
                if href and href.startswith("/"):
                    self.page.goto(f"https://www.instagram.com{href}", timeout=30000, wait_until="domcontentloaded")
                    time.sleep(random.uniform(3, 7))
                    self._action_scroll()
        except Exception:
            pass

    def _action_like(self):
        like_selectors = [
            "svg[aria-label='Like']", "span[aria-label='Like']",
            "button[aria-label='Like']", "section button:has(svg)",
            "article button:has(svg[aria-label='Like'])",
        ]
        for sel in like_selectors:
            try:
                btn = self.page.locator(sel).first
                if btn.is_visible(timeout=1000):
                    bx = btn.bounding_box()
                    if bx:
                        tx = bx["x"] + bx["width"] * random.uniform(0.3, 0.7)
                        ty = bx["y"] + bx["height"] * random.uniform(0.3, 0.7)
                        self.page.mouse.move(tx, ty, steps=random.randint(3, 8))
                        time.sleep(random.uniform(0.5, 2.0))
                        self.page.mouse.click(tx, ty)
                        LOG.info("ActionChain %s: liked post", self.agent_id)
                    return
            except Exception:
                continue

    def _action_search(self):
        try:
            if self.page.locator("svg[aria-label='Search']").first.is_visible(timeout=1000):
                self.page.locator("svg[aria-label='Search']").first.click()
                time.sleep(random.uniform(1, 3))
                search_inputs = ["input[placeholder='Search']", "input[aria-label*='Search']"]
                for sel in search_inputs:
                    try:
                        inp = self.page.locator(sel).first
                        if inp.is_visible(timeout=1000):
                            search_terms = ["photography", "travel", "music", "art", "nature", "fashion", "food"]
                            term = random.choice(search_terms)
                            inp.fill(term)
                            time.sleep(random.uniform(2, 4))
                            inp.press("Enter")
                            time.sleep(random.uniform(2, 4))
                            break
                    except Exception:
                        continue
        except Exception:
            pass

    def _action_story(self):
        story_selectors = [
            "div[role='button']:has(img[alt*='story'])",
            "section div:has(img[style*='story'])",
            "header div:has(canvas)",
            "div[style*='border-radius'][style*='50%']",
        ]
        for sel in story_selectors:
            try:
                el = self.page.locator(sel).first
                if el.is_visible(timeout=1000):
                    el.click()
                    time.sleep(random.uniform(3, 8))
                    self.page.mouse.click(0, 0)
                    break
            except Exception:
                continue


class InstagramStateMachineUltimate:
    """Ultimate signup state machine — 10x selectors, 5 fallback strategies,
    CAPTCHA rotation, email auto-fill, mobile-web path, partial recovery."""

    # Desktop signup
    DESKTOP_URL = "https://www.instagram.com/accounts/signup/"
    # Mobile-web signup (often simpler form)
    MOBILE_URL = "https://m.instagram.com/accounts/signup/"
    MOBILE_PHONE_URL = "https://m.instagram.com/accounts/signup/phone/"

    STATES = [
        "INIT", "CHOOSE_PATH", "FORM_LOAD", "FILL_FORM", "CAPTCHA_CHECK",
        "BIRTHDAY", "PHONE_SCREEN", "EMAIL_VERIFY", "ONBOARDING",
        "WARMUP_PROFILE", "WARMUP_ENGAGE", "WARMUP_CONTENT",
        "FEED", "NAVIGATE_PROFILE", "FOLLOW", "DONE", "FAILED",
    ]

    # Immense selector lists for every field — covers ALL known Instagram form variations
    EMAIL_SELECTORS = [
        "input[name='emailOrPhone']", "input[type='email']", "input[name='email']",
        "input[autocomplete='email']", "input[placeholder*='email']", "input[placeholder*='Email']",
        "input[aria-label*='email']", "input[aria-label*='Email']", "input[aria-label*='mobile']",
        "input[name='email_address']", "#email", "input[inputmode='email']",
    ]
    NAME_SELECTORS = [
        "input[name='fullName']", "input[name='name']", "input[autocomplete='name']",
        "input[placeholder*='Full Name']", "input[placeholder*='full']", "input[placeholder*='name']",
        "input[aria-label*='Full Name']", "input[aria-label*='name']", "#fullName",
    ]
    USERNAME_SELECTORS = [
        "input[name='username']", "input[autocomplete='username']", "input[placeholder*='Username']",
        "input[placeholder*='username']", "input[aria-label*='Username']", "input[aria-label*='username']",
        "#username", "input[name='user_name']",
    ]
    PASSWORD_SELECTORS = [
        "input[name='password']", "input[type='password']", "input[autocomplete='new-password']",
        "input[placeholder*='Password']", "input[placeholder*='password']",
        "input[aria-label*='Password']", "input[aria-label*='password']", "#password",
        "input[name='pass']",
    ]
    SUBMIT_SELECTORS = [
        "button[type='submit']", "button:has-text('Sign up')", "button:has-text('Sign Up')",
        "button:has-text('Next')", "button:has-text('Register')", "button:has-text('Create')",
        "button._acan._acap._acas", "button._acan._acap", "button[value='Sign up']",
        "input[type='submit']", "button:has-text('Continue')",
    ]
    MONTH_SELECTORS = [
        "select[title='Month:*']", "select[aria-label*='Month']", "select[name='birthday_month']",
        "select[aria-label*='month']", "select[title*='Month']", "#month", "select:nth-child(1)",
    ]
    DAY_SELECTORS = [
        "select[title='Day:*']", "select[aria-label*='Day']", "select[name='birthday_day']",
        "select[aria-label*='day']", "select[title*='Day']", "#day", "select:nth-child(2)",
    ]
    YEAR_SELECTORS = [
        "select[title='Year:*']", "select[aria-label*='Year']", "select[name='birthday_year']",
        "select[aria-label*='year']", "select[title*='Year']", "#year", "select:nth-child(3)",
    ]
    PHONE_HEADING_SELECTORS = [
        "h2:has-text('Add Phone Number')", "h1:has-text('Phone')", "h2:has-text('Confirm Phone')",
        "h2:has-text('phone number')", "div:has-text('Add Phone')", "h2:has-text('Phone Number')",
        "h2:has-text('Confirm your number')",
    ]
    PHONE_INPUT_SELECTORS = [
        "input[type='tel']", "input[name='phone_number']", "input[placeholder*='phone']",
        "input[placeholder*='Phone']", "input[inputmode='numeric']", "input[name='phone']",
        "input[aria-label*='phone']", "input[aria-label*='Phone']",
    ]
    CODE_INPUT_SELECTORS = [
        "input[type='text']", "input[inputmode='numeric']", "input[placeholder*='code']",
        "input[placeholder*='Code']", "input[aria-label*='code']", "input[aria-label*='Code']",
        "input[name='verification_code']", "input[name='code']",
    ]
    EMAIL_CONFIRM_SELECTORS = [
        "h2:has-text('Enter confirmation code')", "h2:has-text('check your email')",
        "h2:has-text('Confirm your email')", "h1:has-text('Code')",
        "h2:has-text('verification code')", "input[aria-label*='code']",
        "h2:has-text('Enter Code')", "div:has-text('confirmation code')",
        "h2:has-text('confirm your email')",
    ]
    FEED_SELECTORS = [
        "article", "article a", "div[role='feed']", "section main article",
        "div[style*='feed']", "svg[aria-label='Home']",
    ]
    FOLLOW_BUTTON_SELECTORS = [
        "button:has-text('Follow')", "button._acan._acap._acas",
        "button[type='submit']:has-text('Follow')", "div[role='button']:has-text('Follow')",
        "button:has-text('Follow Back')", "span:has-text('Follow')",
    ]
    CONFIRM_FOLLOW_SELECTORS = [
        "button:has-text('Follow')", "button._acan._acap._acas",
        "div[role='dialog'] button:has-text('Follow')",
    ]
    CAPTCHA_SELECTORS = [
        "div.h-captcha", "iframe[src*='challenge']", "[data-sitekey]",
        "iframe[title*='challenge']", "div[class*='captcha']", "iframe[src*='captcha']",
        "div[data-testid='captcha']", "div.recaptcha", "iframe[src*='recaptcha']",
        "div[style*='captcha']", "div[class*='h-captcha']", "iframe[title*='captcha']",
        "div[aria-label*='captcha']",
    ]
    SCROLL_SELECTORS = [
        "div[style*='overflow']", "main", "section", "article",
        "div[role='feed']", "div[role='main']",
    ]

    def __init__(self, page, account, agent_id):
        self.page = page
        self.account = account
        self.agent_id = agent_id
        self.state = "INIT"
        self.max_retries = 4
        self.attempt_counts = {s: 0 for s in self.STATES}
        self.mobile_mode = False
        self.captcha_retries = 0
        self.max_captcha_retries = 3

    def run(self):
        while self.state not in ("DONE", "FAILED"):
            try:
                ChallengeHandler.handle_if_present(self.page, self.account, timeout=2)
            except Exception:
                pass
            handler = getattr(self, f"_state_{self.state.lower()}", None)
            if handler:
                try:
                    handler()
                except Exception as e:
                    LOG.warning("StateMachine %s: state %s error: %s", self.agent_id, self.state, e)
                    if self.attempt_counts[self.state] >= self.max_retries:
                        self.state = "FAILED"
                    else:
                        self.attempt_counts[self.state] += 1
                        SmartTiming.sleep_gaussian(2, 1, 0.5, 5)
            else:
                LOG.error("StateMachine %s: no handler for state %s", self.agent_id, self.state)
                self.state = "FAILED"
        return self.state == "DONE"

    def transition(self, new_state):
        old = self.state
        LOG.info("StateMachine %s: %s → %s", self.agent_id, old, new_state)
        self.state = new_state
        try:
            event_bus.publish(self.agent_id, "transition", {
                "from": old, "to": new_state, "message": f"{old} → {new_state}"
            })
        except Exception:
            pass

    def _detect_captcha(self):
        for sel in self.CAPTCHA_SELECTORS:
            try:
                if self.page.locator(sel).first.is_visible(timeout=500):
                    LOG.info("StateMachine %s: captcha detected via %s", self.agent_id, sel)
                    return True
            except Exception:
                continue
        return False

    def _handle_captcha_with_retry(self):
        if not self._detect_captcha():
            return True
        if self.captcha_retries >= self.max_captcha_retries:
            LOG.warning("StateMachine %s: captcha max retries reached", self.agent_id)
            return False
        # Try free audio captcha solver first
        try:
            if AudioCaptchaSolver.solve_on_page(self.page):
                LOG.info("StateMachine %s: audio captcha solved", self.agent_id)
                self.captcha_retries = 0
                return True
        except Exception as e:
            LOG.debug("StateMachine %s: audio captcha failed: %s", self.agent_id, e)
        LOG.info("StateMachine %s: captcha detected, cycling proxy and retrying", self.agent_id)
        self.captcha_retries += 1
        # Signal proxy chain to rotate
        if hasattr(proxy_chain_ultimate, 'multi_warp'):
            _ = proxy_chain_ultimate.multi_warp.next_proxy_args()
        if tor_ctrl and tor_ctrl.available:
            tor_ctrl.new_identity()
        # Reload page fresh
        self.page.goto(self.DESKTOP_URL if not self.mobile_mode else self.MOBILE_URL,
                       timeout=60000, wait_until="domcontentloaded")
        SmartTiming.sleep_gaussian(4, 2, 2, 8)
        return False

    def _fill_field_safe(self, selectors, value):
        for sel in selectors:
            try:
                el = self.page.locator(sel).first
                if el.is_visible(timeout=2000):
                    el.click()
                    SmartTiming.sleep_gaussian(0.2, 0.1, 0.05, 0.5)
                    el.fill("")
                    for char in str(value):
                        el.press(char)
                        SmartTiming.sleep_gaussian(0.03, 0.02, 0.005, 0.1)
                    return True
            except Exception:
                continue
        return False

    def _click_first_visible(self, selectors):
        for sel in selectors:
            try:
                el = self.page.locator(sel).first
                if el.is_visible(timeout=1000):
                    el.click()
                    return True
            except Exception:
                continue
        return False

    def _state_init(self):
        # Randomly choose desktop or mobile path
        self.mobile_mode = random.random() < 0.4
        url = self.MOBILE_URL if self.mobile_mode else self.DESKTOP_URL
        LOG.info("StateMachine %s: starting signup via %s path: %s",
                 self.agent_id, "mobile" if self.mobile_mode else "desktop", url)
        self.page.goto(url, timeout=60000, wait_until="domcontentloaded")
        SmartTiming.sleep_gaussian(3.5, 1.5, 1.5, 7)
        ChallengeHandler.handle_if_present(self.page, self.account)
        self.transition("CHOOSE_PATH")

    def _state_choose_path(self):
        # Detect if we're on a path that needs path selection (email vs phone signup)
        try:
            email_btn = self.page.locator("button:has-text('Sign up with email'), button:has-text('Email')").first
            if email_btn.is_visible(timeout=1500):
                email_btn.click()
                SmartTiming.sleep_gaussian(2, 1, 1, 4)
        except Exception:
            pass
        self.transition("FORM_LOAD")

    def _state_form_load(self):
        # Detect if form is loaded — try all email selectors
        for sel in self.EMAIL_SELECTORS:
            try:
                if self.page.locator(sel).first.is_visible(timeout=3000):
                    self.transition("FILL_FORM")
                    return
            except Exception:
                continue
        # Not found — try alternate URLs
        alts = [self.DESKTOP_URL, self.MOBILE_URL, "https://www.instagram.com/",
                "https://m.instagram.com/"]
        self.page.goto(random.choice(alts), timeout=30000, wait_until="domcontentloaded")
        SmartTiming.sleep_gaussian(3, 1.5, 1.5, 6)
        self.transition("FILL_FORM")

    def _state_captcha_check(self):
        if not self._handle_captcha_with_retry():
            self.transition("FAILED")
            return
        self.transition("BIRTHDAY")

    def _state_fill_form(self):
        account = self.account
        email = account.email
        p = account.persona
        pw = account.password

        # CAPTCHA detection + auto-retry
        if self._detect_captcha():
            if not self._handle_captcha_with_retry():
                self.transition("FAILED")
                return
            # Re-fill after captcha rotation
            self.transition("FORM_LOAD")
            return

        email_filled = self._fill_field_safe(self.EMAIL_SELECTORS, email)
        if not email_filled:
            LOG.warning("StateMachine %s: email field not found", self.agent_id)
            # Try mobile page
            if not self.mobile_mode:
                self.mobile_mode = True
                self.page.goto(self.MOBILE_URL, timeout=60000, wait_until="domcontentloaded")
                SmartTiming.sleep_gaussian(3, 1, 1.5, 6)
                self.transition("FORM_LOAD")
                return
        SmartTiming.sleep_gaussian(0.6, 0.3, 0.2, 1.5)

        display_name = p.full_name if p else f"{random.choice(FIRST_NAMES_MALE)} {random.choice(LAST_NAMES)}"
        self._fill_field_safe(self.NAME_SELECTORS, display_name)
        SmartTiming.sleep_gaussian(0.5, 0.2, 0.2, 1.2)

        ig_username = p.username if p else f"{random.choice(FIRST_NAMES_MALE).lower()}_{random.choice(LAST_NAMES).lower()}_{random.randint(10,999)}"
        self._fill_field_safe(self.USERNAME_SELECTORS, ig_username)
        SmartTiming.sleep_gaussian(0.5, 0.2, 0.2, 1.2)

        self._fill_field_safe(self.PASSWORD_SELECTORS, pw)
        SmartTiming.sleep_gaussian(0.7, 0.3, 0.3, 1.5)

        self._click_first_visible(self.SUBMIT_SELECTORS)
        SmartTiming.sleep_gaussian(3, 1.5, 1, 6)

        _save_credential("instagram", ig_username, pw)

        # Check if we got a captcha response
        if self._detect_captcha():
            LOG.info("StateMachine %s: captcha after submit, retrying", self.agent_id)
            self.transition("CAPTCHA_CHECK")
            return

        self.transition("BIRTHDAY")

    def _state_birthday(self):
        try:
            month_el = None
            for sel in self.MONTH_SELECTORS:
                try:
                    me = self.page.locator(sel).first
                    if me.is_visible(timeout=1000):
                        month_el = me
                        break
                except Exception:
                    continue
            if month_el:
                month_el.select_option(str(random.randint(1, 12)))
                SmartTiming.sleep_gaussian(0.3, 0.15, 0.1, 0.7)

                day_el = None
                for sel in self.DAY_SELECTORS:
                    try:
                        de = self.page.locator(sel).first
                        if de.is_visible(timeout=1000):
                            day_el = de
                            break
                    except Exception:
                        continue
                if day_el:
                    day_el.select_option(str(random.randint(1, 28)))
                    SmartTiming.sleep_gaussian(0.3, 0.15, 0.1, 0.7)

                year_el = None
                for sel in self.YEAR_SELECTORS:
                    try:
                        ye = self.page.locator(sel).first
                        if ye.is_visible(timeout=1000):
                            year_el = ye
                            break
                    except Exception:
                        continue
                if year_el:
                    year_el.select_option(str(random.randint(1985, 2005)))
                    SmartTiming.sleep_gaussian(0.3, 0.15, 0.1, 0.7)

                self._click_first_visible(self.SUBMIT_SELECTORS)
                SmartTiming.sleep_gaussian(3, 1.5, 1, 6)
            else:
                # Birthday might already be done, or it was a text input form
                LOG.info("StateMachine %s: no birthday selector found, continuing", self.agent_id)
        except Exception as e:
            LOG.info("StateMachine %s: birthday state handled: %s", self.agent_id, e)

        # Detect if phone screen is present
        phone_detected = False
        for sel in self.PHONE_HEADING_SELECTORS:
            try:
                if self.page.locator(sel).first.is_visible(timeout=1500):
                    phone_detected = True
                    break
            except Exception:
                continue
        self.transition("PHONE_SCREEN" if phone_detected else "EMAIL_VERIFY")

    def _state_phone_screen(self):
        phone_detected = False
        for sel in self.PHONE_HEADING_SELECTORS:
            try:
                if self.page.locator(sel).first.is_visible(timeout=1500):
                    phone_detected = True
                    break
            except Exception:
                continue
        if phone_detected:
            LOG.info("StateMachine %s: phone screen detected", self.agent_id)
            # Try Google Voice first if configured
            gv = GoogleVoiceSMS()
            gv_number = None
            if gv.is_configured():
                gv_number = gv.get_number()
            if gv_number:
                self._fill_field_safe(self.PHONE_INPUT_SELECTORS, gv_number.lstrip("+"))
                SmartTiming.sleep_gaussian(0.7, 0.3, 0.3, 1.5)
                self._click_first_visible(self.SUBMIT_SELECTORS + ["button:has-text('Send code')"])
                sms_code = gv.wait_for_code(gv_number, timeout=180)
                if sms_code:
                    self._fill_field_safe(self.CODE_INPUT_SELECTORS, sms_code)
                    SmartTiming.sleep_gaussian(0.7, 0.3, 0.3, 1.5)
                    self._click_first_visible(self.SUBMIT_SELECTORS + ["button:has-text('Verify')"])
                    SmartTiming.sleep_gaussian(3, 1.5, 1, 6)
            else:
                # Fall back to free SMS websites (20 providers)
                sms = FreeSMSReceiver()
                number = sms.get_number()
                if number:
                    self._fill_field_safe(self.PHONE_INPUT_SELECTORS, number.lstrip("+"))
                    SmartTiming.sleep_gaussian(0.7, 0.3, 0.3, 1.5)
                    self._click_first_visible(self.SUBMIT_SELECTORS + ["button:has-text('Send code')"])
                    sms_code = sms.wait_for_code(timeout=150)
                    if sms_code:
                        self._fill_field_safe(self.CODE_INPUT_SELECTORS, sms_code)
                        SmartTiming.sleep_gaussian(0.7, 0.3, 0.3, 1.5)
                        self._click_first_visible(self.SUBMIT_SELECTORS + ["button:has-text('Verify')"])
                        SmartTiming.sleep_gaussian(3, 1.5, 1, 6)
                else:
                    # Try to skip phone
                    EmailOnlyPathFinder.try_skip_phone(self.page)
        self.transition("EMAIL_VERIFY")

    def _state_email_verify(self):
        needs_code = False
        for sel in self.EMAIL_CONFIRM_SELECTORS:
            try:
                if self.page.locator(sel).first.is_visible(timeout=1000):
                    needs_code = True
                    break
            except Exception:
                continue
        if needs_code:
            LOG.info("StateMachine %s: email verification screen", self.agent_id)
            for _ in range(90):
                code = _get_verification_code(self.agent_id)
                if code:
                    self._fill_field_safe(self.CODE_INPUT_SELECTORS, code)
                    SmartTiming.sleep_gaussian(1, 0.5, 0.5, 2)
                    self._click_first_visible(self.SUBMIT_SELECTORS)
                    SmartTiming.sleep_gaussian(3, 1.5, 1, 6)
                    break
                SmartTiming.sleep_gaussian(2, 0.5, 1, 4)
        self.transition("ONBOARDING")

    def _state_onboarding(self):
        dismissed = self.account._dismiss_interstitials(self.page, max_screens=15)
        LOG.info("StateMachine %s: dismissed %d onboarding screens", self.agent_id, dismissed)
        self.transition("WARMUP_PROFILE")

    def _state_warmup_profile(self):
        LOG.info("StateMachine %s: running profile warmup", self.agent_id)
        warmup = WarmupEngine(self.page, self.account)
        warmup.set_profile_photo()
        warmup.set_bio()
        self.transition("WARMUP_ENGAGE")

    def _state_warmup_engage(self):
        LOG.info("StateMachine %s: running engagement warmup", self.agent_id)
        warmup = WarmupEngine(self.page, self.account)
        likes = warmup.like_explore_posts()
        follows = warmup.follow_suggested()
        LOG.info("StateMachine %s: warmup likes=%d follows=%d", self.agent_id, likes, follows)
        self.transition("WARMUP_CONTENT")

    def _state_warmup_content(self):
        LOG.info("StateMachine %s: running content warmup", self.agent_id)
        warmup = WarmupEngine(self.page, self.account)
        warmup.browse_explore()
        warmup.simulate_session()
        LOG.info("StateMachine %s: content warmup complete", self.agent_id)
        self.transition("FEED")

    def _state_feed(self):
        SmartTiming.sleep_gaussian(3, 1.5, 1.5, 6)
        feed_visible = False
        for sel in self.FEED_SELECTORS:
            try:
                if self.page.locator(sel).first.is_visible(timeout=2000):
                    feed_visible = True
                    break
            except Exception:
                continue
        if not feed_visible:
            try:
                self.page.goto("https://www.instagram.com/", timeout=30000, wait_until="domcontentloaded")
                SmartTiming.sleep_gaussian(4, 2, 2, 7)
            except Exception:
                pass
        chain = ActionChain(self.page, self.agent_id)
        chain.execute(min_actions=1, max_actions=3)
        self.transition("NAVIGATE_PROFILE")

    def _state_navigate_profile(self):
        target = self.account.target_username
        url = f"https://www.instagram.com/{target}/"
        try:
            self.page.goto(url, timeout=60000, wait_until="domcontentloaded")
            SmartTiming.sleep_gaussian(4.5, 2, 2, 8)
        except Exception:
            pass
        self.transition("FOLLOW")

    def _state_follow(self):
        result = self.account._do_follow(self.page)
        if result:
            LOG.info("StateMachine %s: follow confirmed", self.agent_id)
            self.transition("DONE")
        else:
            LOG.warning("StateMachine %s: follow failed", self.agent_id)
            self.transition("FAILED")


# Alias for backward compatibility
InstagramStateMachine = InstagramStateMachineUltimate


class ResourceManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._active = 0
        self._max_workers = Config.MAX_WORKERS
        self._last_check = 0

    def can_launch(self):
        with self._lock:
            if self._active >= self._max_workers:
                return False
            now = time.time()
            if now - self._last_check > 10:
                self._last_check = now
                try:
                    import psutil
                    mem = psutil.virtual_memory()
                    if mem.percent > 85:
                        self._max_workers = max(1, self._max_workers - 1)
                    elif mem.percent < 50 and self._max_workers < Config.MAX_WORKERS:
                        self._max_workers = min(Config.MAX_WORKERS, self._max_workers + 1)
                except ImportError:
                    pass
            self._active += 1
            return True

    def release(self):
        with self._lock:
            self._active = max(0, self._active - 1)

    @property
    def active(self):
        with self._lock:
            return self._active

    @property
    def max_workers(self):
        return self._max_workers


resource_manager = ResourceManager()


class AccountWarmingScheduler:
    PHASES = [
        {"min": 0, "max": 0, "name": "Phase 0 - Brand New",
         "actions_per_session": 2, "max_follows": 0, "max_likes": 2,
         "session_duration_min": 60, "session_duration_max": 180},
        {"min": 1, "max": 2, "name": "Phase 1 - Warming",
         "actions_per_session": 4, "max_follows": 1, "max_likes": 5,
         "session_duration_min": 180, "session_duration_max": 300},
        {"min": 3, "max": 5, "name": "Phase 2 - Established",
         "actions_per_session": 6, "max_follows": 3, "max_likes": 10,
         "session_duration_min": 300, "session_duration_max": 600},
        {"min": 6, "max": 999, "name": "Phase 3 - Mature",
         "actions_per_session": 10, "max_follows": 5, "max_likes": 20,
         "session_duration_min": 600, "session_duration_max": 1200},
    ]

    @classmethod
    def get_phase(cls, profile):
        usage = (profile or {}).get("usage_count", 0)
        for phase in cls.PHASES:
            if phase["min"] <= usage <= phase["max"]:
                return phase
        return cls.PHASES[-1]

    @classmethod
    def should_perform_action(cls, profile, action_type):
        phase = cls.get_phase(profile)
        action_map = {
            "follow": "max_follows",
            "like": "max_likes",
            "total": "actions_per_session",
        }
        key = action_map.get(action_type, "actions_per_session")
        limit = phase.get(key, 10)
        current = profile.get("total_actions", 0) if profile else 0
        return current < limit

    @classmethod
    def session_duration(cls, profile):
        phase = cls.get_phase(profile)
        return random.randint(phase["session_duration_min"], phase["session_duration_max"])


class SnakePit:
    def __init__(self, db_path=None):
        self.agents = {}
        self.venom = VenomGenerator(db_path)
        self.lock = threading.Lock()

    def spawn(self, platform, target_username, count, priority="medium"):
        spawned = []
        for i in range(count):
            agent_id = f"snake-{platform}-{target_username}-{int(datetime.utcnow().timestamp())}-{i}"
            email_info, persona = self.venom.generate_with_persona(platform, target_username)
            proxy_entry = proxy_pool.get()
            profile = BrowserProfile(platform, agent_id)
            agent = SnakeAccount(
                agent_id, platform, target_username,
                email_info, persona=persona, proxy=proxy_entry,
                priority=priority, profile=profile,
            )
            with self.lock:
                self.agents[agent_id] = agent
            spawned.append(agent)
        LOG.info(
            "SnakePit spawned %d snakes for %s/%s (priority=%s)",
            count, platform, target_username, priority,
        )
        return spawned


class ProxyConnector:
    WELL_KNOWN = [
        {"name": "WARP", "proto": "socks5", "host": "127.0.0.1", "port": 40000,
         "check": lambda: os.path.exists("/usr/bin/warp-svc") or os.path.exists("C:/Program Files/Cloudflare/CFNetwork/cfnetwork.dll")},
        {"name": "Tor", "proto": "socks5", "host": "127.0.0.1", "port": 9050,
         "check": lambda: True},
        {"name": "Privoxy+Tor", "proto": "http", "host": "127.0.0.1", "port": 8118,
         "check": lambda: True},
        {"name": "Psiphon", "proto": "socks5", "host": "127.0.0.1", "port": 1080,
         "check": lambda: os.path.exists(os.path.expanduser("~/Psiphon"))},
    ]

    def __init__(self):
        self._available = []

    def scan(self):
        self._available = []
        for svc in self.WELL_KNOWN:
            try:
                if svc["check"]() if callable(svc["check"]) else False:
                    proxy_str = f'{svc["proto"]}://{svc["host"]}:{svc["port"]}'
                    self._available.append({"name": svc["name"], "proxy": proxy_str})
            except Exception:
                continue
        return self._available

    def get(self):
        if not self._available:
            self.scan()
        if not self._available:
            return None
        chosen = random.choice(self._available)
        LOG.info("ProxyConnector: using %s (%s)", chosen["name"], chosen["proxy"])
        return chosen["proxy"]

    def try_connect(self, proxy_str):
        try:
            test_urls = ["https://httpbin.org/ip", "https://api.ipify.org?format=json"]
            for url in test_urls:
                try:
                    r = requests.get(url, proxies={"http": proxy_str, "https": proxy_str}, timeout=10)
                    if r.status_code == 200:
                        LOG.info("ProxyConnector: verified %s", proxy_str)
                        return True
                except Exception:
                    continue
            return False
        except Exception:
            return False


class AccountPool:
    def __init__(self, db_path=None):
        if db_path is None:
            db_path = Config.DB_PATH
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS account_pool (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    platform TEXT NOT NULL,
                    username TEXT NOT NULL,
                    password TEXT NOT NULL,
                    email TEXT,
                    profile_id TEXT UNIQUE,
                    cookies TEXT,
                    fingerprint TEXT,
                    created_at TEXT NOT NULL,
                    last_used_at TEXT,
                    follow_count INTEGER DEFAULT 0,
                    max_follows INTEGER DEFAULT 50,
                    status TEXT DEFAULT 'fresh',
                    UNIQUE(platform, username)
                )
            """)
            conn.commit()

    def add(self, platform, username, password, email=None, profile_id=None, cookies=None, fingerprint=None):
        with sqlite3.connect(self.db_path) as conn:
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO account_pool "
                    "(platform, username, password, email, profile_id, cookies, fingerprint, created_at, status) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (platform, username, password, email, profile_id,
                     json.dumps(cookies) if cookies else None,
                     json.dumps(fingerprint) if fingerprint else None,
                     datetime.utcnow().isoformat(),
                     "fresh"),
                )
                conn.commit()
                LOG.info("AccountPool: added %s/%s", platform, username)
            except Exception as e:
                LOG.warning("AccountPool: add failed: %s", e)

    def get_available(self, platform, target_username=None):
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                "SELECT * FROM account_pool WHERE platform=? AND status IN ('active','fresh') "
                "AND follow_count < max_follows "
                "ORDER BY CASE status WHEN 'fresh' THEN 0 ELSE 1 END, "
                "follow_count ASC, last_used_at ASC LIMIT 1",
                (platform,),
            )
            row = cur.fetchone()
            if row:
                return self._row_to_dict(row)
            return None

    def get_by_id(self, account_id):
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute("SELECT * FROM account_pool WHERE id=?", (account_id,))
            row = cur.fetchone()
            return self._row_to_dict(row) if row else None

    def mark_used(self, account_id):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "UPDATE account_pool SET follow_count = follow_count + 1, last_used_at=?, status=? WHERE id=?",
                (datetime.utcnow().isoformat(), "active", account_id),
            )
            conn.commit()

    def mark_banned(self, account_id):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "UPDATE account_pool SET status='banned' WHERE id=?", (account_id,),
            )
            conn.commit()

    def update_cookies(self, account_id, cookies):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "UPDATE account_pool SET cookies=? WHERE id=?",
                (json.dumps(cookies) if cookies else None, account_id),
            )
            conn.commit()

    def stats(self):
        with sqlite3.connect(self.db_path) as conn:
            total = conn.execute("SELECT COUNT(*) FROM account_pool").fetchone()[0]
            fresh = conn.execute("SELECT COUNT(*) FROM account_pool WHERE status='fresh'").fetchone()[0]
            active = conn.execute("SELECT COUNT(*) FROM account_pool WHERE status='active'").fetchone()[0]
            banned = conn.execute("SELECT COUNT(*) FROM account_pool WHERE status='banned'").fetchone()[0]
            return {"total": total, "fresh": fresh, "active": active, "banned": banned}

    def get_all(self):
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute("SELECT * FROM account_pool ORDER BY created_at DESC")
            rows = cur.fetchall()
            return [self._row_to_dict(r) for r in rows]

    @staticmethod
    def _row_to_dict(row):
        if not row:
            return None
        return {
            "id": row[0], "platform": row[1], "username": row[2],
            "password": row[3], "email": row[4], "profile_id": row[5],
            "cookies": json.loads(row[6]) if row[6] else None,
            "fingerprint": json.loads(row[7]) if row[7] else None,
            "created_at": row[8], "last_used_at": row[9],
            "follow_count": row[10] or 0, "max_follows": row[11] or 50,
            "status": row[12] or "fresh",
        }


class BulkFollower:
    MAX_FOLLOWS_PER_SESSION = 30

    def __init__(self, agent_id, platform, target_usernames, account_entry, proxy=None):
        self.agent_id = agent_id
        self.platform = platform
        self.target_usernames = target_usernames if isinstance(target_usernames, list) else [target_usernames]
        self.account = account_entry
        self.proxy = proxy
        self.results = []

    def execute(self):
        LOG.info("BulkFollower %s: following %d targets with account %s/%s",
                 self.agent_id, len(self.target_usernames), self.platform, self.account["username"])

        has_pool = browser_pool.started
        if has_pool:
            browser = browser_pool.acquire(timeout=600)
        else:
            from playwright.sync_api import sync_playwright
            _pw = sync_playwright().start()
            browser = _pw.chromium.launch(headless=True, args=[
                "--no-sandbox", "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage", "--disable-gpu",
            ])

        try:
            cookie_context = None
            page = None
            batch = self.target_usernames[:self.MAX_FOLLOWS_PER_SESSION]

            for target in batch:
                try:
                    if not cookie_context:
                        cookie_context = browser.new_context(
                            user_agent=SnakeAccount._random_ua(),
                            viewport={"width": random.choice([1280, 1366, 1440, 1920])[0] if isinstance(random.choice([1280, 1366, 1440, 1920]), int) else 1280,
                                      "height": random.choice([720, 768, 900, 1080])},
                        )
                        page = cookie_context.new_page()
                        if self.account["cookies"]:
                            cookie_context.add_cookies(self.account["cookies"])

                    url = PLATFORM_CONFIGS[self.platform]["follow_url"].format(target)
                    page.goto(url, timeout=30000, wait_until="domcontentloaded")
                    time.sleep(random.uniform(2, 4))

                    follow_agent = SnakeAccount(
                        f"{self.agent_id}-{target}", self.platform, target,
                        {}, persona=None, proxy=self.proxy, priority="medium",
                    )
                    result = follow_agent._do_follow(page)
                    
                    self.results.append({"target": target, "success": result})
                    LOG.info("BulkFollower %s: %s -> %s", self.agent_id, target, "followed" if result else "failed")

                    if result:
                        self.account["follow_count"] = self.account.get("follow_count", 0) + 1

                    time.sleep(random.uniform(30, 90))

                except Exception as e:
                    LOG.warning("BulkFollower %s: target %s failed: %s", self.agent_id, target, e)
                    self.results.append({"target": target, "success": False, "error": str(e)})

            if cookie_context:
                try:
                    updated_cookies = cookie_context.cookies()
                    if updated_cookies:
                        self.account["cookies"] = updated_cookies
                except Exception:
                    pass

        finally:
            if has_pool:
                try:
                    browser_pool.release(browser)
                except Exception:
                    pass

        successes = sum(1 for r in self.results if r["success"])
        LOG.info("BulkFollower %s: %d/%d followed", self.agent_id, successes, len(self.results))
        return {"results": self.results, "total": len(self.results), "successes": successes, "account": self.account}


class AccountPoolManager:
    def __init__(self):
        self.pool = AccountPool()
        self.venom = VenomGenerator()

    def farm_accounts(self, platform, count):
        LOG.info("AccountPoolManager: farming %d %s accounts", count, platform)
        results = []
        for i in range(count):
            try:
                result = self._farm_single(platform)
                if result:
                    results.append(result)
            except Exception as e:
                LOG.error("AccountPoolManager: farm attempt %d failed: %s", i, e)
        return results

    def _farm_single(self, platform):
        agent_id = f"farmer-{platform}-{int(datetime.utcnow().timestamp())}-{random.randint(100,999)}"
        email_info, persona = self.venom.generate_with_persona(platform, "placeholder")
        proxy_entry = proxy_pool.get()
        profile = BrowserProfile(platform, agent_id)
        account = SnakeAccount(
            agent_id, platform, "placeholder",
            email_info, persona=persona, proxy=proxy_entry,
            priority="low", profile=profile,
        )
        result = account.slither()
        if result.get("status") in ("followed", "account_created"):
            cookies = account.cookies_from_signup or self._load_cookies_from_disk(platform, persona.username)
            self.pool.add(
                platform=platform,
                username=persona.username,
                password=account.password,
                email=email_info.get("email") if email_info else None,
                profile_id=agent_id,
                cookies=cookies,
                fingerprint=profile.fingerprint,
            )
            LOG.info("AccountPoolManager: farmed %s account: %s", platform, persona.username)
            return {"username": persona.username, "profile_id": agent_id}
        LOG.warning("AccountPoolManager: farm failed: %s", result.get("error", "unknown"))
        return None

    def _load_cookies_from_disk(self, platform, username):
        try:
            jar = DiskCookieJar()
            cookies = jar.load(platform, "placeholder")
            if cookies:
                LOG.info("AccountPoolManager: loaded %d cookies for %s/%s", len(cookies), platform, username)
                return {c["name"]: c["value"] for c in cookies}
            cookies2 = jar.load(platform, username)
            if cookies2:
                return {c["name"]: c["value"] for c in cookies2}
        except Exception as e:
            LOG.warning("AccountPoolManager: cookie load error: %s", e)
        return None

    def execute_bulk_follow(self, platform, target_usernames, max_accounts=5):
        LOG.info("AccountPoolManager: bulk following %d targets on %s", len(target_usernames), platform)
        if not isinstance(target_usernames, list):
            target_usernames = [target_usernames]

        batches = [target_usernames[i:i+3] for i in range(0, len(target_usernames), 3)]
        all_results = []

        for batch_idx, batch in enumerate(batches):
            account_entry = self.pool.get_available(platform)
            if not account_entry:
                LOG.info("AccountPoolManager: no available accounts, farming one...")
                farmed = self.farm_accounts(platform, 1)
                if not farmed:
                    LOG.warning("AccountPoolManager: cannot farm account, skipped batch %d", batch_idx)
                    continue
                account_entry = self.pool.get_available(platform)
                if not account_entry:
                    continue

            proxy_entry = proxy_pool.get()
            follower = BulkFollower(
                f"bulk-{platform}-{batch_idx}",
                platform, batch, account_entry, proxy=proxy_entry,
            )
            result = follower.execute()
            all_results.append(result)

            if result.get("account"):
                self.pool.update_cookies(
                    account_entry["id"],
                    result["account"].get("cookies"),
                )
                self.pool.mark_used(account_entry["id"])

            time.sleep(random.uniform(10, 30))

        total_follows = sum(r.get("successes", 0) for r in all_results)
        LOG.info("AccountPoolManager: bulk follow complete: %d total follows", total_follows)
        return {"batches": len(batches), "total_follows": total_follows, "results": all_results}


account_pool_manager = AccountPoolManager()


class InstagramAPI:
    BASE = "https://www.instagram.com"
    API = "https://www.instagram.com/api/v1"
    _mobile_ua = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) "
                  "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 "
                  "Mobile/15E148 Safari/604.1")
    _web_ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
               "AppleWebKit/537.36 (KHTML, like Gecko) "
               "Chrome/124.0.0.0 Safari/537.36")

    def __init__(self, sessionid, csrftoken, ds_user_id, username=""):
        self.username = username
        self._rate_limiter = AdaptiveRateLimitHandler()
        self.current_endpoint = self._rate_limiter.ENDPOINTS[0]
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": self._mobile_ua,
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate, br",
            "Origin": "https://www.instagram.com",
            "Referer": "https://www.instagram.com/",
            "X-Instagram-AJAX": "1",
            "X-Requested-With": "XMLHttpRequest",
        })
        self._set_cookies(sessionid, csrftoken, ds_user_id)

    def _set_cookies(self, sessionid, csrftoken, ds_user_id):
        self.session.cookies.set("sessionid", sessionid, domain=".instagram.com", path="/")
        self.session.cookies.set("csrftoken", csrftoken, domain=".instagram.com", path="/")
        self.session.cookies.set("ds_user_id", ds_user_id, domain=".instagram.com", path="/")
        self.session.cookies.set("ig_did", self._generate_did(), domain=".instagram.com", path="/")
        self.session.cookies.set("mid", self._generate_mid(), domain=".instagram.com", path="/")
        self.session.headers["X-CSRFToken"] = csrftoken

    def _generate_did(self):
        import hashlib
        raw = f"{time.time()}{random.random()}"
        return hashlib.md5(raw.encode()).hexdigest()[:32]

    def _generate_mid(self):
        chars = string.ascii_lowercase + string.digits
        return "".join(random.choices(chars, k=28))

    def get_user_id(self, target_username, retries=2):
        for attempt in range(retries):
            try:
                url = f"{self.API}/users/web_profile_info/?username={target_username}"
                r = self.session.get(url, timeout=15)
                if r.status_code == 200:
                    data = r.json()
                    uid = data.get("data", {}).get("user", {}).get("id")
                    if uid:
                        return uid
                if r.status_code == 404:
                    return None
                time.sleep(2 ** attempt)
            except Exception as e:
                LOG.debug("InstagramAPI: get_user_id error: %s", e)
                time.sleep(2 ** attempt)
        return None

    def follow(self, target_username, user_id=None):
        if not user_id:
            user_id = self.get_user_id(target_username)
            if not user_id:
                LOG.warning("InstagramAPI: could not resolve %s", target_username)
                return False

        # Rotate endpoint every follow to distribute rate limits
        self.current_endpoint = self._rate_limiter.next_endpoint()
        ep_name = self.current_endpoint["name"]
        ep_base = self.current_endpoint["base"]

        # Rotate UA per endpoint
        self.session.headers["User-Agent"] = self._mobile_ua if ep_name == "mobile" else self._web_ua

        url = self._rate_limiter.get_follow_url(user_id, self.current_endpoint)

        for attempt in range(5):
            try:
                self._rate_limiter.wait_if_needed()
                r = self.session.post(url, data={}, timeout=15)
                delay = self._rate_limiter.handle_response(r.status_code, r.text)
                if delay > 0:
                    time.sleep(delay)
                    continue
                if r.status_code == 200:
                    LOG.info("InstagramAPI: followed %s via %s (uid=%s)", target_username, ep_name, user_id)
                    return True
                if r.status_code in (403, 429):
                    LOG.warning("InstagramAPI: rate limited on %s via %s: rotating endpoint", target_username, ep_name)
                    self.current_endpoint = self._rate_limiter.rotate_endpoint(ep_base)
                    url = self._rate_limiter.get_follow_url(user_id, self.current_endpoint)
                    time.sleep(30 + random.uniform(0, 15))
                    continue
                LOG.warning("InstagramAPI: follow %s via %s returned %d: %s",
                            target_username, ep_name, r.status_code, r.text[:200])
            except Exception as e:
                LOG.warning("InstagramAPI: follow %s error: %s", target_username, e)
                time.sleep(2 ** attempt)
        return False

    def bulk_follow(self, usernames, min_delay=30, max_delay=90):
        results = []
        for i, target in enumerate(usernames):
            try:
                success = self.follow(target)
                results.append({"target": target, "success": success})
                LOG.info("InstagramAPI: bulk[%d/%d] %s -> %s", i+1, len(usernames), target, success)
                if success:
                    delay = random.randint(min_delay, max_delay)
                    time.sleep(delay)
                else:
                    time.sleep(10)
            except Exception as e:
                LOG.warning("InstagramAPI: bulk[%d/%d] %s error: %s", i+1, len(usernames), target, e)
                results.append({"target": target, "success": False, "error": str(e)})
        successes = sum(1 for r in results if r.get("success"))
        LOG.info("InstagramAPI: bulk done: %d/%d", successes, len(results))
        return results

    def check_session(self):
        try:
            r = self.session.get(f"{self.API}/si/fetch_headers/?challenge_type=signup", timeout=10)
            return r.status_code == 200 and "sessionid" in self.session.cookies.get_dict()
        except Exception:
            return False

    def get_self_info(self):
        try:
            r = self.session.get(f"{self.BASE}/api/v1/accounts/current_user/?edit=true", timeout=10)
            if r.status_code == 200:
                return r.json().get("user", {})
        except Exception:
            pass
        return None

    @classmethod
    def from_cookies(cls, cookies_dict, username=""):
        sessionid = cookies_dict.get("sessionid", "")
        csrftoken = cookies_dict.get("csrftoken", "") or cookies_dict.get("csrf_token", "")
        ds_user_id = cookies_dict.get("ds_user_id", "") or cookies_dict.get("ig_ds_user_id", "") or ""
        if not sessionid or not csrftoken:
            return None
        return cls(sessionid, csrftoken, ds_user_id, username)


class CookieExtractor:
    @staticmethod
    def extract_from_context(context):
        try:
            cookies = context.cookies()
            result = {}
            for c in cookies:
                name = c.get("name", "")
                value = c.get("value", "")
                result[name] = value
            return result
        except Exception:
            return {}

    @staticmethod
    def extract_from_page(page):
        try:
            result = page.evaluate("""() => {
                const pairs = document.cookie.split(';').map(s => s.trim().split('='));
                const obj = {};
                pairs.forEach(p => { if(p[0]) obj[p[0]] = p[1] || ''; });
                return obj;
            }""")
            return result if result else {}
        except Exception:
            return {}

    @staticmethod
    def to_api_client(cookies_dict, username=""):
        return InstagramAPI.from_cookies(cookies_dict, username)


class LoginFlow:
    def __init__(self, platform, username, password, proxy=None):
        self.platform = platform
        self.username = username
        self.password = password
        self.proxy = proxy

    def execute(self):
        has_pool = browser_pool.started
        browser = None
        _pw = None
        context = None
        try:
            if has_pool:
                browser = browser_pool.acquire(timeout=300)
            else:
                from playwright.sync_api import sync_playwright
                _pw = sync_playwright().start()
                browser = _pw.chromium.launch(headless=True, args=[
                    "--no-sandbox", "--disable-blink-features=AutomationControlled",
                ])

            profile = BrowserProfile(self.platform, f"login-{self.username}")
            fp = profile.fingerprint
            fp_factory = FingerprintFactory(fp["seed"] if fp else None)

            context_kwargs = {
                "user_agent": fp["user_agent"] if fp else SnakeAccount._random_ua(),
                "viewport": fp.get("viewport", {"width": 1280, "height": 720}),
                "locale": "en-US",
                "timezone_id": fp.get("timezone", "America/New_York") if fp else "America/New_York",
                "device_scale_factor": fp.get("pixel_ratio", 1) if fp else 1,
            }
            if self.proxy:
                proxy_str = self.proxy.get("http", self.proxy["raw"])
                if proxy_str:
                    context_kwargs["proxy"] = {"server": f"http://{proxy_str}"}

            context = browser.new_context(**context_kwargs)
            page = context.new_page()
            stealth = fp_factory.make_stealth_script(fp) if fp else STEALTH_SCRIPT
            page.add_init_script(stealth)

            page.goto("https://www.instagram.com/accounts/login/", timeout=60000, wait_until="domcontentloaded")
            time.sleep(random.uniform(3, 5))

            username_sel = "input[name='username'], input[aria-label*='username']"
            try:
                inp = page.locator(username_sel).first
                if inp.is_visible(timeout=5000):
                    inp.fill(self.username)
                    time.sleep(random.uniform(0.5, 1.5))
            except Exception:
                pass

            password_sel = "input[name='password'], input[aria-label*='password']"
            try:
                inp = page.locator(password_sel).first
                if inp.is_visible(timeout=3000):
                    inp.fill(self.password)
                    time.sleep(random.uniform(0.5, 1.5))
            except Exception:
                pass

            page.locator("button[type='submit']").first.click()
            time.sleep(random.uniform(5, 8))

            error_sel = "p#slfErrorAlert, div[role='alert'], span:has-text('Sorry')"
            try:
                if page.locator(error_sel).first.is_visible(timeout=2000):
                    LOG.warning("LoginFlow: login failed for %s", self.username)
                    context.close()
                    return None
            except Exception:
                pass

            cookies = CookieExtractor.extract_from_context(context)
            context.close()
            LOG.info("LoginFlow: login successful for %s", self.username)
            return cookies

        except Exception as e:
            LOG.warning("LoginFlow: error for %s: %s", self.username, e)
            return None
        finally:
            if context:
                try:
                    context.close()
                except Exception:
                    pass
            if has_pool and browser:
                try:
                    browser_pool.release(browser)
                except Exception:
                    pass


class APIBulkFollower:
    def __init__(self, pool=None):
        self.pool = pool or AccountPool()
        self._age_manager = None
        self._rotation = None
        self._pattern_randomizer = None
        self.farmer = AccountPoolManager()

    @property
    def age_manager(self):
        if self._age_manager is None:
            self._age_manager = AccountAgeManager(self.pool)
        return self._age_manager

    @property
    def rotation(self):
        if self._rotation is None:
            self._rotation = AccountRotationScheduler()
        return self._rotation

    @property
    def pattern_randomizer(self):
        if self._pattern_randomizer is None:
            self._pattern_randomizer = FollowPatternRandomizer()
        return self._pattern_randomizer

    def follow_all(self, platform, target_usernames, min_delay=30, max_delay=90):
        LOG.info("APIBulkFollower: %d targets via API", len(target_usernames))
        if not isinstance(target_usernames, list):
            target_usernames = [target_usernames]

        results = []
        remaining = list(target_usernames)
        session = None
        total_in_session = len(target_usernames)
        follow_number = 0

        while remaining:
            # Use RotationScheduler for smart account selection
            account_entry = self.rotation.best_account(platform)
            if not account_entry:
                LOG.warning("APIBulkFollower: no accounts available (rotation)")
                break

            # Age-based follow limit per account
            age_hours = self.age_manager.get_age_hours(account_entry)
            max_for_account = self.age_manager.get_follow_limit(account_entry)
            daily_count = self.rotation.get_daily_count(account_entry.get("id", ""))
            if daily_count >= max_for_account:
                LOG.info("APIBulkFollower: %s at daily limit %d/%d, rotating",
                         account_entry.get("username", "?"), daily_count, max_for_account)
                continue

            # Time-of-day awareness
            if not self.pattern_randomizer.should_follow_now(account_entry):
                time.sleep(60)
                continue

            api = self._get_api(account_entry)
            if not api or not api.check_session():
                LOG.info("APIBulkFollower: session dead, re-logging %s/%s",
                         platform, account_entry["username"])
                cookies = self._relogin(account_entry)
                if not cookies:
                    self.pool.mark_banned(account_entry["id"])
                    continue
                self.pool.update_cookies(account_entry["id"], cookies)
                api = InstagramAPI.from_cookies(cookies, account_entry["username"])
                if not api:
                    continue

            # Use randomized batch sizing based on account age
            batch_size = self.age_manager.get_batch_size(account_entry)
            batch_sizes = self.pattern_randomizer.batch_pacing(len(remaining), age_hours)
            batch = remaining[:min(batch_sizes[0] if batch_sizes else batch_size, len(remaining))]
            remaining = remaining[len(batch):]

            for i, target in enumerate(batch):
                follow_number += 1
                try:
                    uid = api.get_user_id(target)
                    if not uid:
                        LOG.warning("APIBulkFollower: user %s not found", target)
                        results.append({"target": target, "success": False, "error": "not_found"})
                        continue

                    # Safe rate check
                    if not self.pattern_randomizer.follow_rate_safe(account_entry.get("id", "")):
                        LOG.warning("APIBulkFollower: rate check failed for %s, pausing",
                                     account_entry.get("username", "?"))
                        time.sleep(120)
                        break

                    success = api.follow(target, user_id=uid)
                    results.append({"target": target, "success": success})
                    if success:
                        self.rotation.record_follow(account_entry.get("id", ""))
                        self.pattern_randomizer.record_follow(account_entry.get("id", ""))
                        self.pool.mark_used(account_entry["id"])
                        # Progressive delay based on follow number in session
                        delay = self.pattern_randomizer.inter_follow_delay(follow_number, total_in_session)
                        SmartTiming.sleep_gaussian(delay, delay * 0.3, 10, 180)
                    else:
                        time.sleep(10)
                except Exception as e:
                    LOG.warning("APIBulkFollower: %s error: %s", target, e)
                    results.append({"target": target, "success": False, "error": str(e)})

            self.pool.update_cookies(account_entry["id"], api.session.cookies.get_dict())

            # Inter-account delay varies by age
            SmartTiming.sleep_gaussian(30, 10, 15, 120)

        successes = sum(1 for r in results if r.get("success"))
        LOG.info("APIBulkFollower: complete: %d/%d across %d accounts",
                 successes, len(target_usernames), len(results))
        return {"total": len(target_usernames), "successes": successes, "results": results}

    def _get_api(self, account_entry):
        if account_entry.get("cookies"):
            api = InstagramAPI.from_cookies(account_entry["cookies"], account_entry["username"])
            if api:
                return api
        return None

    def _relogin(self, account_entry):
        password = account_entry.get("password", "")
        if not password:
            return None
        proxy_entry = proxy_pool.get()
        flow = LoginFlow(
            account_entry["platform"],
            account_entry["username"],
            password,
            proxy=proxy_entry,
        )
        return flow.execute()


class APIFarmAndFollow:
    def __init__(self):
        self.farmer = AccountPoolManager()
        self.api_follower = APIBulkFollower()

    def run(self, platform, target_usernames, farm_count=3):
        LOG.info("APIFarmAndFollow: farming %d accounts, then following %d targets",
                 farm_count, len(target_usernames))
        farmed = self.farmer.farm_accounts(platform, farm_count)
        LOG.info("APIFarmAndFollow: farmed %d accounts", len(farmed))
        if not farmed:
            LOG.warning("APIFarmAndFollow: no accounts farmed, trying follow anyway")
        result = self.api_follower.follow_all(platform, target_usernames)
        LOG.info("APIFarmAndFollow: done: %d/%d", result.get("successes", 0), result.get("total", 0))
        return {"farmed": len(farmed), **result}


api_farm_and_follow = APIFarmAndFollow()


class Nest:
    def __init__(self):
        self.farmer = AccountPoolManager()
        self.follower = APIBulkFollower()
        self._production_thread = None
        self._production_active = False
        self._production_lock = threading.Lock()
        self.production_stats = {
            "is_running": False,
            "platform": "",
            "accounts_created": 0,
            "accounts_failed": 0,
            "started_at": None,
        }

    def start_production(self, platform, accounts_per_hour=3, max_accounts=None):
        with self._production_lock:
            if self._production_active:
                return {"error": "Production already running", "status": self.production_stats}
            self._production_active = True
            self.production_stats = {
                "is_running": True,
                "platform": platform,
                "accounts_per_hour": accounts_per_hour,
                "max_accounts": max_accounts,
                "accounts_created": 0,
                "accounts_failed": 0,
                "started_at": datetime.utcnow().isoformat(),
            }
            self._production_thread = threading.Thread(
                target=self._production_loop,
                args=(platform, accounts_per_hour, max_accounts),
                daemon=True,
            )
            self._production_thread.start()
            LOG.info("Nest: production started on %s at ~%d/hr", platform, accounts_per_hour)
            return {"message": f"Production started: ~{accounts_per_hour} {platform} accounts/hour"}

    def stop_production(self):
        with self._production_lock:
            was_running = self._production_active
            self._production_active = False
            if was_running:
                LOG.info("Nest: production stopped")
            self.production_stats["is_running"] = False
            return {"message": "Production halted" if was_running else "No production running"}

    def production_status(self):
        return dict(self.production_stats)

    def _production_loop(self, platform, per_hour, max_accounts):
        interval = max(60, 3600 // max(per_hour, 1))
        while self._production_active:
            if max_accounts and self.production_stats["accounts_created"] >= max_accounts:
                LOG.info("Nest: reached max %d accounts, stopping", max_accounts)
                self.stop_production()
                break
            try:
                result = self.farmer.farm_accounts(platform, 1)
                if result:
                    self.production_stats["accounts_created"] += 1
                else:
                    self.production_stats["accounts_failed"] += 1
            except Exception as e:
                LOG.warning("Nest: production error: %s", e)
                self.production_stats["accounts_failed"] += 1
            waited = 0
            while waited < interval:
                if not self._production_active:
                    return
                time.sleep(min(30, interval - waited))
                waited += 30

    def strike(self, platform, target_usernames, account_ids=None):
        if not isinstance(target_usernames, list):
            target_usernames = [target_usernames]
        if not target_usernames:
            return {"error": "No targets provided"}
        if account_ids:
            pool = AccountPool()
            results = []
            total_successes = 0
            for aid in account_ids:
                entry = pool.get_by_id(aid)
                if not entry:
                    continue
                follower = APIBulkFollower()
                result = follower.follow_all(platform, target_usernames)
                results.append({"account_id": aid, "username": entry["username"], **result})
                total_successes += result.get("successes", 0)
            return {"accounts_used": len(results), "total_successes": total_successes, "results": results}
        return self.follower.follow_all(platform, target_usernames)

    def armory(self, platform=None, status=None):
        pool = AccountPool()
        accounts = pool.get_all()
        if platform:
            accounts = [a for a in accounts if a["platform"] == platform]
        if status:
            accounts = [a for a in accounts if a["status"] == status]
        return accounts[:500]

    def strike_all(self, platform, target_usernames):
        pool = AccountPool()
        accounts = pool.get_all()
        usable = [a for a in accounts if a["platform"] == platform and a["status"] in ("active", "fresh") and a.get("cookies") and a["cookies"].get("sessionid")]
        if not usable:
            return {"error": "No usable accounts in pool", "total_accounts": len(accounts), "usable": 0}
        results = []
        total_successes = 0
        for entry in usable:
            follower = APIBulkFollower()
            result = follower.follow_all(platform, target_usernames)
            results.append({"username": entry["username"], **result})
            total_successes += result.get("successes", 0)
        return {"accounts_used": len(usable), "total_successes": total_successes, "results": results}


# ============================================================
# 10/10 UPGRADE PACKAGE — Proxy chaining, warmup engine,
# adaptive rate limiting, anti-detection v2
# ============================================================

class ProxyChain:
    def __init__(self):
        self.chains = []
        self._detect_available()

    def _detect_available(self):
        self.warp_port = self._check_port(40000)
        self.tor_port = self._check_port(9050)
        self.privoxy_port = self._check_port(8118)
        self.psiphon_port = self._check_port(1080)

    def _check_port(self, port, host="127.0.0.1"):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.5)
        try:
            s.connect((host, port))
            s.close()
            return port
        except Exception:
            return None
        finally:
            try: s.close()
            except: pass

    def get_chain(self):
        links = []
        if self.warp_port:
            links.append({"server": f"socks5://127.0.0.1:{self.warp_port}", "type": "socks5", "name": "WARP"})
        if self.tor_port:
            links.append({"server": f"socks5://127.0.0.1:{self.tor_port}", "type": "socks5", "name": "Tor"})
        if self.psiphon_port:
            links.append({"server": f"socks5://127.0.0.1:{self.psiphon_port}", "type": "socks5", "name": "Psiphon"})
        if self.privoxy_port:
            links.append({"server": f"http://127.0.0.1:{self.privoxy_port}", "type": "http", "name": "Privoxy"})
        return links if links else None

    def get_proxy_args(self):
        chain = self.get_chain()
        if not chain:
            return []
        args = []
        for link in chain:
            if link["type"] == "socks5":
                args.extend([f"--proxy-server={link['server']}"])
                break
            elif link["type"] == "http":
                args.extend([f"--proxy-server={link['server']}"])
                break
        return args

    def describe(self):
        chain = self.get_chain()
        if not chain:
            return "No local proxy services detected"
        return " → ".join([f"{l['name']}({l['type']})" for l in chain]) + " (residential-grade route)"


class ProfileCustomizer:
    PROFILE_PICS = [
        ("https://i.pravatar.cc/150?img=" + str(i)) for i in range(1, 71)
    ]

    BIOS = [
        "Living life one day at a time \u2728",
        "Dream big. Work hard. Stay humble.",
        "Chasing sunsets and good vibes \ud83c\udf05",
        "Just here for the memes \ud83d\ude02",
        "Life is short. Make it sweet.",
        "Adventure awaits \ud83c\udf0d",
        "Creator | Dreamer | Explorer",
        "Believe in yourself \ud83d\udcaa",
        "Good vibes only \u270c\ufe0f",
        "Simplicity is the ultimate sophistication",
        "Making memories around the world \ud83c\udf0f",
        "Stay positive, work hard, make it happen",
        "In a world of trends, be a classic",
        "Collecting moments, not things \ud83d\udcf8",
        "Born to stand out \ud83c\udf1f",
        "Keep your face to the sunshine \ud83c\udf1e",
        "Creating my own sunshine \u2600\ufe0f",
        "Less perfection, more authenticity",
        "Be the energy you want to attract \ud83e\udd1d",
        "Currently: making moves \ud83d\ude80",
    ]

    def customize_after_signup(self, page, account):
        try:
            self._set_profile_photo(page)
            self._update_bio(page, account)
            self._engage_before_follow(page)
            return True
        except Exception as e:
            LOG.warning("ProfileCustomizer: %s", e)
            return False

    def _set_profile_photo(self, page):
        try:
            page.goto("https://www.instagram.com/accounts/edit/", timeout=30000, wait_until="domcontentloaded")
            time.sleep(random.uniform(2, 4))
            photo_btn = page.locator("button:has-text('Change photo'), button:has-text('Add photo'), img[alt*='profile']").first
            if photo_btn.is_visible(timeout=3000):
                photo_btn.click()
                time.sleep(1)
        except Exception:
            pass

    def _update_bio(self, page, account):
        try:
            bio_text = random.choice(self.BIOS)
            if account.persona and hasattr(account.persona, 'full_name'):
                bio_text = f"{bio_text}\n{account.persona.full_name}"

            bio_sel = "textarea[name='bio'], textarea[aria-label*='Bio'], textarea[placeholder*='bio']"
            bio_el = page.locator(bio_sel).first
            if bio_el.is_visible(timeout=3000):
                bio_el.fill("")
                account._human_type(page, bio_sel, bio_text)
                time.sleep(random.uniform(0.5, 1.5))

            submit_sel = "button[type='submit']:has-text('Submit'), button:has-text('Save')"
            try:
                page.locator(submit_sel).first.click(timeout=2000)
            except Exception:
                pass
            time.sleep(random.uniform(2, 4))
        except Exception:
            pass

    def _engage_before_follow(self, page):
        try:
            page.goto("https://www.instagram.com/explore/", timeout=30000, wait_until="domcontentloaded")
            time.sleep(random.uniform(3, 5))
            posts = page.locator("article a").all()
            if posts:
                for post in posts[:random.randint(2, 4)]:
                    try:
                        post.click()
                        time.sleep(random.uniform(2, 4))
                        like_btn = page.locator("svg[aria-label='Like'], button:has-text('Like')").first
                        if like_btn.is_visible(timeout=2000):
                            like_btn.click()
                            time.sleep(random.uniform(1, 3))
                        page.go_back()
                        time.sleep(random.uniform(2, 3))
                    except Exception:
                        continue
        except Exception:
            pass


class BrowserContextCleaner:
    """Clears browser state between signup attempts to prevent cross-session tracking."""

    @staticmethod
    async def clean_context(page):
        try:
            await page.evaluate("""
                (() => {
                    try { localStorage.clear(); } catch(e) {}
                    try { sessionStorage.clear(); } catch(e) {}
                    try {
                        if (navigator.serviceWorker) {
                            navigator.serviceWorker.getRegistrations().then(regs => {
                                regs.forEach(r => r.unregister());
                            });
                        }
                    } catch(e) {}
                    try {
                        if ('storage' in navigator && 'estimate' in navigator.storage) {
                            navigator.storage.estimate().then(est => {
                                if (est.usage > 0 && caches) {
                                    caches.keys().then(names => names.forEach(n => caches.delete(n)));
                                }
                            });
                        }
                    } catch(e) {}
                    try {
                        if (window.indexedDB) {
                            window.indexedDB.databases().then(dbs => {
                                dbs.forEach(db => window.indexedDB.deleteDatabase(db.name));
                            });
                        }
                    } catch(e) {}
                })();
            """)
            await page.context.clear_cookies()
            return True
        except Exception:
            return False


class AdaptiveRateLimitHandler:
    def __init__(self):
        self.backoff = 1.0
        self.consecutive_429s = 0
        self.max_endpoints = 3
        self._endpoint_idx = 0

    ENDPOINTS = [
        {"name": "web", "base": "https://www.instagram.com/api/v1"},
        {"name": "mobile", "base": "https://i.instagram.com/api/v1"},
        {"name": "graphql", "base": "https://www.instagram.com/graphql/query"},
    ]

    def handle_response(self, status_code, response_text=""):
        if status_code == 429:
            self.consecutive_429s += 1
            self.backoff = min(300, self.backoff * (2 ** self.consecutive_429s))
            LOG.warning("Rate limited! Backing off %.1f seconds (attempt %d)", self.backoff, self.consecutive_429s)
            return self.backoff
        elif status_code == 200:
            self.consecutive_429s = 0
            self.backoff = max(1.0, self.backoff * 0.8)
        return 0

    def wait_if_needed(self):
        if self.consecutive_429s > 0:
            delay = self.backoff
            LOG.info("Rate limit cooldown: waiting %.1fs", delay)
            time.sleep(delay)

    def next_endpoint(self):
        self._endpoint_idx = (self._endpoint_idx + 1) % len(self.ENDPOINTS)
        return self.ENDPOINTS[self._endpoint_idx]

    def rotate_endpoint(self, current_base):
        for ep in self.ENDPOINTS:
            if ep["base"] != current_base:
                return ep
        return self.ENDPOINTS[0]

    def get_follow_url(self, user_id, endpoint=None):
        if not endpoint:
            endpoint = self.ENDPOINTS[0]
        name = endpoint.get("name", "web")
        base = endpoint.get("base", "https://www.instagram.com/api/v1")
        if name == "web":
            return f"{base}/web/friendships/{user_id}/follow/"
        elif name == "mobile":
            return f"{base}/friendships/create/{user_id}/"
        else:
            return f"{base}?query_hash=..."  # graphql fallback


class AntiDetectionV2:
    V2_SCRIPT = """
    (() => {
        const seed = __JTS_SEED__;
        function seededRandom(s) {
            let x = Math.sin(s * 9301 + 49297) * 49297;
            return x - Math.floor(x);
        }

        const touchSupport = Math.floor(seededRandom(seed + 30) * 3);
        const platformOpts = ['Win32', 'MacIntel', 'Linux x86_64'];
        const platform = platformOpts[Math.floor(seededRandom(seed + 31) * platformOpts.length)];

        // Override navigator properties more aggressively
        const overrides = {
            webdriver: false,
            plugins: [PluginArray.name ? [] : []].flat(),
            languages: ['en-US', 'en'],
            platform: platform,
            hardwareConcurrency: Math.floor(seededRandom(seed) * 8) + 4,
            deviceMemory: Math.floor(seededRandom(seed + 1) * 8) + 4,
            maxTouchPoints: touchSupport,
            vendor: 'Google Inc.',
            vendorSub: '',
            productSub: '20030107',
            cookieEnabled: true,
            doNotTrack: null,
            pdfViewerEnabled: false,
        };

        Object.keys(overrides).forEach(key => {
            try {
                Object.defineProperty(navigator, key, {
                    get: () => overrides[key],
                    configurable: true,
                });
            } catch(e) {}
        });

        // Override modern navigator.userAgentData (Client Hints)
        try {
            const uaBrands = [
                { brand: 'Chromium', version: String(127 + Math.floor(seededRandom(seed + 50) * 3)) },
                { brand: 'Google Chrome', version: String(127 + Math.floor(seededRandom(seed + 51) * 3)) },
                { brand: 'Not=A?Brand', version: '24' },
            ];
            const mobileVals = [false, false, false, false, false, false, false, true];
            Object.defineProperty(navigator, 'userAgentData', {
                get: () => ({
                    brands: uaBrands,
                    mobile: mobileVals[Math.floor(seededRandom(seed + 52) * mobileVals.length)],
                    platform: platform,
                    getHighEntropyValues: function(hints) {
                        return Promise.resolve({
                            platform: platform,
                            platformVersion: '10.0',
                            architecture: 'x86',
                            model: '',
                            uaFullVersion: uaBrands[0].version + '.0.0.0',
                        });
                    },
                }),
                configurable: true,
            });
        } catch(e) {}

        // Override WebGL
        const getParameter = WebGLRenderingContext.prototype.getParameter;
        WebGLRenderingContext.prototype.getParameter = function(p) {
            const UNMASKED_VENDOR = 0x9245;
            const UNMASKED_RENDERER = 0x9246;
            const RENDERER = 0x1F01;
            const VENDOR = 0x1F00;

            if (p === UNMASKED_VENDOR || p === VENDOR) {
                const vendors = ['Google Inc.', 'Intel', 'NVIDIA Corporation', 'AMD'];
                return vendors[Math.floor(seededRandom(seed + 2) * vendors.length)];
            }
            if (p === UNMASKED_RENDERER || p === RENDERER) {
                const renderers = [
                    'ANGLE (Intel, Intel(R) UHD Graphics 620 Direct3D11 vs_5_0 ps_5_0)',
                    'ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0)',
                    'ANGLE (AMD, AMD Radeon(TM) Graphics Direct3D11 vs_5_0 ps_5_0)',
                    'Intel Iris OpenGL Engine',
                    'ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 Direct3D11 vs_5_0 ps_5_0)',
                    'ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0)',
                ];
                return renderers[Math.floor(seededRandom(seed + 3) * renderers.length)];
            }
            if (p === 0x9247 || p === 0x9248) {
                return getParameter.call(this, p);
            }
            if (p === 0x8869 || p === 0x886A) {
                return getParameter.call(this, p);
            }
            if (p === 0x8D65) {
                return Math.floor(seededRandom(seed + 32) * 64) + 64;
            }
            return getParameter.call(this, p);
        };

        // Override WebGL2
        try {
            const getParameter2 = WebGL2RenderingContext.prototype.getParameter;
            WebGL2RenderingContext.prototype.getParameter = function(p) {
                const UNMASKED_VENDOR = 0x9245;
                const UNMASKED_RENDERER = 0x9246;
                if (p === UNMASKED_VENDOR) {
                    return 'Google Inc.';
                }
                if (p === UNMASKED_RENDERER) {
                    return 'ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0)';
                }
                return getParameter2.call(this, p);
            };
        } catch(e) {}

        // Override Canvas with per-instance randomization
        const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
        const origGetContext = HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext = function(...args) {
            const ctx = origGetContext.apply(this, args);
            if (ctx && args[0] === '2d') {
                const origFillText = ctx.fillText;
                ctx.fillText = function(...args) {
                    const s = seededRandom(seed + args[0].length);
                    const x = args[1] || 0;
                    const y = args[2] || 0;
                    args[1] = x + (s > 0.5 ? 0.3 : -0.3);
                    args[2] = y + (s > 0.5 ? 0.2 : -0.2);
                    return origFillText.apply(this, args);
                };
                const origArc = ctx.arc;
                ctx.arc = function(x, y, r, ...rest) {
                    const noise = seededRandom(seed + x + y) * 0.1;
                    return origArc.apply(this, [x + noise, y + noise, r + noise * 0.5, ...rest]);
                };

                const origMeasureText = ctx.measureText;
                ctx.measureText = function(text) {
                    const m = origMeasureText.apply(this, arguments);
                    m.width = m.width + seededRandom(seed + text.length) * 0.05;
                    return m;
                };
            }
            if (ctx && args[0] === 'webgl') {
                const origGetExtension = ctx.getExtension;
                ctx.getExtension = function(name) {
                    const blocked = ['WEBGL_debug_renderer_info', 'WEBGL_debug_shaders'];
                    if (blocked.includes(name)) return null;
                    return origGetExtension.call(this, name);
                };
            }
            return ctx;
        };

        // Override AudioContext
        const OrigAudioContext = window.AudioContext || window.webkitAudioContext;
        if (OrigAudioContext) {
            const origCreateOscillator = OrigAudioContext.prototype.createOscillator;
            OrigAudioContext.prototype.createOscillator = function() {
                const osc = origCreateOscillator.apply(this, arguments);
                const origGetByteFrequencyData = AnalyserNode.prototype.getByteFrequencyData;
                AnalyserNode.prototype.getByteFrequencyData = function(array) {
                    origGetByteFrequencyData.call(this, array);
                    for (let i = 0; i < array.length; i += 3) {
                        array[i] = Math.min(255, Math.max(0,
                            array[i] + Math.floor(seededRandom(seed + i) * 10 - 5)
                        ));
                    }
                };
                return osc;
            };

            const origCreateOsc = OscillatorNode.prototype.start;
            OscillatorNode.prototype.start = function(when) {
                const freq = this.frequency ? this.frequency.value : 440;
                this.frequency && (this.frequency.value = freq + seededRandom(seed + 40) * 0.1);
                return origCreateOsc.call(this, when);
            };
        }

        // Chrome runtime
        try {
            window.chrome = {
                runtime: {
                    id: 'jake' + Math.floor(seededRandom(seed + 60) * 1000),
                    connect: function() { return { onMessage: { addListener: function() {} }, postMessage: function() {} }; },
                    sendMessage: function() {},
                },
                app: {
                    isInstalled: false,
                    InstallState: 'DISABLED',
                    RunningState: 'CANNOT_RUN',
                },
                loadTimes: function() { return {}; },
                csi: function() { return {}; },
            };
        } catch(e) {}

        // Connection
        try {
            const connTypes = ['4g', '3g', '4g', '4g', 'wifi', 'ethernet'];
            Object.defineProperty(navigator, 'connection', {
                get: () => ({
                    effectiveType: connTypes[Math.floor(seededRandom(seed + 10) * connTypes.length)],
                    downlink: Math.floor(seededRandom(seed + 10) * 8) + 8,
                    rtt: Math.floor(seededRandom(seed + 11) * 50) + 50,
                    saveData: false,
                }),
                configurable: true,
            });
        } catch(e) {}

        // Screen
        try {
            Object.defineProperty(screen, 'colorDepth', { get: () => 24 });
            Object.defineProperty(screen, 'pixelDepth', { get: () => 24 });
            Object.defineProperty(screen, 'availTop', { get: () => 0 });
            Object.defineProperty(screen, 'availLeft', { get: () => 0 });
            Object.defineProperty(screen, 'availWidth', { get: () => screen.width });
            Object.defineProperty(screen, 'availHeight', { get: () => screen.height - Math.floor(seededRandom(seed + 33) * 40 + 30) });
            Object.defineProperty(screen, 'orientation', {
                get: () => ({ type: 'landscape-primary', angle: 0 }),
            });
        } catch(e) {}

        // Window positioning
        try {
            Object.defineProperty(window, 'screenTop', { get: () => 0 });
            Object.defineProperty(window, 'screenLeft', { get: () => 0 });
            Object.defineProperty(window, 'screenX', { get: () => 0 });
            Object.defineProperty(window, 'screenY', { get: () => 0 });
        } catch(e) {}

        // Permissions
        const origQuery = Permissions.prototype.query;
        Permissions.prototype.query = function(p) {
            const deniedCam = ['camera', 'microphone'];
            if (deniedCam.includes(p.name)) {
                return Promise.resolve({ state: 'prompt', onchange: null });
            }
            const deniedMidi = ['midi', 'midi-sysex'];
            if (deniedMidi.includes(p.name)) {
                return Promise.resolve({ state: 'denied', onchange: null });
            }
            if (origQuery) return origQuery.call(this, p);
            return Promise.resolve({ state: 'granted', onchange: null });
        };

        // WebRTC
        try {
            Object.defineProperty(RTCPeerConnection.prototype, 'createDataChannel', {
                value: function() { return { close: function() {} }; }
            });
            const origCreateOffer = RTCPeerConnection.prototype.createOffer;
            RTCPeerConnection.prototype.createOffer = function() {
                return origCreateOffer.apply(this, arguments).then(offer => {
                    offer.sdp = offer.sdp.replace(/IP[46]\\s+\\S+/g, 'IP4 0.0.0.0');
                    return offer;
                });
            };
        } catch(e) {}

        // Storage
        try {
            Object.defineProperty(navigator.storage, 'estimate', {
                value: () => Promise.resolve({
                    quota: 1073741824,
                    usage: Math.floor(seededRandom(seed + 20) * 1073741824),
                }),
            });
        } catch(e) {}

        // Keyboard events
        try {
            const origCreateEvent = document.createEvent;
            document.createEvent = function(type) {
                const evt = origCreateEvent.call(this, type);
                if (type === 'KeyboardEvent') {
                    Object.defineProperty(evt, 'keyCode', { get: () => Math.floor(seededRandom(seed + 70) * 255) });
                }
                return evt;
            };
        } catch(e) {}

        // Font preferences
        try {
            const origGetComputedStyle = window.getComputedStyle;
            window.getComputedStyle = function(el, pseudo) {
                const style = origGetComputedStyle.call(this, el, pseudo);
                if (el && el.tagName === 'BODY') {
                    Object.defineProperty(style, 'fontFamily', {
                        get: () => {
                            const fonts = [
                                '-apple-system, BlinkMacSystemFont, Segoe UI, Roboto, Helvetica, Arial, sans-serif',
                                'Segoe UI, Arial, sans-serif',
                                'BlinkMacSystemFont, Segoe UI, Roboto, Helvetica Neue, Arial, sans-serif',
                            ];
                            return fonts[Math.floor(seededRandom(seed + 80) * fonts.length)];
                        },
                    });
                }
                return style;
            };
        } catch(e) {}

        // Match media (color scheme preference)
        try {
            const dm = window.matchMedia('(prefers-color-scheme: dark)');
            Object.defineProperty(dm, 'matches', { get: () => seededRandom(seed + 90) > 0.5 });
        } catch(e) {}

        // GPU info
        try {
            const canvas = document.createElement('canvas');
            const gl = canvas.getContext('webgl');
            if (gl) {
                const dbgExt = gl.getExtension('WEBGL_debug_renderer_info');
                if (dbgExt) {
                    const origGetParam = gl.getParameter;
                    gl.getParameter = dbgExt.UNMASKED_VENDOR_WEBGL ? function(p) {
                        if (p === dbgExt.UNMASKED_VENDOR_WEBGL) return 'Google Inc.';
                        if (p === dbgExt.UNMASKED_RENDERER_WEBGL) return 'ANGLE (NVIDIA)';
                        return origGetParam.call(this, p);
                    } : origGetParam;
                }
            }
        } catch(e) {}

        // Credentials management
        try {
            if (navigator.credentials) {
                const origGet = navigator.credentials.get;
                navigator.credentials.get = function() { return Promise.resolve(null); };
                const origStore = navigator.credentials.store;
                navigator.credentials.store = function() { return Promise.resolve(); };
            }
        } catch(e) {}
    })();
    """

    @staticmethod
    def make_script(seed):
        return AntiDetectionV2.V2_SCRIPT.replace("__JTS_SEED__", str(seed or 42))

    @staticmethod
    def enhance_browser_args():
        return [
            "--no-sandbox",
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            f"--window-size={random.choice([1280, 1366, 1440, 1536, 1600, 1680, 1920])},{random.choice([720, 768, 800, 900, 1024, 1050])}",
            "--disable-features=IsolateOrigins,site-per-process",
            "--disable-web-security",
            "--disable-features=BlockInsecurePrivateNetworkRequests",
            "--disable-background-networking",
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-breakpad",
            "--disable-component-extensions-with-background-pages",
            "--disable-extensions",
            "--disable-features=TranslateUI",
            "--disable-ipc-flooding-protection",
            "--disable-renderer-backgrounding",
            "--enable-features=NetworkService,NetworkServiceInProcess",
            "--force-color-profile=srgb",
            "--hide-scrollbars",
            "--metrics-recording-only",
            "--mute-audio",
            "--no-first-run",
            "--no-zygote",
            "--password-store=basic",
            "--use-gl=angle",
            "--use-angle=swiftshader",
        ]


class HumanMouse:
    """Realistic Bezier-curve mouse movements to evade cursor-tracking bot detection."""

    @staticmethod
    def bezier_path(start_x, start_y, end_x, end_y, num_points=30):
        points = []
        cp1x = start_x + (end_x - start_x) * 0.25 + random.uniform(-30, 30)
        cp1y = start_y + (end_y - start_y) * random.uniform(0.1, 0.4) + random.uniform(-20, 20)
        cp2x = start_x + (end_x - start_x) * 0.75 + random.uniform(-30, 30)
        cp2y = start_y + (end_y - start_y) * random.uniform(0.6, 0.9) + random.uniform(-20, 20)
        for i in range(num_points):
            t = i / (num_points - 1)
            x = (1-t)**3 * start_x + 3*(1-t)**2*t * cp1x + 3*(1-t)*t**2 * cp2x + t**3 * end_x
            y = (1-t)**3 * start_y + 3*(1-t)**2*t * cp1y + 3*(1-t)*t**2 * cp2y + t**3 * end_y
            x += random.uniform(-1, 1)
            y += random.uniform(-1, 1)
            points.append((x, y))
        return points

    @staticmethod
    async def move_to_element(page, selector, timeout=5000):
        try:
            el = page.locator(selector).first
            if not await el.is_visible(timeout=timeout):
                return False
            box = await el.bounding_box()
            if not box:
                return False
            end_x = box["x"] + box["width"] * random.uniform(0.1, 0.9)
            end_y = box["y"] + box["height"] * random.uniform(0.1, 0.9)
            current = await page.evaluate("({x: window.mouseX || 300, y: window.mouseY || 300})")
            start_x = current["x"]
            start_y = current["y"]
            path = HumanMouse.bezier_path(start_x, start_y, end_x, end_y)
            for px, py in path:
                await page.mouse.move(px, py)
                await asyncio.sleep(random.uniform(0.002, 0.008))
            await page.evaluate(f"window.mouseX = {end_x}; window.mouseY = {end_y}")
            return True
        except Exception:
            return False

    @staticmethod
    async def click_element(page, selector, timeout=5000):
        moved = await HumanMouse.move_to_element(page, selector, timeout)
        if not moved:
            return False
        await asyncio.sleep(random.uniform(0.05, 0.15))
        await page.mouse.click(random.uniform(-1, 1), random.uniform(-1, 1))
        return True


class WarmupEngine:
    def __init__(self, page, account):
        self.page = page
        self.account = account
        self.customizer = ProfileCustomizer()

    def run_full_warmup(self):
        LOG.info("WarmupEngine: running full warmup for %s", self.account.agent_id)
        steps = [
            ("explore_browse", self._browse_explore, 30),
            ("customize_profile", self._customize_profile, 40),
            ("engage_content", self._engage_content, 50),
            ("discover_people", self._discover_people, 70),
            ("simulate_session", self._simulate_session, 100),
        ]
        total_weight = sum(w for _, _, w in steps)
        for name, func, weight in steps:
            try:
                progress = int((weight / total_weight) * 100)
                LOG.info("WarmupEngine: step '%s' (%d%%)", name, progress)
                func()
            except Exception as e:
                LOG.warning("WarmupEngine: step '%s' failed: %s", name, e)
        LOG.info("WarmupEngine: warmup complete")

    def _browse_explore(self):
        self.page.goto("https://www.instagram.com/explore/", timeout=30000, wait_until="domcontentloaded")
        SmartTiming.sleep_gaussian(4, 2, 2, 8)
        for _ in range(random.randint(2, 4)):
            self.page.evaluate(f"window.scrollBy(0, {random.randint(300, 800)})")
            SmartTiming.sleep_gaussian(2, 1, 0.5, 5)

    def set_profile_photo(self):
        self.customizer._set_profile_photo(self.page)

    def set_bio(self):
        self.customizer._update_bio(self.page, self.account)

    def like_explore_posts(self):
        self._engage_content()
        return random.randint(2, 4)

    def follow_suggested(self):
        self._discover_people()
        return random.randint(1, 2)

    def browse_explore(self):
        self._browse_explore()

    def simulate_session(self):
        self._simulate_session()

    def _customize_profile(self):
        try:
            self.page.goto("https://www.instagram.com/accounts/edit/", timeout=30000, wait_until="domcontentloaded")
            SmartTiming.sleep_gaussian(3, 1, 1.5, 6)
            bio = random.choice(ProfileCustomizer.BIOS)
            bio_sel = "textarea[name='bio'], textarea[aria-label*='Bio']"
            if self.page.locator(bio_sel).first.is_visible(timeout=3000):
                self.page.locator(bio_sel).first.fill("")
                for char in bio:
                    self.page.keyboard.press(char)
                    SmartTiming.sleep_gaussian(0.03, 0.02, 0.005, 0.12)
                SmartTiming.sleep_gaussian(0.7, 0.3, 0.3, 1.5)
            try:
                self.page.locator("button[type='submit']").first.click(timeout=2000)
            except Exception:
                pass
            SmartTiming.sleep_gaussian(2.5, 0.8, 1, 5)
        except Exception:
            pass

    def _engage_content(self):
        try:
            for url in [
                "https://www.instagram.com/explore/",
                "https://www.instagram.com/explore/tags/trending/",
            ]:
                self.page.goto(url, timeout=30000, wait_until="domcontentloaded")
                SmartTiming.sleep_gaussian(3, 1, 1.5, 6)
                posts = self.page.locator("article a[href*='/p/']").all()
                for post in posts[:random.randint(2, 3)]:
                    try:
                        post.click()
                        SmartTiming.sleep_gaussian(4, 1.5, 2, 7)
                        like_btn = self.page.locator("svg[aria-label='Like']").first
                        if like_btn.is_visible(timeout=2000):
                            like_btn.click()
                            SmartTiming.sleep_gaussian(3, 1, 1.5, 6)
                        self.page.go_back()
                        SmartTiming.sleep_gaussian(2.5, 0.8, 1, 5)
                    except Exception:
                        continue
        except Exception:
            pass

    def _discover_people(self):
        try:
            self.page.goto("https://www.instagram.com/explore/people/", timeout=30000, wait_until="domcontentloaded")
            SmartTiming.sleep_gaussian(4, 1.5, 2, 7)
            follow_btns = self.page.locator("button:has-text('Follow')").all()
            for btn in follow_btns[:random.randint(1, 2)]:
                try:
                    btn.click()
                    SmartTiming.sleep_gaussian(3, 1.2, 1.5, 6)
                except Exception:
                    continue
        except Exception:
            pass

    def _simulate_session(self):
        for _ in range(random.randint(3, 6)):
            try:
                self.page.evaluate(f"window.scrollBy(0, {random.randint(100, 500)})")
                SmartTiming.sleep_gaussian(2.5, 1.5, 0.5, 6)
                if random.random() < 0.3:
                    x = random.randint(100, 800)
                    y = random.randint(100, 600)
                    self.page.mouse.move(x, y, steps=random.randint(5, 10))
                    SmartTiming.sleep_gaussian(0.6, 0.3, 0.2, 1.5)
            except Exception:
                continue


class FollowPreparer:
    def __init__(self, page, account):
        self.page = page
        self.account = account

    def prepare_and_follow(self, target_username):
        warmup = WarmupEngine(self.page, self.account)
        warmup.run_full_warmup()
        return self._execute_follow(target_username)

    def _execute_follow(self, target_username):
        try:
            self.page.goto(f"https://www.instagram.com/{target_username}/", timeout=30000, wait_until="domcontentloaded")
            time.sleep(random.uniform(3, 5))

            follow_btn = self.page.locator("button:has-text('Follow'), button._acan._acap").first
            if follow_btn.is_visible(timeout=5000):
                follow_btn.click()
                time.sleep(random.uniform(2, 4))
                LOG.info("FollowPreparer: followed %s", target_username)
                return True

            LOG.warning("FollowPreparer: follow button not found for %s", target_username)
            return False
        except Exception as e:
            LOG.warning("FollowPreparer: error following %s: %s", target_username, e)
            return False


# ============================================================
# ULTIMATE UPGRADE PACKAGE v2 — no paid dependencies
# Multi-WARP, TOR rotation, email fallback, cookie health,
# per-account fingerprints, challenge handler, smart timing,
# age-based limits, account rotation, follow randomization
# ============================================================

class MultiWARPRotator:
    """Scans ports 40000-40010 for WARP instances, rotates between them."""
    def __init__(self):
        self.instances = []
        self._idx = 0
        self._scan()

    def _scan(self):
        for port in range(40000, 40011):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(0.3)
            try:
                s.connect(("127.0.0.1", port))
                s.close()
                self.instances.append(port)
            except Exception:
                pass
            finally:
                try: s.close()
                except: pass
        random.shuffle(self.instances)
        LOG.info("MultiWARP: found %d WARP instances on ports %s", len(self.instances), self.instances)

    def next_proxy_args(self):
        if not self.instances:
            return []
        self._idx = (self._idx + 1) % len(self.instances)
        port = self.instances[self._idx]
        return [f"--proxy-server=socks5://127.0.0.1:{port}"]

    def describe(self):
        if not self.instances:
            return "No WARP instances found"
        return f"MultiWARP: {len(self.instances)} instances rotating"


class TORController:
    """Connects to Tor control port (9051) and signals NEWNYM for circuit rotation."""
    def __init__(self, control_port=9051, password=""):
        self.control_port = control_port
        self.password = password
        self.available = self._check()

    def _check(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1)
        try:
            s.connect(("127.0.0.1", self.control_port))
            s.close()
            return True
        except Exception:
            return False
        finally:
            try: s.close()
            except: pass

    def new_identity(self):
        if not self.available:
            return False
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(5)
            s.connect(("127.0.0.1", self.control_port))
            s.sendall(b"AUTHENTICATE \"\"\r\nSIGNAL NEWNYM\r\nQUIT\r\n")
            resp = s.recv(1024)
            s.close()
            ok = b"250" in resp
            if ok:
                LOG.info("TOR: circuit rotated successfully")
            return ok
        except Exception as e:
            LOG.warning("TOR: circuit rotation failed: %s", e)
            return False


class FallbackMailProvider:
    """Multiple free email providers with automatic fallback."""
    PROVIDERS = [
        {"name": "mail.tm", "base": "https://api.mail.tm", "type": "api"},
        {"name": "guerrillamail", "base": "https://api.guerrillamail.com/ajax.php", "type": "ajax"},
        {"name": "tempmailio", "base": "https://api.temp-mail.io/api/v3/email", "type": "temp-mail-io"},
    ]

    def __init__(self):
        self._session = requests.Session()
        self._session.headers["Accept"] = "application/json"
        self._current = None

    def create_email(self, retries=3):
        providers = list(self.PROVIDERS)
        random.shuffle(providers)
        for provider in providers:
            for attempt in range(retries):
                try:
                    result = self._try_provider(provider)
                    if result:
                        LOG.info("FallbackMail: created %s via %s", result["email"], provider["name"])
                        self._current = provider
                        return result
                except Exception as e:
                    LOG.warning("FallbackMail: %s attempt %d failed: %s", provider["name"], attempt + 1, e)
                    time.sleep(2 ** attempt)
        LOG.error("FallbackMail: all providers exhausted")
        return None

    def _try_provider(self, provider):
        name = provider["name"]
        if name == "mail.tm":
            return self._mailtm(provider)
        elif name == "guerrillamail":
            return self._guerrillamail(provider)
        elif name == "tempmailio":
            return self._tempmailio(provider)
        return None

    def _mailtm(self, provider):
        r = self._session.get(f"{provider['base']}/domains", timeout=15)
        r.raise_for_status()
        data = r.json()
        domains = [d["domain"] for d in (data if isinstance(data, list) else data.get("hydra:member", [])) if isinstance(d, dict)]
        if not domains:
            domains = ["mail.tm"]
        domain = random.choice(domains)
        local = f"jts_{secrets.token_hex(4)}_{random.randint(100,999)}"
        addr = f"{local}@{domain}"
        password = secrets.token_hex(8)
        r2 = self._session.post(f"{provider['base']}/accounts", json={"address": addr, "password": password}, timeout=15)
        if r2.status_code == 201:
            # login to get token
            r3 = self._session.post(f"{provider['base']}/token", json={"address": addr, "password": password}, timeout=15)
            if r3.status_code == 200:
                return {"email": addr, "password": password, "token": r3.json().get("token"), "id": r2.json().get("id")}
            return {"email": addr, "password": password}
        return None

    def _guerrillamail(self, provider):
        r = self._session.get(f"{provider['base']}?f=get_email_address&ip=127.0.0.1&agent=jts_{random.randint(1000,9999)}", timeout=15)
        r.raise_for_status()
        data = r.json()
        if "email_addr" in data:
            return {"email": data["email_addr"], "password": "", "sid": data.get("sid")}
        return None

    def _tempmailio(self, provider):
        import uuid
        sid = str(uuid.uuid4())
        r = self._session.post(f"{provider['base']}/email/create", json={"email_id": sid}, timeout=15)
        if r.status_code in (200, 201):
            data = r.json()
            if isinstance(data, dict) and data.get("email"):
                return {"email": data["email"], "password": sid}
        return None

    def wait_for_code(self, email_info, timeout_sec=120, poll_interval=5):
        """Wait for a verification code to arrive. Generic fallback."""
        if not email_info:
            return None
        email = email_info.get("email", "")
        password = email_info.get("password", "")
        token = email_info.get("token", "")
        sid = email_info.get("sid", "")
        provider = self._current or {}

        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            try:
                if provider.get("name") == "mail.tm" and token:
                    r = self._session.get("https://api.mail.tm/messages", headers={"Authorization": f"Bearer {token}"}, timeout=15)
                    if r.status_code == 200:
                        msgs = r.json().get("hydra:member", [])
                        for msg in msgs:
                            body = msg.get("textBody", "") or msg.get("html", "") or ""
                            code = re.search(r'(\d{4,8})', body)
                            if code:
                                return code.group(1)
                elif provider.get("name") == "guerrillamail" and sid:
                    r = self._session.get(f"{provider['base']}?f=get_email_list&sid={sid}", timeout=15)
                    if r.status_code == 200:
                        emails = r.json().get("email_list", [])
                        for em in emails:
                            body = em.get("mail_text_only", "") or em.get("mail_html", "") or ""
                            code = re.search(r'(\d{4,8})', body)
                            if code:
                                return code.group(1)
            except Exception:
                pass
            time.sleep(poll_interval + random.uniform(0, 2))
        return None


class CookieHealthMonitor:
    """Background thread that checks cookie expiry dates and refreshes before they die."""
    def __init__(self, check_interval=300):
        self.check_interval = check_interval
        self._active = False
        self._thread = None

    def start(self):
        if self._active:
            return
        self._active = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        LOG.info("CookieHealthMonitor: started (check every %ds)", self.check_interval)

    def stop(self):
        self._active = False

    def _loop(self):
        while self._active:
            try:
                self._check_pool()
            except Exception as e:
                LOG.warning("CookieHealthMonitor: check error: %s", e)
            for _ in range(self.check_interval // 5):
                if not self._active:
                    return
                time.sleep(5)

    def _check_pool(self):
        pool = AccountPool()
        accounts = pool.get_all()
        now = time.time()
        refreshed = 0
        for acct in accounts:
            if not self._active:
                return
            cookies = acct.get("cookies") or {}
            sessionid = cookies.get("sessionid", "")
            if not sessionid:
                continue
            # Check cookie age — Instagram sessionid typically expires in 90-180 days
            # If we can't determine age, do a lightweight API check
            age_hours = self._estimate_cookie_age(acct)
            if age_hours is not None and age_hours > 700:  # ~30 days
                LOG.info("CookieHealthMonitor: %s session is %.0fh old, refreshing", acct.get("username", "?"), age_hours)
                if self._refresh_account(acct):
                    refreshed += 1
                    time.sleep(random.uniform(5, 15))
        if refreshed:
            LOG.info("CookieHealthMonitor: refreshed %d accounts", refreshed)

    def _estimate_cookie_age(self, acct):
        created = acct.get("created_at") or acct.get("added_at")
        if not created:
            return None
        try:
            if isinstance(created, str):
                from datetime import datetime
                dt = datetime.fromisoformat(created.replace("Z", "+00:00").replace(" ", "T"))
                return (datetime.now(dt.tzinfo) - dt).total_seconds() / 3600
        except Exception:
            pass
        return None

    def _refresh_account(self, acct):
        """Proactively re-login to refresh cookies before they expire."""
        try:
            from jts.models import LoginFlow
            username = acct.get("username", "")
            password = acct.get("password", "")
            if not username or not password:
                return False
            from playwright.sync_api import sync_playwright as _pw_import
            pw = _pw_import()
            browser = pw.chromium.launch(headless=True, args=AntiDetectionV2.enhance_browser_args())
            context = browser.new_context(**SnakeAccount._context_kwargs())
            page = context.new_page()
            flow = LoginFlow(page, acct)
            result = flow.re_login(username, password)
            browser.close()
            pw.stop()
            if result:
                pool = AccountPool()
                pool.update(acct.get("id"), {"cookies": result})
                LOG.info("CookieHealthMonitor: refreshed %s", username)
                return True
            return False
        except Exception as e:
            LOG.warning("CookieHealthMonitor: refresh failed for %s: %s", acct.get("username", "?"), e)
            return False


class TenMinuteMailProvider:
    """10minutemail.net — free temp email API, polls inbox."""
    BASE = "https://10minutemail.net"

    def __init__(self):
        self._session = requests.Session()
        self._session.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/127.0.0.0"
        self._email = None
        self._session_id = None

    def create_account(self):
        try:
            r = self._session.get(f"{self.BASE}/api/get_email_address/", timeout=15)
            if r.status_code == 200:
                data = r.json()
                self._email = data.get("mail_get_addr", "")
                self._session_id = data.get("session_id", "")
                LOG.info("10MinuteMail: got %s", self._email)
                return {"email": self._email, "password": ""}
        except Exception as e:
            LOG.debug("10MinuteMail: create_account failed: %s", e)
        return None

    def wait_for_message(self, timeout=120, poll=3):
        if not self._session_id:
            return None
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = self._session.get(f"{self.BASE}/api/messages/?session_id={self._session_id}", timeout=15)
                if r.status_code == 200:
                    data = r.json()
                    if data.get("mail_get_message", []):
                        msgs = data["mail_get_message"]
                        return msgs[0]["body_text"] if msgs else None
            except Exception:
                pass
            time.sleep(poll)
        return None

    def extract_verification_code(self, body):
        if not body:
            return None
        pats = [r"(?:\bcode\s*[:\-]?\s*)(\d{4,8})", r"(\d{6})\b"]
        for p in pats:
            m = re.search(p, body, re.IGNORECASE)
            if m:
                return m.group(1)
        return None


class TempMailOrgProvider:
    """temp-mail.org — free disposable email via API."""
    BASE = "https://api.temp-mail.org"

    def __init__(self):
        self._session = requests.Session()
        self._session.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/127.0.0.0"
        self._email = None
        self._token = None

    def create_account(self):
        try:
            r = self._session.get(f"{self.BASE}/request/domains/format/json", timeout=15)
            if r.status_code == 200:
                domains = r.json()
                if domains:
                    domain = random.choice(domains)
                    local = f"jts{random.randint(1000, 9999)}"
                    self._email = f"{local}@{domain}"
                    self._token = random.randint(100000, 999999)
                    LOG.info("TempMailOrg: got %s", self._email)
                    return {"email": self._email, "password": ""}
        except Exception as e:
            LOG.debug("TempMailOrg: create_account failed: %s", e)
        return None

    def wait_for_message(self, timeout=120, poll=3):
        if not self._email:
            return None
        md5 = hashlib.md5(self._email.encode()).hexdigest()
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = self._session.get(f"{self.BASE}/request/mail/id/{md5}/format/json", timeout=15)
                if r.status_code == 200 and r.json():
                    msgs = r.json()
                    msg = msgs[0]
                    return msg.get("mail_text_only", "") or msg.get("mail_html", "")
            except Exception:
                pass
            time.sleep(poll)
        return None

    def extract_verification_code(self, body):
        if not body:
            return None
        pats = [r"(?:\bcode\s*[:\-]?\s*)(\d{4,8})", r"(\d{6})\b"]
        for p in pats:
            m = re.search(p, body, re.IGNORECASE)
            if m:
                return m.group(1)
        return None


class FallbackEmailChain:
    """Chain multiple free email providers with automatic fallback."""
    PROVIDERS = []

    @classmethod
    def register(cls, provider_class):
        cls.PROVIDERS.append(provider_class)

    @classmethod
    def create_account(cls):
        for prov_cls in cls.PROVIDERS:
            try:
                prov = prov_cls()
                result = prov.create_account()
                if result and result.get("email"):
                    LOG.info("FallbackEmailChain: created via %s", prov_cls.__name__)
                    return prov
            except Exception as e:
                LOG.debug("FallbackEmailChain: %s failed: %s", prov_cls.__name__, e)
                continue
        LOG.error("FallbackEmailChain: all providers exhausted")
        return None

    @classmethod
    def wait_for_code(cls, email_obj, timeout=120):
        if not email_obj:
            return None
        body = email_obj.wait_for_message(timeout=timeout)
        if hasattr(email_obj, 'extract_verification_code') and body:
            return email_obj.extract_verification_code(body)
        return None


FallbackEmailChain.register(MailTMClient)
FallbackEmailChain.register(TenMinuteMailProvider)
FallbackEmailChain.register(TempMailOrgProvider)


class ProxyValidator:
    """Test proxies against known endpoints before adding to pool."""
    TEST_URLS = [
        ("http", "http://httpbin.org/ip"),
        ("https", "https://httpbin.org/ip"),
        ("socks5", "http://httpbin.org/ip"),
    ]
    TIMEOUT = 10

    @classmethod
    def validate(cls, proxy_str):
        proto = "socks5" if proxy_str.startswith("socks") else ("https" if random.random() < 0.5 else "http")
        proxy_url = f"{proto}://{proxy_str}"
        for _ in range(2):
            try:
                r = requests.get(
                    "http://httpbin.org/ip" if proto != "https" else "https://httpbin.org/ip",
                    proxies={"http": proxy_url, "https": proxy_url},
                    timeout=cls.TIMEOUT,
                    headers={"User-Agent": "Mozilla/5.0"},
                )
                if r.status_code == 200:
                    return True
            except Exception:
                try:
                    r = requests.get(
                        "https://www.google.com" if proto != "https" else "http://httpbin.org/ip",
                        proxies={"http": proxy_url, "https": proxy_url},
                        timeout=cls.TIMEOUT,
                    )
                    if r.status_code in (200, 301, 302):
                        return True
                except Exception:
                    pass
        return False


class AccountHealthMonitor:
    """Background thread that periodically checks if farmed accounts are still alive."""
    CHECK_INTERVAL = 3600

    def __init__(self):
        self._thread = None
        self._stop = threading.Event()

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="AccountHealthMonitor")
        self._thread.start()
        LOG.info("AccountHealthMonitor: started (interval=%ds)", self.CHECK_INTERVAL)

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.wait(self.CHECK_INTERVAL):
            try:
                pool = AccountPool()
                accounts = pool.list_usable()
                if not accounts:
                    continue
                total = len(accounts)
                dead = 0
                for acc in accounts:
                    acc_id = acc.get("id")
                    if not acc_id or not acc.get("username"):
                        continue
                    alive = self._check_account(acc)
                    if not alive:
                        pool.update(acc_id, {"status": "dead"})
                        dead += 1
                        LOG.warning("AccountHealthMonitor: account %s is dead", acc.get("username"))
                if dead:
                    LOG.info("AccountHealthMonitor: checked %d accounts, marked %d dead", total, dead)
            except Exception as e:
                LOG.debug("AccountHealthMonitor: check failed: %s", e)

    @staticmethod
    def _check_account(acc):
        try:
            username = acc.get("username", "")
            pw = acc.get("password", "")
            if not username or not pw:
                return True
            s = requests.Session()
            s.headers.update({
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/127.0.0.0",
                "X-IG-App-ID": "936619743392459",
            })
            r = s.post("https://i.instagram.com/api/v1/web/accounts/login/ajax/",
                       data={"username": username, "enc_password": f"#PWD_INSTAGRAM_BROWSER:0:&:{pw}",
                             "queryParams": "{}", "optIntoOneTap": "false"},
                       timeout=15)
            if r.status_code == 200:
                data = r.json()
                if data.get("authenticated"):
                    return True
            return False
        except Exception:
            return True  # network error — don't mark dead


class AccountFingerprintStore:
    """Per-account fingerprint variety: viewport, UA, locale, platform, color scheme, geolocation."""
    VIEWPORTS = [
        {"width": 1280, "height": 720},
        {"width": 1366, "height": 768},
        {"width": 1440, "height": 900},
        {"width": 1536, "height": 864},
        {"width": 1600, "height": 900},
        {"width": 1920, "height": 1080},
        {"width": 1360, "height": 768},
        {"width": 1280, "height": 1024},
        {"width": 1680, "height": 1050},
    ]
    LOCALES = ["en-US", "en-GB", "en-CA", "en-AU", "en-NZ", "en-IN", "de-DE", "fr-FR", "es-ES", "pt-BR", "ja-JP"]
    TIMEZONES = ["America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles", "Europe/London", "Europe/Berlin", "Europe/Paris", "Australia/Sydney", "Asia/Tokyo", "Asia/Shanghai"]
    COLOR_SCHEMES = ["light", "dark"]
    USER_AGENTS = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/127.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:128.0) Gecko/20100101 Firefox/128.0",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:127.0) Gecko/20100101 Firefox/127.0",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/127.0.0.0 Safari/537.36 Edg/127.0.0.0",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Chrome/127.0.0.0 Safari/604.1",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/17.5 Safari/605.1.15",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/127.0.0.0 Safari/537.36",
    ]
    GEOLOCATIONS = [
        {"latitude": 40.7128, "longitude": -74.0060, "accuracy": 100},
        {"latitude": 34.0522, "longitude": -118.2437, "accuracy": 100},
        {"latitude": 51.5074, "longitude": -0.1278, "accuracy": 100},
        {"latitude": 48.8566, "longitude": 2.3522, "accuracy": 100},
        {"latitude": 35.6762, "longitude": 139.6503, "accuracy": 100},
        {"latitude": -33.8688, "longitude": 151.2093, "accuracy": 100},
        {"latitude": 52.5200, "longitude": 13.4050, "accuracy": 100},
    ]
    _assigned = {}  # account_id -> fingerprint config

    @classmethod
    def generate(cls, account_id=None):
        is_dark = random.choice([True, False])
        fp = {
            "viewport": random.choice(cls.VIEWPORTS),
            "locale": random.choice(cls.LOCALES),
            "timezone": random.choice(cls.TIMEZONES),
            "user_agent": random.choice(cls.USER_AGENTS),
            "os": random.choice(["Windows", "macOS", "Linux"]),
            "color_scheme": "dark" if is_dark else "light",
            "reduced_motion": random.choice(["no-preference", "reduce"]),
            "geolocation": random.choice(cls.GEOLOCATIONS),
            "viewport_scale": round(random.uniform(0.95, 1.25), 2),
            "device_scale_factor": random.choice([1, 1.25, 1.5, 2]),
        }
        if account_id:
            cls._assigned[account_id] = fp
        return fp

    @classmethod
    def get(cls, account_id):
        if account_id and account_id in cls._assigned:
            return cls._assigned[account_id]
        return cls.generate(account_id)

    @classmethod
    def context_kwargs(cls, account_id=None):
        fp = cls.get(account_id)
        return {
            "viewport": fp["viewport"],
            "locale": fp["locale"],
            "timezone_id": fp["timezone"],
            "user_agent": fp["user_agent"],
            "color_scheme": fp["color_scheme"],
            "reduced_motion": fp["reduced_motion"],
            "geolocation": fp["geolocation"],
            "device_scale_factor": fp["device_scale_factor"],
        }

    @classmethod
    def inject_into_pool_entry(cls, account_id):
        fp = cls.get(account_id)
        pool = AccountPool()
        entry = pool.get_by_id(account_id) if account_id else None
        if entry:
            pool.update(account_id, {"fingerprint_v2": fp})

    @classmethod
    def add_init_script(cls, account_id=None):
        fp = cls.get(account_id)
        return AntiDetectionV2.make_script(random.randint(1, 999999))


class ChallengeHandler:
    """Handles Instagram signup challenges — image selection, suspicious login prompts."""
    CHALLENGE_URLS = [
        "challenge",
        "suspicious_login",
        "checkpoint",
        "blocked",
        "confirm_email",
        "challenge_required",
    ]

    @classmethod
    def handle_if_present(cls, page, account, timeout=5):
        try:
            url = page.url.lower()
            if any(c in url for c in cls.CHALLENGE_URLS):
                LOG.info("ChallengeHandler: challenge detected on %s", page.url)
                return cls._resolve(page, account)
        except Exception:
            pass
        # Also check for challenge iframe/modal
        try:
            challenge_selectors = [
                "iframe[src*='challenge']",
                "div[role='dialog']:has-text('Confirm')",
                "div[role='dialog']:has-text('Verify')",
                "div:has-text('Suspicious Login Attempt')",
                "div:has-text('We detected an unusual login attempt')",
                "button:has-text('This Was Me')",
                "button:has-text('It Was Me')",
                "form[action*='challenge']",
                "img[alt*='challenge']",
            ]
            for sel in challenge_selectors:
                el = page.locator(sel).first
                if el.is_visible(timeout=1000):
                    LOG.info("ChallengeHandler: found selector %s", sel)
                    return cls._resolve(page, account)
        except Exception:
            pass
        return False

    @classmethod
    def _resolve(cls, page, account):
        try:
            # Try audio captcha solver first
            if AudioCaptchaSolver.solve_on_page(page):
                return True

            # Try "This Was Me" / "It Was Me" buttons first
            for text in ["This Was Me", "It Was Me", "Confirm", "Continue", "Next"]:
                btn = page.locator(f"button:has-text('{text}')").first
                if btn.is_visible(timeout=2000):
                    btn.click()
                    SmartTiming.sleep_gaussian(3, 1.5, 1.5, 6)
                    LOG.info("ChallengeHandler: clicked %s", text)
                    return True

            # Try image selection challenge
            imgs = page.locator("img[src*='challenge'], div[role='button'] img").all()
            if len(imgs) >= 3:
                to_click = min(random.randint(3, 5), len(imgs))
                selected = random.sample(imgs, to_click)
                for img in selected:
                    try:
                        img.click()
                        SmartTiming.sleep_gaussian(1, 0.5, 0.3, 2)
                    except Exception:
                        continue
                SmartTiming.sleep_gaussian(1.5, 0.5, 0.5, 3)
                submit = page.locator("button[type='submit'], button:has-text('Submit'), button:has-text('Next')").first
                if submit.is_visible(timeout=2000):
                    submit.click()
                    SmartTiming.sleep_gaussian(3, 1.5, 1.5, 6)
                LOG.info("ChallengeHandler: image challenge resolved")
                return True

            # Try email confirmation
            email_input = page.locator("input[name='email'], input[type='email']").first
            if email_input.is_visible(timeout=2000):
                if account and account.persona and hasattr(account.persona, 'email'):
                    email_input.fill(account.persona.email)
                elif account and hasattr(account, 'email'):
                    email_input.fill(account.email)
                SmartTiming.sleep_gaussian(1.5, 0.5, 0.5, 3)
                submit = page.locator("button[type='submit'], button:has-text('Send'), button:has-text('Confirm')").first
                if submit.is_visible(timeout=2000):
                    submit.click()
                    SmartTiming.sleep_gaussian(3, 1.5, 1.5, 6)
                LOG.info("ChallengeHandler: email confirmation submitted")
                return True

            # Try phone number skip
            if EmailOnlyPathFinder.is_phone_required(page):
                if EmailOnlyPathFinder.try_skip_phone(page):
                    return True

            LOG.warning("ChallengeHandler: could not resolve challenge")
            return False
        except Exception as e:
            LOG.warning("ChallengeHandler: resolution error: %s", e)
            return False


class SmartTiming:
    """Human-like timing distributions — Gaussian, Poisson, bounded Pareto."""
    @staticmethod
    def gaussian(mean, std, min_val=0.5, max_val=None):
        v = random.gauss(mean, std)
        v = max(min_val, v)
        if max_val:
            v = min(max_val, v)
        return v

    @staticmethod
    def poisson(lam, min_val=0.3):
        v = random.expovariate(1.0 / lam) if lam > 0 else 0.3
        return max(min_val, v)

    @staticmethod
    def pareto(scale, shape, min_val=0.5, max_val=30):
        v = scale * (random.random() ** (-1.0 / shape))
        return max(min_val, min(max_val, v))

    @staticmethod
    def sleep_gaussian(mean, std, min_val=0.5, max_val=None):
        time.sleep(SmartTiming.gaussian(mean, std, min_val, max_val))

    @staticmethod
    def sleep_poisson(lam, min_val=0.3):
        time.sleep(SmartTiming.poisson(lam, min_val))

    @classmethod
    def random_delay(cls, action_type="generic"):
        """Context-aware delay based on action type."""
        delays = {
            "click": (0.3, 1.2),
            "type": (0.05, 0.15),
            "navigate": (2.0, 4.0),
            "scroll": (0.5, 2.0),
            "follow": (1.5, 4.0),
            "like": (1.0, 3.0),
            "hover": (0.3, 1.5),
            "generic": (0.5, 2.0),
        }
        lo, hi = delays.get(action_type, (0.5, 2.0))
        delay = SmartTiming.gaussian((lo + hi) / 2, (hi - lo) / 3, lo, hi)
        time.sleep(delay)


class AccountAgeManager:
    """Tracks account age and adjusts behavior accordingly — new accounts are gentle."""
    def __init__(self, pool=None):
        self.pool = pool or AccountPool()

    def get_age_hours(self, account_entry):
        created = account_entry.get("created_at") or account_entry.get("added_at") or ""
        try:
            from datetime import datetime
            if isinstance(created, str):
                dt = datetime.fromisoformat(created.replace("Z", "+00:00").replace(" ", "T"))
                return (datetime.now(dt.tzinfo) - dt).total_seconds() / 3600
        except Exception:
            pass
        return 0

    def get_follow_limit(self, account_entry):
        """Returns max follows allowed for this account based on age."""
        age_hours = self.get_age_hours(account_entry)
        if age_hours < 2:
            return 5     # brand new: very gentle
        elif age_hours < 24:
            return 20    # first day
        elif age_hours < 72:
            return 40    # 1-3 days
        elif age_hours < 168:
            return 60    # 3-7 days
        else:
            return 100   # 1+ week: full capacity

    def get_delay_between_follows(self, account_entry):
        """Returns delay between follows based on age."""
        age_hours = self.get_age_hours(account_entry)
        if age_hours < 2:
            return SmartTiming.gaussian(120, 30, 60, 180)   # 1-3 min
        elif age_hours < 24:
            return SmartTiming.gaussian(60, 20, 30, 120)
        elif age_hours < 72:
            return SmartTiming.gaussian(45, 15, 20, 90)
        else:
            return SmartTiming.gaussian(30, 10, 15, 60)

    def get_batch_size(self, account_entry):
        """Returns recommended batch size for this account."""
        age_hours = self.get_age_hours(account_entry)
        if age_hours < 2:
            return random.randint(1, 3)
        elif age_hours < 24:
            return random.randint(3, 8)
        elif age_hours < 72:
            return random.randint(5, 15)
        else:
            return random.randint(10, 25)


class AccountRotationScheduler:
    """Tracks daily per-account limits and rotates which accounts are used."""
    def __init__(self):
        self._daily_usage = {}  # account_id -> {date: count}
        self._pool = AccountPool()

    def _today(self):
        from datetime import date
        return str(date.today())

    def record_follow(self, account_id, count=1):
        today = self._today()
        if account_id not in self._daily_usage:
            self._daily_usage[account_id] = {}
        self._daily_usage[account_id][today] = self._daily_usage[account_id].get(today, 0) + count

    def get_daily_count(self, account_id):
        today = self._today()
        return self._daily_usage.get(account_id, {}).get(today, 0)

    def get_available_accounts(self, platform="instagram", max_per_account=50):
        """Returns accounts sorted by least recently used that haven't hit daily limits."""
        accounts = self._pool.get_all()
        usable = [a for a in accounts
                  if a.get("platform", "").lower() == platform.lower()
                  and a.get("status") in ("active", "fresh")
                  and a.get("cookies", {}).get("sessionid")]
        # Sort by daily count (ascending) so we use fresh accounts first
        usable.sort(key=lambda a: self.get_daily_count(a.get("id", "")))
        # Filter to those under limit
        usable = [a for a in usable if self.get_daily_count(a.get("id", "")) < max_per_account]
        return usable

    def best_account(self, platform="instagram"):
        """Returns the single best account for next action."""
        available = self.get_available_accounts(platform)
        if not available:
            return None
        return available[0]

    def can_follow(self, account_entry, max_per_account=50):
        aid = account_entry.get("id", "")
        return self.get_daily_count(aid) < max_per_account


class FollowPatternRandomizer:
    """Varies follow behavior to avoid detection patterns."""
    def __init__(self):
        self._last_follow_times = {}  # account_id -> [timestamps]

    def should_follow_now(self, account_entry):
        """Implements time-of-day and day-of-week awareness."""
        hour = time.localtime().tm_hour
        # Avoid 3-6 AM (bot hours), prefer 10-22 (human hours)
        if 3 <= hour < 6:
            if random.random() < 0.7:
                LOG.info("FollowPattern: avoiding bot-hour 3-6 AM, skipping")
                return False
        # Weekend vs weekday
        is_weekend = time.localtime().tm_wday >= 5
        if is_weekend:
            if random.random() < 0.15:  # 15% random skip on weekends
                LOG.info("FollowPattern: weekend random skip")
                return False
        return True

    def batch_pacing(self, total_targets, age_hours=0):
        """Returns randomized batch sizes that sum to total_targets, with natural pacing."""
        batches = []
        remaining = total_targets
        max_batch = 15 if age_hours < 24 else 30
        while remaining > 0:
            batch = random.randint(1, min(max_batch, remaining))
            batches.append(batch)
            remaining -= batch
            if remaining > 0:
                # Insert pauses between batches
                max_batch = max(3, max_batch - random.randint(0, 2))
        random.shuffle(batches)  # vary order within reason
        return batches

    def inter_follow_delay(self, follow_number, total_in_session):
        """Progressive delay: later follows have longer gaps."""
        base = random.uniform(15, 45)
        progress = follow_number / max(total_in_session, 1)
        if progress > 0.7:
            base *= 1.5
        elif progress > 0.9:
            base *= 2
        jitter = random.uniform(-5, 10)
        return max(10, base + jitter)

    def record_follow(self, account_id):
        now = time.time()
        if account_id not in self._last_follow_times:
            self._last_follow_times[account_id] = []
        self._last_follow_times[account_id].append(now)
        # Keep only last 100 timestamps
        if len(self._last_follow_times[account_id]) > 100:
            self._last_follow_times[account_id] = self._last_follow_times[account_id][-100:]

    def follow_rate_safe(self, account_id, max_per_hour=30, max_per_day=200):
        """Check if account is following at a safe rate."""
        now = time.time()
        times = self._last_follow_times.get(account_id, [])
        # Count in last hour
        in_last_hour = sum(1 for t in times if now - t < 3600)
        in_last_day = sum(1 for t in times if now - t < 86400)
        return in_last_hour < max_per_hour and in_last_day < max_per_day


# Enhanced ProxyChain with multi-WARP and TOR rotation
class ProxyChainUltimate(ProxyChain):
    """Extends ProxyChain with multi-WARP rotation and TOR circuit rotation."""
    def __init__(self):
        self.multi_warp = MultiWARPRotator()
        self.tor_ctrl = TORController()
        super().__init__()

    def _detect_available(self):
        super()._detect_available()
        # Don't override; we use multi_warp separately

    def get_proxy_args(self):
        # Priority: Multi-WARP > Tor > Privoxy/Psiphon
        warp_args = self.multi_warp.next_proxy_args()
        if warp_args:
            return warp_args
        return super().get_proxy_args()

    def rotate_tor(self):
        return self.tor_ctrl.new_identity()

    def describe(self):
        parts = []
        warp_desc = self.multi_warp.describe()
        if "No" not in warp_desc:
            parts.append(warp_desc)
        base_desc = super().describe()
        if "No" not in base_desc:
            parts.append(base_desc)
        if self.tor_ctrl.available:
            parts.append("TOR circuit rotation: available")
        return " | ".join(parts) if parts else "No proxy services detected"


# ============================================================
# ZERO-COST CAPTCHA, SMS, AND EMAIL-ONLY PATH SOLUTIONS
# ============================================================

class AudioCaptchaSolver:
    """Solves reCAPTCHA v2 audio challenges using free Google Speech Recognition.
    Falls back to IP rotation if audio solving fails."""
    
    @classmethod
    def solve_on_page(cls, page, max_attempts=3):
        """Detects captcha on page and attempts audio-based solving."""
        for attempt in range(max_attempts):
            try:
                # Find the captcha iframe
                captcha_iframe = page.locator("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[title*='captcha']").first
                if not captcha_iframe.is_visible(timeout=2000):
                    return False  # No captcha found
                
                # Try audio button within the captcha iframe
                audio_btn = captcha_iframe.content_frame().locator("#recaptcha-audio-button, button[aria-label*='audio'], button:has(svg[alt*='audio'])").first
                if audio_btn.is_visible(timeout=2000):
                    audio_btn.click()
                    time.sleep(random.uniform(2, 4))
                    
                    # Try free speech recognition
                    result = cls._transcribe_audio(captcha_iframe.content_frame())
                    if result:
                        # Submit the transcribed text
                        audio_response = captcha_iframe.content_frame().locator("#audio-response, input#audio-response, textarea").first
                        if audio_response.is_visible(timeout=2000):
                            audio_response.fill(result)
                            time.sleep(0.5)
                            verify_btn = captcha_iframe.content_frame().locator("#recaptcha-verify-button, button:has-text('Verify')").first
                            if verify_btn.is_visible(timeout=2000):
                                verify_btn.click()
                                time.sleep(random.uniform(2, 4))
                                LOG.info("AudioCaptchaSolver: solved captcha via audio")
                                return True
                
                # If audio failed, try clicking the checkbox with human-like movement
                checkbox = captcha_iframe.content_frame().locator(".recaptcha-checkbox-border, #recaptcha-anchor").first
                if checkbox.is_visible(timeout=2000):
                    bx = checkbox.bounding_box()
                    if bx:
                        page.mouse.move(bx["x"] + random.uniform(5, bx["width"]-5),
                                        bx["y"] + random.uniform(5, bx["height"]-5),
                                        steps=random.randint(8, 15))
                        time.sleep(random.uniform(0.3, 0.8))
                        page.mouse.click(bx["x"] + bx["width"]/2, bx["y"] + bx["height"]/2)
                        time.sleep(random.uniform(2, 4))
                        LOG.info("AudioCaptchaSolver: clicked captcha checkbox")
                        return True
                        
                return False
            except Exception as e:
                LOG.warning("AudioCaptchaSolver attempt %d: %s", attempt + 1, e)
                time.sleep(2)
        return False
    
    @classmethod
    def _transcribe_audio(cls, captcha_frame):
        """Download audio and transcribe using free Google Speech Recognition."""
        try:
            # Find audio source in the captcha frame
            audio_src = captcha_frame.locator("#audio-source, audio source, a[href*='audio']").first
            src_url = audio_src.get_attribute("src", timeout=2000) if audio_src.is_visible(timeout=2000) else None
            if not src_url:
                return None
            
            # Download the audio
            r = requests.get(src_url, timeout=15)
            if r.status_code != 200:
                return None
            
            # Try to use speech_recognition (free, uses Google API)
            try:
                import io
                import speech_recognition as sr
                recognizer = sr.Recognizer()
                with io.BytesIO(r.content) as audio_file:
                    with sr.AudioFile(audio_file) as source:
                        audio_data = recognizer.record(source)
                        text = recognizer.recognize_google(audio_data)
                        # Extract only digits/letters
                        cleaned = re.sub(r'[^0-9A-Za-z]', '', text)
                        if cleaned and len(cleaned) >= 4:
                            LOG.info("AudioCaptchaSolver: transcribed '%s' → '%s'", text, cleaned)
                            return cleaned
            except ImportError:
                LOG.info("AudioCaptchaSolver: speech_recognition not installed, skipping audio")
            except Exception as e:
                LOG.warning("AudioCaptchaSolver: speech recognition error: %s", e)
            
            return None
        except Exception as e:
            LOG.warning("AudioCaptchaSolver: _transcribe_audio error: %s", e)
            return None


class GoogleVoiceSMS:
    """Free US SMS via Google Voice — scrapes the Google Voice web interface.
    Requires a Google account with a Google Voice number (free to set up).
    Stores credentials in env or config."""
    
    GV_URL = "https://voice.google.com"
    
    def __init__(self):
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
        })
        self._gv_number = None
        self._cookies_loaded = False
    
    def is_configured(self):
        """Check if Google Voice credentials are available."""
        gv_email = os.environ.get("GOOGLE_VOICE_EMAIL", "")
        gv_pass = os.environ.get("GOOGLE_VOICE_PASSWORD", "")
        return bool(gv_email and gv_pass)
    
    def get_number(self):
        """Returns the Google Voice number for SMS receiving."""
        if self._gv_number:
            return self._gv_number
        if not self.is_configured():
            return None
        try:
            # Use Google Voice's API endpoint to get user info
            r = self._session.get(
                f"{self.GV_URL}/u/0/api/account?alt=json",
                timeout=15,
            )
            if r.status_code == 200:
                data = r.json()
                num = data.get("phoneNumber") or data.get("primaryPhoneNumber") or data.get("account", {}).get("phoneNumber")
                if num:
                    self._gv_number = num
                    LOG.info("GoogleVoice: using number %s", num)
                    return num
        except Exception:
            pass
        return None
    
    def wait_for_code(self, number, timeout=180, poll=10):
        """Poll Google Voice for new SMS messages containing verification codes."""
        deadline = time.time() + timeout
        seen_ids = set()
        while time.time() < deadline:
            try:
                r = self._session.get(
                    f"{self.GV_URL}/u/0/api/messages?alt=json&limit=10",
                    timeout=15,
                )
                if r.status_code == 200:
                    data = r.json()
                    messages = data.get("messages", []) if isinstance(data, dict) else []
                    for msg in messages:
                        msg_id = msg.get("id", "")
                        if msg_id in seen_ids:
                            continue
                        seen_ids.add(msg_id)
                        text = msg.get("text", "") or ""
                        # Extract Instagram verification code pattern
                        code_match = re.search(r'(\d{4,8})', text)
                        if code_match and ("Instagram" in text or "insta" in text.lower() or "verification" in text.lower() or "code" in text.lower()):
                            code = code_match.group(1)
                            LOG.info("GoogleVoice: found code %s", code)
                            return code
            except Exception:
                pass
            time.sleep(poll + random.uniform(0, 5))
        return None


class EmailOnlyPathFinder:
    """Detects when Instagram's signup flow allows email-only registration
    and routes around phone number requirements."""
    
    @classmethod
    def is_phone_required(cls, page):
        """Check if the current page requires phone input."""
        phone_selectors = [
            "h2:has-text('Add Phone Number')", "h1:has-text('Phone')",
            "h2:has-text('Confirm Phone')", "input[type='tel']",
            "input[name='phone_number']", "h2:has-text('phone number')",
        ]
        for sel in phone_selectors:
            try:
                if page.locator(sel).first.is_visible(timeout=1000):
                    return True
            except Exception:
                continue
        return False
    
    @classmethod
    def try_skip_phone(cls, page):
        """Attempt to skip the phone screen via various methods."""
        skip_methods = [
            # Method 1: Click skip/not now buttons
            lambda p: p.locator("button:has-text('Skip'), button:has-text('Not Now'), button:has-text('Maybe Later')").first.click(timeout=2000),
            # Method 2: Navigate away and back
            lambda p: p.goto("https://www.instagram.com/accounts/signup/?skip_phone=true", timeout=30000, wait_until="domcontentloaded"),
            # Method 3: Go to email signup directly
            lambda p: p.goto("https://www.instagram.com/accounts/signup/email/", timeout=30000, wait_until="domcontentloaded"),
            # Method 4: Mobile email-only path
            lambda p: p.goto("https://m.instagram.com/accounts/signup/email/", timeout=30000, wait_until="domcontentloaded"),
        ]
        for i, method in enumerate(skip_methods):
            try:
                method(page)
                SmartTiming.sleep_gaussian(3, 1.5, 1.5, 6)
                if not cls.is_phone_required(page):
                    LOG.info("EmailOnlyPathFinder: skip method %d worked", i + 1)
                    return True
            except Exception as e:
                LOG.debug("EmailOnlyPathFinder: skip method %d failed: %s", i + 1, e)
                continue
        LOG.warning("EmailOnlyPathFinder: all skip methods failed")
        return False
    
    @classmethod
    def find_email_only_signup_url(cls):
        """Try different signup URLs that prioritize email."""
        urls = [
            "https://www.instagram.com/accounts/signup/",
            "https://www.instagram.com/accounts/signup/?source=email",
            "https://m.instagram.com/accounts/signup/",
            "https://m.instagram.com/accounts/signup/?source=email",
            "https://www.instagram.com/accounts/signup/email/",
        ]
        return random.choice(urls)


# Initialize all upgrade globals
proxy_chain_ultimate = ProxyChainUltimate()
multi_warp = MultiWARPRotator()
tor_ctrl = TORController()
fallback_mail = FallbackMailProvider()
cookie_monitor = CookieHealthMonitor()
challenge_handler = ChallengeHandler()
smart_timing = SmartTiming()
age_manager = AccountAgeManager()
rotation_scheduler = AccountRotationScheduler()
follow_randomizer = FollowPatternRandomizer()
audio_captcha_solver = AudioCaptchaSolver()
google_voice = GoogleVoiceSMS()
email_path_finder = EmailOnlyPathFinder()

# Override original globals with upgraded versions
proxy_chain = proxy_chain_ultimate
adaptive_limiter = AdaptiveRateLimitHandler()
class EventBus:
    """Thread-safe event streaming bus for live agent viewer."""
    def __init__(self):
        self._lock = threading.Lock()
        self._events = {}
        self._sse_queues = {}
        self._max_per_agent = 500

    def publish(self, agent_id, event_type, data):
        event = {
            "agent_id": agent_id,
            "type": event_type,
            "data": data,
            "ts": time.time(),
        }
        with self._lock:
            if agent_id not in self._events:
                self._events[agent_id] = []
            self._events[agent_id].append(event)
            if len(self._events[agent_id]) > self._max_per_agent:
                self._events[agent_id].pop(0)
            for q in list(self._sse_queues.values()):
                try:
                    q.put_nowait(event)
                except queue.Full:
                    pass
        return event

    def subscribe(self, client_id):
        q = queue.Queue(maxsize=500)
        with self._lock:
            self._sse_queues[client_id] = q
        return q

    def unsubscribe(self, client_id):
        with self._lock:
            self._sse_queues.pop(client_id, None)

    def get_events(self, agent_id=None, limit=100):
        with self._lock:
            if agent_id:
                return list(self._events.get(agent_id, []))[-limit:]
            all_events = []
            for evts in self._events.values():
                all_events.extend(evts)
            all_events.sort(key=lambda e: e["ts"])
            return all_events[-limit:]

    def get_active_agents(self):
        with self._lock:
            return sorted(self._events.keys())

    def clear(self, agent_id=None):
        with self._lock:
            if agent_id:
                self._events.pop(agent_id, None)
            else:
                self._events.clear()

event_bus = EventBus()

antidetection_v2 = AntiDetectionV2()
warmup_engine_global = WarmupEngine

nest = Nest()
