import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .credentials import load_key


class AgentError(ValueError):
    pass


@dataclass(frozen=True)
class AgentConfig:
    api_key: str = field(default="", repr=False)
    base_url: str = "https://cf.api.fan/v1"
    model: str = "deepseek-v4-flash"
    timeout: float = 60
    daily_hour: int = 8
    daily_enabled: bool = True
    cooldown_seconds: float = 30
    max_history_chars: int = 120000
    enabled: bool = True

    def __post_init__(self):
        address = urllib.parse.urlsplit(self.base_url)
        if address.scheme != "https" or not address.netloc or address.username or address.password or address.query or address.fragment:
            raise ValueError("AI 接口必须是无账号密码、无查询参数的 HTTPS 地址")
        if not 0 <= self.daily_hour <= 23 or not 1 <= self.timeout <= 120:
            raise ValueError("AI 定时小时或接口超时配置无效")
        if not self.model.strip() or self.cooldown_seconds < 0 or self.max_history_chars < 1000:
            raise ValueError("AI 模型或长度限制配置无效")

    @classmethod
    def from_environment(cls):
        enabled = os.environ.get("CHATROOM_AGENT_ENABLED", "1") != "0"
        return cls(api_key=load_key() if enabled else "",
                   base_url=os.environ.get("CHATROOM_AI_BASE_URL", "https://cf.api.fan/v1").rstrip("/"),
                   model=os.environ.get("CHATROOM_AI_MODEL", "deepseek-v4-flash"),
                   daily_hour=int(os.environ.get("CHATROOM_AI_DAILY_HOUR", "8")),
                   daily_enabled=os.environ.get("CHATROOM_AI_SCHEDULE", "1") != "0", enabled=enabled)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class ChatCompletionBackend:
    def __init__(self, config):
        self.config = config
        self.opener = urllib.request.build_opener(NoRedirect())

    def request(self, path, payload=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            self.config.base_url.rstrip("/") + path, data=body,
            headers={"Authorization": "Bearer " + self.config.api_key,
                     "Content-Type": "application/json", "User-Agent": "TCPChatroom/1.0"},
            method="POST" if payload is not None else "GET",
        )
        try:
            with self.opener.open(request, timeout=self.config.timeout) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise AgentError("AI 响应过大")
            return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as error:
            raise AgentError(f"AI 接口返回 HTTP {error.code}，请检查密钥、模型、余额或接口状态") from None
        except (urllib.error.URLError, OSError, socket.timeout):
            raise AgentError("AI 接口连接失败或超时，请检查网络后重试") from None
        except (UnicodeError, json.JSONDecodeError, RecursionError):
            raise AgentError("AI 接口返回了无效 JSON") from None

    def complete(self, messages, **options):
        response = self.request("/chat/completions", {
            "model": self.config.model, "messages": messages, "stream": False,
            "temperature": 0.1, "max_tokens": 7000, **options,
        })
        try:
            choice = response["choices"][0]
            message = choice["message"]
            if choice.get("finish_reason") in ("length", "content_filter"):
                raise AgentError("AI 输出被截断或过滤，未发送不完整的总结")
            if not isinstance(message, dict):
                raise TypeError()
            return message
        except (KeyError, IndexError, TypeError):
            raise AgentError("AI 接口响应缺少有效结果") from None
