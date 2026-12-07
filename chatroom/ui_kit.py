"""界面基础件：配色、字体、圆角绘制与自绘控件。

只依赖 tkinter 标准库，供 client.py 组装聊天室窗口使用。
"""

import hashlib
import tkinter as tk
from tkinter import font as tkfont, ttk

# ---------- 配色 ----------
BG = "#eef1f7"          # 应用底色
CHAT_BG = "#f7f9fd"     # 消息区底色
CARD = "#ffffff"        # 卡片 / 他人气泡
SIDEBAR = "#1b2231"     # 侧边栏
SIDEBAR_ROW = "#1b2231"
SIDEBAR_HOVER = "#252d3f"
SIDEBAR_ACTIVE = "#2c374d"
ACCENT = "#2f6feb"
ACCENT_DARK = "#2258c4"
ACCENT_SOFT = "#eaf1ff"
TEXT = "#1e2433"
MUTED = "#8a94a8"
BORDER = "#e2e7f0"
AGENT_BG = "#f2eeff"
AGENT_FG = "#43397a"
ONLINE = "#22b573"

AVATAR_COLORS = ("#4c8dff", "#7c5cff", "#12b886", "#f59f00",
                 "#f06595", "#22b8cf", "#845ef7", "#ff922b")


def _pick_font(root, candidates):
    available = set(tkfont.families(root))
    for name in candidates:
        if name in available:
            return name
    return "TkDefaultFont"


FAMILY = "Microsoft YaHei UI"


def init_fonts(root):
    """按平台挑选中文字体，返回一组字体元组。"""
    global FAMILY
    FAMILY = _pick_font(root, ("Microsoft YaHei UI", "微软雅黑", "Microsoft YaHei",
                               "PingFang SC", "Noto Sans CJK SC", "Segoe UI"))
    return {
        "title": (FAMILY, 14, "bold"),
        "heading": (FAMILY, 13, "bold"),
        "body": (FAMILY, 10),
        "bold": (FAMILY, 10, "bold"),
        "small": (FAMILY, 9),
        "tiny": (FAMILY, 8),
        "brand": (FAMILY, 12, "bold"),
    }


def round_rect(canvas, x1, y1, x2, y2, radius=12, **kwargs):
    """在 Canvas 上画一个平滑圆角矩形，返回 item id。"""
    r = min(radius, (x2 - x1) / 2, (y2 - y1) / 2)
    points = [
        x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r,
        x2, y2 - r, x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2,
        x1 + r, y2, x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r, x1, y1 + r,
        x1, y1, x1 + r, y1,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=24, **kwargs)


def avatar_color(name):
    digest = hashlib.md5(name.encode("utf-8")).digest()
    return AVATAR_COLORS[digest[0] % len(AVATAR_COLORS)]


def initial_of(name):
    if name == "Agent":
        return "AI"
    return (name or "?")[:1].upper()


class Avatar(tk.Canvas):
    """圆形文字头像。"""

    def __init__(self, master, name, size=34, bg=CHAT_BG, color=None, font=None):
        super().__init__(master, width=size, height=size, bg=bg,
                         highlightthickness=0, bd=0, takefocus=0)
        color = color or avatar_color(name)
        self.create_oval(1, 1, size - 1, size - 1, fill=color, outline="")
        self.create_text(size / 2, size / 2 + 1, text=initial_of(name), fill="#ffffff",
                         font=font or (FAMILY, 8 if name == "Agent" else 11, "bold"))


class Pill(tk.Canvas):
    """胶囊形标签，用于在线状态、未读计数等。"""

    def __init__(self, master, text, fg="#ffffff", bg=ACCENT, font=None,
                 padx=9, pady=3, bg_parent=BG, radius=None):
        self._font = font or (FAMILY, 8, "bold")
        probe = tkfont.Font(family=self._font[0], size=self._font[1],
                            weight=self._font[2] if len(self._font) > 2 else "normal")
        width = probe.measure(text) + padx * 2
        height = probe.metrics("linespace") + pady * 2
        super().__init__(master, width=width, height=height, bg=bg_parent,
                         highlightthickness=0, bd=0, takefocus=0)
        radius = height / 2 if radius is None else radius
        round_rect(self, 0, 0, width, height, radius, fill=bg, outline=bg)
        self.create_text(width / 2, height / 2, text=text, fill=fg, font=self._font)


