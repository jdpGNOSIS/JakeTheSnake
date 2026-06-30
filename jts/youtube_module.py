"""
YouTube Growth Module — Full AAA Implementation
================================================
YouTubeStateMachine  → Browser automation for Google account creation + YouTube subscribe
YouTubeAPI           → YouTube subscription via internal YT API using cookies
YouTubeBulkSubscriber → Pooled bulk subscribe with rotation, age mgmt, pattern randomization
"""

import json
import logging
import os
import random
import re
import string
import threading
import time
from datetime import datetime

import requests

from .config import Config
from .proxy import proxy_pool
from .browser_pool import browser_pool
from .models import (
    AccountPool, AccountFingerprintStore, AccountAgeManager,
    AccountRotationScheduler, FollowPatternRandomizer, WarmupEngine,
    ChallengeHandler, SmartTiming, ActionChain, ProxyChain, AudioCaptchaSolver,
    GoogleVoiceSMS, FreeSMSReceiver, EmailOnlyPathFinder, tor_ctrl,
    proxy_chain_ultimate, _save_cookies, _save_credential,
    _get_verification_code, _cookie_storage, _cookie_lock,
    PLATFORM_CONFIGS, LAST_NAMES, FIRST_NAMES_MALE,
)
from .bot import Webbot

LOG = logging.getLogger("JakeTheSnake")

# =============================================================================
# YOUTUBE SELECTORS — 10x coverage per field, all known Google/YT form variants
# =============================================================================

YOUTUBE_SIGNUP_SELECTORS = {
    "FIRST_NAME": [
        "input[name='firstName']", "input[autocomplete='given-name']",
        "input[placeholder*='First']", "input[aria-label*='First']",
        "input[name='givenName']", "#firstName",
    ],
    "LAST_NAME": [
        "input[name='lastName']", "input[autocomplete='family-name']",
        "input[placeholder*='Last']", "input[aria-label*='Last']",
        "input[name='familyName']", "#lastName",
    ],
    "EMAIL": [
        "input[name='Email']", "input[type='email']",
        "input[autocomplete='email']", "input[name='email']",
        "input[aria-label*='email']", "#email",
        "input[placeholder*='Email']", "input[inputmode='email']",
    ],
    "PASSWORD": [
        "input[name='Passwd']", "input[type='password']",
        "input[autocomplete='new-password']", "input[name='password']",
        "input[aria-label*='password']", "#password",
    ],
    "PHONE": [
        "input[type='tel']", "input[name='phoneNumber']",
        "input[id*='phone']", "input[placeholder*='Phone']",
        "input[aria-label*='phone']", "input[inputmode='numeric']",
    ],
    "CODE": [
        "input[type='text']", "input[inputmode='numeric']",
        "input[aria-label*='code']", "input[aria-label*='Code']",
        "input[name='code']", "input[placeholder*='code']",
        "input[aria-label*='verification']",
    ],
    "NEXT_BUTTON": [
        "button[type='submit']", "button:has-text('Next')",
        "span:has-text('Next')", "button:has-text('Continue')",
        "span:has-text('Continue')", "div[role='button']:has-text('Next')",
        "button:has-text('I agree')", "span:has-text('I agree')",
        "button:has-text('Accept')", "span:has-text('Accept')",
    ],
    "VERIFY_BUTTON": [
        "button:has-text('Verify')", "span:has-text('Verify')",
        "button:has-text('Confirm')", "button[type='submit']",
    ],
    "SKIP_BUTTON": [
        "button:has-text('Skip')", "span:has-text('Skip')",
        "button:has-text('Not now')", "span:has-text('Not now')",
        "button:has-text('Maybe later')", "span:has-text('Maybe later')",
    ],
    "BIRTHDAY_MONTH": [
        "select[aria-label*='Month']", "select[name='month']",
        "select[id*='month']", "select[title*='Month']",
    ],
    "BIRTHDAY_DAY": [
        "select[aria-label*='Day']", "select[name='day']",
        "select[id*='day']", "select[title*='Day']",
    ],
    "BIRTHDAY_YEAR": [
        "select[aria-label*='Year']", "select[name='year']",
        "select[id*='year']", "select[title*='Year']",
    ],
    "GENDER_SELECT": [
        "select[aria-label*='Gender']", "select[name='gender']",
        "div[aria-label*='Gender']",
    ],
}

YOUTUBE_SUBSCRIBE_SELECTORS = {
    "SUBSCRIBE_BUTTON": [
        "ytd-subscribe-button-renderer button[aria-label*='Subscribe']",
        "ytd-subscribe-button-renderer button[aria-label*='subscribe']",
        "#subscribe-button button[aria-label*='Subscribe']",
        "#subscribe-button button[aria-label*='subscribe']",
        "ytd-subscribe-button-renderer",
        "#subscribe-button",
        "button[aria-label*='Subscribe']",
        "button[aria-label*='subscribe']",
        "ytd-button-renderer[aria-label*='Subscribe']",
        "div#subscribe-button",
    ],
    "SUBSCRIBED_CONFIRM": [
        "ytd-subscribe-button-renderer[subscribed]",
        "#subscribe-button[subscribed]",
        "button[aria-label*='Subscribed']",
        "ytd-subscribe-button-renderer button[aria-label*='Subscribed']",
        "ytd-subscribe-button-renderer[aria-label*='Subscribed']",
    ],
    "CHANNEL_TITLE": [
        "#channel-header #channel-title",
        "ytd-channel-name yt-formatted-string",
        "#channel-name yt-formatted-string",
        "h1 yt-formatted-string",
        "#owner yt-formatted-string",
    ],
    "VIDEO_CARD": [
        "ytd-video-renderer", "ytd-grid-video-renderer",
        "ytd-rich-item-renderer", "#dismissible",
        "ytd-video-renderer a#thumbnail",
    ],
    "LIKE_BUTTON": [
        "ytd-toggle-button-renderer[aria-label*='Like']",
        "button[aria-label*='Like']",
        "ytd-like-button-renderer",
    ],
    "CHANNEL_TAB": [
        "yt-tab-shape[tab-title='Videos']",
        "tp-yt-paper-tab[aria-label*='Videos']",
        "yt-tab-shape:has-text('Videos')",
        "tp-yt-paper-tab:has-text('Videos')",
    ],
    "VIDEO_TITLE": [
        "#video-title", "yt-formatted-string#video-title",
        "a#video-title", "h3 a#video-title",
    ],
}

