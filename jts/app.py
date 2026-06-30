import logging
import os
import queue
import random
import sqlite3
import threading
import time
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

from flask import Flask, render_template, request, jsonify, Response

from .config import Config
from .models import (
    PLATFORM_CONFIGS, SnakePit, SnakeAccount,
    InstagramAPI, api_farm_and_follow, AccountPool,
    nest,
)
from .youtube_module import (
    youtube_nest, youtube_api_subscriber, youtube_farm_and_subscribe,
    YouTubeAccountPoolManager,
)
from .notify import NotificationService
from .proxy import proxy_pool
from .browser_pool import browser_pool
from .util import api_limiter

LOG = logging.getLogger("JakeTheSnake")

task_queue = queue.PriorityQueue()
active_slithers = {}
_active_slithers_lock = threading.Lock()
scheduled_jobs = {}
cancelled_jobs = set()
_cancelled_lock = threading.Lock()
pit = SnakePit(Config.DB_PATH)
notifier = NotificationService()

PRIORITY_MAP = {"high": 0, "medium": 1, "low": 2}
_sched_lock = threading.Lock()


def _runner(platform, target_username, count, priority="medium", job_id=None):
    results = []
    email_queue = queue.Queue()
    future_to_agent = {}

    def _produce():
        try:
            for i in range(count):
                with _cancelled_lock:
                    if job_id and job_id in cancelled_jobs:
                        LOG.info("Job %s cancelled, stopping producer", job_id)
                        break
                agent_id = f"snake-{platform}-{target_username}-{i}-{int(datetime.utcnow().timestamp())}"
                email_info, persona = pit.venom.generate_with_persona(platform, target_username)
                proxy_entry = proxy_pool.get()
                agent = SnakeAccount(
                    agent_id, platform, target_username,
                    email_info, persona=persona, proxy=proxy_entry, priority=priority,
                )
                with pit.lock:
                    pit.agents[agent_id] = agent
                email_queue.put(agent)
        finally:
            email_queue.put(None)

    producer = threading.Thread(target=_produce, daemon=True)
    producer.start()

    with ThreadPoolExecutor(max_workers=Config.MAX_WORKERS) as pool:
        active_futures = set()
        producer_done = False

        while True:
            if not producer_done:
                try:
                    while len(active_futures) < Config.MAX_WORKERS:
                        agent = email_queue.get_nowait()
                        if agent is None:
                            producer_done = True
                            break
                        fut = pool.submit(agent.slither)
                        future_to_agent[fut] = agent
                        active_futures.add(fut)
                except queue.Empty:
                    pass

            with _cancelled_lock:
                if job_id and job_id in cancelled_jobs:
                    LOG.info("Job %s cancelled, draining %d active snakes", job_id, len(active_futures))
                    break

            if not active_futures and producer_done:
                break

            done_set = {f for f in active_futures if f.done()}
            for f in done_set:
                future_to_agent.pop(f, None)
                results.append(f.result())
                active_futures.discard(f)
                if job_id:
                    with _active_slithers_lock:
                        info = active_slithers.get(job_id, {})
                        if isinstance(info, dict):
                            info["done"] = len(results)
                            info["total"] = count
                            active_slithers[job_id] = info

            if not active_futures and not producer_done:
                time.sleep(0.3)
            elif active_futures:
                time.sleep(0.1)

    return results