def build_style(root):
    """统一配置 ttk 主题，让原生控件与自绘部分观感一致。"""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    fonts = init_fonts(root)
    style.configure(".", font=fonts["body"], background=BG, foreground=TEXT)

    style.configure("TButton", background=CARD, foreground=TEXT, bordercolor=BORDER,
                    lightcolor=CARD, darkcolor=CARD, focuscolor=BG, relief="flat",
                    padding=(12, 6), font=fonts["small"])
    style.map("TButton",
              background=[("pressed", "#e4eaf4"), ("active", "#f4f7fc"), ("disabled", "#f3f5f9")],
              foreground=[("disabled", "#b7bfcd")],
              bordercolor=[("active", "#cdd6e5"), ("disabled", "#eaeef5")])

    style.configure("Accent.TButton", background=ACCENT, foreground="#ffffff",
                    bordercolor=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT,
                    focuscolor=ACCENT, padding=(22, 8), font=fonts["bold"])
    style.map("Accent.TButton",
              background=[("pressed", ACCENT_DARK), ("active", "#3b7bf5"), ("disabled", "#aec6f4")],
              foreground=[("disabled", "#eef3fe")],
              bordercolor=[("disabled", "#aec6f4")])

    style.configure("Ghost.TButton", background=BG, foreground="#5b6b86",
                    bordercolor=BG, lightcolor=BG, darkcolor=BG, focuscolor=BG,
                    padding=(10, 6), font=fonts["small"])
    style.map("Ghost.TButton",
              background=[("active", "#e3e9f3"), ("pressed", "#d9e1ee")],
              foreground=[("disabled", "#b7bfcd")])

    style.configure("Secondary.TButton", background="#f1f4fa", foreground="#46536b",
                    bordercolor="#e3e8f2", lightcolor="#f1f4fa", darkcolor="#f1f4fa",
                    focuscolor="#f1f4fa", padding=(18, 8), font=fonts["body"])
    style.map("Secondary.TButton",
              background=[("active", "#e7ecf6"), ("pressed", "#dde4f1"),
                          ("disabled", "#f6f8fb")],
              foreground=[("disabled", "#b7bfcd")],
              bordercolor=[("active", "#d8dfec"), ("disabled", "#eef1f7")])

    style.configure("Side.TButton", background="#242d40", foreground="#dde4f2",
                    bordercolor="#242d40", lightcolor="#242d40", darkcolor="#242d40",
                    focuscolor="#242d40", padding=(10, 8), font=fonts["small"])
    style.map("Side.TButton",
              background=[("active", "#303b52"), ("pressed", "#39455f"), ("disabled", "#202838")],
              foreground=[("disabled", "#5f6a80")],
              bordercolor=[("active", "#303b52"), ("disabled", "#202838")])

    style.configure("TEntry", fieldbackground=CARD, foreground=TEXT, bordercolor=BORDER,
                    lightcolor=BORDER, darkcolor=BORDER, insertcolor=TEXT,
                    padding=(9, 7), relief="flat")
    style.map("TEntry",
              bordercolor=[("focus", ACCENT)],
              lightcolor=[("focus", ACCENT)],
              darkcolor=[("focus", ACCENT)])

    style.configure("TCombobox", fieldbackground=CARD, background=CARD, foreground=TEXT,
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                    arrowcolor=MUTED, padding=(8, 5), relief="flat")
    style.map("TCombobox",
              fieldbackground=[("readonly", CARD), ("disabled", "#f3f5f9")],
              bordercolor=[("focus", ACCENT)],
              lightcolor=[("focus", ACCENT)],
              darkcolor=[("focus", ACCENT)])

    style.configure("Vertical.TScrollbar", gripcount=0, background="#ccd4e2",
                    darkcolor=BG, lightcolor=BG, troughcolor=BG, bordercolor=BG,
                    arrowcolor="#9aa4b6", arrowsize=10, width=9)
    style.map("Vertical.TScrollbar", background=[("active", "#b6c0d2")])

    style.configure("Side.Vertical.TScrollbar", gripcount=0, background="#39445c",
                    darkcolor=SIDEBAR, lightcolor=SIDEBAR, troughcolor=SIDEBAR,
                    bordercolor=SIDEBAR, arrowcolor="#5c6884", arrowsize=10, width=8)

    root.option_add("*TCombobox*Listbox.background", CARD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT_SOFT)
    root.option_add("*TCombobox*Listbox.selectForeground", ACCENT)
    root.option_add("*TCombobox*Listbox.font", fonts["small"])
    return style, fonts


