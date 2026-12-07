import argparse
import base64
import math
import queue
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from .log import configure_logging, logger
from .server import MAX_IMAGE_BYTES
from .transport import ClientTransport
from .ui_kit import (ACCENT, BG, BORDER, CARD, CHAT_BG, FAMILY, MUTED, ONLINE, SIDEBAR,
                     TEXT, ConversationList, MessageView, Pill, build_style,
                     draw_bubble_icon)


class ChatClient:
    def __init__(self, root, host="127.0.0.1", port=9009):
        self.root = root
        root.title("TCP 聊天室")
        root.geometry("1000x720")
        root.minsize(900, 640)
        self.transport = None
        self.events = queue.Queue()
        self.username = None
        self.agent_enabled = False
        self.closed = False
        self.auth_pending = None
        self.scope, self.target = "group", None
        self.messages = {}
        self.conversations = [("group", None)]
        self.peers = set()
        self.online = []
        self.unread = {}
        self.image_cache = []
        self.history_sequence = 0
        self.history_request = None
        self.next_before = None
        self.active_query = ""
        self.host = tk.StringVar(value=host)
        self.port = tk.StringVar(value=str(port))
        self.account = tk.StringVar()
        self.password = tk.StringVar()
        self.status = tk.StringVar(value="请注册或登录。先启动服务端；局域网使用服务端电脑的 IP。")
        self.search = tk.StringVar()
        self.recall_choice = tk.StringVar()
        self._resize_job = None
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.poll_id = root.after(80, self._poll)
        root.bind("<Destroy>", self._destroyed, add="+")

    def _destroyed(self, event):
        if event.widget is self.root:
            self.closed = True
            if self.poll_id:
                self.root.after_cancel(self.poll_id)
                self.poll_id = None
            if self.transport:
                self.transport.close()

    # ------------------------------------------------------------------ 布局
    def _build(self):
        self.style, self.fonts = build_style(self.root)
        self.root.configure(bg=BG)
        self._build_header()
        self._build_status()
        self._build_login()
        self._build_body()
        self.body_frame.pack_forget()
        self.root.bind_all("<MouseWheel>", self._wheel)
        self.root.bind_all("<Button-4>", lambda event: self._wheel(event, 1))
        self.root.bind_all("<Button-5>", lambda event: self._wheel(event, -1))
        self._refresh_conversations()

    def _build_header(self):
        header = tk.Frame(self.root, bg=CARD)
        header.pack(fill="x")
        brand = tk.Frame(header, bg=CARD)
        brand.pack(side="left", padx=18, pady=12)
        logo = tk.Canvas(brand, width=36, height=36, bg=CARD, highlightthickness=0)
        logo.pack(side="left")
        draw_bubble_icon(logo, 36)
        titles = tk.Frame(brand, bg=CARD)
        titles.pack(side="left", padx=11)
        tk.Label(titles, text="TCP 聊天室", bg=CARD, fg=TEXT,
                 font=self.fonts["title"]).pack(anchor="w")
        tk.Label(titles, text="Socket · 多人在线即时通讯", bg=CARD, fg=MUTED,
                 font=self.fonts["tiny"]).pack(anchor="w")

        right = tk.Frame(header, bg=CARD)
        right.pack(side="right", padx=18)
        self.disconnect_button = ttk.Button(right, text="退出 / 断开", style="Ghost.TButton",
                                           command=self.disconnect, state="disabled")
        self.disconnect_button.pack(side="right")
        state = tk.Frame(right, bg="#f4f7fb", highlightbackground=BORDER, highlightthickness=1)
        state.pack(side="right", padx=(0, 10), ipady=1)
        self.conn_dot = tk.Canvas(state, width=9, height=9, bg="#f4f7fb", highlightthickness=0)
        self.conn_dot.pack(side="left", padx=(10, 6), pady=7)
        self._dot = self.conn_dot.create_oval(1, 1, 8, 8, fill="#c3cad6", outline="")
        self.conn_label = tk.Label(state, text="未连接", bg="#f4f7fb", fg="#6d798f",
                                   font=self.fonts["tiny"])
        self.conn_label.pack(side="left", padx=(0, 10))
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x")

    def _build_login(self):
        self.login_view = tk.Frame(self.root, bg=BG)
        self.login_view.pack(fill="both", expand=True)
        card = tk.Frame(self.login_view, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        card.place(relx=0.5, rely=0.5, anchor="center", width=520)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", padx=36, pady=30)

        logo = tk.Canvas(inner, width=52, height=52, bg=CARD, highlightthickness=0)
        logo.pack()
        draw_bubble_icon(logo, 52)
        tk.Label(inner, text="TCP 聊天室", bg=CARD, fg=TEXT,
                 font=(FAMILY, 16, "bold")).pack(pady=(14, 2))
        tk.Label(inner, text="基于 Socket 的多人在线即时通讯", bg=CARD, fg=MUTED,
                 font=self.fonts["small"]).pack()

        form = tk.Frame(inner, bg=CARD)
        form.pack(fill="x", pady=(24, 0))
        form.columnconfigure(0, weight=3)
        form.columnconfigure(1, weight=1)
        tk.Label(form, text="服务器", bg=CARD, fg="#5f6c85", font=self.fonts["tiny"],
                 anchor="w").grid(row=0, column=0, sticky="w", pady=(0, 4))
        tk.Label(form, text="端口", bg=CARD, fg="#5f6c85", font=self.fonts["tiny"],
                 anchor="w").grid(row=0, column=1, sticky="w", pady=(0, 4), padx=(10, 0))
        self.auth_entries = []
        host_entry = ttk.Entry(form, textvariable=self.host)
        host_entry.grid(row=1, column=0, sticky="ew", padx=(0, 10))
        port_entry = ttk.Entry(form, textvariable=self.port)
        port_entry.grid(row=1, column=1, sticky="ew")
        self.auth_entries.extend([host_entry, port_entry])

        tk.Label(form, text="用户名", bg=CARD, fg="#5f6c85", font=self.fonts["tiny"],
                 anchor="w").grid(row=2, column=0, columnspan=2, sticky="w", pady=(14, 4))
        account_entry = ttk.Entry(form, textvariable=self.account)
        account_entry.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.auth_entries.append(account_entry)

        tk.Label(form, text="密码", bg=CARD, fg="#5f6c85", font=self.fonts["tiny"],
                 anchor="w").grid(row=4, column=0, columnspan=2, sticky="w", pady=(14, 4))
        password_entry = ttk.Entry(form, textvariable=self.password, show="*")
        password_entry.grid(row=5, column=0, columnspan=2, sticky="ew")
        password_entry.bind("<Return>", lambda event: self.authenticate("login"))
        self.auth_entries.append(password_entry)

        actions = tk.Frame(inner, bg=CARD)
        actions.pack(fill="x", pady=(24, 0))
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)
        self.login_button = ttk.Button(actions, text="登 录", style="Accent.TButton",
                                       command=lambda: self.authenticate("login"))
        self.login_button.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.register_button = ttk.Button(actions, text="注 册", style="Secondary.TButton",
                                          command=lambda: self.authenticate("register"))
        self.register_button.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        tk.Label(inner, text="用户名 1～20 字，密码 6～128 位；Agent 为保留名", bg=CARD,
                 fg="#aab3c4", font=self.fonts["tiny"]).pack(pady=(14, 0))

    def _build_status(self):
        tk.Frame(self.root, bg=BORDER, height=1).pack(side="bottom", fill="x")
        bar = tk.Frame(self.root, bg=CARD)
        bar.pack(side="bottom", fill="x")
        self.status_dot = tk.Canvas(bar, width=8, height=8, bg=CARD, highlightthickness=0)
        self.status_dot.pack(side="left", padx=(18, 6), pady=7)
        self._status_dot = self.status_dot.create_oval(1, 1, 7, 7, fill="#c3cad6", outline="")
        tk.Label(bar, textvariable=self.status, bg=CARD, fg="#6d798f", font=self.fonts["tiny"],
                 anchor="w").pack(side="left", fill="x", expand=True, pady=7)
        tk.Label(bar, text="明文 TCP · 课程实验版", bg=CARD, fg="#aab2c1",
                 font=self.fonts["tiny"]).pack(side="right", padx=18)

    def _build_body(self):
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True)
        self.body_frame = body
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        sidebar = tk.Frame(body, bg=SIDEBAR, width=238)
        sidebar.grid(row=0, column=0, sticky="nsew", padx=(16, 0), pady=14)
        sidebar.grid_propagate(False)
        sidebar.pack_propagate(False)

        head = tk.Frame(sidebar, bg=SIDEBAR)
        head.pack(fill="x", padx=16, pady=(16, 8))
        tk.Label(head, text="会话", bg=SIDEBAR, fg="#e8ecf5",
                 font=self.fonts["brand"]).pack(side="left")
        self.online_label = tk.Label(head, text="在线 0", bg=SIDEBAR, fg="#8e99b0",
                                     font=self.fonts["tiny"])
        self.online_label.pack(side="right")

        self.conversation_list = ConversationList(sidebar, self.fonts, self._open_conversation)

        tips = tk.Frame(sidebar, bg=SIDEBAR)
        tips.pack(side="bottom", fill="x", padx=16, pady=(0, 14))
        self.agent_label = tk.Label(tips, text="群聊面向全体用户，私聊仅双方可见",
                                    bg=SIDEBAR, fg="#7c879d", font=self.fonts["tiny"],
                                    justify="left", anchor="w", wraplength=200)
        self.agent_label.pack(fill="x")

        tools = tk.Frame(sidebar, bg=SIDEBAR)
        tools.pack(side="bottom", fill="x", padx=12, pady=(0, 6))
        self.private_button = ttk.Button(tools, text="＋ 按用户名打开私聊", style="Side.TButton",
                                         command=self.open_private, state="disabled")
        self.private_button.pack(fill="x", pady=2)
        self.summary_button = ttk.Button(tools, text="✦ AI 总结过去 24 小时", style="Side.TButton",
                                         command=self.summarize, state="disabled")
        self.summary_button.pack(fill="x", pady=2)
        self.agent_logs_button = ttk.Button(tools, text="◎ Agent 调用记录", style="Side.TButton",
                                            command=lambda: self.request("agent_logs"),
                                            state="disabled")
        self.agent_logs_button.pack(fill="x", pady=2)

        self.conversation_list.pack(fill="both", expand=True, pady=(2, 6))

        main = tk.Frame(body, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        main.grid(row=0, column=1, sticky="nsew", padx=(14, 16), pady=14)

        head_row = tk.Frame(main, bg=CARD)
        head_row.pack(fill="x", padx=20, pady=(16, 0))
        self.heading = tk.Label(head_row, text="全体群聊", bg=CARD, fg=TEXT,
                                font=self.fonts["heading"])
        self.heading.pack(side="left")
        self.presence_label = tk.Label(head_row, text="消息实时同步", bg="#eef7f1", fg="#1f9d63",
                                       font=self.fonts["tiny"], padx=9, pady=3)
        self.presence_label.pack(side="right")

        tk.Frame(main, bg="#f1f4f9", height=1).pack(fill="x", padx=20, pady=(12, 0))

        search_bar = tk.Frame(main, bg=CARD)
        search_bar.pack(fill="x", padx=20, pady=(10, 8))
        self.search_entry = tk.Entry(search_bar, textvariable=self.search, relief="flat", bd=0,
                                     bg="#f5f7fb", fg=TEXT, insertbackground=ACCENT,
                                     font=self.fonts["small"], highlightthickness=1,
                                     highlightbackground="#e6ebf4", highlightcolor=ACCENT)
        self.search_entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.search_entry.bind("<Return>", lambda event: self.search_history())
        self.search_hint = tk.Label(self.search_entry, text="搜索当前会话的消息，回车检索",
                                    bg="#f5f7fb", fg="#aab3c4", font=self.fonts["tiny"])
        self.search_hint.place(x=10, rely=0.5, anchor="w")
        self.search.trace_add("write", lambda *_: self._sync_search_hint())
        self.search_button = ttk.Button(search_bar, text="检索", style="Ghost.TButton",
                                        command=self.search_history, state="disabled")
        self.search_button.pack(side="left", padx=(8, 0))
        self.reset_button = ttk.Button(search_bar, text="最近记录", style="Ghost.TButton",
                                       command=self.reset_history, state="disabled")
        self.reset_button.pack(side="left", padx=4)
        self.older_button = ttk.Button(search_bar, text="更早记录", style="Ghost.TButton",
                                       command=lambda: self.load_history(older=True),
                                       state="disabled")
        self.older_button.pack(side="left")

        self.chat_view = MessageView(main, self.fonts, on_width_change=self._on_view_resize)
        tk.Frame(main, bg="#f1f4f9", height=1).pack(fill="x", padx=20, pady=(0, 2))

        composer = tk.Frame(main, bg=CARD)
        composer.pack(side="bottom", fill="x", padx=20, pady=(4, 16))

        recall_bar = tk.Frame(composer, bg=CARD)
        recall_bar.pack(fill="x", pady=(0, 6))
        tk.Label(recall_bar, text="撤回自己的消息", bg=CARD, fg="#8f99ab",
                 font=self.fonts["tiny"]).pack(side="left", padx=(2, 8))
        self.recall_combo = ttk.Combobox(recall_bar, textvariable=self.recall_choice,
                                         state="readonly", width=34, font=self.fonts["tiny"])
        self.recall_combo.pack(side="left", fill="x", expand=True)
        self.recall_button = ttk.Button(recall_bar, text="撤回", style="Ghost.TButton",
                                        command=self.recall, state="disabled")
        self.recall_button.pack(side="left", padx=(8, 0))

        editor_card = tk.Frame(composer, bg="#fbfcfe", highlightbackground="#e6ebf4",
                               highlightthickness=1)
        editor_card.pack(fill="x")
        self.editor = tk.Text(editor_card, height=3, wrap="word", font=(FAMILY, 10),
                              relief="flat", bd=0, bg="#fbfcfe", fg=TEXT,
                              insertbackground=ACCENT, padx=12, pady=10,
                              highlightthickness=0, state="disabled")
        self.editor.pack(fill="x")
        self.editor.bind("<Return>", self._enter)
        self.editor.bind("<FocusIn>", lambda _e: self.editor_hint.place_forget())
        self.editor.bind("<FocusOut>", lambda _e: self._sync_editor_hint())
        self.editor.bind("<KeyRelease>", lambda _e: self._sync_editor_hint())
        self.editor.bind("<Button-1>", lambda _e: self.editor_hint.place_forget())
        self.editor_hint = tk.Label(self.editor, text="输入消息，Enter 发送，Shift+Enter 换行",
                                    bg="#fbfcfe", fg="#aab3c4", font=(FAMILY, 10))
        self.editor_hint.place(x=13, y=10)

        toolbar = tk.Frame(composer, bg=CARD)
        toolbar.pack(fill="x", pady=(8, 0))
        self.emoji_button = ttk.Button(toolbar, text="🙂 表情", style="Ghost.TButton",
                                       command=self.emoji_menu, state="disabled")
        self.emoji_button.pack(side="left")
        self.image_button = ttk.Button(toolbar, text="🖼 发送图片", style="Ghost.TButton",
                                       command=self.send_image, state="disabled")
        self.image_button.pack(side="left", padx=6)
        tk.Label(toolbar, text="Enter 发送 · Shift+Enter 换行", bg=CARD, fg="#a7afbe",
                 font=self.fonts["tiny"]).pack(side="left", padx=8)
        self.send_button = ttk.Button(toolbar, text="发送", style="Accent.TButton",
                                      command=self.send_text, state="disabled")
        self.send_button.pack(side="right")

        self.chat_view.pack(fill="both", expand=True)

    # ------------------------------------------------------------------ 交互
    def _wheel(self, event, direction=None):
        widget = self.root.winfo_containing(event.x_root, event.y_root)
        target = None
        while widget is not None:
            if widget in (self.chat_view.canvas, self.chat_view.body):
                target = self.chat_view
                break
            if widget in (self.conversation_list.canvas, self.conversation_list.inner):
                target = self.conversation_list
                break
            widget = getattr(widget, "master", None)
        if target is None:
            return
        if direction is not None:
            target.scroll(direction * 3)
        else:
            target.scroll(-3 if event.delta > 0 else 3)

    def _on_view_resize(self, _width):
        if self._resize_job:
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(140, self._rerender)

    def _rerender(self):
        self._resize_job = None
        if not self.closed:
            self.render_messages()

    def _set_connection(self, text, color):
        self.conn_label.configure(text=text)
        self.conn_dot.itemconfigure(self._dot, fill=color)
        self.status_dot.itemconfigure(self._status_dot, fill=color)

    def _sync_search_hint(self):
        if self.search.get():
            self.search_hint.place_forget()
        elif not self.search_hint.winfo_ismapped():
            self.search_hint.place(x=10, rely=0.5, anchor="w")

    def _sync_editor_hint(self):
        empty = not self.editor.get("1.0", "end-1c").strip()
        focused = self.editor.focus_get() is self.editor
        if empty and self.username and not focused:
            self.editor_hint.place(x=13, y=10)
        else:
            self.editor_hint.place_forget()

    def authenticate(self, operation):
        if self.auth_pending:
            return
        try:
            port = int(self.port.get())
            if not 1 <= port <= 65535 or not self.host.get().strip():
                raise ValueError()
        except ValueError:
            messagebox.showerror("连接参数", "请输入有效的服务器地址和端口（1～65535）")
            return
        username, password = self.account.get().strip(), self.password.get()
        if not username or not 6 <= len(password) <= 128:
            messagebox.showerror("账号", "请填写用户名和 6～128 位密码")
            return
        self.auth_pending = {"type": operation, "username": username, "password": password}
        self.login_button.configure(state="disabled")
        self.register_button.configure(state="disabled")
        self.disconnect_button.configure(state="normal")
        self._set_connection("连接中…", "#f0a742")
        if self.transport is None or self.transport.stopped.is_set():
            self.events = queue.Queue()
            self.transport = ClientTransport(self.host.get().strip(), port, self.events)
            self.transport.start()
            self.status.set("正在连接服务器…")
        else:
            self.transport.send(self.auth_pending)

    def _auth_finished(self):
        self.auth_pending = None
        state = "disabled" if self.username else "normal"
        self.login_button.configure(state=state)
        self.register_button.configure(state=state)

    def _set_chat_enabled(self, enabled):
        state = "normal" if enabled else "disabled"
        for widget in (self.private_button, self.agent_logs_button, self.search_button, self.reset_button, self.recall_button,
                       self.emoji_button, self.image_button, self.send_button):
            widget.configure(state=state)
        self.summary_button.configure(state="normal" if enabled and self.agent_enabled else "disabled")
        self.editor.configure(state=state)
        for entry in self.auth_entries:
            entry.configure(state="disabled" if enabled else "normal")
        self.older_button.configure(state="normal" if enabled and self.next_before else "disabled")
        self._sync_editor_hint()
        if enabled:
            self.login_view.pack_forget()
            self.body_frame.pack(fill="both", expand=True)
        else:
            self.body_frame.pack_forget()
            self.login_view.pack(fill="both", expand=True)

    def _poll(self):
        self.poll_id = None
        for _ in range(100):
            if self.closed:
                break
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            self._handle(event)
        if not self.closed:
            self.poll_id = self.root.after(80, self._poll)

    def _handle(self, event):
        event_type = event.get("type")
        if event_type == "connected":
            if self.auth_pending:
                self.transport.send(self.auth_pending)
            self.status.set("已连接，正在验证账号…")
            self._set_connection("验证账号…", "#f0a742")
        elif event_type == "registered":
            self._auth_finished()
            self.status.set("注册成功，请点击登录。")
            self._set_connection("已连接", ONLINE)
            messagebox.showinfo("注册成功", "账号已创建，请点击登录。")
        elif event_type == "logged_in":
            self.username = event["username"]
            self.agent_enabled = event.get("agent_enabled", False)
            if event.get("agent_contact"):
                self.peers.add("Agent")
                if event.get("agent_unread"):
                    self.unread[("private", "Agent")] = event["agent_unread"]
            self.password.set("")
            self._auth_finished()
            self.root.title(f"TCP 聊天室 — {self.username}")
            self._set_chat_enabled(True)
            self._set_connection(f"在线 · {self.username}", ONLINE)
            if self.agent_enabled:
                schedule = f"AI 每日 {event.get('agent_hour', 8):02d}:00 北京时间" if event.get("agent_daily_enabled", True) else "AI 已启用，群内发送 @AI总结"
                self.agent_label.configure(text=schedule + "\n群聊参与总结，私聊不上传")
                self.status.set(f"已登录：{self.username}。群内发送 @AI总结，个人待办在 Agent 私聊查看。")
            else:
                self.agent_label.configure(text="AI 当前未启用；基础聊天正常，已有 AI 历史仍可查看")
                self.status.set(f"已登录：{self.username}。AI 未启用，普通聊天可正常使用。")
            self.switch_conversation("group", None)
        elif event_type == "error":
            self._auth_finished()
            if event.get("request_id") == self.history_request:
                self.history_request = None
            self.status.set(event["message"])
            self._set_connection("未连接" if not self.username else "在线", "#c3cad6" if not self.username else ONLINE)
            messagebox.showerror("操作失败", event["message"])
        elif event_type == "presence":
            self.online = event["users"]
            self.peers.update(name for name in self.online if name != self.username)
            self._refresh_conversations()
        elif event_type in ("message", "recalled"):
            message = event["message"]
            peer = message["recipient"] if message["sender"] == self.username else message["sender"]
            if message["scope"] == "private":
                self.peers.add(peer)
            current = message["scope"] == self.scope and (self.scope == "group" or peer == self.target)
            if current:
                if self.active_query and (message["recalled_at"] or message["kind"] != "text" or
                                          self.active_query.casefold() not in message["content"].casefold()):
                    self.messages.pop(message["id"], None)
                else:
                    self.messages[message["id"]] = message
                self.render_messages()
            elif event_type == "message":
                key = (message["scope"], peer if message["scope"] == "private" else None)
                self.unread[key] = self.unread.get(key, 0) + 1
                self.status.set(f"收到{peer + ' 的私聊' if message['scope'] == 'private' else '群聊消息'}")
            self._refresh_conversations()
        elif event_type == "history" and event.get("request_id") == self.history_request:
            for message in event["messages"]:
                existing = self.messages.get(message["id"])
                if not existing or not existing["recalled_at"]:
                    self.messages[message["id"]] = message
            self.next_before = event["next_before"]
            self.history_request = None
            self.older_button.configure(state="normal" if self.next_before else "disabled")
            self.render_messages()
            self.status.set(f"{'检索结果' if self.active_query else '历史记录'}：当前显示 {len(self.messages)} 条")
        elif event_type == "disconnected":
            self._reset_connection(event["message"])
        elif event_type == "agent_status":
            self.status.set(f"任务 {event['job_id']}：{event['message']}")
        elif event_type == "agent_logs":
            self.show_agent_logs(event)

    def summarize(self):
        if self.username:
            self.request("agent", scope="group", target=None, prompt="@AI总结")

    def show_agent_logs(self, event):
        window = tk.Toplevel(self.root)
        window.title("Agent 真实工具调用记录")
        window.geometry("920x662")
        window.configure(bg=CARD)
        head = tk.Frame(window, bg=CARD)
        head.pack(fill="x", padx=20, pady=(16, 8))
        tk.Label(head, text="Agent 真实工具调用记录", bg=CARD, fg=TEXT,
                 font=self.fonts["heading"]).pack(side="left")
        Pill(head, "最近 20 次任务 · 40 次调用", fg="#5b6b86", bg="#eef2f9", bg_parent=CARD,
             font=self.fonts["tiny"], padx=10, pady=3).pack(side="right")
        tk.Frame(window, bg=BORDER, height=1).pack(fill="x", padx=20)
        display = tk.Text(window, wrap="word", font=(FAMILY, 10), padx=20, pady=14,
                          relief="flat", bd=0, bg="#fbfcfe", fg="#33405a",
                          spacing1=2, spacing3=2, highlightthickness=0)
        scrollbar = ttk.Scrollbar(window, command=display.yview)
        scrollbar.pack(side="right", fill="y", padx=(0, 8), pady=8)
        display.pack(fill="both", expand=True, padx=20, pady=(10, 16))
        display.configure(yscrollcommand=scrollbar.set)
        display.tag_configure("head", font=(FAMILY, 10, "bold"), foreground=ACCENT, spacing1=8)
        display.tag_configure("meta", foreground="#7c879d", font=(FAMILY, 9))
        display.tag_configure("tool", font=(FAMILY, 10, "bold"), foreground="#1f9d63")
        display.tag_configure("body", foreground="#3b4761", font=(FAMILY, 9))
        display.tag_configure("empty", foreground="#98a1b3", font=(FAMILY, 10), spacing1=20)
        display.insert("end", "最近 20 次任务与 40 次真实工具调用（不含私聊内容或 API 密钥）\n", "meta")
        for job in event["jobs"]:
            display.insert("end", f"任务 {job['id']}  ·  {job['status']}  ·  {job['trigger']}\n", "head")
            display.insert("end", f"发起人：{job['requested_by'] or '每日定时'}\n"
                                  f"窗口：{job['window_start']} → {job['window_end']}\n", "meta")
            if job["error"]:
                display.insert("end", f"说明：{job['error']}\n", "body")
            for call in event["calls"]:
                if call["job_id"] == job["id"]:
                    display.insert("end", f"工具 {call['tool']}\n", "tool")
                    display.insert("end", f"参数：{call['arguments']}\n结果元信息：{call['result']}\n", "body")
            display.insert("end", "\n")
        if not event["jobs"]:
            display.insert("end", "暂无任务。请先在群聊发送 @AI总结。", "empty")
        display.configure(state="disabled")

    def _refresh_conversations(self):
        self.conversations = [("group", None)] + [("private", name) for name in sorted(self.peers) if name != self.username]
        items = []
        for key in self.conversations:
            group = key[0] == "group"
            if key == ("private", "Agent"):
                title = "Agent · 我的 AI 总结"
                subtitle = "AI 待办与摘要"
                dot = "#7c5cff"
            elif group:
                title = "全体群聊"
                subtitle = "所有人可见"
                dot = ONLINE
            else:
                title = key[1]
                subtitle = "在线" if key[1] in self.online else "离线"
                dot = ONLINE if key[1] in self.online else "#6b778e"
            items.append({
                "key": key,
                "title": title,
                "subtitle": subtitle,
                "name": "Agent" if key == ("private", "Agent") else (title if not group else "群"),
                "group": group,
                "unread": self.unread.get(key, 0),
                "active": key == (self.scope, self.target),
                "dot": dot,
            })
        self.conversation_list.set_items(items)
        humans = len([name for name in self.online if name != "Agent"])
        self.online_label.configure(text=f"在线 {humans}" + (" · AI" if "Agent" in self.online else ""))
        self.presence_label.configure(text=f"{humans} 人在线 · 消息实时同步" if self.username else "等待登录")

    def _open_conversation(self, key):
        if self.username and key != (self.scope, self.target):
            self.switch_conversation(key[0], key[1])

    def switch_conversation(self, scope, target):
        self.scope, self.target = scope, target
        self.unread.pop((scope, target), None)
        self.search.set("")
        self.active_query = ""
        self.messages.clear()
        self.next_before = None
        self.editor.delete("1.0", "end")
        self.heading.configure(text="全体群聊" if scope == "group" else f"与 {target} 私聊")
        if scope == "private" and target == "Agent":
            self.heading.configure(text="Agent 总结与我的待办")
        self._refresh_conversations()
        self.render_messages()
        self._sync_editor_hint()
        self.load_history()

    def open_private(self):
        target = simpledialog.askstring("打开私聊", "输入已注册的用户名（离线用户也可查阅历史）：", parent=self.root)
        if target and target.strip() and target.strip() != self.username:
            target = target.strip()
            self.peers.add(target)
            self.switch_conversation("private", target)

    def request(self, operation, **values):
        if not self.username or self.transport is None:
            return False
        try:
            self.transport.send({"type": operation, "scope": self.scope, "target": self.target, **values})
            return True
        except ValueError as error:
            self.status.set(str(error))
            return False

    def load_history(self, older=False):
        if not self.username or (older and (self.next_before is None or self.history_request)):
            return
        self.history_sequence += 1
        self.history_request = f"history-{self.history_sequence}"
        self.older_button.configure(state="disabled")
        if not self.request("history", request_id=self.history_request, query=self.active_query,
                            before_id=self.next_before if older else None, limit=30):
            self.history_request = None

    def search_history(self):
        if not self.username:
            return
        query = self.search.get().strip()
        if len(query) > 100:
            messagebox.showerror("检索", "关键词不能超过 100 字")
            return
        self.active_query = query
        self.messages.clear()
        self.next_before = None
        self.render_messages()
        self.load_history()

    def reset_history(self):
        self.search.set("")
        self.search_history()

    def render_messages(self):
        self.chat_view.clear()
        self.image_cache.clear()
        recall_values = []
        messages = sorted(self.messages.values(), key=lambda item: item["id"])
        wrap = max(200, min(520, int(self.chat_view.width() * 0.6)))
        last_day = None
        for message in messages:
            try:
                sent = datetime.fromisoformat(message["created_at"]).astimezone()
            except ValueError:
                sent = datetime.now()
            day = sent.strftime("%Y-%m-%d")
            if day != last_day:
                last_day = day
                self.chat_view.add_day(self._day_label(sent))
            own = message["sender"] == self.username
            if message["recalled_at"]:
                self.chat_view.add_system(f"{message['sender']} 撤回了一条消息")
            elif message["kind"] == "text":
                self.chat_view.add_message(message["sender"], message["content"],
                                           sent.strftime("%H:%M"), own, wrap,
                                           agent=message["sender"] == "Agent")
            else:
                photo = None
                try:
                    photo = tk.PhotoImage(data=message["content"])
                    if photo.width() < 48 and photo.height() < 48:
                        photo = photo.zoom(max(2, math.ceil(48 / max(photo.width(), photo.height()))))
                    factor = max(1, math.ceil(photo.width() / 320), math.ceil(photo.height() / 240))
                    if factor > 1:
                        photo = photo.subsample(factor, factor)
                    self.image_cache.append(photo)
                except tk.TclError:
                    self.chat_view.add_system("图片无法预览")
                if photo is not None:
                    self.chat_view.add_message(message["sender"], None, sent.strftime("%H:%M"),
                                               own, wrap, photo=photo,
                                               caption=f"图片 · {message['filename']}",
                                               agent=message["sender"] == "Agent")
            if own and not message["recalled_at"]:
                preview = message["content"].replace("\n", " ")[:24] if message["kind"] == "text" else "[图片] " + message["filename"]
                recall_values.append(f"#{message['id']} {preview}")
        if not self.messages:
            if self.active_query:
                self.chat_view.show_empty("没有找到匹配的消息", "换个关键词，或点击「最近记录」恢复")
            else:
                self.chat_view.show_empty("还没有消息", "发送第一条消息，开始本次实验的对话")
        self.chat_view.scroll_to_bottom()
        self.recall_combo.configure(values=list(reversed(recall_values)))
        if self.recall_choice.get() not in recall_values:
            self.recall_choice.set(recall_values[-1] if recall_values else "")

    @staticmethod
    def _day_label(moment):
        today = datetime.now().astimezone().date()
        if moment.date() == today:
            return "今天"
        return moment.strftime("%Y 年 %m 月 %d 日")

    def _enter(self, event):
        if event.state & 0x1:
            return None
        self.send_text()
        return "break"

    def send_text(self):
        if not self.username:
            return
        content = self.editor.get("1.0", "end-1c")
        if not content.strip():
            return
        if len(content) > 4000:
            messagebox.showerror("发送", "文本消息不能超过 4000 字")
            return
        if content.lstrip().casefold().startswith("@agent"):
            successful = self.request("agent", prompt=content)
        else:
            successful = self.request("send", kind="text", content=content)
        if successful:
            if not content.lstrip().casefold().startswith("@agent"):
                self.editor.delete("1.0", "end")
            self.status.set("请求已提交，等待服务器处理。")
            self._sync_editor_hint()

    def emoji_menu(self):
        menu = tk.Menu(self.root, tearoff=False, bg=CARD, fg=TEXT, activebackground="#eef3ff",
                       activeforeground=ACCENT, bd=0, font=(FAMILY, 13), relief="flat")
        for emoji in ("😀", "😊", "😂", "👍", "🎉", "❤️", "😢", "🤔"):
            menu.add_command(label=emoji, command=lambda value=emoji: self.editor.insert("insert", value))
        menu.tk_popup(self.emoji_button.winfo_rootx(), self.emoji_button.winfo_rooty())

    def send_image(self):
        filename = filedialog.askopenfilename(title="发送图片（PNG / GIF，最大 1 MiB）", filetypes=[("图片", "*.png *.gif")])
        if not filename:
            return
        try:
            path = Path(filename)
            if path.stat().st_size > MAX_IMAGE_BYTES:
                raise ValueError("图片不得超过 1 MiB")
            photo = tk.PhotoImage(file=filename)
            if photo.width() > 4096 or photo.height() > 4096 or photo.width() * photo.height() > 8000000:
                raise ValueError("图片宽高不能超过 4096，像素总数不能超过 800 万")
            content = base64.b64encode(path.read_bytes()).decode("ascii")
            self.request("send", kind="image", content=content, filename=path.name)
        except (OSError, ValueError, tk.TclError) as error:
            messagebox.showerror("发送图片", str(error))

    def recall(self):
        choice = self.recall_choice.get()
        if not choice:
            self.status.set("当前记录中没有可撤回的本人消息。")
            return
        message_id = int(choice.split(" ", 1)[0][1:])
        if messagebox.askyesno("撤回消息", f"确定撤回消息 #{message_id}？"):
            self.request("recall", message_id=message_id)

    def _reset_connection(self, reason):
        self.username = None
        self.agent_enabled = False
        self.auth_pending = None
        self.transport = None
        self.online.clear()
        self.peers.clear()
        self.unread.clear()
        self.messages.clear()
        self.scope, self.target = "group", None
        self.next_before = None
        self.history_request = None
        self.image_cache.clear()
        self._auth_finished()
        self._set_chat_enabled(False)
        self.disconnect_button.configure(state="disabled")
        self._set_connection("未连接", "#c3cad6")
        self._refresh_conversations()
        self.render_messages()
        self.heading.configure(text="全体群聊")
        self.root.title("TCP 聊天室")
        self.agent_label.configure(text="群聊面向全体用户，私聊仅双方可见")
        self.status.set(f"已断开：{reason}。可点击登录重新连接。")

    def disconnect(self):
        if self.transport:
            self.transport.close()

    def close(self):
        if self.transport:
            self.transport.close()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description="TCP 聊天室桌面客户端")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9009)
    parser.add_argument("--log-level", choices=("DEBUG", "INFO", "WARNING", "ERROR"), default="INFO")
    arguments = parser.parse_args()
    configure_logging(arguments.log_level)
    logger.info("正在启动桌面客户端，目标服务端 {}:{}", arguments.host, arguments.port)
    try:
        root = tk.Tk()
        ChatClient(root, arguments.host, arguments.port)
        root.mainloop()
    except Exception:
        logger.exception("桌面客户端运行异常")
        raise SystemExit(1) from None
    finally:
        logger.info("桌面客户端已退出")


if __name__ == "__main__":
    main()