def _queue_worker():
    while True:
        try:
            try:
                priority, item = task_queue.get(timeout=1)
            except queue.Empty:
                try:
                    _check_scheduled_jobs()
                except Exception:
                    pass
                continue
            if item is None:
                break
            platform, target_username, count, job_id = item
            with _cancelled_lock:
                if job_id in cancelled_jobs:
                    LOG.info("Queue worker skipping cancelled job %s", job_id)
                    task_queue.task_done()
                    continue
            LOG.info("Queue worker starting job %s", job_id)
            with _active_slithers_lock:
                active_slithers[job_id] = {"status": "running", "done": 0, "total": count, "priority": "medium"}
            try:
                res = _runner(platform, target_username, count, job_id=job_id)
                with _cancelled_lock:
                    already_cancelled = job_id in cancelled_jobs
                final_status = "cancelled" if already_cancelled else "completed"
                with _active_slithers_lock:
                    active_slithers[job_id] = {"status": final_status, "results": res, "done": len(res), "total": count}
                pit.venom.update_job_status(job_id, final_status)
                if not already_cancelled:
                    notify_job_complete(job_id, res)
            except Exception as exc:
                LOG.error("Job %s failed: %s", job_id, exc)
                active_slithers[job_id] = {"status": "failed", "error": str(exc)}
                pit.venom.update_job_status(job_id, "failed")
            finally:
                task_queue.task_done()
        except Exception:
            LOG.exception("Queue worker crashed — restarting loop")


threading.Thread(target=_queue_worker, daemon=True).start()

def _rate_limiter_cleanup():
    while True:
        time.sleep(300)
        api_limiter.cleanup()

threading.Thread(target=_rate_limiter_cleanup, daemon=True).start()


def _check_scheduled_jobs():
    now = time.time()
    to_fire = []
    with _sched_lock:
        for job_id, job in list(scheduled_jobs.items()):
            if job.get("next_run", 0) <= now:
                to_fire.append((job_id, job))
    for job_id, job in to_fire:
        LOG.info("Scheduled job %s firing", job_id)
        new_job_id = f"sched-{int(datetime.utcnow().timestamp())}-{random.randint(1000, 9999)}"
        with _active_slithers_lock:
            active_slithers[new_job_id] = {"status": "queued", "priority": job.get("priority", "medium")}
        pit.venom.save_job(
            new_job_id, job["platform"], job["target_username"],
            job["count"], job.get("priority", "medium"), "queued",
        )
        task_queue.put((
            PRIORITY_MAP.get(job.get("priority", "medium"), 1),
            (job["platform"], job["target_username"], job["count"], new_job_id),
        ))
        interval = job.get("interval_seconds", 3600)
        scheduled_jobs[job_id]["next_run"] = now + interval


def notify_job_complete(job_id, results):
    followed = sum(1 for r in results if r.get("status") == "followed")
    created = sum(1 for r in results if r.get("status") == "account_created")
    failed = sum(1 for r in results if r.get("status") == "failed")
    subject = f"JakeTheSnake Job {job_id} Complete"
    message = (f"Job {job_id} finished.\n"
               f"Followed: {followed}\n"
               f"Account created (follow unconfirmed): {created}\n"
               f"Failed: {failed}\n"
               f"Total: {len(results)}")
    notifier.send(subject, message)