class MessageView(tk.Frame):
    """气泡式消息列表：自绘圆角气泡、圆形头像、日期分隔与空状态。"""

    def __init__(self, master, fonts, on_width_change=None):
        super().__init__(master, bg=CHAT_BG)
        self.fonts = fonts
        self.on_width_change = on_width_change
        self.canvas = tk.Canvas(self, bg=CHAT_BG, highlightthickness=0, bd=0, takefocus=0)
        self.vbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._sync_scrollbar)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = tk.Frame(self.canvas, bg=CHAT_BG)
        self.window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body)
        self.canvas.bind("<Configure>", self._on_canvas)
        self.images = []
        self._width = 0

    # ---- 滚动 ----
    def _on_body(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas(self, event):
        self.canvas.itemconfigure(self.window, width=event.width)
        previous, self._width = self._width, event.width
        if self.on_width_change and previous and abs(event.width - previous) > 48:
            self.on_width_change(event.width)

    def _sync_scrollbar(self, first, last):
        if float(first) <= 0.0 and float(last) >= 1.0:
            self.vbar.pack_forget()
        elif not self.vbar.winfo_ismapped():
            self.vbar.pack(side="right", fill="y")
        self.vbar.set(first, last)

    def scroll(self, delta):
        first, last = self.canvas.yview()
        if first <= 0.0 and last >= 1.0:
            return
        self.canvas.yview_scroll(delta, "units")

    def scroll_to_bottom(self):
        self.canvas.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self.canvas.yview_moveto(1.0)

    def width(self):
        return self._width or self.canvas.winfo_width() or 720

    # ---- 内容 ----
    def clear(self):
        for child in self.body.winfo_children():
            child.destroy()
        self.images.clear()
        self.canvas.yview_moveto(0.0)

    def show_empty(self, text, hint=""):
        holder = tk.Frame(self.body, bg=CHAT_BG)
        holder.pack(fill="x", pady=(90, 0))
        icon = tk.Canvas(holder, width=64, height=64, bg=CHAT_BG, highlightthickness=0)
        icon.pack()
        round_rect(icon, 4, 4, 60, 60, 18, fill="#ffffff", outline=BORDER)
        icon.create_text(32, 32, text="💬", font=(FAMILY, 20))
        tk.Label(holder, text=text, bg=CHAT_BG, fg="#7d879b",
                 font=(FAMILY, 10, "bold")).pack(pady=(12, 2))
        if hint:
            tk.Label(holder, text=hint, bg=CHAT_BG, fg="#a6aebe",
                     font=(FAMILY, 9)).pack()

    def add_day(self, text):
        holder = tk.Frame(self.body, bg=CHAT_BG)
        holder.pack(fill="x", pady=(14, 10))
        chip = Pill(holder, text, fg="#8d97a9", bg="#e4e9f2", bg_parent=CHAT_BG,
                    font=(FAMILY, 8), padx=12, pady=3)
        chip.pack()

    def add_system(self, text):
        holder = tk.Frame(self.body, bg=CHAT_BG)
        holder.pack(fill="x", pady=(2, 10))
        chip = Pill(holder, text, fg="#8d97a9", bg="#e9edf5", bg_parent=CHAT_BG,
                    font=(FAMILY, 8), padx=12, pady=3)
        chip.pack()

    def add_message(self, sender, text, time_text, own, wrap, photo=None, caption=None,
                    agent=False):
        row = tk.Frame(self.body, bg=CHAT_BG)
        row.pack(fill="x", padx=18, pady=(2, 12))
        avatar = Avatar(row, sender, bg=CHAT_BG)
        column = tk.Frame(row, bg=CHAT_BG)
        if own:
            avatar.pack(side="right", anchor="n")
            column.pack(side="right", fill="x", expand=True, padx=(8, 0))
        else:
            avatar.pack(side="left", anchor="n")
            column.pack(side="left", fill="x", expand=True, padx=(0, 8))
        meta = tk.Frame(column, bg=CHAT_BG)
        meta.pack(fill="x")
        name = tk.Label(meta, text=sender, bg=CHAT_BG, fg="#5d6a82",
                        font=(FAMILY, 9, "bold"))
        when = tk.Label(meta, text=time_text, bg=CHAT_BG, fg="#a7afbe",
                        font=(FAMILY, 8))
        if own:
            when.pack(side="right")
            name.pack(side="right", padx=(0, 8))
        else:
            name.pack(side="left")
            when.pack(side="left", padx=(8, 0))
        holder = tk.Frame(column, bg=CHAT_BG)
        holder.pack(anchor="e" if own else "w", pady=(4, 0))
        bubble = self._bubble(holder, text, photo, caption, own, wrap, agent)
        bubble.pack(anchor="e" if own else "w")

    def _bubble(self, parent, text, photo, caption, own, wrap, agent=False):
        if photo is not None:
            fill, fg, outline = CARD, TEXT, BORDER
        elif own:
            fill, fg, outline = ACCENT, "#ffffff", ACCENT
        elif agent:
            fill, fg, outline = AGENT_BG, AGENT_FG, "#e0d7ff"
        else:
            fill, fg, outline = CARD, TEXT, BORDER
        canvas = tk.Canvas(parent, bg=CHAT_BG, highlightthickness=0, bd=0, takefocus=0)
        pad_x, pad_y = 14, 10
        if photo is not None:
            pad_x = pad_y = 6
            image_w, image_h = photo.width(), photo.height()
            canvas.create_image(pad_x, pad_y, anchor="nw", image=photo)
            bottom = pad_y + image_h
            width = image_w + pad_x * 2
            if caption:
                item = canvas.create_text(pad_x + 4, bottom + 7, anchor="nw", text=caption,
                                          width=max(image_w - 8, 150),
                                          font=(FAMILY, 8), fill="#98a1b3")
                box = canvas.bbox(item)
                width = max(width, box[2] - box[0] + pad_x * 2)
                bottom = box[3] + 2
            height = bottom + pad_y
        else:
            item = canvas.create_text(pad_x, pad_y, anchor="nw", text=text,
                                      width=wrap, font=(FAMILY, 10), fill=fg)
            x1, y1, x2, y2 = canvas.bbox(item)
            width = (x2 - x1) + pad_x * 2
            height = (y2 - y1) + pad_y * 2
        canvas.configure(width=width, height=height)
        round_rect(canvas, 0, 0, width, height, 12, fill=fill, outline=outline)
        canvas.tag_lower(canvas.find_all()[-1])
        return canvas


class ConversationList(tk.Frame):
    """深色侧边栏里的会话列表（自绘行，支持头像、未读气泡与悬停）。"""

    def __init__(self, master, fonts, on_select):
        super().__init__(master, bg=SIDEBAR)
        self.fonts = fonts
        self.on_select = on_select
        self.canvas = tk.Canvas(self, bg=SIDEBAR, highlightthickness=0, bd=0, takefocus=0)
        self.canvas.pack(fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=SIDEBAR)
        self.window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.window, width=e.width))
        self.rows = []

    def scroll(self, delta):
        first, last = self.canvas.yview()
        if first <= 0.0 and last >= 1.0:
            return
        self.canvas.yview_scroll(delta, "units")

    def set_items(self, items):
        for child in self.inner.winfo_children():
            child.destroy()
        self.rows = []
        for item in items:
            self.rows.append(self._row(item))

    def _row(self, item):
        active = item.get("active")
        bg = SIDEBAR_ACTIVE if active else SIDEBAR
        row = tk.Frame(self.inner, bg=bg, cursor="hand2")
        row.pack(fill="x", padx=8, pady=1)
        bar = tk.Frame(row, bg=ACCENT if active else bg, width=3)
        bar.pack(side="left", fill="y")
        inner = tk.Frame(row, bg=bg)
        inner.pack(fill="x", padx=(9, 8), pady=7)

        avatar = Avatar(inner, item["name"], size=32, bg=bg,
                        color=ACCENT if item.get("group") else None)
        avatar.pack(side="left")

        texts = tk.Frame(inner, bg=bg)
        texts.pack(side="left", fill="x", expand=True, padx=(9, 4))
        title = tk.Label(texts, text=item["title"], bg=bg, fg="#f0f3fa",
                         font=(FAMILY, 10, "bold" if item.get("unread") else "normal"),
                         anchor="w")
        title.pack(fill="x")
        sub = tk.Frame(texts, bg=bg)
        sub.pack(fill="x")
        if item.get("dot"):
            dot = tk.Canvas(sub, width=7, height=7, bg=bg, highlightthickness=0)
            dot.create_oval(1, 1, 6, 6, fill=item["dot"], outline="")
            dot.pack(side="left", pady=(4, 0))
            pad = (4, 0)
        else:
            pad = (0, 0)
        tk.Label(sub, text=item["subtitle"], bg=bg, fg="#8b96ad",
                 font=(FAMILY, 8), anchor="w").pack(side="left", padx=pad)

        badge = None
        if item.get("unread"):
            badge = Pill(inner, str(item["unread"]), bg="#ff5b5b", bg_parent=bg,
                         font=(FAMILY, 8, "bold"), padx=6, pady=1)
            badge.pack(side="right")

        widgets = [row, inner, texts, title, sub, avatar]
        for widget in widgets:
            widget.bind("<Button-1>", lambda _e, key=item["key"]: self.on_select(key))
            widget.bind("<Enter>", lambda _e, r=row, i=inner, t=texts, s=sub,
                                              a=avatar, ti=title, b=badge, ac=active:
                        self._paint(r, i, t, s, a, ti, b, SIDEBAR_ACTIVE if ac else SIDEBAR_HOVER))
            widget.bind("<Leave>", lambda _e, r=row, i=inner, t=texts, s=sub,
                                              a=avatar, ti=title, b=badge, ac=active:
                        self._paint(r, i, t, s, a, ti, b, SIDEBAR_ACTIVE if ac else SIDEBAR))
        return row

    @staticmethod
    def _paint(row, inner, texts, sub, avatar, title, badge, color):
        for widget in (row, inner, texts, sub, avatar, title):
            widget.configure(bg=color)
        for child in sub.winfo_children():
            child.configure(bg=color)
        if badge is not None:
            badge.configure(bg=color)


def draw_bubble_icon(canvas, size, fg="#ffffff", accent=ACCENT, radius=None):
    """在方形画布上画一个圆角对话框图标，替代各平台渲染不一的 emoji。"""
    radius = size * 0.3 if radius is None else radius
    round_rect(canvas, 0, 0, size, size, radius, fill=accent, outline=accent)
    pad = size * 0.24
    bottom = size - pad - size * 0.1
    round_rect(canvas, pad, pad, size - pad, bottom, size * 0.14, fill=fg, outline=fg)
    canvas.create_polygon(pad + size * 0.06, bottom - size * 0.02,
                          pad + size * 0.06, size - pad + size * 0.02,
                          pad + size * 0.26, bottom, fill=fg, outline=fg)
    dot = max(1.5, size * 0.055)
    center_y = (pad + bottom) / 2
    for offset in (-1, 0, 1):
        cx = size / 2 + offset * size * 0.17
        canvas.create_oval(cx - dot, center_y - dot, cx + dot, center_y + dot,
                           fill=accent, outline=accent)
