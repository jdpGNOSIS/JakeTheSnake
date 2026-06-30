import logging
from datetime import datetime

LOG = logging.getLogger("JakeTheSnake")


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
    def fetch_content(url, timeout=15):
        import requests
        resp = requests.get(url, timeout=timeout)
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def fetch_content_text(url, timeout=15):
        import requests
        resp = requests.get(url, timeout=timeout)
        resp.raise_for_status()
        return resp.text
