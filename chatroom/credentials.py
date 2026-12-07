import ctypes
import getpass
import os
from ctypes import wintypes
from pathlib import Path


class DataBlob(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def key_path():
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "TcpChatroom" / "agent-key.dpapi"


def _protect(data, decrypt=False):
    if os.name != "nt":
        raise ValueError("非 Windows 环境请使用 CHATROOM_AI_API_KEY 环境变量")
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = DataBlob(len(data), buffer)
    result = DataBlob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    if decrypt:
        success = crypt.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result))
    else:
        success = crypt.CryptProtectData(ctypes.byref(source), "TCP Chatroom", None, None, None, 1, ctypes.byref(result))
    if not success:
        raise ValueError("无法保存或读取当前 Windows 用户的加密密钥")
    try:
        return ctypes.string_at(result.data, result.length)
    finally:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree(result.data)


def save_key(key):
    if not isinstance(key, str) or not key.strip() or any(character.isspace() for character in key):
        raise ValueError("API 密钥不能为空或含空白")
    encrypted = _protect(key.encode("utf-8"))
    path = key_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encrypted)


def load_key():
    key = os.environ.get("CHATROOM_AI_API_KEY", "").strip()
    if key:
        return key
    if os.name == "nt" and key_path().exists():
        return _protect(key_path().read_bytes(), decrypt=True).decode("utf-8")
    return ""


def main():
    save_key(getpass.getpass("请输入 API Key（输入不显示）：").strip())
    print("密钥已用 Windows DPAPI 加密保存，仅当前 Windows 用户可解密。")


if __name__ == "__main__":
    main()
