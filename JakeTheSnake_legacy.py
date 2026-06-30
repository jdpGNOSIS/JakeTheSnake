import os
import sys
import re
import json
import queue
import random
import string
import logging
import threading
import smtplib
import sqlite3
import socket
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.mime.text import MIMEText

import requests
from flask import Flask, render_template, request, jsonify, redirect, url_for

app = Flask(__name__)
app.secret_key = os.urandom(24).hex()
task_queue = queue.PriorityQueue()
active_slithers = {}
LOG = logging.getLogger("JakeTheSnake")

PLATFORM_CONFIGS = {
    "youtube": {
        "name": "YouTube",
        "signup_url": "https://accounts.google.com/SignUp",
        "follow_url": "https://www.youtube.com/@{}",
        "icon": "🐍"
    },
    "instagram": {
        "name": "Instagram",
        "signup_url": "https://www.instagram.com/accounts/signup/",
        "follow_url": "https://www.instagram.com/{}/",
        "icon": "🐍"
    },
    "soundcloud": {
        "name": "SoundCloud",
        "signup_url": "https://soundcloud.com/signup",
        "follow_url": "https://soundcloud.com/{}",
        "icon": "🐍"
    }
}


class Bot:
    def __init__(self, agent_id=None):
        self.agent_id = agent_id
        self.status = 'pending'
        self.todos = []
        self.priority = 'medium'
        self.created_at = datetime.utcnow()
        self.notifications = []

    def add_todo(self, todo):
        self.todos.append({"task": todo, "done": False, "added_at": datetime.utcnow().isoformat()})

    def change_status(self, status):
        valid = ['pending', 'queued', 'in_progress', 'completed', 'failed']
        if status in valid:
            self.status = status
            LOG.info("Bot %s status -> %s", self.agent_id, status)

    def set_priority(self, priority):
        valid = ['low', 'medium', 'high']
        if priority in valid:
            self.priority = priority
            LOG.info("Bot %s priority -> %s", self.agent_id, priority)

    def update_todo_list(self):
        for todo in self.todos:
            LOG.debug("Bot %s todo: %s (done=%s)", self.agent_id, todo['task'], todo['done'])

    def add_notification(self, channel, config):
        self.notifications.append({"channel": channel, "config": config})

    def to_dict(self):
        return {
            "agent_id": self.agent_id,
            "status": self.status,
            "priority": self.priority,
            "todos": self.todos,
            "created_at": self.created_at.isoformat()
        }


class Webbot(Bot):
    def __init__(self, agent_id=None):
        super().__init__(agent_id)

    @staticmethod
    def fetch_content(url):
        resp = requests.get(url, timeout=15)
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def fetch_content_text(url):
        resp = requests.get(url, timeout=15)
        resp.raise_for_status()
        return resp.text


class NotificationService:
    def __init__(self):
        self.channels = []

    def send(self, subject, message, channel_config=None):
        if channel_config is None:
            channel_config = {}
        method = channel_config.get("method", "log")
        if method == "email":
            self._send_email(subject, message, channel_config)
        elif method == "webhook":
            self._send_webhook(subject, message, channel_config)
        elif method == "socket":
            self._send_socket(subject, message, channel_config)
        else:
            LOG.info("[NOTIFY] %s: %s", subject, message)

    def _send_email(self, subject, message, cfg):
        try:
            to = cfg.get("to")
            if not to:
                LOG.warning("No email recipient configured")
                return
            smtp_host = cfg.get("smtp_host", "localhost")
            smtp_port = cfg.get("smtp_port", 25)
            msg = MIMEText(message)
            msg["Subject"] = subject
            msg["From"] = cfg.get("from", "jake@snakemail.com")
            msg["To"] = to
            with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as s:
                s.send_message(msg)
            LOG.info("Email notification sent to %s", to)
        except Exception as e:
            LOG.error("Email notification failed: %s", e)

    def _send_webhook(self, subject, message, cfg):
        try:
            url = cfg.get("url")
            if not url:
                return
            requests.post(url, json={"subject": subject, "message": message}, timeout=10)
            LOG.info("Webhook notification sent to %s", url)
        except Exception as e:
            LOG.error("Webhook notification failed: %s", e)

    def _send_socket(self, subject, message, cfg):
        try:
            host = cfg.get("host", "127.0.0.1")
            port = int(cfg.get("port", 9999))
            payload = json.dumps({"subject": subject, "message": message})
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.connect((host, port))
                sock.sendall(payload.encode())
            LOG.info("Socket notification sent to %s:%d", host, port)
        except Exception as e:
            LOG.error("Socket notification failed: %s", e)