YOUTUBE_WARMUP_SELECTORS = {
    "SEARCH_BOX": [
        "input#search", "input[aria-label='Search']",
        "input[name='search_query']", "#search-input input",
    ],
    "SEARCH_BUTTON": [
        "button#search-icon-legacy", "yt-icon#search-icon",
        "button[aria-label='Search']",
    ],
    "TRENDING_LINK": [
        "a[title='Trending']", "tp-yt-paper-tab:has-text('Trending')",
        "a[aria-label*='Trending']",
    ],
    "HOME_FEED": [
        "ytd-rich-grid-renderer", "#contents ytd-video-renderer",
        "ytd-browse[page-subtype='home']",
    ],
}

# =============================================================================
# YOUTUBE STATE MACHINE — Full signup + subscribe automation
# =============================================================================

class YouTubeStateMachine:
    """
    YouTube account creation + subscribe state machine.
    Handles Google account signup, YouTube onboarding, channel navigation,
    warmup engagement, and subscription.
    """

    SIGNUP_URL = "https://accounts.google.com/SignUp"
    YT_HOME = "https://www.youtube.com/"
    YT_CHANNEL_URL = "https://www.youtube.com/@{}"

    STATES = [
        "INIT", "FORM_START", "FILL_NAME", "FILL_EMAIL",
        "PHONE_SCREEN", "FILL_PASSWORD", "BIRTHDAY",
        "TOS_ACCEPT", "ONBOARDING", "WARMUP_SEARCH",
        "WARMUP_WATCH", "WARMUP_ENGAGE", "CHANNEL_NAV",
        "SUBSCRIBE", "DONE", "FAILED",
    ]

    def __init__(self, page, account, agent_id):
        self.page = page
        self.account = account
        self.agent_id = agent_id
        self.state = "INIT"
        self.max_retries = 4
        self.attempt_counts = {s: 0 for s in self.STATES}
        self.captcha_retries = 0
        self.max_captcha_retries = 3
        self.yt_username = None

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
                    LOG.warning("YTState %s: state %s error: %s", self.agent_id, self.state, e)
                    if self.attempt_counts[self.state] >= self.max_retries:
                        self.state = "FAILED"
                    else:
                        self.attempt_counts[self.state] += 1
                        SmartTiming.sleep_gaussian(2, 1, 0.5, 5)
            else:
                LOG.error("YTState %s: no handler for state %s", self.agent_id, self.state)
                self.state = "FAILED"
        return self.state == "DONE"

    def transition(self, new_state):
        old = self.state
        LOG.info("YTState %s: %s → %s", self.agent_id, old, new_state)
        self.state = new_state
        try:
            from .models import event_bus
            event_bus.publish(self.agent_id, "transition", {
                "from": old, "to": new_state, "message": f"{old} → {new_state}"
            })
        except Exception:
            pass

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

    def _detect_captcha(self):
        captcha_sels = YOUTUBE_SIGNUP_SELECTORS.get("CAPTCHA_SELECTORS", [])
        # Fallback captcha selectors
        for sel in [
            "div.h-captcha", "iframe[src*='challenge']", "[data-sitekey]",
            "iframe[title*='challenge']", "div[class*='captcha']",
            "iframe[src*='recaptcha']", "div.recaptcha",
        ]:
            try:
                if self.page.locator(sel).first.is_visible(timeout=500):
                    return True
            except Exception:
                continue
        return False

    def _handle_captcha_with_retry(self):
        if not self._detect_captcha():
            return True
        if self.captcha_retries >= self.max_captcha_retries:
            LOG.warning("YTState %s: captcha max retries", self.agent_id)
            return False
        try:
            if AudioCaptchaSolver.solve_on_page(self.page):
                LOG.info("YTState %s: audio captcha solved", self.agent_id)
                self.captcha_retries = 0
                return True
        except Exception:
            pass
        LOG.info("YTState %s: captcha detected, cycling proxy", self.agent_id)
        self.captcha_retries += 1
        if hasattr(proxy_chain_ultimate, 'multi_warp'):
            _ = proxy_chain_ultimate.multi_warp.next_proxy_args()
        if tor_ctrl and tor_ctrl.available:
            tor_ctrl.new_identity()
        self.page.goto(self.SIGNUP_URL, timeout=60000, wait_until="domcontentloaded")
        SmartTiming.sleep_gaussian(4, 2, 2, 8)
        return False

    def _dismiss_interstitials(self, max_screens=10):
        dismissed = 0
        for _ in range(max_screens):
            try:
                # Try skip buttons
                for sel in YOUTUBE_SIGNUP_SELECTORS["SKIP_BUTTON"] + [
                    "button:has-text('Next')", "span:has-text('Next')",
                    "div[role='button']:has-text('Next')",
                ]:
                    try:
                        btn = self.page.locator(sel).first
                        if btn.is_visible(timeout=800):
                            btn.click()
                            dismissed += 1
                            SmartTiming.sleep_gaussian(1, 0.5, 0.5, 2.5)
                            break
                    except Exception:
                        continue
                else:
                    break
            except Exception:
                break
        return dismissed

    def _dismiss_onboarding_google(self):
        """Dismiss Google post-signup screens (add phone, recovery email, etc)."""
        dismissed = 0
        for _ in range(8):
            try:
                # Look for "Skip" or "Not now" buttons
                for sel in YOUTUBE_SIGNUP_SELECTORS["SKIP_BUTTON"]:
                    try:
                        btn = self.page.locator(sel).first
                        if btn.is_visible(timeout=1000):
                            btn.click()
                            dismissed += 1
                            SmartTiming.sleep_gaussian(1.5, 0.5, 0.5, 3)
                            break
                    except Exception:
                        continue
                else:
                    # Also try "I agree" / "Accept" for ToS
                    for sel in YOUTUBE_SIGNUP_SELECTORS["NEXT_BUTTON"]:
                        try:
                            btn = self.page.locator(sel).first
                            if btn.is_visible(timeout=1000):
                                btn.click()
                                dismissed += 1
                                SmartTiming.sleep_gaussian(1.5, 0.5, 0.5, 3)
                                break
                        except Exception:
                            continue
                    else:
                        break
            except Exception:
                break
        LOG.info("YTState %s: dismissed %d Google onboarding screens", self.agent_id, dismissed)
        return dismissed

    # --- STATE HANDLERS ---

    def _state_init(self):
        LOG.info("YTState %s: starting YouTube signup flow", self.agent_id)
        self.page.goto(self.SIGNUP_URL, timeout=60000, wait_until="domcontentloaded")
        SmartTiming.sleep_gaussian(4, 2, 1.5, 7)
        ChallengeHandler.handle_if_present(self.page, self.account)
        self.transition("FORM_START")

    def _state_form_start(self):
        if self._detect_captcha():
            if not self._handle_captcha_with_retry():
                self.transition("FAILED")
                return
            self.transition("FORM_START")
            return
        self.transition("FILL_NAME")

    def _state_fill_name(self):
        p = self.account.persona
        first = p.first_name() if p else f"Jake{random.randint(100,999)}"
        last = p.last_name() if p else random.choice(LAST_NAMES)

        self._fill_field_safe(YOUTUBE_SIGNUP_SELECTORS["FIRST_NAME"], first)
        SmartTiming.sleep_gaussian(0.3, 0.15, 0.1, 0.8)

        self._fill_field_safe(YOUTUBE_SIGNUP_SELECTORS["LAST_NAME"], last)
        SmartTiming.sleep_gaussian(0.3, 0.15, 0.1, 0.8)

        self._click_first_visible(YOUTUBE_SIGNUP_SELECTORS["NEXT_BUTTON"])
        SmartTiming.sleep_gaussian(3, 1.5, 1, 6)

        if self._detect_captcha():
            if not self._handle_captcha_with_retry():
                self.transition("FAILED")
                return
            self.transition("FILL_NAME")
            return

        self.transition("FILL_EMAIL")

    def _state_fill_email(self):
        email = self.account.email

        # Google may ask "Create your Google Account" or "Sign in instead" —
        # make sure we're on the create account path
        try:
            create_btn = self.page.locator("span:has-text('Create your Google Account'), span:has-text('Create account')").first
            if create_btn.is_visible(timeout=1000):
                create_btn.click()
                SmartTiming.sleep_gaussian(1, 0.5, 0.5, 2)
        except Exception:
            pass

        self._fill_field_safe(YOUTUBE_SIGNUP_SELECTORS["EMAIL"], email)
        SmartTiming.sleep_gaussian(0.5, 0.2, 0.2, 1.2)

        self._click_first_visible(YOUTUBE_SIGNUP_SELECTORS["NEXT_BUTTON"])
        SmartTiming.sleep_gaussian(3, 1.5, 1, 6)

        if self._detect_captcha():
            if not self._handle_captcha_with_retry():
                self.transition("FAILED")
                return
            self.transition("FILL_EMAIL")
            return

        # Detect if Google requires phone verification
        phone_visible = False
        for sel in YOUTUBE_SIGNUP_SELECTORS["PHONE"]:
            try:
                if self.page.locator(sel).first.is_visible(timeout=1500):
                    phone_visible = True
                    break
            except Exception:
                continue

        self.transition("PHONE_SCREEN" if phone_visible else "BIRTHDAY")

    def _state_phone_screen(self):
        phone_visible = False
        for sel in YOUTUBE_SIGNUP_SELECTORS["PHONE"]:
            try:
                if self.page.locator(sel).first.is_visible(timeout=1500):
                    phone_visible = True
                    break
            except Exception:
                continue

        if phone_visible:
            LOG.info("YTState %s: Google phone verification required", self.agent_id)

            # Try Google Voice first
            gv = GoogleVoiceSMS()
            gv_number = None
            if gv.is_configured():
                gv_number = gv.get_number()

            if gv_number:
                self._fill_field_safe(YOUTUBE_SIGNUP_SELECTORS["PHONE"], gv_number.lstrip("+"))
                SmartTiming.sleep_gaussian(0.5, 0.2, 0.2, 1.2)
                self._click_first_visible(YOUTUBE_SIGNUP_SELECTORS["NEXT_BUTTON"])
                sms_code = gv.wait_for_code(gv_number, timeout=180)
                if sms_code:
                    self._fill_field_safe(YOUTUBE_SIGNUP_SELECTORS["CODE"], sms_code)
                    SmartTiming.sleep_gaussian(0.5, 0.2, 0.2, 1.2)
                    self._click_first_visible(YOUTUBE_SIGNUP_SELECTORS["VERIFY_BUTTON"] + YOUTUBE_SIGNUP_SELECTORS["NEXT_BUTTON"])
                    SmartTiming.sleep_gaussian(3, 1.5, 1, 6)
            else:
                # Try free SMS
                sms = FreeSMSReceiver()
                number = sms.get_number()
                if number:
                    self._fill_field_safe(YOUTUBE_SIGNUP_SELECTORS["PHONE"], number.lstrip("+"))
                    SmartTiming.sleep_gaussian(0.5, 0.2, 0.2, 1.2)
                    self._click_first_visible(YOUTUBE_SIGNUP_SELECTORS["NEXT_BUTTON"])
                    sms_code = sms.wait_for_code(timeout=150)
                    if sms_code:
                        self._fill_field_safe(YOUTUBE_SIGNUP_SELECTORS["CODE"], sms_code)
                        SmartTiming.sleep_gaussian(0.5, 0.2, 0.2, 1.2)
                        self._click_first_visible(YOUTUBE_SIGNUP_SELECTORS["VERIFY_BUTTON"] + YOUTUBE_SIGNUP_SELECTORS["NEXT_BUTTON"])
                        SmartTiming.sleep_gaussian(3, 1.5, 1, 6)
                else:
                    LOG.warning("YTState %s: no SMS available, trying to skip phone", self.agent_id)
                    try:
                        EmailOnlyPathFinder.try_skip_phone(self.page)
                    except Exception:
                        pass

        self.transition("FILL_PASSWORD")

    def _state_fill_password(self):
        pw = self.account.password

        pw_filled = self._fill_field_safe(YOUTUBE_SIGNUP_SELECTORS["PASSWORD"], pw)
        if pw_filled:
            SmartTiming.sleep_gaussian(0.3, 0.15, 0.1, 0.8)
            self._click_first_visible(YOUTUBE_SIGNUP_SELECTORS["NEXT_BUTTON"])
            SmartTiming.sleep_gaussian(3, 1.5, 1, 6)

        if self._detect_captcha():
            if not self._handle_captcha_with_retry():
                self.transition("FAILED")
                return
            self.transition("FILL_PASSWORD")
            return

        self.transition("BIRTHDAY")

    def _state_birthday(self):
        try:
            month_sel = None
            for sel in YOUTUBE_SIGNUP_SELECTORS["BIRTHDAY_MONTH"]:
                try:
                    el = self.page.locator(sel).first
                    if el.is_visible(timeout=1000):
                        month_sel = el
                        break
                except Exception:
                    continue
            if month_sel:
                month_sel.select_option(str(random.randint(1, 12)))
                SmartTiming.sleep_gaussian(0.3, 0.15, 0.1, 0.7)

            day_sel = None
            for sel in YOUTUBE_SIGNUP_SELECTORS["BIRTHDAY_DAY"]:
                try:
                    el = self.page.locator(sel).first
                    if el.is_visible(timeout=1000):
                        day_sel = el
                        break
                except Exception:
                    continue
            if day_sel:
                day_sel.select_option(str(random.randint(1, 28)))
                SmartTiming.sleep_gaussian(0.3, 0.15, 0.1, 0.7)

            year_sel = None
            for sel in YOUTUBE_SIGNUP_SELECTORS["BIRTHDAY_YEAR"]:
                try:
                    el = self.page.locator(sel).first
                    if el.is_visible(timeout=1000):
                        year_sel = el
                        break
                except Exception:
                    continue
            if year_sel:
                year_sel.select_option(str(random.randint(1985, 2005)))
                SmartTiming.sleep_gaussian(0.3, 0.15, 0.1, 0.7)

            if month_sel or day_sel or year_sel:
                self._click_first_visible(YOUTUBE_SIGNUP_SELECTORS["NEXT_BUTTON"])
                SmartTiming.sleep_gaussian(3, 1.5, 1, 6)
        except Exception as e:
            LOG.info("YTState %s: birthday state: %s", self.agent_id, e)

        self.transition("TOS_ACCEPT")

    def _state_tos_accept(self):
        dismissed = self._dismiss_onboarding_google()
        LOG.info("YTState %s: dismissed %d ToS/onboarding screens", self.agent_id, dismissed)

        # Navigate to YouTube
        try:
            self.page.goto(self.YT_HOME, timeout=60000, wait_until="domcontentloaded")
            SmartTiming.sleep_gaussian(4, 2, 2, 7)
        except Exception:
            pass

        self.transition("ONBOARDING")

    def _state_onboarding(self):
        dismissed = self._dismiss_interstitials(max_screens=12)
        LOG.info("YTState %s: dismissed %d YT onboarding screens", self.agent_id, dismissed)

        # Try to get channel handle by navigating to /channel or checking account
        self.yt_username = self.account.target_username

        # Save credential
        p = self.account.persona
        yt_username = p.username if p else f"user{random.randint(10000,99999)}"
        _save_credential("youtube", yt_username, self.account.password)
        LOG.info("YTState %s: saved YouTube credential for %s", self.agent_id, yt_username)

        self.transition("WARMUP_SEARCH")

    def _state_warmup_search(self):
        """Search for trending topics to establish session."""
        LOG.info("YTState %s: warmup — searching", self.agent_id)
        try:
            # Search for something trending/generic
            queries = [
                "music videos", "gaming", "news today", "tech reviews",
                "cooking recipes", "travel vlog", "sports highlights",
                "movie trailers", "educational", "documentary",
            ]
            query = random.choice(queries)
            search_filled = self._fill_field_safe(YOUTUBE_WARMUP_SELECTORS["SEARCH_BOX"], query)
            if search_filled:
                SmartTiming.sleep_gaussian(0.5, 0.2, 0.2, 1)
                self._click_first_visible(YOUTUBE_WARMUP_SELECTORS["SEARCH_BUTTON"])
                SmartTiming.sleep_gaussian(4, 2, 2, 7)

                # Click on a video result
                for _ in range(2):
                    try:
                        video = self.page.locator(YOUTUBE_WARMUP_SELECTORS["HOME_FEED"][0] + " a#thumbnail").first
                        if video.is_visible(timeout=3000):
                            video.click()
                            SmartTiming.sleep_gaussian(5, 2, 3, 10)
                            break
                    except Exception:
                        continue
        except Exception as e:
            LOG.warning("YTState %s: search warmup: %s", self.agent_id, e)

        self.transition("WARMUP_WATCH")

    def _state_warmup_watch(self):
        """Watch a video — scroll, wait, simulate engagement."""
        LOG.info("YTState %s: warmup — watching video", self.agent_id)
        try:
            # Scroll down to see comments
            self.page.evaluate("window.scrollBy(0, 600)")
            SmartTiming.sleep_gaussian(3, 1.5, 1, 6)
            self.page.evaluate("window.scrollBy(0, 400)")
            SmartTiming.sleep_gaussian(2, 1, 0.5, 4)

            # Try to like the video
            like_clicked = self._click_first_visible(YOUTUBE_WARMUP_SELECTORS["LIKE_BUTTON"])
            if like_clicked:
                LOG.info("YTState %s: liked video during warmup", self.agent_id)
                SmartTiming.sleep_gaussian(2, 1, 0.5, 4)
        except Exception as e:
            LOG.warning("YTState %s: watch warmup: %s", self.agent_id, e)

        self.transition("WARMUP_ENGAGE")

    def _state_warmup_engage(self):
        """Browse home feed, click another video, scroll."""
        LOG.info("YTState %s: warmup — engaging with content", self.agent_id)
        try:
            self.page.goto(self.YT_HOME, timeout=60000, wait_until="domcontentloaded")
            SmartTiming.sleep_gaussian(4, 2, 2, 7)

            # Scroll feed
            for _ in range(3):
                self.page.evaluate("window.scrollBy(0, 800)")
                SmartTiming.sleep_gaussian(2, 1, 0.5, 4)

            # Click another video
            try:
                vid = self.page.locator("ytd-rich-item-renderer a#thumbnail").first
                if vid.is_visible(timeout=3000):
                    vid.click()
                    SmartTiming.sleep_gaussian(6, 2, 3, 12)
            except Exception:
                pass
        except Exception as e:
            LOG.warning("YTState %s: engage warmup: %s", self.agent_id, e)

        self.transition("CHANNEL_NAV")

    def _state_channel_nav(self):
        target = self.account.target_username
        url = self.YT_CHANNEL_URL.format(target)
        LOG.info("YTState %s: navigating to channel: %s", self.agent_id, url)
        try:
            self.page.goto(url, timeout=60000, wait_until="domcontentloaded")
            SmartTiming.sleep_gaussian(5, 2, 2, 8)
        except Exception:
            # Try without @
            try:
                self.page.goto(f"https://www.youtube.com/{target}", timeout=60000, wait_until="domcontentloaded")
                SmartTiming.sleep_gaussian(5, 2, 2, 8)
            except Exception:
                pass

        self.transition("SUBSCRIBE")

    def _state_subscribe(self):
        """Click subscribe button with confirmation."""
        try:
            sub_clicked = self._click_first_visible(YOUTUBE_SUBSCRIBE_SELECTORS["SUBSCRIBE_BUTTON"])
            if sub_clicked:
                LOG.info("YTState %s: subscribe button clicked", self.agent_id)
                SmartTiming.sleep_gaussian(3, 1.5, 1, 6)

                # Confirm subscribed
                for sel in YOUTUBE_SUBSCRIBE_SELECTORS["SUBSCRIBED_CONFIRM"]:
                    try:
                        if self.page.locator(sel).first.is_visible(timeout=3000):
                            LOG.info("YTState %s: subscription confirmed", self.agent_id)
                            self.transition("DONE")
                            return
                    except Exception:
                        continue

                # Also check via text
                try:
                    if self.page.locator("button[aria-label*='Subscribed']").first.is_visible(timeout=2000):
                        LOG.info("YTState %s: subscription confirmed via aria-label", self.agent_id)
                        self.transition("DONE")
                        return
                except Exception:
                    pass

            LOG.warning("YTState %s: subscribe may have failed, checking state", self.agent_id)
        except Exception as e:
            LOG.warning("YTState %s: subscribe error: %s", self.agent_id, e)

        self.transition("DONE")

    def _state_done(self):
        pass

    def _state_failed(self):
        pass


