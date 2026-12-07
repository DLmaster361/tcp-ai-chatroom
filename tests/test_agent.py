import json
import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from chatroom.agent import AgentContext, AgentService, BEIJING, validate_result
from chatroom.ai_provider import AgentConfig, AgentError
from chatroom.server import ChatServer
from chatroom.storage import Store
from tests.test_chatroom import Peer


class FakeBackend:
    def __init__(self, make_result=None, gate=None):
        self.requests = []
        self.make_result = make_result
        self.gate = gate
        self.entered = threading.Event()

    def complete(self, messages, **options):
        self.requests.append((messages.copy(), options))
        if isinstance(options.get("tool_choice"), dict):
            self.entered.set()
            if self.gate:
                self.gate.wait(timeout=5)
            return {"role": "assistant", "content": None, "tool_calls": [
                {"id": "real-function-request", "type": "function", "function": {"name": "read_group_history", "arguments": "{}"}}]}
        payload = json.loads(messages[-1]["content"])
        result = self.make_result(payload) if self.make_result else {"summary": ["讨论了小组工作。"], "users": [], "unassigned": []}
        return {"role": "assistant", "content": json.dumps(result, ensure_ascii=False)}


class AgentIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.database = str(Path(self.temporary.name) / "chat.db")
        self.backend = FakeBackend(self.result)
        self.config = AgentConfig(api_key="test-only-key", daily_enabled=False, cooldown_seconds=0)
        self.server = ChatServer("127.0.0.1", 0, self.database, agent_config=self.config, agent_backend=self.backend)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.peers = []

    def peer(self, name, register=True):
        peer = Peer(self.server.address).login(name, register)
        self.peers.append(peer)
        return peer

    def wait_job(self, job_id, status="completed"):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            job = self.server.store.agent_job(job_id)
            if job["status"] in ("completed", "failed", "skipped", "interrupted") and self.server.agent.active_job is None:
                self.assertEqual(job["status"], status, job)
                return job
            time.sleep(0.01)
        self.fail("Agent 任务未及时结束")

    @staticmethod
    def result(payload):
        records = payload["messages"]
        source = next(message for message in records if "学生乙负责" in message["content"])
        return {"summary": ["讨论了网络实验的开发安排。"], "users": [
            {"username": "学生乙", "todos": [{"task": "编写测试", "deadline": "未明确", "source_ids": [source["id"]]}]}],
            "unassigned": []}

    def tearDown(self):
        if self.backend.gate:
            self.backend.gate.set()
        for peer in self.peers:
            peer.close()
        self.server.shutdown()
        self.worker.join(timeout=3)
        self.temporary.cleanup()

    def test_group_command_real_database_tool_private_delivery_and_offline_inbox(self):
        alice = self.peer("学生甲")
        bob = self.peer("学生乙")
        carol = self.peer("学生丙")
        bob.close()
        alice.wait("presence", lambda event: "学生乙" not in event["users"])
        alice.send("send", scope="group", content="学生乙负责编写测试，我负责服务端。")
        original = alice.wait("message")["message"]
        alice.send("send", scope="private", target="学生乙", content="PRIVATE_SECRET 不得发给模型")
        alice.wait("message")
        alice.send("send", scope="group", content="已撤回的内容")
        recalled = alice.wait("message")["message"]
        alice.send("recall", message_id=recalled["id"])
        alice.wait("recalled")
        with self.server.store.lock, self.server.store.connection:
            old = self.server.store.add_message("学生甲", None, "text", "OLD_SECRET 超出24小时")
            self.server.store.connection.execute("UPDATE messages SET created_at=? WHERE id=?",
                ((datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(), old["id"]))
        alice.send("send", scope="group", content="@AI总结")
        job_id = alice.wait("agent_status")["job_id"]
        self.wait_job(job_id)
        group = alice.wait("message", lambda event: event["message"]["sender"] == "Agent" and "[AI 群聊总结]" in event["message"]["content"])
        self.assertIsNone(group["message"]["recipient"])
        personal = alice.wait("message", lambda event: event["message"]["sender"] == "Agent" and event["message"]["scope"] == "private")
        self.assertIn("暂无明确分配给你的", personal["message"]["content"])
        self.assertNotIn("□ 编写测试", personal["message"]["content"])
        carol.assert_no("message", lambda event: event["message"]["recipient"] in ("学生甲", "学生乙"))
        self.assertEqual(len(self.backend.requests), 2)
        transcript = self.backend.requests[1][0][-1]["content"]
        self.assertNotIn("PRIVATE_SECRET", transcript)
        self.assertNotIn("OLD_SECRET", transcript)
        self.assertNotIn("已撤回的内容", transcript)
        self.assertNotIn("@AI总结", transcript)
        self.assertEqual(json.loads(transcript)["messages"][0]["id"], original["id"])
        logs = self.server.store.agent_logs()
        self.assertEqual(logs["calls"][0]["tool"], "read_group_history")
        self.assertEqual(json.loads(logs["calls"][0]["result"])["count"], 1)
        alice.send("agent_logs")
        self.assertEqual(alice.wait("agent_logs")["jobs"][0]["status"], "completed")
        bob_again = self.peer("学生乙", register=False)
        bob_again.send("history", scope="private", target="Agent")
        inbox = bob_again.wait("history")["messages"]
        self.assertIn("□ 编写测试", inbox[0]["content"])
        self.assertIn("#" + str(original["id"]), inbox[0]["content"])
        self.assertEqual(self.server.store.unread_agent_count("学生乙"), 0)
        self.assertEqual(self.server.store.unread_agent_count("学生丙"), 1)

    def test_agent_runs_outside_chat_lock_busy_rejection_and_failure_recovery(self):
        alice, bob = self.peer("学生甲"), self.peer("学生乙")
        alice.send("send", scope="group", content="学生乙负责编写测试")
        alice.wait("message")
        self.backend.gate = threading.Event()
        alice.send("agent", scope="group", prompt="@AI总结")
        job_id = alice.wait("agent_status")["job_id"]
        self.assertTrue(self.backend.entered.wait(timeout=2))
        bob.send("send", scope="group", content="模型忙时普通聊天仍正常")
        bob.wait("message", lambda event: event["message"]["content"] == "模型忙时普通聊天仍正常")
        bob.send("agent", scope="group", prompt="@AI总结")
        self.assertIn("正在执行", bob.wait("error")["message"])
        self.backend.gate.set()
        self.wait_job(job_id)
        self.assertEqual(len(self.backend.requests), 2)
        self.backend.complete = lambda *arguments, **options: (_ for _ in ()).throw(AgentError("AI 接口连接失败或超时"))
        alice.send("agent", scope="group", prompt="@AI总结")
        failed = alice.wait("agent_status")["job_id"]
        self.wait_job(failed, "failed")
        alice.send("send", scope="group", content="接口失败后仍可聊天")
        bob.wait("message", lambda event: event["message"]["content"] == "接口失败后仍可聊天")

    def test_private_trigger_and_model_fabrication_are_rejected(self):
        alice, bob = self.peer("学生甲"), self.peer("学生乙")
        alice.send("agent", scope="private", target="学生乙", prompt="@AI总结")
        self.assertIn("全体群聊", alice.wait("error")["message"])
        self.assertEqual(self.backend.requests, [])
        alice.send("send", scope="group", content="学生乙负责编写测试")
        alice.wait("message")
        self.backend.make_result = lambda payload: {"summary": ["结果"], "users": [
            {"username": "陌生人", "todos": []}], "unassigned": []}
        alice.send("agent", scope="group", prompt="@AI总结")
        job_id = alice.wait("agent_status")["job_id"]
        self.wait_job(job_id, "failed")
        self.assertEqual(self.server.store.unread_agent_count("学生甲"), 0)
        self.assertEqual(self.server.store.unread_agent_count("学生乙"), 0)

    def test_recall_during_model_execution_aborts_atomic_delivery(self):
        alice = self.peer("学生甲")
        self.peer("学生乙")
        alice.send("send", scope="group", content="学生乙负责编写测试")
        original = alice.wait("message")["message"]

        def recall_then_result(payload):
            self.server.store.recall(original["id"], "学生甲")
            return self.result(payload)

        self.backend.make_result = recall_then_result
        alice.send("agent", scope="group", prompt="@AI总结")
        job_id = alice.wait("agent_status")["job_id"]
        self.wait_job(job_id, "failed")
        self.assertIn("撤回", self.server.store.agent_job(job_id)["error"])
        self.assertEqual(self.server.store.unread_agent_count("学生乙"), 0)

    def test_model_must_request_real_tool_without_preset_fallback(self):
        alice = self.peer("学生甲")
        self.backend.complete = lambda *arguments, **options: {"role": "assistant", "content": "直接编造的总结"}
        alice.send("agent", scope="group", prompt="@AI总结")
        job_id = alice.wait("agent_status")["job_id"]
        self.wait_job(job_id, "failed")
        self.assertIn("真实工具调用", self.server.store.agent_job(job_id)["error"])
        self.assertEqual(self.server.store.agent_logs()["calls"], [])
        self.assertEqual(self.server.store.unread_agent_count("学生甲"), 0)


class AgentScheduleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.store = Store(str(Path(self.temporary.name) / "chat.db"))
        self.store.register("学生甲", "password123")
        self.config = AgentConfig(api_key="test-only-key", cooldown_seconds=0)
        self.backend = FakeBackend()
        self.deliveries = []
        self.service = self.make_service()

    def make_service(self):
        return AgentService(self.store, lambda recipient, content: None,
            lambda job, result, deliveries, source_ids: self.deliveries.extend(
                self.store.commit_agent_result(job, result, deliveries, source_ids)), self.config, self.backend)

    def finish(self, job_id):
        self.service.worker.join(timeout=3)
        self.assertIsNone(self.service.active_job)
        return self.store.agent_job(job_id)

    def tearDown(self):
        self.service.stop()
        self.store.close()
        self.temporary.cleanup()

    def test_beijing_8am_utc_boundary_daily_dedup_and_restart(self):
        due = datetime(2026, 12, 6, 8, tzinfo=BEIJING)
        early = self.store.add_message("学生甲", None, "text", "窗口内的消息")
        edge = self.store.add_message("学生甲", None, "text", "窗口外的消息")
        last_microsecond = self.store.add_message("学生甲", None, "text", "右边界前一微秒")
        with self.store.lock, self.store.connection:
            self.store.connection.execute("UPDATE messages SET created_at=? WHERE id=?", ((due - timedelta(hours=24)).isoformat(), early["id"]))
            self.store.connection.execute("UPDATE messages SET created_at=? WHERE id=?", (due.isoformat(), edge["id"]))
            self.store.connection.execute("UPDATE messages SET created_at=? WHERE id=?", ((due - timedelta(microseconds=1)).isoformat(), last_microsecond["id"]))
        self.assertIsNone(self.service.schedule_tick(due - timedelta(seconds=1)))
        job_id = self.service.schedule_tick(due.astimezone(timezone.utc))
        job = self.finish(job_id)
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["schedule_key"], "2026-12-06")
        self.assertEqual(datetime.fromisoformat(job["window_end"]), due)
        transcript = json.loads(self.backend.requests[1][0][-1]["content"])
        self.assertEqual([message["id"] for message in transcript["messages"]], [early["id"], last_microsecond["id"]])
        self.assertIsNone(self.service.schedule_tick(due + timedelta(hours=10)))
        self.service.stop()
        self.service = self.make_service()
        self.assertIsNone(self.service.schedule_tick(due + timedelta(hours=11)))
        next_job = self.service.schedule_tick(due + timedelta(days=1))
        self.assertIsNotNone(next_job)
        self.assertEqual(self.finish(next_job)["status"], "completed")

    def test_restart_marks_interrupted_jobs_without_duplicate_daily_send(self):
        self.store.create_agent_job("unfinished", "daily", None, "2026-12-05T00:00:00+00:00", "2026-12-06T00:00:00+00:00", "2026-12-06")
        self.service.stop()
        self.service = self.make_service()
        self.assertEqual(self.store.agent_job("unfinished")["status"], "interrupted")
        self.assertIsNone(self.service.schedule_tick(datetime(2026, 12, 6, 9, tzinfo=BEIJING)))

    def test_empty_window_skips_generation_and_manual_cooldown(self):
        self.service.config = replace(self.config, cooldown_seconds=30)
        job_id = self.service.invoke("@AI总结", AgentContext("学生甲", "group", None))
        self.assertEqual(self.finish(job_id)["status"], "skipped")
        self.assertEqual(len(self.backend.requests), 1)
        self.assertEqual(self.deliveries, [])
        with self.assertRaisesRegex(ValueError, "间隔"):
            self.service.invoke("@AI总结", AgentContext("学生甲", "group", None))

    def test_result_validation_refuses_fake_sources_and_wrong_owner(self):
        records = [{"id": 1, "sender": "学生甲", "content": "我负责编写测试"}]
        result = {"summary": ["讨论分工"], "users": [{"username": "学生乙", "todos": [
            {"task": "编写测试", "deadline": "未明确", "source_ids": [999]}]}], "unassigned": []}
        with self.assertRaisesRegex(AgentError, "真实消息"):
            validate_result(json.dumps(result), ["学生甲", "学生乙"], records)
        result["users"][0]["todos"][0]["source_ids"] = [1]
        with self.assertRaisesRegex(AgentError, "责任人"):
            validate_result(json.dumps(result), ["学生甲", "学生乙"], records)


