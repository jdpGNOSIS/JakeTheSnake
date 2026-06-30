import json
import logging
import os
import socket

import requests

LOG = logging.getLogger("JakeTheSnake")


class NotificationService:
    def __init__(self):
        self.channels = []

    def send(self, subject, message, channel_config=None):
        if channel_config is None:
            channel_config = {}
        method = channel_config.get("method", "log")
        if method == "email":
            self._send_email(subject, message, channel_config)
        elif method == "sendgrid":
            self._send_sendgrid(subject, message, channel_config)
        elif method == "mailgun":
            self._send_mailgun(subject, message, channel_config)
        elif method == "webhook":
            self._send_webhook(subject, message, channel_config)
        elif method == "slack":
            self._send_slack(subject, message, channel_config)
        elif method == "discord":
            self._send_discord(subject, message, channel_config)
        elif method == "socket":
            self._send_socket(subject, message, channel_config)
        else:
            LOG.info("[NOTIFY] %s: %s", subject, message)

    def _send_email(self, subject, message, cfg):
        try:
            import smtplib
            from email.mime.text import MIMEText
            to = cfg.get("to") or os.environ.get("JTS_NOTIFY_EMAIL_TO")
            if not to:
                LOG.warning("No email recipient configured")
                return
            smtp_host = cfg.get("smtp_host") or os.environ.get("JTS_NOTIFY_SMTP_HOST", "localhost")
            smtp_port = int(cfg.get("smtp_port") or os.environ.get("JTS_NOTIFY_SMTP_PORT", 25))
            smtp_user = cfg.get("smtp_user") or os.environ.get("JTS_NOTIFY_SMTP_USER", "")
            smtp_pass = cfg.get("smtp_pass") or os.environ.get("JTS_NOTIFY_SMTP_PASS", "")
            use_tls = cfg.get("smtp_tls") or os.environ.get("JTS_NOTIFY_SMTP_TLS", "0")
            msg = MIMEText(message)
            msg["Subject"] = subject
            msg["From"] = cfg.get("from") or os.environ.get("JTS_NOTIFY_EMAIL_FROM", "jake@snakemail.com")
            msg["To"] = to
            with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as s:
                if use_tls in ("1", "true", "yes"):
                    s.starttls()
                if smtp_user and smtp_pass:
                    s.login(smtp_user, smtp_pass)
                s.send_message(msg)
            LOG.info("Email sent to %s via %s:%d", to, smtp_host, smtp_port)
        except Exception as e:
            LOG.error("Email failed: %s", e)

    def _send_sendgrid(self, subject, message, cfg):
        api_key = cfg.get("api_key") or os.environ.get("SENDGRID_API_KEY", "")
        if not api_key:
            LOG.warning("SendGrid: no API key")
            return
        to = cfg.get("to") or os.environ.get("JTS_NOTIFY_EMAIL_TO", "")
        from_ = cfg.get("from") or os.environ.get("JTS_NOTIFY_EMAIL_FROM", "jake@snakemail.com")
        if not to:
            return
        try:
            r = requests.post(
                "https://api.sendgrid.com/v3/mail/send",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "personalizations": [{"to": [{"email": to}]}],
                    "from": {"email": from_},
                    "subject": subject,
                    "content": [{"type": "text/plain", "value": message}],
                },
                timeout=15,
            )
            r.raise_for_status()
            LOG.info("SendGrid: sent to %s (HTTP %d)", to, r.status_code)
        except Exception as e:
            LOG.error("SendGrid failed: %s", e)

    def _send_mailgun(self, subject, message, cfg):
        api_key = cfg.get("api_key") or os.environ.get("MAILGUN_API_KEY", "")
        domain = cfg.get("domain") or os.environ.get("MAILGUN_DOMAIN", "")
        to = cfg.get("to") or os.environ.get("JTS_NOTIFY_EMAIL_TO", "")
        from_ = cfg.get("from") or os.environ.get("JTS_NOTIFY_EMAIL_FROM", f"jake@{domain}" if domain else "jake@snakemail.com")
        if not api_key or not domain or not to:
            LOG.warning("Mailgun: missing config")
            return
        try:
            r = requests.post(
                f"https://api.mailgun.net/v3/{domain}/messages",
                auth=("api", api_key),
                data={"from": from_, "to": to, "subject": subject, "text": message},
                timeout=15,
            )
            r.raise_for_status()
            LOG.info("Mailgun: sent to %s", to)
        except Exception as e:
            LOG.error("Mailgun failed: %s", e)

    def _send_webhook(self, subject, message, cfg):
        url = cfg.get("url") or os.environ.get("JTS_NOTIFY_WEBHOOK_URL", "")
        if not url:
            return
        try:
            payload = {"subject": subject, "message": message, "timestamp": __import__("datetime").datetime.utcnow().isoformat()}
            headers = {"Content-Type": "application/json"}
            token = cfg.get("token") or os.environ.get("JTS_NOTIFY_WEBHOOK_TOKEN", "")
            if token:
                headers["Authorization"] = f"Bearer {token}"
            r = requests.post(url, json=payload, headers=headers, timeout=15)
            r.raise_for_status()
            LOG.info("Webhook sent to %s (HTTP %d)", url, r.status_code)
        except Exception as e:
            LOG.error("Webhook failed: %s", e)

    def _send_slack(self, subject, message, cfg):
        webhook_url = cfg.get("webhook_url") or os.environ.get("SLACK_WEBHOOK_URL", "")
        if not webhook_url:
            LOG.warning("Slack: no webhook URL")
            return
        try:
            blocks = [
                {"type": "header", "text": {"type": "plain_text", "text": subject}},
                {"type": "section", "text": {"type": "mrkdwn", "text": f"```{message}```"}},
                {
                    "type": "context",
                    "elements": [
                        {"type": "mrkdwn", "text": f"JakeTheSnake 🐍 | {__import__('datetime').datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')}"}
                    ],
                },
            ]
            r = requests.post(webhook_url, json={"blocks": blocks}, timeout=15)
            r.raise_for_status()
            LOG.info("Slack notification sent")
        except Exception as e:
            LOG.error("Slack failed: %s", e)

    def _send_discord(self, subject, message, cfg):
        webhook_url = cfg.get("webhook_url") or os.environ.get("DISCORD_WEBHOOK_URL", "")
        if not webhook_url:
            LOG.warning("Discord: no webhook URL")
            return
        try:
            embed = {
                "title": subject,
                "description": f"```{message[:4096]}```",
                "color": 0x3ab63a,
                "footer": {"text": "JakeTheSnake 🐍"},
                "timestamp": __import__("datetime").datetime.utcnow().isoformat() + "Z",
            }
            r = requests.post(webhook_url, json={"embeds": [embed]}, timeout=15)
            r.raise_for_status()
            LOG.info("Discord notification sent")
        except Exception as e:
            LOG.error("Discord failed: %s", e)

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