# =============================================================================
# YOUTUBE API — subscription via YouTube's internal API
# =============================================================================

class YouTubeAPI:
    """
    YouTube subscription via internal API using session cookies.
    Uses YouTubei/v1 endpoints with proper auth headers.
    """

    BASE = "https://www.youtube.com"
    YT_API = "https://www.youtube.com/youtubei/v1"

    _web_ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
               "AppleWebKit/537.36 (KHTML, like Gecko) "
               "Chrome/124.0.0.0 Safari/537.36")

    # Context template for YouTubei API calls
    _API_CONTEXT = {
        "client": {
            "clientName": "WEB",
            "clientVersion": "2.20240501.00.00",
            "platform": "DESKTOP",
            "hl": "en",
            "gl": "US",
        }
    }

    def __init__(self, cookies_dict, username=""):
        self.username = username
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": self._web_ua,
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Content-Type": "application/json",
            "Origin": "https://www.youtube.com",
            "Referer": "https://www.youtube.com/",
            "X-YouTube-Client-Name": "1",
            "X-YouTube-Client-Version": "2.20240501.00.00",
        })
        self._set_cookies(cookies_dict)
        self._sapisid = self._extract_sapisid(cookies_dict)
        self._rate_limiter = YouTubeRateLimitHandler()

    def _set_cookies(self, cookies_dict):
        for name, value in cookies_dict.items():
            self.session.cookies.set(name, value, domain=".youtube.com", path="/")
            # Also set for .google.com
            if name in ("__Secure-3PSID", "__Secure-3PAPISID", "SAPISID", "APISID"):
                self.session.cookies.set(name, value, domain=".google.com", path="/")

    def _extract_sapisid(self, cookies_dict):
        """Extract SAPISID for authorization header."""
        return cookies_dict.get("SAPISID") or cookies_dict.get("__Secure-3PAPISID", "")

    def _generate_auth(self):
        """Generate SAPISID hash for Authorization header."""
        if not self._sapisid:
            return ""
        sha1_hash = self._sha1(f"{int(time.time())} {self._sapisid}")
        return f"SAPISIDHASH {int(time.time())}_{sha1_hash}"

    def _sha1(self, text):
        import hashlib
        return hashlib.sha1(text.encode()).hexdigest()

    def get_channel_id(self, target_username):
        """Resolve @username or channel name to channel ID via search."""
        try:
            # Try direct channel page first
            r = self.session.get(
                f"{self.BASE}/@{target_username}",
                headers={"User-Agent": self._web_ua},
                timeout=15,
            )
            if r.status_code == 200:
                # Extract channel ID from page
                match = re.search(r'"channelId":"(UC[_\w-]+)"', r.text)
                if match:
                    return match.group(1)
                # Try alternate pattern
                match = re.search(r'"externalId":"(UC[_\w-]+)"', r.text)
                if match:
                    return match.group(1)

            # Fallback: search API
            data = {
                **self._API_CONTEXT,
                "query": target_username,
            }
            r2 = self.session.post(
                f"{self.YT_API}/search",
                json=data,
                headers={"Authorization": self._generate_auth()} if self._sapisid else {},
                timeout=15,
            )
            if r2.status_code == 200:
                j = r2.json()
                # Navigate to find channel ID in search results
                contents = (
                    j.get("contents", {}).get("twoColumnSearchResultsRenderer", {})
                    .get("primaryContents", {}).get("sectionListRenderer", {})
                    .get("contents", [])
                )
                for section in contents:
                    items = (section.get("itemSectionRenderer", {})
                             .get("contents", []))
                    for item in items:
                        channel = (item.get("channelRenderer", {}))
                        if channel:
                            cid = channel.get("channelId", "")
                            if cid:
                                return cid
        except Exception as e:
            LOG.debug("YouTubeAPI: get_channel_id error: %s", e)
        return None

    def subscribe(self, target_username, channel_id=None):
        """Subscribe to a YouTube channel via API."""
        if not channel_id:
            channel_id = self.get_channel_id(target_username)
            if not channel_id:
                LOG.warning("YouTubeAPI: could not resolve %s", target_username)
                return False

        data = {
            **self._API_CONTEXT,
            "channelIds": [channel_id],
            "params": "CgIIAQ%3D%3D",  # Subscribe action param
        }

        for attempt in range(5):
            try:
                self._rate_limiter.wait_if_needed()
                r = self.session.post(
                    f"{self.YT_API}/subscription/subscribe",
                    json=data,
                    headers={"Authorization": self._generate_auth()} if self._sapisid else {},
                    timeout=15,
                )
                delay = self._rate_limiter.handle_response(r.status_code)
                if delay > 0:
                    time.sleep(delay)
                    continue
                if r.status_code == 200:
                    LOG.info("YouTubeAPI: subscribed to %s (cid=%s)", target_username, channel_id)
                    return True
                if r.status_code in (403, 429):
                    LOG.warning("YouTubeAPI: rate limited on %s, backing off", target_username)
                    time.sleep(60 + random.uniform(0, 30))
                    continue
                LOG.warning("YouTubeAPI: subscribe %s returned %d: %s",
                            target_username, r.status_code, r.text[:200])
            except Exception as e:
                LOG.warning("YouTubeAPI: subscribe %s error: %s", target_username, e)
                time.sleep(2 ** attempt)
        return False

    def verify_subscription(self, channel_id):
        """Check if subscribed to a channel."""
        try:
            data = {
                **self._API_CONTEXT,
                "channelIds": [channel_id],
            }
            r = self.session.post(
                f"{self.YT_API}/subscription/get_subscriptions",
                json=data,
                headers={"Authorization": self._generate_auth()} if self._sapisid else {},
                timeout=15,
            )
            if r.status_code == 200:
                j = r.json()
                subs = j.get("subscriptions", j.get("items", []))
                return len(subs) > 0
        except Exception as e:
            LOG.debug("YouTubeAPI: verify error: %s", e)
        return False

    def bulk_subscribe(self, usernames, min_delay=20, max_delay=60):
        """Subscribe to multiple channels sequentially."""
        results = []
        for i, target in enumerate(usernames):
            try:
                success = self.subscribe(target)
                results.append({"target": target, "success": success})
                LOG.info("YouTubeAPI: bulk[%d/%d] %s -> %s", i+1, len(usernames), target, success)
                if success:
                    delay = random.randint(min_delay, max_delay)
                    time.sleep(delay)
                else:
                    time.sleep(10)
            except Exception as e:
                LOG.warning("YouTubeAPI: bulk[%d/%d] %s error: %s", i+1, len(usernames), target, e)
                results.append({"target": target, "success": False, "error": str(e)})
        successes = sum(1 for r in results if r.get("success"))
        LOG.info("YouTubeAPI: bulk done: %d/%d", successes, len(results))
        return results

    def check_session(self):
        """Verify the session is still valid."""
        try:
            r = self.session.get(f"{self.BASE}/", timeout=10)
            if r.status_code == 200:
                return "PREF" in self.session.cookies.get_dict()
        except Exception:
            pass
        return False

    @classmethod
    def from_cookies(cls, cookies_dict, username=""):
        if not cookies_dict:
            return None
        # Check for required YouTube cookies
        has_session = any(k in cookies_dict for k in
                          ["__Secure-3PSID", "SAPISID", "LOGIN_INFO"])
        if not has_session:
            return None
        return cls(cookies_dict, username)


