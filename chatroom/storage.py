import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Store:
    def __init__(self, database):
        Path(database).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.connection = sqlite3.connect(database, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY,
                salt BLOB NOT NULL,
                password_hash BLOB NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender TEXT NOT NULL REFERENCES users(username),
                recipient TEXT REFERENCES users(username),
                kind TEXT NOT NULL CHECK(kind IN ('text', 'image')),
                content TEXT NOT NULL,
                filename TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                recalled_at TEXT
            );
            CREATE INDEX IF NOT EXISTS messages_recipient_id ON messages(recipient, id);
            CREATE INDEX IF NOT EXISTS messages_sender_recipient_id ON messages(sender, recipient, id);
            CREATE INDEX IF NOT EXISTS messages_group_time ON messages(recipient, created_at);
            CREATE TABLE IF NOT EXISTS agent_jobs (
                id TEXT PRIMARY KEY,
                trigger TEXT NOT NULL,
                requested_by TEXT,
                schedule_key TEXT UNIQUE,
                window_start TEXT NOT NULL,
                window_end TEXT NOT NULL,
                created_at TEXT NOT NULL,
                finished_at TEXT,
                status TEXT NOT NULL,
                error TEXT NOT NULL DEFAULT '',
                result_json TEXT
            );
            CREATE TABLE IF NOT EXISTS agent_tool_calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL REFERENCES agent_jobs(id),
                tool TEXT NOT NULL,
                arguments TEXT NOT NULL,
                result TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS agent_inbox (
                username TEXT PRIMARY KEY REFERENCES users(username),
                last_seen_id INTEGER NOT NULL DEFAULT 0
            );
        """)

    def ensure_agent(self):
        with self.lock, self.connection:
            self.connection.execute("INSERT OR IGNORE INTO users VALUES (?, ?, ?, ?)",
                                    ("Agent", secrets.token_bytes(16), secrets.token_bytes(32), timestamp()))

    def human_users(self):
        with self.lock:
            return [row[0] for row in self.connection.execute(
                "SELECT username FROM users WHERE username != 'Agent' ORDER BY username")]

    def group_window(self, start, end, limit=2000):
        start_time, end_time = datetime.fromisoformat(start), datetime.fromisoformat(end)
        messages = []
        with self.lock:
            cursor = self.connection.execute(
                "SELECT * FROM messages WHERE recipient IS NULL AND sender != 'Agent' "
                "AND recalled_at IS NULL AND julianday(created_at)>=julianday(?) "
                "AND julianday(created_at)<=julianday(?) ORDER BY id", (start, end))
            while rows := cursor.fetchmany(100):
                for row in rows:
                    if start_time <= datetime.fromisoformat(row["created_at"]) < end_time:
                        messages.append(self.serialize(row))
                        if len(messages) > limit:
                            raise ValueError("过去 24 小时超过 2000 条群聊，超出单次总结上限；未截断或遗漏生成总结")
        return messages

    def create_agent_job(self, job_id, trigger, requester, start, end, schedule_key=None):
        with self.lock, self.connection:
            cursor = self.connection.execute(
                "INSERT OR IGNORE INTO agent_jobs(id,trigger,requested_by,schedule_key,window_start,window_end,created_at,status) "
                "VALUES (?,?,?,?,?,?,?,'queued')", (job_id, trigger, requester, schedule_key, start, end, timestamp()))
            return cursor.rowcount == 1

    def update_agent_job(self, job_id, status, error=""):
        with self.lock, self.connection:
            self.connection.execute("UPDATE agent_jobs SET status=?,error=?,finished_at=? WHERE id=?",
                                    (status, error, timestamp() if status != "running" else None, job_id))

    def interrupt_agent_jobs(self):
        with self.lock, self.connection:
            self.connection.execute(
                "UPDATE agent_jobs SET status='interrupted', error='服务器重启，未完成的任务已中止',finished_at=? "
                "WHERE status IN ('queued','running')", (timestamp(),))

    def audit_agent_tool(self, job_id, name, arguments, result):
        with self.lock, self.connection:
            self.connection.execute(
                "INSERT INTO agent_tool_calls(job_id,tool,arguments,result,created_at) VALUES (?,?,?,?,?)",
                (job_id, name, json.dumps(arguments, ensure_ascii=False), json.dumps(result, ensure_ascii=False), timestamp()))

    def agent_job(self, job_id):
        with self.lock:
            row = self.connection.execute("SELECT * FROM agent_jobs WHERE id=?", (job_id,)).fetchone()
            return dict(row) if row else None

    def agent_logs(self):
        with self.lock:
            jobs = [dict(row) for row in self.connection.execute(
                "SELECT id,trigger,requested_by,window_start,window_end,created_at,finished_at,status,error "
                "FROM agent_jobs ORDER BY rowid DESC LIMIT 20")]
            calls = [dict(row) for row in self.connection.execute(
                "SELECT * FROM agent_tool_calls ORDER BY id DESC LIMIT 40")]
        return {"jobs": jobs, "calls": calls}

    def commit_agent_result(self, job_id, result, deliveries, source_ids=()):
        messages = []
        with self.lock, self.connection:
            job = self.agent_job(job_id)
            if not job or job["status"] != "running":
                raise ValueError("任务状态不允许再次投递")
            if source_ids:
                placeholders = ",".join("?" for _ in source_ids)
                valid = self.connection.execute(
                    "SELECT COUNT(*) FROM messages WHERE recalled_at IS NULL AND recipient IS NULL "
                    "AND id IN (" + placeholders + ")", list(source_ids)).fetchone()[0]
                if valid != len(source_ids):
                    raise ValueError("总结期间有原始消息被撤回，请重新发起总结")
            for recipient, content in deliveries:
                cursor = self.connection.execute(
                    "INSERT INTO messages(sender,recipient,kind,content,filename,created_at) VALUES ('Agent',?,'text',?,'',?)",
                    (recipient, content, timestamp()))
                messages.append(self.get_message(cursor.lastrowid))
            self.connection.execute(
                "UPDATE agent_jobs SET status='completed',result_json=?,finished_at=? WHERE id=?",
                (json.dumps(result, ensure_ascii=False), timestamp(), job_id))
        return messages

    def unread_agent_count(self, username):
        with self.lock:
            return self.connection.execute(
                "SELECT COUNT(*) FROM messages WHERE sender='Agent' AND recipient=? AND id>"
                "COALESCE((SELECT last_seen_id FROM agent_inbox WHERE username=?),0)", (username, username)
            ).fetchone()[0]

    def mark_agent_seen(self, username, message_id):
        with self.lock, self.connection:
            self.connection.execute(
                "INSERT INTO agent_inbox VALUES (?,?) ON CONFLICT(username) DO UPDATE SET "
                "last_seen_id=MAX(last_seen_id,excluded.last_seen_id)", (username, message_id))

    def register(self, username, password):
        salt = secrets.token_bytes(16)
        password_hash = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200000)
        with self.lock, self.connection:
            try:
                self.connection.execute(
                    "INSERT INTO users VALUES (?, ?, ?, ?)",
                    (username, salt, password_hash, timestamp()),
                )
            except sqlite3.IntegrityError as error:
                raise ValueError("用户名已存在") from error

    def authenticate(self, username, password):
        with self.lock:
            account = self.connection.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        salt = account["salt"] if account else bytes(16)
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200000)
        return account is not None and hmac.compare_digest(candidate, account["password_hash"])

    def user_exists(self, username):
        with self.lock:
            return self.connection.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone() is not None

    @staticmethod
    def serialize(row):
        message = dict(row)
        message["scope"] = "private" if message["recipient"] else "group"
        return message

    def add_message(self, sender, recipient, kind, content, filename=""):
        with self.lock, self.connection:
            cursor = self.connection.execute(
                "INSERT INTO messages(sender, recipient, kind, content, filename, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (sender, recipient, kind, content, filename, timestamp()),
            )
            return self.get_message(cursor.lastrowid)

    def get_message(self, message_id):
        with self.lock:
            row = self.connection.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
            return self.serialize(row) if row else None

    def recall(self, message_id, username):
        with self.lock, self.connection:
            message = self.get_message(message_id)
            if not message or message["sender"] != username:
                raise ValueError("只能撤回自己发送的消息")
            if message["recalled_at"]:
                raise ValueError("消息已经撤回")
            self.connection.execute(
                "UPDATE messages SET content='', filename='', recalled_at=? WHERE id=?",
                (timestamp(), message_id),
            )
            return self.get_message(message_id)

    def history(self, username, scope, target, query="", before_id=None, limit=30):
        parameters = []
        if scope == "group":
            condition = "recipient IS NULL"
        else:
            condition = "((sender=? AND recipient=?) OR (sender=? AND recipient=?))"
            parameters.extend((username, target, target, username))
        if query:
            condition += " AND kind='text' AND recalled_at IS NULL AND content LIKE ? ESCAPE '\\'"
            escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            parameters.append("%" + escaped + "%")
        if before_id is not None:
            condition += " AND id<?"
            parameters.append(before_id)
        parameters.append(limit + 1)
        with self.lock:
            rows = self.connection.execute(
                "SELECT * FROM messages WHERE " + condition + " ORDER BY id DESC LIMIT ?", parameters
            ).fetchall()
        has_more = len(rows) > limit
        messages = [self.serialize(row) for row in reversed(rows[:limit])]
        return messages, messages[0]["id"] if messages and has_more else None

    def close(self):
        with self.lock:
            self.connection.close()
