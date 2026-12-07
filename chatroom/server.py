import argparse
import base64
import binascii
import re
import socket
import struct
import threading

from .agent import AgentContext, AgentService, is_summary_command
from .ai_provider import AgentConfig
from .log import configure_logging, logger
from .protocol import ProtocolError, encode_frame, receive_frame
from .storage import Store


MAX_IMAGE_BYTES = 1024 * 1024


class Session:
    def __init__(self, connection):
        self.connection = connection
        self.username = None
        self.send_lock = threading.Lock()

    def send(self, message):
        with self.send_lock:
            self.connection.sendall(encode_frame(message))

    def close(self):
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.connection.close()


class ChatServer:
    def __init__(self, host="0.0.0.0", port=9009, database="data/chat.db", agent_config=None, agent_backend=None):
        self.store = Store(database)
        self.lock = threading.RLock()
        self.sessions = set()
        self.users = {}
        self.threads = set()
        self.stopping = threading.Event()
        self.scheduler = None
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.listener.bind((host, port))
            self.listener.listen(64)
            self.listener.settimeout(0.5)
        except OSError:
            self.listener.close()
            self.store.close()
            raise
        self.address = self.listener.getsockname()
        if agent_config is None:
            try:
                agent_config = AgentConfig.from_environment()
            except (ValueError, OSError):
                logger.warning("Agent 配置不可用，继续提供基础聊天。请重新配置服务端密钥及模型参数。")
                agent_config = AgentConfig(enabled=False)
        self.agent = AgentService(self.store, self._agent_publish, self._agent_deliver, agent_config, agent_backend)

    def _agent_publish(self, recipient, content):
        with self.lock:
            if not self.stopping.is_set():
                self._publish(self.store.add_message("Agent", recipient, "text", content))

    def _agent_deliver(self, job_id, result, deliveries, source_ids):
        with self.lock:
            if self.stopping.is_set():
                raise ValueError("服务端关闭，本次总结未投递")
            messages = self.store.commit_agent_result(job_id, result, deliveries, source_ids)
            for message in messages:
                self._publish(message)

    def _schedule_agent(self):
        while not self.stopping.is_set():
            try:
                self.agent.schedule_tick()
            except Exception:
                logger.exception("Agent 定时检查失败，下一轮重试；基础聊天继续运行")
            self.stopping.wait(15)

    def serve_forever(self):
        logger.info("TCP 服务启动 {}:{}，按 Ctrl+C 关闭", *self.address)
        if not self.agent.enabled:
            logger.info("Agent 未启用，基础聊天正常可用")
        elif not self.agent.config.daily_enabled:
            logger.info("Agent 已启用 model={}，每日定时总结已关闭", self.agent.config.model)
        if self.agent.enabled and self.agent.config.daily_enabled:
            logger.info("Agent 已启用 model={} 每日 {:02d}:00 Asia/Shanghai", self.agent.config.model, self.agent.config.daily_hour)
            self.scheduler = threading.Thread(target=self._schedule_agent, daemon=True, name="agent-daily")
            self.scheduler.start()
        while not self.stopping.is_set():
            try:
                connection, address = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                if self.stopping.is_set():
                    break
                raise
            connection.settimeout(1)
            session = Session(connection)
            thread = threading.Thread(target=self._serve_session, args=(session, address), daemon=True)
            with self.lock:
                if self.stopping.is_set():
                    session.close()
                    break
                self.sessions.add(session)
                self.threads.add(thread)
                logger.info("客户端连接 {}:{}，当前连接数={}", *address, len(self.sessions))
                thread.start()

    def _send(self, session, message):
        try:
            session.send(message)
        except (OSError, ProtocolError) as error:
            logger.warning("发送失败 user={} reason={}", session.username, error)
            session.close()

    def _presence(self):
        payload = {"type": "presence", "users": sorted(list(self.users) + (["Agent"] if self.agent.enabled else []))}
        for session in list(self.users.values()):
            self._send(session, payload)

    def _publish(self, message, event="message"):
        if message["scope"] == "group":
            recipients = list(self.users.values())
        else:
            recipients = [self.users[name] for name in {message["sender"], message["recipient"]} if name in self.users]
        for recipient in recipients:
            self._send(recipient, {"type": event, "message": message})
        logger.info("消息投递 event={} id={} scope={} sender={} target={} kind={} recipients={}",
                    event, message["id"], message["scope"], message["sender"], message["recipient"],
                    message["kind"], len(recipients))

    def _serve_session(self, session, address):
        try:
            while not self.stopping.is_set():
                request = receive_frame(session.connection)
                request_id = request.get("request_id")
                if request_id is not None and (not isinstance(request_id, str) or len(request_id) > 64):
                    raise ProtocolError("request_id 无效")
                try:
                    self._dispatch(session, request)
                except ValueError as error:
                    logger.warning("请求被拒绝 address={} user={} reason={}", address, session.username, error)
                    self._send(session, {"type": "error", "request_id": request_id, "message": str(error)})
        except (EOFError, OSError, ProtocolError, TimeoutError) as error:
            logger.info("连接关闭 address={} user={} reason={}", address, session.username, error)
        except Exception:
            logger.exception("处理客户端失败 address={} user={}", address, session.username)
            self._send(session, {"type": "error", "message": "服务器内部错误，请重试"})
        finally:
            with self.lock:
                self.sessions.discard(session)
                if session.username and self.users.get(session.username) is session:
                    del self.users[session.username]
                    logger.info("用户下线 user={}，当前在线人数={}", session.username, len(self.users))
                    self._presence()
                self.threads.discard(threading.current_thread())
            session.close()

    @staticmethod
    def _credentials(request):
        username, password = request.get("username"), request.get("password")
        if not isinstance(username, str) or not re.fullmatch(r"[\w\-]{1,20}", username):
            raise ValueError("用户名须为 1～20 位中文、字母、数字、下划线或短横线")
        if username.casefold() == "agent":
            raise ValueError("Agent 为系统保留名称")
        if not isinstance(password, str) or not 6 <= len(password) <= 128:
            raise ValueError("密码须为 6～128 位")
        return username, password

    def _conversation(self, session, request):
        scope = request.get("scope")
        if scope == "group":
            return scope, None
        target = request.get("target")
        if scope != "private" or not isinstance(target, str) or not self.store.user_exists(target):
            raise ValueError("私聊对象不存在或会话类型无效")
        if target == session.username:
            raise ValueError("请选择其他用户进行私聊")
        return scope, target

    @staticmethod
    def _image(content):
        if len(content) > (MAX_IMAGE_BYTES + 2) // 3 * 4:
            raise ValueError("图片不得超过 1 MiB")
        try:
            image_data = base64.b64decode(content, validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError("图片编码无效") from error
        if len(image_data) > MAX_IMAGE_BYTES:
            raise ValueError("图片不得超过 1 MiB")
        if image_data.startswith(b"\x89PNG\r\n\x1a\n") and len(image_data) >= 33 and image_data[12:16] == b"IHDR":
            width, height = struct.unpack("!II", image_data[16:24])
        elif image_data[:6] in (b"GIF87a", b"GIF89a") and len(image_data) >= 13:
            width, height = struct.unpack("<HH", image_data[6:10])
        else:
            raise ValueError("仅支持 PNG、GIF 图片")
        if not 0 < width <= 4096 or not 0 < height <= 4096 or width * height > 8000000:
            raise ValueError("图片尺寸过大或无效")

    def _dispatch(self, session, request):
        operation = request.get("type")
        request_id = request.get("request_id")
        if operation == "ping":
            self._send(session, {"type": "pong"})
            return
        if operation in ("register", "login"):
            if session.username:
                raise ValueError("当前连接已登录")
            username, password = self._credentials(request)
            if operation == "register":
                self.store.register(username, password)
                logger.info("用户注册成功 user={}", username)
                self._send(session, {"type": "registered", "request_id": request_id, "message": "注册成功，请登录"})
                return
            if not self.store.authenticate(username, password):
                raise ValueError("用户名或密码错误")
            with self.lock:
                if username in self.users:
                    raise ValueError("此用户已经在线，请先退出原客户端")
                session.username = username
                self.users[username] = session
                logger.info("用户登录成功 user={}，当前在线人数={}", username, len(self.users))
                self._send(session, {"type": "logged_in", "request_id": request_id,
                                     "username": username, "agent_enabled": self.agent.enabled,
                                     "agent_contact": self.store.user_exists("Agent"),
                                     "agent_unread": self.store.unread_agent_count(username),
                                     "agent_daily_enabled": self.agent.config.daily_enabled,
                                     "agent_hour": self.agent.config.daily_hour})
                self._presence()
            return
        if not session.username:
            raise ValueError("请先登录")
        with self.lock:
            if operation in ("send", "history", "agent"):
                scope, target = self._conversation(session, request)
            if operation == "send":
                kind, content = request.get("kind", "text"), request.get("content")
                if not isinstance(content, str):
                    raise ValueError("消息内容必须是字符串")
                filename = ""
                if kind == "text":
                    if not content.strip() or len(content) > 4000:
                        raise ValueError("文本消息须为 1～4000 字")
                elif kind == "image":
                    self._image(content)
                    filename = request.get("filename", "图片")
                    if not isinstance(filename, str) or len(filename) > 120:
                        raise ValueError("图片文件名无效")
                    filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
                else:
                    raise ValueError("不支持的消息类型")
                job_id = None
                if kind == "text" and is_summary_command(content):
                    job_id = self.agent.invoke(content, AgentContext(session.username, scope, target))
                message = self.store.add_message(session.username, target, kind, content, filename)
                self._publish(message)
                if job_id:
                    self._send(session, {"type": "agent_status", "job_id": job_id,
                                         "message": "总结任务已提交，完成后查看 Agent 私聊。"})
            elif operation == "history":
                query, before_id, limit = request.get("query", ""), request.get("before_id"), request.get("limit", 30)
                if not isinstance(query, str) or len(query) > 100:
                    raise ValueError("检索关键词不能超过 100 字")
                if type(limit) is not int or not 1 <= limit <= 100:
                    raise ValueError("历史条数须为 1～100")
                if before_id is not None and (type(before_id) is not int or before_id <= 0):
                    raise ValueError("历史游标无效")
                messages, cursor = self.store.history(session.username, scope, target, query, before_id, limit)
                response = {"type": "history", "request_id": request_id, "scope": scope, "target": target,
                            "messages": messages, "next_before": cursor, "query": query}
                while sum(len(encode_frame(message)) for message in response["messages"]) > 1500000 and len(response["messages"]) > 1:
                    response["messages"].pop(0)
                    response["next_before"] = response["messages"][0]["id"]
                self._send(session, response)
                logger.debug("历史查询 user={} scope={} target={} results={}",
                             session.username, scope, target, len(response["messages"]))
                if scope == "private" and target == "Agent" and messages:
                    self.store.mark_agent_seen(session.username, max(message["id"] for message in messages))
            elif operation == "recall":
                message_id = request.get("message_id")
                if type(message_id) is not int or message_id <= 0:
                    raise ValueError("消息编号无效")
                self._publish(self.store.recall(message_id, session.username), "recalled")
            elif operation == "agent":
                prompt = request.get("prompt", "")
                if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4000:
                    raise ValueError("Agent 指令须为 1～4000 字")
                job_id = self.agent.invoke(prompt, AgentContext(session.username, scope, target))
                self._send(session, {"type": "agent_status", "job_id": job_id,
                                     "message": "总结任务已提交，完成后查看 Agent 私聊。"})
            elif operation == "agent_logs":
                self._send(session, {"type": "agent_logs", **self.store.agent_logs()})
            else:
                raise ValueError("未知操作")

    def shutdown(self):
        logger.info("正在关闭服务端")
        self.stopping.set()
        self.listener.close()
        if self.scheduler:
            self.scheduler.join(timeout=2)
        self.agent.stop()
        with self.lock:
            sessions, threads = list(self.sessions), list(self.threads)
        for session in sessions:
            session.close()
        for thread in threads:
            thread.join(timeout=5)
        self.store.close()
        logger.info("服务端已关闭")


def main():
    parser = argparse.ArgumentParser(description="TCP 聊天室服务端")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", default=9009, type=int)
    parser.add_argument("--db", default="data/chat.db")
    parser.add_argument("--log-level", choices=("DEBUG", "INFO", "WARNING", "ERROR"), default="INFO")
    arguments = parser.parse_args()
    configure_logging(arguments.log_level)
    logger.info("正在启动服务端 host={} port={} db={}", arguments.host, arguments.port, arguments.db)
    try:
        server = ChatServer(arguments.host, arguments.port, arguments.db)
    except Exception:
        logger.exception("服务端启动失败，请检查监听地址、端口、数据库及配置")
        raise SystemExit(1) from None
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("收到 Ctrl+C，准备退出")
    except Exception:
        logger.exception("服务端运行异常")
        raise SystemExit(1) from None
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