@unittest.skipUnless(os.environ.get("CHATROOM_LIVE_AI_TEST") == "1", "设置 CHATROOM_LIVE_AI_TEST=1 调用真实 API（会产生用量）")
class LiveAgentTests(unittest.TestCase):
    def test_real_provider_tool_summary_and_personal_tasks(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(str(Path(directory) / "live.db"))
            store.register("学生甲", "password123")
            store.register("学生乙", "password123")
            store.add_message("学生甲", None, "text", "本次实验学生甲负责实现TCP服务端，学生乙负责写集成测试。两项工作都还没开始。")
            store.add_message("学生乙", None, "text", "收到，我会在明天18点前完成集成测试。")
            store.add_message("学生甲", "学生乙", "text", "私聊标记 PRIVATE_DO_NOT_UPLOAD")
            deliveries = []
            config = replace(AgentConfig.from_environment(), daily_enabled=False)
            self.assertTrue(config.api_key, "请先配置真实密钥")
            service = AgentService(store, lambda recipient, content: None,
                lambda job, result, messages, ids: deliveries.extend(store.commit_agent_result(job, result, messages, ids)), config)
            try:
                job_id = service.invoke("@AI总结", AgentContext("学生甲", "group", None))
                service.worker.join(timeout=60)
                self.assertIsNone(service.active_job, "真实 API 超时")
                job = store.agent_job(job_id)
                self.assertEqual(job["status"], "completed", job["error"])
                self.assertEqual(len(store.agent_logs()["calls"]), 1)
                self.assertEqual({message["recipient"] for message in deliveries}, {None, "学生甲", "学生乙"})
                bob = next(message for message in deliveries if message["recipient"] == "学生乙")
                self.assertIn("测试", bob["content"])
                self.assertIn("□", bob["content"])
                self.assertNotIn("PRIVATE_DO_NOT_UPLOAD", job["result_json"])
                print("真实 API 验证通过：模型请求工具 → 服务端读取群聊 → AI 摘要及任务 → 分用户持久化投递")
            finally:
                service.stop()
                store.close()


if __name__ == "__main__":
    unittest.main()
