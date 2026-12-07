import base64
import queue
import socket
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path

from chatroom.agent import AgentContext, AuthorizedHistoryTools
from chatroom.ai_provider import AgentConfig
from chatroom.protocol import MAX_FRAME_BYTES, ProtocolError, encode_frame, receive_frame
from chatroom.server import ChatServer


PNG = "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFElEQVR4nGM0abrEgA0wYRUdtBIANakBmECqvekAAAAASUVORK5CYII="


class Peer:
    def __init__(self, address):
        self.connection = socket.create_connection(address, timeout=3)
        self.connection.settimeout(0.1)
        self.events = queue.Queue()
        self.backlog = []
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            while True:
                self.events.put(receive_frame(self.connection, idle_timeout=5))
        except (OSError, EOFError, ValueError, TimeoutError):
            return

    def send(self, operation, **values):
        self.connection.sendall(encode_frame({"type": operation, **values}))

    def wait(self, event_type, predicate=lambda event: True, timeout=4):
        for index, event in enumerate(self.backlog):
            if event["type"] == event_type and predicate(event):
                return self.backlog.pop(index)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                event = self.events.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                break
            if event["type"] == event_type and predicate(event):
                return event
            self.backlog.append(event)
        raise AssertionError(f"未收到 {event_type}，已有事件：{self.backlog}")

    def assert_no(self, event_type, predicate=lambda event: True):
        try:
            self.wait(event_type, predicate, timeout=0.2)
        except AssertionError:
            return
        raise AssertionError(f"不应收到 {event_type}")

    def login(self, username, register=True):
        if register:
            self.send("register", username=username, password="password123")
            self.wait("registered")
        self.send("login", username=username, password="password123")
        self.wait("logged_in")
        return self

    def close(self):
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.connection.close()
        self.reader.join(timeout=2)


