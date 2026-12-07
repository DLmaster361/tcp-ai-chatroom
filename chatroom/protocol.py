import json
import socket
import struct
import time


MAX_FRAME_BYTES = 2 * 1024 * 1024


class ProtocolError(ValueError):
    pass


def encode_frame(message):
    if not isinstance(message, dict):
        raise ProtocolError("消息必须是 JSON 对象")
    payload = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if not 0 < len(payload) <= MAX_FRAME_BYTES:
        raise ProtocolError("消息长度超出限制")
    return struct.pack("!I", len(payload)) + payload


def _receive_exact(connection, length, timeout):
    chunks = bytearray()
    deadline = time.monotonic() + timeout
    while len(chunks) < length:
        if time.monotonic() >= deadline:
            raise TimeoutError("连接空闲或消息接收超时")
        try:
            chunk = connection.recv(length - len(chunks))
        except socket.timeout:
            continue
        if not chunk:
            if chunks:
                raise ProtocolError("消息帧尚未收完整，连接已关闭")
            raise EOFError("连接已关闭")
        chunks.extend(chunk)
    return bytes(chunks)


def receive_frame(connection, idle_timeout=60):
    header = _receive_exact(connection, 4, idle_timeout)
    length = struct.unpack("!I", header)[0]
    if not 0 < length <= MAX_FRAME_BYTES:
        raise ProtocolError("非法消息帧长度")
    payload = _receive_exact(connection, length, 15)
    try:
        message = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ProtocolError("无效的 UTF-8 JSON 消息") from error
    if not isinstance(message, dict):
        raise ProtocolError("消息必须是 JSON 对象")
    return message