class YouTubeRateLimitHandler:
    """Smart rate limiting for YouTube API calls."""

    def __init__(self):
        self.min_delay = 2.0
        self.max_delay = 30.0
        self.current_delay = 2.0
        self.last_call = 0
        self.consecutive_429s = 0
        self.max_consecutive_429 = 3

    def wait_if_needed(self):
        elapsed = time.time() - self.last_call
        if elapsed < self.current_delay:
            time.sleep(self.current_delay - elapsed)

    def handle_response(self, status_code):
        self.last_call = time.time()
        if status_code == 429:
            self.consecutive_429s += 1
            backoff = min(
                self.current_delay * (2 ** self.consecutive_429s),
                self.max_delay
            )
            self.current_delay = min(self.current_delay * 1.5, self.max_delay)
            return backoff
        elif status_code == 403:
            return 60 + random.uniform(0, 30)
        else:
            self.consecutive_429s = 0
            if status_code == 200:
                self.current_delay = max(self.min_delay, self.current_delay * 0.9)
            return 0


# =============================================================================
# YOUTUBE BULK SUBSCRIBER — Pooled, rotated, age-managed
# =============================================================================

class YouTubeBulkSubscriber:
    """Bulk YouTube subscriber using account pool with rotation and age management."""

    def __init__(self, pool=None):
        self.pool = pool or AccountPool()
        self._age_manager = None
        self._rotation = None
        self._pattern_randomizer = None
        self.farmer = YouTubeAccountPoolManager()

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

    def subscribe_all(self, platform, target_usernames, min_delay=20, max_delay=60):
        LOG.info("YouTubeBulkSubscriber: %d targets via API", len(target_usernames))
        if not isinstance(target_usernames, list):
            target_usernames = [target_usernames]

        results = []
        remaining = list(target_usernames)
        session = None
        total_in_session = len(target_usernames)
        sub_number = 0

        while remaining:
            account_entry = self.rotation.best_account(platform)
            if not account_entry:
                LOG.warning("YouTubeBulkSubscriber: no accounts available")
                break

            age_hours = self.age_manager.get_age_hours(account_entry)
            max_for_account = self.age_manager.get_follow_limit(account_entry)
            daily_count = self.rotation.get_daily_count(account_entry.get("id", ""))
            if daily_count >= max_for_account:
                LOG.info("YouTubeBulkSubscriber: %s at daily limit %d/%d",
                         account_entry.get("username", "?"), daily_count, max_for_account)
                continue

            if not self.pattern_randomizer.should_follow_now(account_entry):
                time.sleep(60)
                continue

            api = self._get_api(account_entry)
            if not api or not api.check_session():
                LOG.info("YouTubeBulkSubscriber: session dead, re-login %s/%s",
                         platform, account_entry["username"])
                cookies = self._relogin(account_entry)
                if not cookies:
                    self.pool.mark_banned(account_entry["id"])
                    continue
                self.pool.update_cookies(account_entry["id"], cookies)
                api = YouTubeAPI.from_cookies(cookies, account_entry["username"])
                if not api:
                    continue

            batch_size = self.age_manager.get_batch_size(account_entry)
            batch_sizes = self.pattern_randomizer.batch_pacing(len(remaining), age_hours)
            batch = remaining[:min(batch_sizes[0] if batch_sizes else batch_size, len(remaining))]
            remaining = remaining[len(batch):]

            for i, target in enumerate(batch):
                sub_number += 1
                try:
                    if not self.pattern_randomizer.follow_rate_safe(account_entry.get("id", "")):
                        LOG.warning("YouTubeBulkSubscriber: rate check failed, pausing")
                        time.sleep(120)
                        break

                    success = api.subscribe(target)
                    results.append({"target": target, "success": success})
                    if success:
                        self.rotation.record_follow(account_entry.get("id", ""))
                        self.pattern_randomizer.record_follow(account_entry.get("id", ""))
                        self.pool.mark_used(account_entry["id"])
                        delay = self.pattern_randomizer.inter_follow_delay(sub_number, total_in_session)
                        SmartTiming.sleep_gaussian(delay, delay * 0.3, 10, 120)
                    else:
                        time.sleep(10)
                except Exception as e:
                    LOG.warning("YouTubeBulkSubscriber: %s error: %s", target, e)
                    results.append({"target": target, "success": False, "error": str(e)})

            self.pool.update_cookies(account_entry["id"], api.session.cookies.get_dict())
            SmartTiming.sleep_gaussian(30, 10, 15, 120)

        successes = sum(1 for r in results if r.get("success"))
        LOG.info("YouTubeBulkSubscriber: complete: %d/%d", successes, len(target_usernames))
        return {"total": len(target_usernames), "successes": successes, "results": results}

    def _get_api(self, account_entry):
        if account_entry.get("cookies"):
            api = YouTubeAPI.from_cookies(account_entry["cookies"], account_entry["username"])
            if api:
                return api
        return None

    def _relogin(self, account_entry):
        password = account_entry.get("password", "")
        if not password:
            return None
        proxy_entry = proxy_pool.get()
        flow = YouTubeLoginFlow(
            account_entry["platform"],
            account_entry["username"],
            password,
            proxy=proxy_entry,
        )
        return flow.execute()