notifier = NotificationService()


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
            conn.commit()

    def _random_string(self, length=10):
        return ''.join(random.choices(string.ascii_lowercase + string.digits, k=length))

    def generate(self, platform, username):
        local = f"jake_{self._random_string(6)}"
        domain = random.choice(["snakemail.com", "viperbox.org", "cobramail.io", "python.me"])
        email = f"{local}@{domain}"
        LOG.info("VenomGenerator: generated %s", email)
        return email

    def persist(self, email, platform, username):
        with sqlite3.connect(self.db_path) as conn:
            try:
                conn.execute(
                    "INSERT INTO generated_emails (email, created_at, platform, username) VALUES (?, ?, ?, ?)",
                    (email, datetime.utcnow().isoformat(), platform, username)
                )
                conn.commit()
            except sqlite3.IntegrityError:
                LOG.warning("Email %s already in snake pit", email)

    def save_job(self, job_id, platform, username, count, priority, status, channel=None):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO job_history (job_id, platform, target_username, count, priority, status, created_at, notification_channel) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (job_id, platform, username, count, priority, status, datetime.utcnow().isoformat(), channel)
            )
            conn.commit()

    def update_job_status(self, job_id, status):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "UPDATE job_history SET status=?, completed_at=? WHERE job_id=?",
                (status, datetime.utcnow().isoformat(), job_id)
            )
            conn.commit()

    def get_job_history(self, limit=50):
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                "SELECT * FROM job_history ORDER BY created_at DESC LIMIT ?", (limit,)
            )
            return cur.fetchall()


class SnakeAccount(Webbot):
    def __init__(self, agent_id, platform, target_username, email, proxy=None, priority='medium'):
        super().__init__(agent_id)
        self.platform = platform
        self.target_username = target_username
        self.email = email
        self.proxy = proxy
        self.set_priority(priority)

    def slither(self):
        self.change_status('in_progress')
        self.add_todo(f'Visit {self.platform} signup page')
        self.add_todo(f'Follow {self.target_username} on {self.platform}')
        LOG.info("Snake %s slithering to %s to follow %s", self.agent_id, self.platform, self.target_username)
        try:
            sess = requests.Session()
            if self.proxy:
                sess.proxies = {"http": self.proxy, "https": self.proxy}
            sess.headers.update({
                "User-Agent": self._random_ua()
            })
            sess.get(PLATFORM_CONFIGS[self.platform]["signup_url"], timeout=10)
            LOG.info("Snake %s completed signup visit for %s", self.agent_id, self.platform)
            self.todos[0]['done'] = True
            follow_url = PLATFORM_CONFIGS[self.platform]["follow_url"].format(self.target_username)
            resp = sess.get(follow_url, timeout=10)
            self.todos[1]['done'] = True
            LOG.info("Snake %s followed %s on %s (status=%s)", self.agent_id, self.target_username, self.platform, resp.status_code)
            self.change_status('completed')
            return {"agent_id": self.agent_id, "platform": self.platform, "status": "followed", "http_status": resp.status_code}
        except Exception as exc:
            LOG.error("Snake %s failed to slither: %s", self.agent_id, exc)
            self.change_status('failed')
            return {"agent_id": self.agent_id, "platform": self.platform, "status": "failed", "error": str(exc)}

    @staticmethod
    def _random_ua():
        agents = [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.1 Safari/605.1.15",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
        ]
        return random.choice(agents)


class SnakePit:
    def __init__(self):
        self.agents = {}
        self.venom = VenomGenerator()
        self.lock = threading.Lock()

    def spawn(self, platform, target_username, count, priority='medium'):
        spawned = []
        for i in range(count):
            agent_id = f"snake-{platform}-{target_username}-{int(datetime.utcnow().timestamp())}-{i}"
            email = self.venom.generate(platform, target_username)
            self.venom.persist(email, platform, target_username)
            agent = SnakeAccount(agent_id, platform, target_username, email, priority=priority)
            with self.lock:
                self.agents[agent_id] = agent
            spawned.append(agent)
        LOG.info("SnakePit spawned %d snakes for %s/%s (priority=%s)", count, platform, target_username, priority)
        return spawned


pit = SnakePit()