class ProtocolTests(unittest.TestCase):
    def test_split_header_payload_and_coalesced_frames(self):
        sender, receiver = socket.socketpair()
        receiver.settimeout(0.1)
        messages = [{"type": "text", "content": "中文 😀"}, {"type": "ping"}]
        wire = b"".join(encode_frame(message) for message in messages)

        def write_chunks():
            for chunk in (wire[:1], wire[1:3], wire[3:8], wire[8:]):
                sender.sendall(chunk)
                time.sleep(0.01)

        worker = threading.Thread(target=write_chunks)
        worker.start()
        try:
            self.assertEqual(receive_frame(receiver), messages[0])
            self.assertEqual(receive_frame(receiver), messages[1])
        finally:
            worker.join()
            sender.close()
            receiver.close()

    def test_invalid_lengths_json_and_truncated_frames(self):
        invalid_frames = [struct.pack("!I", 0), struct.pack("!I", MAX_FRAME_BYTES + 1),
                          struct.pack("!I", 2) + b"[]", struct.pack("!I", 1) + b"\xff",
                          struct.pack("!I", 8) + b"{}"]
        for frame in invalid_frames:
            with self.subTest(frame=frame):
                sender, receiver = socket.socketpair()
                receiver.settimeout(0.1)
                try:
                    sender.sendall(frame)
                    sender.shutdown(socket.SHUT_WR)
                    with self.assertRaises(ProtocolError):
                        receive_frame(receiver)
                finally:
                    sender.close()
                    receiver.close()


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.database = str(Path(self.temporary.name) / "chat.db")
        self.peers = []
        self.start_server()

    def start_server(self):
        self.server = ChatServer("127.0.0.1", 0, self.database, agent_config=AgentConfig(enabled=False))
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()

    def peer(self):
        peer = Peer(self.server.address)
        self.peers.append(peer)
        return peer

    def tearDown(self):
        for peer in self.peers:
            peer.close()
        self.server.shutdown()
        self.worker.join(timeout=3)
        self.temporary.cleanup()

    def test_three_clients_group_private_access_and_disconnect(self):
        alice = self.peer().login("甲")
        bob = self.peer().login("乙")
        carol = self.peer().login("丙")
        for peer in (alice, bob, carol):
            self.assertEqual(len(peer.wait("presence", lambda event: len(event["users"]) == 3)["users"]), 3)
        alice.send("send", scope="group", kind="text", content="全体消息 😀")
        message_ids = [peer.wait("message")["message"]["id"] for peer in (alice, bob, carol)]
        self.assertEqual(len(set(message_ids)), 1)
        alice.send("send", scope="private", target="乙", content="私密消息")
        private_id = bob.wait("message")["message"]["id"]
        self.assertEqual(alice.wait("message")["message"]["id"], private_id)
        carol.assert_no("message")
        carol.send("history", scope="private", target="甲", username="乙")
        self.assertEqual(carol.wait("history")["messages"], [])
        carol.send("recall", message_id=private_id)
        self.assertIn("自己", carol.wait("error")["message"])
        bob.close()
        for peer in (alice, carol):
            self.assertNotIn("乙", peer.wait("presence", lambda event: "乙" not in event["users"])["users"])
        bob_again = self.peer().login("乙", register=False)
        bob_again.send("history", scope="private", target="甲")
        self.assertEqual(bob_again.wait("history")["messages"][0]["content"], "私密消息")

    def test_registration_validation_and_authentication(self):
        anonymous = self.peer()
        anonymous.send("send", scope="group", content="不应成功")
        self.assertIn("登录", anonymous.wait("error")["message"])
        anonymous.send("register", username="Agent", password="password123")
        self.assertIn("保留", anonymous.wait("error")["message"])
        alice = self.peer().login("alice")
        anonymous.send("register", username="alice", password="password123")
        self.assertIn("存在", anonymous.wait("error")["message"])
        anonymous.send("login", username="alice", password="wrongpass")
        self.assertIn("错误", anonymous.wait("error")["message"])
        anonymous.send("login", username="alice", password="password123")
        self.assertIn("在线", anonymous.wait("error")["message"])
        anonymous.send("history", scope="group")
        self.assertIn("登录", anonymous.wait("error")["message"])
        alice.send("send", scope="private", target="missing", content="失败")
        self.assertIn("不存在", alice.wait("error")["message"])

    def test_history_search_pagination_recall_and_restart(self):
        alice = self.peer().login("alice")
        original = []
        for content in ("第一次会议", "100% 完成", "会议结论 😀", "其他记录"):
            alice.send("send", scope="group", content=content)
            original.append(alice.wait("message")["message"])
        alice.send("history", scope="group", limit=2)
        page = alice.wait("history")
        self.assertEqual([message["id"] for message in page["messages"]], [message["id"] for message in original[2:]])
        alice.send("history", scope="group", before_id=page["next_before"], limit=2)
        self.assertEqual([message["id"] for message in alice.wait("history")["messages"]], [message["id"] for message in original[:2]])
        alice.send("history", scope="group", query="%")
        self.assertEqual(len(alice.wait("history")["messages"]), 1)
        alice.send("history", scope="group", query="会议")
        self.assertEqual(len(alice.wait("history")["messages"]), 2)
        alice.send("recall", message_id=original[2]["id"])
        self.assertEqual(alice.wait("recalled")["message"]["content"], "")
        alice.send("history", scope="group", query="会议")
        self.assertEqual(len(alice.wait("history")["messages"]), 1)
        alice.close()
        self.server.shutdown()
        self.worker.join(timeout=3)
        self.start_server()
        restored = self.peer().login("alice", register=False)
        restored.send("history", scope="group")
        messages = restored.wait("history")["messages"]
        self.assertEqual(len(messages), 4)
        self.assertTrue(messages[2]["recalled_at"])
        self.assertEqual(messages[2]["content"], "")
        password_hash = self.server.store.connection.execute("SELECT password_hash FROM users").fetchone()[0]
        self.assertNotIn(b"password123", password_hash)

    def test_images_recall_and_history_frame_budget(self):
        alice = self.peer().login("alice")
        bob = self.peer().login("bob")
        alice.send("send", scope="group", kind="image", content=PNG, filename="pixel.png")
        image = alice.wait("message")["message"]
        self.assertEqual(bob.wait("message")["message"]["content"], PNG)
        alice.send("recall", message_id=image["id"])
        self.assertEqual(bob.wait("recalled")["message"]["content"], "")
        alice.wait("recalled")
        alice.send("send", scope="group", kind="image", content="not base64", filename="bad.png")
        self.assertIn("编码", alice.wait("error")["message"])
        large_png = base64.b64encode(base64.b64decode(PNG) + bytes(800000)).decode("ascii")
        for _ in range(3):
            alice.send("send", scope="private", target="bob", kind="image", content=large_png, filename="large.png")
            alice.wait("message")
            bob.wait("message")
        alice.send("history", scope="private", target="bob")
        page = alice.wait("history")
        self.assertEqual(len(page["messages"]), 1)
        self.assertIsNotNone(page["next_before"])
        self.assertLess(len(encode_frame(page)), MAX_FRAME_BYTES)

    def test_agent_is_disabled_and_authorized_tool_framework(self):
        alice = self.peer().login("alice")
        self.peer().login("bob")
        self.peer().login("carol")
        alice.send("send", scope="private", target="bob", content="只有双方能读取")
        alice.wait("message")
        audit = []
        allowed = AuthorizedHistoryTools(self.server.store, AgentContext("alice", "private", "bob"), audit.append)
        denied = AuthorizedHistoryTools(self.server.store, AgentContext("carol", "private", "bob"), audit.append)
        self.assertEqual(len(allowed.read_history()["messages"]), 1)
        self.assertEqual(denied.read_history()["messages"], [])
        self.assertEqual(audit[0]["tool"], "read_history")
        alice.send("agent", scope="group", prompt="总结")
        self.assertIn("尚未接入", alice.wait("error")["message"])
        alice.send("send", scope="group", content="Agent 未接入也能聊天")
        self.assertEqual(alice.wait("message")["message"]["content"], "Agent 未接入也能聊天")

    def test_concurrent_sends_and_malformed_clients_do_not_break_server(self):
        peers = [self.peer().login(name) for name in ("alice", "bob", "carol")]

        def send_many(peer, prefix):
            wire = b"".join(encode_frame({"type": "send", "scope": "group", "content": f"{prefix}-{index}"})
                            for index in range(10))
            peer.connection.sendall(wire)

        workers = [threading.Thread(target=send_many, args=(peer, index)) for index, peer in enumerate(peers)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        seen = []
        for peer in peers:
            received = [peer.wait("message")["message"]["id"] for _ in range(30)]
            self.assertEqual(len(set(received)), 30)
            seen.append(received)
        self.assertEqual(seen[0], seen[1])
        self.assertEqual(seen[1], seen[2])
        with socket.create_connection(self.server.address) as invalid:
            invalid.sendall(struct.pack("!I", MAX_FRAME_BYTES + 1))
            invalid.settimeout(2)
            self.assertEqual(invalid.recv(1), b"")
        peers[0].send("history", scope="group", limit=True)
        self.assertIn("条数", peers[0].wait("error")["message"])
        peers[0].send("send", scope="group", content="服务仍然正常")
        for peer in peers:
            self.assertEqual(peer.wait("message")["message"]["content"], "服务仍然正常")


if __name__ == "__main__":
    unittest.main()