class YouTubeAccountPoolManager:
    """Farms YouTube accounts via browser automation for the pool."""

    def farm_accounts(self, platform, count):
        """Create YouTube accounts and add them to the pool."""
        LOG.info("YouTubeAccountPoolManager: farming %d %s accounts", count, platform)
        results = []
        pool = AccountPool()
        for i in range(count):
            try:
                from .models import SnakeAccount, SnakePit, _random_word
                pit = SnakePit(Config.DB_PATH)
                target_username = "youtube_farm"
                email_info, persona = pit.venom.generate_with_persona(platform, target_username)
                proxy_entry = proxy_pool.get()

                agent = SnakeAccount(
                    f"yt-farm-{i}-{int(time.time())}",
                    platform, target_username,
                    email_info, persona=persona, proxy=proxy_entry,
                )
                agent.password = agent._generate_password()

                context = None
                try:
                    from .models import ProxyChain
                    kwargs = agent._context_kwargs()
                    browser = browser_pool.acquire(timeout=300)
                    context = browser.new_context(**kwargs)
                    page = context.new_page()

                    sm = YouTubeStateMachine(page, agent, agent.agent_id)
                    success = sm.run()

                    if success:
                        username = persona.username if persona else f"yt_{_random_word()}_{random.randint(100,999)}"
                        cookies = agent.cookies_from_signup or {}
                        pool.add(
                            platform=platform,
                            username=username,
                            password=agent.password,
                            email=agent.email,
                            cookies=cookies,
                        )
                        _save_credential(platform, username, agent.password)
                        results.append({"username": username, "success": True})
                    else:
                        results.append({"username": "unknown", "success": False})

                    if context:
                        context.close()
                except Exception as e:
                    LOG.warning("YouTubeAccountPoolManager: signup error: %s", e)
                    results.append({"username": "error", "success": False, "error": str(e)})
                finally:
                    try:
                        if context:
                            context.close()
                    except Exception:
                        pass
                    try:
                        browser_pool.release(browser)
                    except Exception:
                        pass
            except Exception as e:
                LOG.warning("YouTubeAccountPoolManager: outer error: %s", e)
        return results