def _runner(platform, target_username, count, priority='medium'):
    snakes = pit.spawn(platform, target_username, count, priority)
    results = []
    with ThreadPoolExecutor(max_workers=min(count, 20)) as pool:
        futures = {pool.submit(s.slither): s for s in snakes}
        for fut in as_completed(futures):
            results.append(fut.result())
    return results


PRIORITY_MAP = {'high': 0, 'medium': 1, 'low': 2}


def _queue_worker():
    while True:
        priority, item = task_queue.get()
        if item is None:
            break
        platform, target_username, count, job_id = item
        LOG.info("Queue worker starting job %s", job_id)
        try:
            res = _runner(platform, target_username, count)
            active_slithers[job_id] = {"status": "completed", "results": res}
            pit.venom.update_job_status(job_id, "completed")
            notify_job_complete(job_id, res)
        except Exception as exc:
            LOG.error("Job %s failed: %s", job_id, exc)
            active_slithers[job_id] = {"status": "failed", "error": str(exc)}
            pit.venom.update_job_status(job_id, "failed")
        finally:
            task_queue.task_done()


threading.Thread(target=_queue_worker, daemon=True).start()


def notify_job_complete(job_id, results):
    info = active_slithers.get(job_id, {})
    success = sum(1 for r in results if r.get("status") == "followed")
    failed = sum(1 for r in results if r.get("status") == "failed")
    subject = f"JakeTheSnake Job {job_id} Complete"
    message = f"Job {job_id} finished.\nSuccess: {success}\nFailed: {failed}\nTotal: {len(results)}"
    notifier.send(subject, message)


# ---------------------------------------------------------------------------
# Web UI (Flask)
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html", platforms=PLATFORM_CONFIGS.keys())


@app.route("/api/slither", methods=["POST"])
def api_slither():
    data = request.get_json(force=True)
    platform = data.get("platform", "").strip().lower()
    target_username = data.get("username", "").strip()
    count = int(data.get("count", 1))
    priority = data.get("priority", "medium")
    if priority not in PRIORITY_MAP:
        priority = "medium"
    if platform not in PLATFORM_CONFIGS:
        return jsonify({"error": f"Unknown platform: {platform}"}), 400
    if not target_username:
        return jsonify({"error": "Username is required"}), 400
    if count < 1 or count > 1000:
        return jsonify({"error": "Count must be 1-1000"}), 400
    job_id = f"job-{int(datetime.utcnow().timestamp())}-{random.randint(1000, 9999)}"
    active_slithers[job_id] = {"status": "queued", "priority": priority}
    pit.venom.save_job(job_id, platform, target_username, count, priority, "queued")
    task_queue.put((PRIORITY_MAP[priority], (platform, target_username, count, job_id)))
    return jsonify({
        "job_id": job_id,
        "message": f"Releasing {count} snakes onto {platform} to follow {target_username} 🐍",
        "priority": priority
    })


@app.route("/api/status/<job_id>")
def api_status(job_id):
    info = active_slithers.get(job_id)
    if info is None:
        return jsonify({"error": "Job not found"}), 404
    return jsonify(info)


@app.route("/api/status")
def api_all_status():
    return jsonify({
        "queue_size": task_queue.qsize(),
        "active_jobs": {k: v for k, v in active_slithers.items()}
    })


@app.route("/api/scales")
def api_scales():
    return jsonify({
        "queue_size": task_queue.qsize(),
        "active_jobs": {k: v["status"] for k, v in active_slithers.items()}
    })


@app.route("/api/history")
def api_history():
    limit = request.args.get("limit", 50, type=int)
    rows = pit.venom.get_job_history(limit)
    history = []
    for row in rows:
        history.append({
            "id": row[0],
            "job_id": row[1],
            "platform": row[2],
            "target_username": row[3],
            "count": row[4],
            "priority": row[5],
            "status": row[6],
            "created_at": row[7],
            "completed_at": row[8],
            "notification_channel": row[9]
        })
    return jsonify(history)


@app.route("/api/notify", methods=["POST"])
def api_notify():
    data = request.get_json(force=True)
    method = data.get("method", "log")
    config = data.get("config", {})
    notifier.channels.append({"method": method, "config": config})
    return jsonify({"message": f"Notification channel added: {method}"})


def main():
    port = int(os.environ.get("JAKETHE_SNAKE_PORT", 5000))
    LOG.info("JakeTheSnake 🐍 ready to slither on port %d", port)
    app.run(host="0.0.0.0", port=port, debug=False)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [JTS] %(levelname)s: %(message)s",
    )
    main()