def create_app():
    app = Flask(
        __name__,
        template_folder=Config.TEMPLATE_DIR,
        static_folder=Config.STATIC_DIR,
    )
    app.secret_key = Config.SECRET_KEY
    app.config['TEMPLATES_AUTO_RELOAD'] = True
    app.jinja_env.auto_reload = True
    app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0

    _init_notifiers()
    # Start background services
    try:
        from .models import cookie_monitor, tor_ctrl
        cookie_monitor.start()
        LOG.info("CookieHealthMonitor: background session monitor started")
        if tor_ctrl and tor_ctrl.available:
            LOG.info("TOR controller: available on port %d", tor_ctrl.control_port)
    except Exception as e:
        LOG.warning("Background services init: %s", e)

    @app.route("/")
    def index():
        return render_template("index.html", platforms=PLATFORM_CONFIGS.keys())

    @app.route("/api/slither", methods=["POST"])
    def api_slither():
        if not api_limiter.allow(request.remote_addr or "local"):
            return jsonify({"error": "Rate limited. Slow down."}), 429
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
        if count < 1 or count > Config.JOB_MAX:
            return jsonify({"error": f"Count must be 1-{Config.JOB_MAX}"}), 400
        job_id = f"job-{int(datetime.utcnow().timestamp())}-{random.randint(1000, 9999)}"
        with _active_slithers_lock:
            active_slithers[job_id] = {"status": "queued", "priority": priority, "done": 0, "total": count}
        pit.venom.save_job(job_id, platform, target_username, count, priority, "queued")
        task_queue.put((PRIORITY_MAP[priority], (platform, target_username, count, job_id)))
        return jsonify({
            "job_id": job_id,
            "message": f"Releasing {count} snakes onto {platform} to follow {target_username}",
            "priority": priority,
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
            "active_jobs": {k: v for k, v in active_slithers.items()},
            "cancelled": len(cancelled_jobs),
        })

    @app.route("/api/cancel/<job_id>", methods=["POST"])
    def api_cancel_job(job_id):
        with _cancelled_lock:
            cancelled_jobs.add(job_id)
        with _active_slithers_lock:
            info = active_slithers.get(job_id, {})
            if isinstance(info, dict) and info.get("status") in ("queued", "running"):
                info["status"] = "cancelled"
                active_slithers[job_id] = info
                pit.venom.update_job_status(job_id, "cancelled")
        return jsonify({"message": f"Cancelled job {job_id}"})

    @app.route("/api/cancel/all", methods=["POST"])
    def api_cancel_all():
        with _cancelled_lock:
            for jid in list(active_slithers.keys()):
                info = active_slithers.get(jid, {})
                if isinstance(info, dict) and info.get("status") in ("queued", "running"):
                    cancelled_jobs.add(jid)
                    info["status"] = "cancelled"
                    active_slithers[jid] = info
                    pit.venom.update_job_status(jid, "cancelled")
        # Clear scheduled jobs too
        with _sched_lock:
            scheduled_jobs.clear()
        return jsonify({"message": "All jobs cancelled"})

    @app.route("/api/scales")
    def api_scales():
        return jsonify({
            "queue_size": task_queue.qsize(),
            "active_jobs": {k: v["status"] for k, v in active_slithers.items()},
            "proxies": proxy_pool.stats(),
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
                "notification_channel": row[9],
            })
        return jsonify(history)

    @app.route("/api/notify", methods=["POST"])
    def api_notify():
        if not api_limiter.allow(request.remote_addr or "local"):
            return jsonify({"error": "Rate limited. Slow down."}), 429
        data = request.get_json(force=True)
        method = data.get("method", "log")
        config = data.get("config", {})
        notifier.channels.append({"method": method, "config": config})
        test_subject = data.get("test_subject", "JakeTheSnake Test")
        test_message = data.get("test_message", "Notification channel test from JakeTheSnake")
        notifier.send(test_subject, test_message, {"method": method, **config})
        return jsonify({"message": f"Notification channel added: {method}"})

    @app.route("/api/proxy", methods=["GET", "POST", "PUT"])
    def api_proxy():
        if request.method == "POST":
            if not api_limiter.allow(request.remote_addr or "local"):
                return jsonify({"error": "Rate limited. Slow down."}), 429
            data = request.get_json(force=True)
            proxy_str = data.get("proxy", "").strip()
            if proxy_str:
                proxy_pool.add(proxy_str)
                return jsonify({"message": f"Proxy added: {proxy_str}"})
            return jsonify({"error": "No proxy string provided"}), 400
        elif request.method == "PUT":
            threading.Thread(target=proxy_pool.validate_all, daemon=True).start()
            return jsonify({"message": "Proxy validation started"})
        return jsonify(proxy_pool.stats())

    @app.route("/api/proxy/scrape", methods=["POST"])
    def api_proxy_scrape():
        from .proxy import FreeProxyScraper
        try:
            scraper = FreeProxyScraper()
            scraped = scraper.scrape()
            LOG.info("Proxy scrape: found %d proxies", len(scraped))
            added = 0
            for p in scraped:
                if proxy_pool.add(p):
                    added += 1
            return jsonify({"message": f"Scraped {len(scraped)} proxies, added {added} new ones", "total": len(scraped), "added": added})
        except Exception as e:
            LOG.warning("Proxy scrape error: %s", e)
            return jsonify({"error": str(e)}), 500

    @app.route("/api/schedule", methods=["GET", "POST", "DELETE"])
    def api_schedule():
        if request.method == "POST":
            if not api_limiter.allow(request.remote_addr or "local"):
                return jsonify({"error": "Rate limited. Slow down."}), 429
            data = request.get_json(force=True)
            platform = data.get("platform", "").strip().lower()
            username = data.get("username", "").strip()
            count = int(data.get("count", 1))
            interval = int(data.get("interval_minutes", 60))
            priority = data.get("priority", "medium")
            if platform not in PLATFORM_CONFIGS:
                return jsonify({"error": "Unknown platform"}), 400
            if not username:
                return jsonify({"error": "Username required"}), 400
            job_id = f"sched-{int(datetime.utcnow().timestamp())}-{random.randint(1000, 9999)}"
            scheduled_jobs[job_id] = {
                "platform": platform,
                "target_username": username,
                "count": count,
                "interval_seconds": interval * 60,
                "priority": priority,
                "next_run": time.time() + interval * 60,
                "created_at": datetime.utcnow().isoformat(),
            }
            return jsonify({"job_id": job_id, "interval_minutes": interval, "message": f"Scheduled every {interval} min"})
        elif request.method == "DELETE":
            job_id = request.args.get("job_id", "")
            if job_id in scheduled_jobs:
                del scheduled_jobs[job_id]
                return jsonify({"message": f"Scheduled job {job_id} removed"})
            return jsonify({"error": "Job not found"}), 404
        return jsonify({
            "scheduled": {
                k: {kk: vv for kk, vv in v.items() if kk != "next_run"}
                for k, v in scheduled_jobs.items()
            }
        })

    @app.route("/api/emails", methods=["GET"])
    def api_emails():
        try:
            with sqlite3.connect(Config.DB_PATH) as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS real_emails (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        email TEXT UNIQUE NOT NULL,
                        password TEXT NOT NULL DEFAULT '',
                        api_id TEXT,
                        created_at TEXT NOT NULL,
                        platform TEXT NOT NULL,
                        username TEXT NOT NULL,
                        status TEXT DEFAULT 'active'
                    )
                """)
                cur = conn.execute(
                    "SELECT email, platform, username, created_at, status FROM real_emails ORDER BY created_at DESC LIMIT 100"
                )
                rows = cur.fetchall()
            return jsonify([
                {"email": r[0], "platform": r[1], "username": r[2], "created_at": r[3], "status": r[4]}
                for r in rows
            ])
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/credentials", methods=["GET", "POST", "DELETE"])
    def api_credentials():
        db = Config.DB_PATH
        if request.method == "POST":
            data = request.get_json(force=True)
            platform = data.get("platform", "").strip().lower()
            username = data.get("username", "").strip()
            password = data.get("password", "").strip()
            if not all([platform, username, password]):
                return jsonify({"error": "platform, username, password required"}), 400
            with sqlite3.connect(db) as conn:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS credentials (platform TEXT, username TEXT, password TEXT, updated_at TEXT, PRIMARY KEY(platform, username))"
                )
                conn.execute(
                    "INSERT OR REPLACE INTO credentials (platform, username, password, updated_at) VALUES (?, ?, ?, ?)",
                    (platform, username, password, datetime.utcnow().isoformat()),
                )
                conn.commit()
            return jsonify({"message": f"Credential saved for {platform}/{username}"})
        elif request.method == "DELETE":
            platform = request.args.get("platform", "")
            username = request.args.get("username", "")
            if platform and username:
                with sqlite3.connect(db) as conn:
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS credentials (platform TEXT, username TEXT, password TEXT, updated_at TEXT, PRIMARY KEY(platform, username))"
                    )
                    conn.execute(
                        "DELETE FROM credentials WHERE platform=? AND username=?",
                        (platform, username),
                    )
                    conn.commit()
                return jsonify({"message": "Credential deleted"})
            return jsonify({"error": "platform and username required"}), 400
        with sqlite3.connect(db) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS credentials (platform TEXT, username TEXT, password TEXT, updated_at TEXT, PRIMARY KEY(platform, username))"
            )
            cur = conn.execute("SELECT platform, username, updated_at FROM credentials ORDER BY platform, username")
            rows = cur.fetchall()
        return jsonify([{"platform": r[0], "username": r[1], "updated_at": r[2]} for r in rows])

    @app.route("/api/farm", methods=["POST"])
    def api_farm():
        if not api_limiter.allow(request.remote_addr or "local"):
            return jsonify({"error": "Rate limited. Slow down."}), 429
        data = request.get_json(force=True)
        platform = data.get("platform", "").strip().lower()
        count = int(data.get("count", 3))
        if platform not in PLATFORM_CONFIGS:
            return jsonify({"error": f"Unknown platform: {platform}"}), 400
        if count < 1 or count > 50:
            return jsonify({"error": "Count must be 1-50"}), 400
        LOG.info("Farm: %d %s accounts", count, platform)
        job_id = f"farm-{int(time.time())}-{random.randint(1000,9999)}"
        def _do_farm():
            try:
                if platform == "youtube":
                    farmer = YouTubeAccountPoolManager()
                else:
                    farmer = api_farm_and_follow.farmer
                result = farmer.farm_accounts(platform, count)
                with _active_slithers_lock:
                    active_slithers[job_id] = {"status": "completed", "result": result}
            except Exception as e:
                LOG.error("Farm job %s failed: %s", job_id, e)
                with _active_slithers_lock:
                    active_slithers[job_id] = {"status": "failed", "error": str(e)}
        threading.Thread(target=_do_farm, daemon=True).start()
        with _active_slithers_lock:
            active_slithers[job_id] = {"status": "running", "platform": platform, "count": count}
        return jsonify({"job_id": job_id, "message": f"Farming {count} {platform} accounts"})

    @app.route("/api/api-follow", methods=["POST"])
    def api_api_follow():
        if not api_limiter.allow(request.remote_addr or "local"):
            return jsonify({"error": "Rate limited. Slow down."}), 429
        data = request.get_json(force=True)
        platform = data.get("platform", "").strip().lower()
        targets = data.get("targets", [])
        farm_count = int(data.get("farm_count", 2))
        if platform not in PLATFORM_CONFIGS:
            return jsonify({"error": f"Unknown platform: {platform}"}), 400
        if not targets:
            return jsonify({"error": "targets list is required"}), 400
        if isinstance(targets, str):
            targets = [t.strip() for t in targets.split(",") if t.strip()]
        LOG.info("API follow: %d targets on %s", len(targets), platform)
        job_id = f"apif-{int(time.time())}-{random.randint(1000,9999)}"
        def _do_api_follow():
            try:
                if platform == "youtube":
                    result = youtube_farm_and_subscribe.run(platform, targets, farm_count=farm_count)
                else:
                    result = api_farm_and_follow.run(platform, targets, farm_count=farm_count)
                with _active_slithers_lock:
                    active_slithers[job_id] = {"status": "completed", "result": result}
            except Exception as e:
                LOG.error("API follow job %s failed: %s", job_id, e)
                with _active_slithers_lock:
                    active_slithers[job_id] = {"status": "failed", "error": str(e)}
        threading.Thread(target=_do_api_follow, daemon=True).start()
        with _active_slithers_lock:
            active_slithers[job_id] = {"status": "running", "platform": platform, "targets": len(targets)}
        return jsonify({"job_id": job_id, "message": f"API-following {len(targets)} targets on {platform}"})

    @app.route("/api/guide")
    def api_guide():
        pool = AccountPool()
        pool_stats = pool.stats()
        proxy_stats = proxy_pool.stats()
        qsize = task_queue.qsize()
        active = {k: v for k, v in active_slithers.items() if isinstance(v, dict) and v.get("status") in ("running", "queued")}

        steps = []
        issues = []
        tips = []

        has_chromium = os.path.isdir(os.path.join(
            os.environ.get("LOCALAPPDATA", ""), "ms-playwright", "chromium-1223"
        )) or os.path.isdir(os.path.join(
            os.environ.get("USERPROFILE", ""), "AppData", "Local", "ms-playwright", "chromium-1223"
        ))

        # Step 1: Check browser
        if has_chromium:
            steps.append({"id": "browser", "label": "Playwright Chromium installed", "done": True, "help": "Browser engine ready for automation."})
        else:
            steps.append({"id": "browser", "label": "Install Playwright Chromium", "done": False, "help": "Run: python -m playwright install chromium", "action": "install"})
            issues.append("Playwright Chromium is not installed. The browser automation engine is required.")

        # Step 2: Check proxies
        if proxy_stats.get("alive", 0) >= 3:
            steps.append({"id": "proxies", "label": f"{proxy_stats['alive']} alive proxies", "done": True, "help": "Proxies rotate per account to avoid IP bans."})
        elif proxy_stats.get("total", 0) > 0:
            steps.append({"id": "proxies", "label": f"{proxy_stats['alive']}/{proxy_stats['total']} proxies alive", "done": proxy_stats['alive'] > 0, "help": "Try validating proxies or adding more. Fewer than 3 alive proxies increases ban risk."})
            tips.append("Run a local proxy service like Cloudflare WARP (warp-svc) for best results. JakeTheSnake detects it automatically.")
        else:
            steps.append({"id": "proxies", "label": "Add proxies or connect WARP/Tor", "done": False, "help": "The system can scrape free proxies automatically, or detect WARP/Tor on localhost.", "action": "auto_scrape"})
            issues.append("No proxies configured. Instagram blocks datacenter IPs. Run Cloudflare WARP or Tor for residential-grade IPs.")

        # Step 3: Check account pool
        available = pool_stats.get("active", 0) + pool_stats.get("fresh", 0)
        if available >= 1:
            steps.append({"id": "pool", "label": f"{available} accounts in pool", "done": True, "help": f"{pool_stats['fresh']} fresh, {pool_stats['active']} active. Farm more accounts to scale."})
        else:
            steps.append({"id": "pool", "label": "Farm accounts", "done": False, "help": "Create accounts via browser automation. Each account can follow 50+ targets.", "action": "farm"})

        # Step 4: Follow targets
        steps.append({"id": "follow", "label": "Ready to follow/subscribe", "done": False, "help": "Enter target usernames and start following via API. Supports Instagram and YouTube."})

        # System health
        warp_running = False
        tor_running = False
        import socket
        for host, port, name in [("127.0.0.1", 40000, "WARP"), ("127.0.0.1", 9050, "Tor"), ("127.0.0.1", 8118, "Privoxy")]:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(1)
            try:
                s.connect((host, port))
                if name == "WARP": warp_running = True
                if name == "Tor": tor_running = True
                tips.append(f"{name} is running on localhost:{port} — residential IP detected!")
            except Exception:
                pass
            finally:
                s.close()

        if warp_running:
            steps.append({"id": "warp", "label": "Cloudflare WARP active", "done": True, "help": "WARP provides residential-grade IPs. Best for signup success."})
        if tor_running:
            steps.append({"id": "tor", "label": "Tor detected — will use", "done": True, "help": "Tor exit nodes appear as residential IPs."})

        next_step = None
        for s in steps:
            if not s.get("done"):
                next_step = s
                break

        return jsonify({
            "status": "ok",
            "browser_ready": has_chromium,
            "proxies_ready": proxy_stats.get("alive", 0) >= 3,
            "pool_ready": available >= 1,
            "warp_active": warp_running,
            "tor_active": tor_running,
            "next_step": next_step,
            "steps": steps,
            "issues": issues,
            "tips": tips,
            "active_jobs": len(active),
        })

    @app.route("/api/pool/stats")
    def api_pool_stats():
        pool = AccountPool()
        stats = pool.stats()
        return jsonify(stats)

    @app.route("/api/pool/accounts")
    def api_pool_accounts():
        pool = AccountPool()
        accounts = pool.get_all()
        return jsonify(accounts[:100])

    # ===== NEST (Production & Strike Command) =====
    @app.route("/api/nest/produce", methods=["POST"])
    def api_nest_produce():
        data = request.get_json(force=True) or {}
        platform = data.get("platform", "instagram").strip().lower()
        per_hour = int(data.get("per_hour", 3))
        max_accounts = data.get("max_accounts")
        if max_accounts is not None:
            max_accounts = int(max_accounts)
        if platform not in PLATFORM_CONFIGS:
            return jsonify({"error": "Unknown platform"}), 400
        if platform == "youtube":
            result = youtube_nest.start_production(platform, per_hour, max_accounts)
        else:
            result = nest.start_production(platform, per_hour, max_accounts)
        return jsonify(result)

    @app.route("/api/nest/halt", methods=["POST"])
    def api_nest_halt():
        ig_result = nest.stop_production()
        yt_result = youtube_nest.stop_production()
        return jsonify({"instagram": ig_result, "youtube": yt_result})

    @app.route("/api/nest/status")
    def api_nest_status():
        return jsonify({
            "instagram": nest.production_status(),
            "youtube": youtube_nest.production_status(),
        })

    @app.route("/api/nest/armory")
    def api_nest_armory():
        platform = request.args.get("platform", "")
        status = request.args.get("status", "")
        p = platform if platform else None
        s = status if status else None
        ig_accounts = nest.armory(p, s)
        yt_accounts = youtube_nest.armory(p, s)
        return jsonify({"instagram": ig_accounts, "youtube": yt_accounts})

    @app.route("/api/nest/strike", methods=["POST"])
    def api_nest_strike():
        data = request.get_json(force=True) or {}
        platform = data.get("platform", "instagram").strip().lower()
        targets = data.get("targets", [])
        account_ids = data.get("account_ids")
        if isinstance(targets, str):
            targets = [t.strip() for t in targets.split(",") if t.strip()]
        if not targets:
            return jsonify({"error": "targets required"}), 400
        if platform not in PLATFORM_CONFIGS:
            return jsonify({"error": "Unknown platform"}), 400
        job_id = f"strike-{int(time.time())}-{random.randint(1000,9999)}"
        def _do_strike():
            try:
                striker = youtube_nest if platform == "youtube" else nest
                if account_ids:
                    result = striker.strike(platform, targets, account_ids=account_ids)
                else:
                    result = striker.strike_all(platform, targets)
                with _active_slithers_lock:
                    active_slithers[job_id] = {"status": "completed", "result": result}
            except Exception as e:
                LOG.error("Strike %s failed: %s", job_id, e)
                with _active_slithers_lock:
                    active_slithers[job_id] = {"status": "failed", "error": str(e)}
        threading.Thread(target=_do_strike, daemon=True).start()
        with _active_slithers_lock:
            active_slithers[job_id] = {"status": "running"}
        return jsonify({"job_id": job_id, "message": f"Strike: {len(targets)} targets, {'all accounts' if not account_ids else str(len(account_ids))+' accounts'}"})

    @app.route("/api/nest/stats")
    def api_nest_stats():
        pool = AccountPool()
        pool_stats = pool.stats()
        ig_prod = nest.production_status()
        yt_prod = youtube_nest.production_status()
        return jsonify({
            "pool": pool_stats,
            "production": {"instagram": ig_prod, "youtube": yt_prod},
            "total_pool_accounts": pool_stats.get("active", 0) + pool_stats.get("fresh", 0),
        })

    @app.route("/health")
    def health():
        return jsonify({
            "status": "ok",
            "app": "JakeTheSnake",
            "version": __import__("jts").__version__,
            "queue_size": task_queue.qsize(),
            "proxies": proxy_pool.stats(),
            "scheduled_jobs": len(scheduled_jobs),
        })

    @app.route("/api/tor/rotate", methods=["POST"])
    def api_tor_rotate():
        from .models import tor_ctrl
        if tor_ctrl.available:
            ok = tor_ctrl.new_identity()
            return jsonify({"success": ok, "message": "TOR circuit rotated" if ok else "Rotation failed"})
        return jsonify({"success": False, "message": "TOR control port not available"}), 400

    @app.route("/api/warp/status")
    def api_warp_status():
        from .models import multi_warp
        return jsonify({
            "instances": len(multi_warp.instances),
            "ports": multi_warp.instances,
            "description": multi_warp.describe(),
        })

    @app.route("/api/fingerprint/<account_id>")
    def api_fingerprint(account_id):
        from .models import AccountFingerprintStore
        fp = AccountFingerprintStore.get(account_id)
        return jsonify(fp)

    # ===== LIVE VIEWER (SSE + REST events) =====
    @app.route("/api/events/stream")
    def api_events_stream():
        from .models import event_bus
        client_id = f"viewer-{time.time()}-{random.randint(1000,9999)}"
        q = event_bus.subscribe(client_id)
        def generate():
            try:
                for evt in event_bus.get_events(limit=50):
                    yield f"data: {json.dumps(evt)}\n\n"
                while True:
                    try:
                        evt = q.get(timeout=30)
                        yield f"data: {json.dumps(evt)}\n\n"
                    except queue.Empty:
                        yield ": keepalive\n\n"
            except GeneratorExit:
                event_bus.unsubscribe(client_id)
        return Response(generate(), mimetype="text/event-stream")

    @app.route("/api/events")
    def api_events():
        from .models import event_bus
        agent_id = request.args.get("agent_id", "")
        limit = int(request.args.get("limit", 100))
        evts = event_bus.get_events(agent_id=agent_id if agent_id else None, limit=limit)
        active = event_bus.get_active_agents()
        return jsonify({"events": evts, "active_agents": active})

    @app.route("/api/events/clear", methods=["POST"])
    def api_events_clear():
        from .models import event_bus
        agent_id = request.args.get("agent_id", "")
        event_bus.clear(agent_id=agent_id if agent_id else None)
        return jsonify({"message": "Events cleared"})

    @app.route("/api/viewer")
    def api_viewer():
        return render_template("viewer.html")

    return app


def _init_notifiers():
    if Config.NOTIFY_METHOD == "webhook" and Config.NOTIFY_WEBHOOK_URL:
        notifier.channels.append({"method": "webhook", "config": {"url": Config.NOTIFY_WEBHOOK_URL}})
    elif Config.NOTIFY_METHOD == "sendgrid" and os.environ.get("SENDGRID_API_KEY"):
        notifier.channels.append({
            "method": "sendgrid",
            "config": {
                "to": Config.NOTIFY_EMAIL_TO,
                "from": Config.NOTIFY_EMAIL_FROM,
            },
        })
    elif Config.NOTIFY_METHOD == "slack" and os.environ.get("SLACK_WEBHOOK_URL"):
        notifier.channels.append({"method": "slack", "config": {"webhook_url": os.environ["SLACK_WEBHOOK_URL"]}})
    elif Config.NOTIFY_METHOD == "discord" and os.environ.get("DISCORD_WEBHOOK_URL"):
        notifier.channels.append({"method": "discord", "config": {"webhook_url": os.environ["DISCORD_WEBHOOK_URL"]}})
    elif Config.NOTIFY_METHOD == "email" and Config.NOTIFY_EMAIL_TO:
        notifier.channels.append({"method": "email", "config": {"to": Config.NOTIFY_EMAIL_TO, "from": Config.NOTIFY_EMAIL_FROM}})