class YouTubeLoginFlow:
    """Re-login flow for YouTube to refresh session cookies."""

    def __init__(self, platform, username, password, proxy=None):
        self.platform = platform
        self.username = username
        self.password = password
        self.proxy = proxy

    def execute(self):
        try:
            browser = browser_pool.acquire(timeout=120)
            kwargs = {
                "user_agent": random.choice([
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0.0.0 Safari/537.36",
                ]),
                "viewport": {"width": 1280, "height": 720},
                "locale": "en-US",
            }
            if self.proxy:
                kwargs["proxy"] = {"server": f"http://{self.proxy.get('http', self.proxy['raw'])}"}
            context = browser.new_context(**kwargs)
            page = context.new_page()
            try:
                page.goto("https://accounts.google.com/ServiceLogin", timeout=60000, wait_until="domcontentloaded")
                time.sleep(3)
                # Fill email
                email_sel = page.locator("input[type='email'], input[name='identifier']").first
                if email_sel.is_visible(timeout=5000):
                    email_sel.fill(self.username)
                    page.locator("button:has-text('Next'), span:has-text('Next')").first.click()
                    time.sleep(3)
                # Fill password
                pw_sel = page.locator("input[type='password'], input[name='Passwd']").first
                if pw_sel.is_visible(timeout=5000):
                    pw_sel.fill(self.password)
                    page.locator("button:has-text('Next'), span:has-text('Next')").first.click()
                    time.sleep(5)
                # Navigate to YouTube to get YT cookies
                page.goto("https://www.youtube.com/", timeout=30000, wait_until="domcontentloaded")
                time.sleep(3)
                cookies = {c["name"]: c["value"] for c in context.cookies()}
                return cookies
            except Exception as e:
                LOG.warning("YouTubeLoginFlow: error: %s", e)
                return None
            finally:
                context.close()
                browser_pool.release(browser)
        except Exception as e:
            LOG.warning("YouTubeLoginFlow: browser error: %s", e)
            return None


