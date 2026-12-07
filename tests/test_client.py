import os
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from chatroom.client import ChatClient
from chatroom.agent import AgentService
from chatroom.ai_provider import AgentConfig, ChatCompletionBackend
from chatroom.server import ChatServer
from tests.test_chatroom import PNG
from tests.test_agent import FakeBackend


@unittest.skipUnless(os.environ.get("CHATROOM_GUI_TEST") == "1", "设置 CHATROOM_GUI_TEST=1 运行桌面集成测试")
class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.server = ChatServer("127.0.0.1", 0, str(Path(self.temporary.name) / "chat.db"), agent_config=AgentConfig(enabled=False))
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.root = tk.Tk()
        self.root.geometry("1000x720+30+30")
        self.windows = [self.root, tk.Toplevel(self.root), tk.Toplevel(self.root)]
        self.clients = [ChatClient(window, "127.0.0.1", self.server.address[1]) for window in self.windows]
        self.errors = []
        self.patches = [patch("chatroom.client.messagebox.showinfo"),
                        patch("chatroom.client.messagebox.showerror", side_effect=lambda title, message: self.errors.append(message)),
                        patch("chatroom.client.messagebox.askyesno", return_value=True)]
        for patcher in self.patches:
            patcher.start()

    def pump(self, predicate, timeout=6):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if predicate():
                return
            time.sleep(0.02)
        self.fail("桌面操作超时；" + "; ".join(client.status.get() for client in self.clients))

    def tearDown(self):
        for client in self.clients:
            if client.transport:
                client.transport.close()
        for patcher in self.patches:
            patcher.stop()
        self.root.destroy()
        self.server.shutdown()
        self.worker.join(timeout=3)
        self.temporary.cleanup()

    def capture(self, name, window=None):
        directory = os.environ.get("CHATROOM_SCREENSHOTS")
        if directory:
            from PIL import ImageGrab

            window = window or self.root
            window.lift()
            self.root.update()
            time.sleep(0.2)
            self.root.update()
            folder = Path(directory)
            folder.mkdir(parents=True, exist_ok=True)
            screenshot = ImageGrab.grab()
            scale_x = screenshot.width / self.root.winfo_screenwidth()
            scale_y = screenshot.height / self.root.winfo_screenheight()
            left, top = window.winfo_rootx(), window.winfo_rooty()
            bounds = (round(left * scale_x), round(top * scale_y),
                      round((left + window.winfo_width()) * scale_x),
                      round((top + window.winfo_height()) * scale_y))
            screenshot.crop(bounds).save(folder / name)

    def test_desktop_chat_history_images_recall_and_reconnect(self):
        for client, username in zip(self.clients, ("学生甲", "学生乙", "学生丙")):
            self.server.store.register(username, "password123")
            client.account.set(username)
            client.password.set("password123")
            client.authenticate("login")
        self.pump(lambda: all(len(client.online) == 3 and client.history_request is None for client in self.clients))
        for client in self.clients:
            self.assertTrue(client.send_button.winfo_viewable())
            self.assertLessEqual(client.send_button.winfo_rooty() + client.send_button.winfo_height(),
                                 client.root.winfo_rooty() + client.root.winfo_height())
        self.root.geometry("900x650+30+30")
        self.root.update()
        self.assertLessEqual(self.clients[0].send_button.winfo_rooty() + self.clients[0].send_button.winfo_height(),
                             self.root.winfo_rooty() + self.root.winfo_height())
        self.root.geometry("1000x720+30+30")
        self.root.update()
        alice, bob, carol = self.clients
        alice.editor.insert("1.0", "小组实验开始 😀")
        alice.send_text()
        self.pump(lambda: all(any(message["content"] == "小组实验开始 😀" for message in client.messages.values()) for client in self.clients))
        alice.request("send", kind="image", content=PNG, filename="pixel.png")
        self.pump(lambda: all(len(client.image_cache) == 1 for client in self.clients))
        self.capture("group.png")
        image_id = next(message["id"] for message in alice.messages.values() if message["kind"] == "image")
        alice.recall_choice.set(next(value for value in alice.recall_combo["values"] if value.startswith(f"#{image_id} ")))
        alice.recall()
        self.pump(lambda: all(any(message["recalled_at"] for message in client.messages.values()) for client in self.clients))
        self.assertEqual(len(bob.image_cache), 0)
        alice.switch_conversation("private", "学生乙")
        self.pump(lambda: alice.history_request is None)
        alice.editor.insert("1.0", "私聊检索关键词")
        alice.send_text()
        self.pump(lambda: bob.unread.get(("private", "学生甲")) == 1)
        self.assertEqual(len(carol.messages), 2)
        bob.switch_conversation("private", "学生甲")
        self.pump(lambda: len(bob.messages) == 1 and bob.history_request is None)
        self.assertEqual(next(iter(bob.messages.values()))["content"], "私聊检索关键词")
        self.capture("private.png")
        bob.search.set("关键词")
        bob.search_history()
        self.pump(lambda: bob.history_request is None and len(bob.messages) == 1)
        alice.disconnect()
        self.pump(lambda: alice.username is None and len(carol.online) == 2)
        alice.password.set("password123")
        alice.authenticate("login")
        self.pump(lambda: alice.username == "学生甲" and len(carol.online) == 3 and alice.history_request is None)
        self.assertEqual(len(alice.messages), 2)
        self.assertEqual(self.errors, [])
        self.capture("reconnected.png")

    def test_desktop_agent_summary_inbox_and_tool_log_window(self):
        live = os.environ.get("CHATROOM_LIVE_AI_TEST") == "1"
        config = AgentConfig.from_environment() if live else AgentConfig(api_key="test-only-key", daily_enabled=False)

        def result(payload):
            source = payload["messages"][0]["id"]
            return {"summary": ["讨论了实验的服务端及测试分工。"], "users": [{"username": "学生乙", "todos": [
                {"task": "编写集成测试", "deadline": "未明确", "source_ids": [source]}]}], "unassigned": []}

        backend = ChatCompletionBackend(config) if live else FakeBackend(result)
        self.server.agent = AgentService(self.server.store, self.server._agent_publish, self.server._agent_deliver, config, backend)
        for client, username in zip(self.clients, ("学生甲", "学生乙", "学生丙")):
            self.server.store.register(username, "password123")
            client.account.set(username)
            client.password.set("password123")
            client.authenticate("login")
        self.pump(lambda: all(len(client.online) == 4 and client.agent_enabled and client.history_request is None for client in self.clients))
        alice, bob, carol = self.clients
        self.assertEqual(str(alice.summary_button["state"]), "normal")
        alice.editor.insert("1.0", "学生甲负责TCP服务端。学生乙负责编写集成测试。任务都尚未开始，截止时间未明确。")
        alice.send_text()
        self.pump(lambda: len(alice.messages) == 1)
        alice.editor.insert("1.0", "@AI总结")
        alice.send_text()
        self.pump(lambda: self.server.agent.active_job is None and bob.unread.get(("private", "Agent"), 0) > 0, timeout=60)
        self.assertEqual(self.server.store.agent_logs()["jobs"][0]["status"], "completed")
        self.capture("agent-group.png")
        bob.switch_conversation("private", "Agent")
        self.pump(lambda: bob.history_request is None and bool(bob.messages))
        todo = next(iter(bob.messages.values()))["content"]
        self.assertIn("□", todo)
        self.assertIn("测试", todo)
        self.assertIn("来源", todo)
        self.assertIn("接收用户：学生乙", todo)
        self.capture("agent-todo.png", bob.root)
        alice.request("agent_logs")
        self.pump(lambda: any(isinstance(window, tk.Toplevel) and window.title() == "Agent 真实工具调用记录"
                              for window in self.root.winfo_children()))
        log_window = next(window for window in self.root.winfo_children()
                          if isinstance(window, tk.Toplevel) and window.title() == "Agent 真实工具调用记录")
        log_text = next(widget for widget in log_window.winfo_children() if isinstance(widget, tk.Text)).get("1.0", "end")
        self.assertIn("read_group_history", log_text)
        self.assertIn("completed", log_text)
        self.capture("agent-tools.png", log_window)
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
