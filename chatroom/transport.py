import queue
import socket
import threading

from .log import logger
from .protocol import ProtocolError, encode_frame, receive_frame


class ClientTransport:
    def __init__(self, host, port, events):
        self.host = host
        self.port = port
        self.events = events
        self.outgoing = queue.Queue(maxsize=100)
        self.stopped = threading.Event()
        self.connection = None
        self.close_lock = threading.Lock()

    def start(self):
        threading.Thread(target=self._read, daemon=True).start()

    def send(self, message):
        if self.stopped.is_set():
            raise ValueError("连接已关闭，请重新登录")
        try:
            self.outgoing.put_nowait(message)
        except queue.Full as error:
            raise ValueError("发送队列已满，请稍后重试") from error

    def _read(self):
        logger.info("正在连接服务端 {}:{}", self.host, self.port)
        try:
            connection = socket.create_connection((self.host, self.port), timeout=5)
            connection.settimeout(1)
            with self.close_lock:
                if self.stopped.is_set():
                    connection.close()
                    return
                self.connection = connection
            logger.info("已连接服务端 {}:{}", self.host, self.port)
            self.events.put({"type": "connected"})
            threading.Thread(target=self._write, daemon=True).start()
            while not self.stopped.is_set():
                self.events.put(receive_frame(connection))
        except (OSError, EOFError, ValueError, TimeoutError) as error:
            if not self.stopped.is_set():
                logger.warning("服务端连接中断 {}:{} reason={}", self.host, self.port, error)
            self.close(str(error))

    def _write(self):
        try:
            while not self.stopped.is_set():
                try:
                    message = self.outgoing.get(timeout=10)
                except queue.Empty:
                    message = {"type": "ping"}
                if message is None:
                    return
                self.connection.sendall(encode_frame(message))
        except (OSError, ProtocolError) as error:
            if not self.stopped.is_set():
                logger.warning("客户端发送失败 {}:{} reason={}", self.host, self.port, error)
            self.close(str(error))

    def close(self, reason="已断开连接"):
        with self.close_lock:
            if self.stopped.is_set():
                return
            self.stopped.set()
            try:
                self.outgoing.put_nowait(None)
            except queue.Full:
                pass
            if self.connection is not None:
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                self.connection.close()
            self.events.put({"type": "disconnected", "message": reason})
            logger.info("客户端连接已关闭 {}:{} reason={}", self.host, self.port, reason)