# =============================================================================
# YOUTUBE FARM AND SUBSCRIBE — Combined orchestrator
# =============================================================================

class YouTubeFarmAndSubscribe:
    """Farms YouTube accounts then bulk subscribes via API."""

    def __init__(self):
        self.farmer = YouTubeAccountPoolManager()
        self.api_subscriber = YouTubeBulkSubscriber()

    def run(self, platform, target_usernames, farm_count=3):
        LOG.info("YouTubeFarmAndSubscribe: farming %d accounts, then subscribing to %d targets",
                 farm_count, len(target_usernames))
        farmed = self.farmer.farm_accounts(platform, farm_count)
        LOG.info("YouTubeFarmAndSubscribe: farmed %d accounts", len(farmed))
        if not farmed:
            LOG.warning("YouTubeFarmAndSubscribe: no accounts farmed, trying anyway")
        result = self.api_subscriber.subscribe_all(platform, target_usernames)
        LOG.info("YouTubeFarmAndSubscribe: done: %d/%d", result.get("successes", 0), result.get("total", 0))
        return {"farmed": len(farmed), **result}


# Singleton instances
youtube_api_subscriber = YouTubeBulkSubscriber()
youtube_farm_and_subscribe = YouTubeFarmAndSubscribe()

# =============================================================================
# YOUTUBE NEST — Production + Strike for 24/7 YouTube operation
# =============================================================================

class YouTubeNest:
    """24/7 YouTube account production + strike command center."""

    def __init__(self):
        self.farmer = YouTubeAccountPoolManager()
        self.subscriber = YouTubeBulkSubscriber()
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
            LOG.info("YouTubeNest: production started on %s at ~%d/hr", platform, accounts_per_hour)
            return {"message": f"Production started: ~{accounts_per_hour} {platform} accounts/hour"}

    def stop_production(self):
        with self._production_lock:
            was_running = self._production_active
            self._production_active = False
            if was_running:
                LOG.info("YouTubeNest: production stopped")
            self.production_stats["is_running"] = False
            return {"message": "Production halted" if was_running else "No production running"}

    def production_status(self):
        return dict(self.production_stats)

    def _production_loop(self, platform, per_hour, max_accounts):
        interval = max(60, 3600 // max(per_hour, 1))
        while self._production_active:
            if max_accounts and self.production_stats["accounts_created"] >= max_accounts:
                LOG.info("YouTubeNest: reached max %d accounts", max_accounts)
                self.stop_production()
                break
            try:
                result = self.farmer.farm_accounts(platform, 1)
                if result:
                    self.production_stats["accounts_created"] += 1
                else:
                    self.production_stats["accounts_failed"] += 1
            except Exception as e:
                LOG.warning("YouTubeNest: production error: %s", e)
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
                subber = YouTubeBulkSubscriber()
                result = subber.subscribe_all(platform, target_usernames)
                results.append({"account_id": aid, "username": entry["username"], **result})
                total_successes += result.get("successes", 0)
            return {"accounts_used": len(results), "total_successes": total_successes, "results": results}
        return self.subscriber.subscribe_all(platform, target_usernames)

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
        usable = [a for a in accounts if a["platform"] == platform
                  and a["status"] in ("active", "fresh")
                  and a.get("cookies")]
        if not usable:
            return {"error": "No usable accounts in pool", "total_accounts": len(accounts), "usable": 0}
        results = []
        total_successes = 0
        for entry in usable:
            subber = YouTubeBulkSubscriber()
            result = subber.subscribe_all(platform, target_usernames)
            results.append({"username": entry["username"], **result})
            total_successes += result.get("successes", 0)
        return {"accounts_used": len(usable), "total_successes": total_successes, "results": results}


youtube_nest = YouTubeNest()
