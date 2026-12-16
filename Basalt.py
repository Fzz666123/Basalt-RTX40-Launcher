# -*- coding: utf-8 -*-
import ctypes
import ctypes.wintypes
import json
import math
import os
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
import webbrowser
from tkinter import filedialog, messagebox, ttk

try:
    import pystray
    from PIL import Image, ImageDraw
    _TRAY_AVAILABLE = True
except Exception:
    _TRAY_AVAILABLE = False

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "basalt_launcher_config.json")
ICON_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "basalt_icon.png")

DEFAULT_PRESET = {
    "exe_path": "", "model_path": "", "host": "127.0.0.1", "port": "8080",
    "ctx_size": "32K", "kv_cache": "int8", "vram_reserve": "1024",
    "ram_reserve": "", "extra_args": "", "api_key": "", "vision": "",
    "max_running": "", "open_web": False, "browser_path": "", "advanced": {},
    "reasoning_effort": "",
}
DEFAULT_CONFIG = {"current_preset": "默认配置",
                  "presets": {"默认配置": dict(DEFAULT_PRESET)}}

BG = "#0a0a0a"; BG_PANEL = "#141414"; BG_INPUT = "#1e1e1e"
BG_HOVER = "#262626"; BG_DISABLED = "#1a1a1a"; BORDER = "#2a2a2a"
ACCENT = "#ff9000"; ACCENT_HOVER = "#ffa733"; ACCENT_DARK = "#cc7300"
TEXT = "#f0f0f0"; TEXT_SECONDARY = "#a0a0a0"; TEXT_MUTED = "#5c5c5c"
SUCCESS = "#2ecc71"; DANGER = "#e74c3c"
CONSOLE_BG = "#070707"; CONSOLE_FG = "#d8e4f0"

FONT_UI = ("Microsoft YaHei UI", 10)
FONT_UI_SMALL = ("Microsoft YaHei UI", 9)
FONT_UI_BOLD = ("Microsoft YaHei UI", 10, "bold")
FONT_CARD = ("Microsoft YaHei UI", 11, "bold")
FONT_MONO = ("Consolas", 10)

CTX_OPTIONS = ["8K", "16K", "32K", "64K", "128K", "256K", "512K", "1M"]
CTX_VALUE = {"8K": "8192", "16K": "16384", "32K": "32768", "64K": "65536",
             "128K": "131072", "256K": "262144", "512K": "524288", "1M": "1048576"}

_TRAY_BASE_CACHE = None


def find_chrome_path():
    candidates = [
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
    ]
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return ""


def hide_own_console():
    if os.name != "nt":
        return
    try:
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)
    except Exception:
        pass


def get_local_ips():
    ips = set()
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ips.add(info[4][0])
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ips.add(s.getsockname()[0])
        finally:
            s.close()
    except Exception:
        pass
    return sorted(ip for ip in ips
                  if len(ip.split(".")) == 4 and not ip.startswith(("127", "0")))


def _no_window_kwargs():
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def get_port_pid(port):
    pids = set()
    if os.name != "nt":
        return pids
    try:
        out = subprocess.run(
            ["netstat", "-ano"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", **_no_window_kwargs()).stdout
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 5:
                continue
            if parts[0].upper() not in ("TCP", "TCPV6"):
                continue
            if parts[3].upper() != "LISTENING":
                continue
            if parts[1].endswith(f":{port}"):
                pid = parts[4]
                if pid.isdigit() and int(pid) > 0:
                    pids.add(int(pid))
    except Exception:
        pass
    return pids


def get_pid_image_name(pid):
    if os.name != "nt":
        return ""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", **_no_window_kwargs()).stdout
        line = out.strip().splitlines()[0] if out.strip() else ""
        if line.startswith('"'):
            return line.split('","')[0].strip('"').lower()
    except Exception:
        pass
    return ""


def get_pid_command_line(pid):
    if os.name != "nt":
        return ""
    try:
        out = subprocess.run(
            ["wmic", "process", "where", f"processid={pid}",
             "get", "CommandLine", "/format:list"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", **_no_window_kwargs()).stdout
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("CommandLine="):
                return line[len("CommandLine="):].strip()
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", **_no_window_kwargs()).stdout
        return out.strip()
    except Exception:
        pass
    return ""


def is_basalt_process(pid, exe_path=""):
    if get_pid_image_name(pid) == "basalt.exe":
        return True
    cmdline = get_pid_command_line(pid).lower()
    if not cmdline:
        return False
    if "basalt.exe" in cmdline:
        return True
    if ".basalt" in cmdline:
        return True
    if exe_path:
        base = os.path.basename(exe_path).lower()
        if base and base in cmdline:
            return True
    if "basalt" in cmdline and " serve" in cmdline:
        return True
    return False


def kill_basalt_processes():
    if os.name != "nt":
        return
    try:
        subprocess.run(["taskkill", "/IM", "basalt.exe", "/T", "/F"],
                       capture_output=True, **_no_window_kwargs())
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["wmic", "process", "where",
             "name='python.exe' and CommandLine like '%basalt%'",
             "get", "ProcessId", "/format:list"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", **_no_window_kwargs()).stdout
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("ProcessId=") and line[len("ProcessId="):].isdigit():
                pid = int(line[len("ProcessId="):])
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               capture_output=True, **_no_window_kwargs())
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
             "Where-Object { $_.CommandLine -match '\\.basalt| serve' } | "
             "Select-Object -ExpandProperty ProcessId"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", **_no_window_kwargs()).stdout
        for line in out.splitlines():
            line = line.strip()
            if line.isdigit():
                subprocess.run(["taskkill", "/PID", line, "/T", "/F"],
                               capture_output=True, **_no_window_kwargs())
    except Exception:
        pass


ERROR_HINTS = [
    ("has no vision projector",
     "该模型没有视觉投影器（mmproj），请把「视觉输入」留空或选 off，不要传 --vision。"),
    ("--kv int8:",
     "该模型的 attention cache 只支持 fp16 或 fp8，请把「KV Cache」改成 fp8（或默认不传）。"),
    ("--kv fp8:",
     "该模型的 attention cache 不支持 fp8，请改用默认不传或按模型文档选择。"),
    ("address already in use",
     "端口已被占用：请换一个端口，或在启动器里确认是否结束残留的 Basalt 进程。"),
    ("is in use",
     "端口已被占用：请换一个端口，或在启动器里确认是否结束残留的 Basalt 进程。"),
    ("no model passed its checks",
     "模型未通过参数校验：请根据上面的具体原因调整对应设置后重试。"),
    ("cuda out of memory",
     "CUDA 显存不足：降低上下文/批大小，或改用 fp8 KV。"),
    ("out of memory",
     "显存/内存不足：可尝试降低上下文、改用 fp8 KV、或减小 batch。"),
    ("cuda error",
     "CUDA 相关错误：检查驱动/CUDA 版本与模型要求是否匹配。"),
]


def hint_for_line(line):
    low = line.lower()
    for key, hint in ERROR_HINTS:
        if key.lower() in low:
            return hint
    return ""


def _get_top_hwnd(win):
    if os.name != "nt":
        return 0
    try:
        wid = win.winfo_id()
        return ctypes.windll.user32.GetAncestor(wid, 2) or wid
    except Exception:
        return 0


def _set_exstyle(hwnd, add_flag, remove_flag):
    if os.name != "nt" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.GetWindowLongW.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
        user32.SetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [
            ctypes.wintypes.HWND, ctypes.c_int, ctypes.c_long]
        GWL_EXSTYLE = -20
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ex = (ex | add_flag) & ~remove_flag
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOZORDER = 0x0004
        SWP_FRAMECHANGED = 0x0020
        SWP_NOACTIVATE = 0x0010
        user32.SetWindowPos(
            hwnd, 0, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER |
            SWP_FRAMECHANGED | SWP_NOACTIVATE)
    except Exception:
        pass


def apply_rounded_corner(win, radius=18):
    if os.name != "nt":
        return
    try:
        if not win.winfo_viewable():
            return
        win.update_idletasks()
        hwnd = _get_top_hwnd(win)
        if not hwnd:
            return
        w, h = win.winfo_width(), win.winfo_height()
        if w <= 1 or h <= 1:
            return
        cur = (w, h, radius)
        if getattr(win, "_last_rgn_size", None) == cur:
            return
        win._last_rgn_size = cur
        try:
            dpi = ctypes.windll.user32.GetDpiForWindow(hwnd)
            scale = dpi / 96.0 if dpi else 1.0
        except Exception:
            scale = 1.0
        r = max(1, int(radius * scale))
        hrgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, r * 2, r * 2)
        if not hrgn:
            return
        if not ctypes.windll.user32.SetWindowRgn(hwnd, hrgn, True):
            ctypes.windll.gdi32.DeleteObject(hrgn)
    except Exception:
        pass


def _build_tray_base():
    global _TRAY_BASE_CACHE
    if _TRAY_BASE_CACHE is not None:
        return _TRAY_BASE_CACHE
    base = None
    if os.path.isfile(ICON_FILE):
        try:
            base = Image.open(ICON_FILE).convert("RGBA").resize((128, 128))
        except Exception:
            base = None
    if base is None:
        size = 128
        base = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(base)
        draw.rounded_rectangle((4, 4, size - 4, size - 4), radius=28,
                               fill=(13, 15, 18, 255))
        def hexagon(cx, cy, r, fill):
            pts = []
            for i in range(6):
                ang = math.radians(60 * i - 90)
                pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
            draw.polygon(pts, fill=fill)
        center = size / 2
        for i in range(6):
            ang = math.radians(60 * i)
            cx = center + 36 * math.cos(ang)
            cy = center + 36 * math.sin(ang)
            hexagon(cx, cy, 22, (40, 48, 60, 255))
        hexagon(center, center, 26, (255, 118, 42, 255))
        hexagon(center, center, 20, (255, 152, 62, 255))
    _TRAY_BASE_CACHE = base
    return base


def make_tray_icon_image(state="stopped"):
    img = _build_tray_base().copy()
    draw = ImageDraw.Draw(img)
    color_map = {
        "loaded": (46, 204, 113, 255),
        "unloaded": (255, 144, 0, 255),
        "stopped": (231, 76, 60, 255),
    }
    dot_color = color_map.get(state, (231, 76, 60, 255))
    cx, cy, r = 98, 98, 20
    draw.ellipse((cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4),
                 fill=(10, 10, 10, 255))
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=dot_color)
    return img


def setup_ttk_styles(widget):
    style = ttk.Style(widget)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure("Accent.TCombobox", fieldbackground=BG_INPUT,
                    background=BG_INPUT, foreground=TEXT, arrowcolor=ACCENT,
                    bordercolor=BORDER, lightcolor=BG_INPUT, darkcolor=BG_INPUT,
                    insertcolor=TEXT, selectbackground=ACCENT,
                    selectforeground="#111111", padding=4)
    style.map("Accent.TCombobox",
              fieldbackground=[("readonly", BG_INPUT), ("disabled", BG_PANEL)],
              foreground=[("readonly", TEXT)],
              background=[("active", BG_HOVER)],
              bordercolor=[("focus", ACCENT), ("hover", ACCENT_DARK)])
    style.configure("Console.Vertical.TScrollbar",
                    background=BG_PANEL, troughcolor=CONSOLE_BG,
                    bordercolor=BG_PANEL, arrowcolor=TEXT_SECONDARY,
                    darkcolor=BG_PANEL, lightcolor=BG_PANEL,
                    relief="flat", arrowsize=10, width=10)
    style.map("Console.Vertical.TScrollbar",
              background=[("active", ACCENT_DARK), ("pressed", ACCENT)],
              arrowcolor=[("active", ACCENT)],
              bordercolor=[("active", BG_PANEL)])
    style.layout("Console.Vertical.TScrollbar", [
        ("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})
        ]})
    ])
    for opt, val in [("*TCombobox*Listbox.background", BG_INPUT),
                     ("*TCombobox*Listbox.foreground", TEXT),
                     ("*TCombobox*Listbox.selectBackground", ACCENT),
                     ("*TCombobox*Listbox.selectForeground", "#111111"),
                     ("*TCombobox*Listbox.font", FONT_UI)]:
        widget.option_add(opt, val)


def enable_double_buffer(root):
    if os.name == "nt":
        try:
            root.attributes("-doublebuffer", True)
        except Exception:
            pass


class Tooltip:
    def __init__(self, widget, text, delay=500, wraplength=320):
        self.widget = widget
        self.text = text
        self.delay = delay
        self.wraplength = wraplength
        self._after_id = None
        self._tip = None
        self._poll_id = None
        widget.bind("<Enter>", self._on_enter, add="+")
        widget.bind("<Leave>", self._on_leave, add="+")
        widget.bind("<ButtonPress>", self._on_leave, add="+")

    def _on_enter(self, _=None):
        self._cancel()
        self._after_id = self.widget.after(self.delay, self._show)

    def _on_leave(self, _=None):
        self._cancel()
        self._hide()

    def _cancel(self):
        if self._after_id:
            try:
                self.widget.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _get_mouse_pos(self):
        try:
            pt = ctypes.wintypes.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            return pt.x, pt.y
        except Exception:
            pass
        try:
            return self.widget.winfo_pointerxy()
        except Exception:
            return (0, 0)

    def _show(self):
        self._after_id = None
        if self._tip is not None:
            return
        mx, my = self._get_mouse_pos()
        tip = None
        try:
            tip = tk.Toplevel(self.widget)
            tip.wm_overrideredirect(True)
            tip.configure(bg=BORDER)
            inner = tk.Frame(tip, bg=BG_PANEL)
            inner.pack(padx=1, pady=1)
            tk.Label(inner, text=self.text, bg=BG_PANEL, fg=TEXT,
                     font=FONT_UI_SMALL, justify="left",
                     wraplength=self.wraplength, padx=10, pady=6).pack()
            tip.update_idletasks()
            sw = tip.winfo_screenwidth()
            sh = tip.winfo_screenheight()
            w = tip.winfo_width()
            h = tip.winfo_height()
            x = mx
            y = my + 18
            if x + w > sw - 4:
                x = mx - w - 4
            if y + h > sh - 4:
                y = my - h - 8
            x = max(0, min(x, sw - w))
            y = max(0, min(y, sh - h))
            try:
                tip.attributes("-topmost", True)
            except Exception:
                pass
            tip.geometry(f"+{x}+{y}")
            tip.update_idletasks()
            hwnd = ctypes.windll.user32.GetAncestor(tip.winfo_id(), 2) or tip.winfo_id()
            SWP_NOSIZE = 0x0001
            SWP_NOZORDER = 0x0004
            SWP_NOACTIVATE = 0x0010
            ctypes.windll.user32.SetWindowPos(
                hwnd, 0, x, y, 0, 0,
                SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
            self._tip = tip
            self._start_poll()
        except Exception:
            if tip is not None:
                try:
                    tip.destroy()
                except Exception:
                    pass
            self._tip = None

    def _start_poll(self):
        self._stop_poll()
        self._poll_id = self.widget.after(80, self._poll)

    def _stop_poll(self):
        if self._poll_id:
            try:
                self.widget.after_cancel(self._poll_id)
            except Exception:
                pass
            self._poll_id = None

    def _poll(self):
        self._poll_id = None
        if self._tip is None:
            return
        try:
            px, py = self.widget.winfo_pointerxy()
            wx = self.widget.winfo_rootx()
            wy = self.widget.winfo_rooty()
            ww = self.widget.winfo_width()
            wh = self.widget.winfo_height()
            inside = (wx <= px <= wx + ww) and (wy <= py <= wy + wh)
            if not inside:
                self._hide()
                return
        except Exception:
            pass
        self._poll_id = self.widget.after(80, self._poll)

    def _hide(self):
        self._stop_poll()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:
                pass
            self._tip = None


def add_tip(widget, text):
    Tooltip(widget, text)
    return widget


class AccentButton(tk.Button):
    _STYLES = {
        "primary": (ACCENT, "#111111", ACCENT_HOVER),
        "secondary": (BG_INPUT, TEXT, BG_HOVER),
        "danger": ("#3a1a1a", DANGER, "#4a2020"),
    }

    def __init__(self, parent, text, command=None, kind="primary", **kwargs):
        bg, fg, hover = self._STYLES.get(kind, self._STYLES["secondary"])
        super().__init__(parent, text=text, command=command, bg=bg, fg=fg,
                         activebackground=hover, activeforeground=fg,
                         disabledforeground=TEXT_MUTED, relief="flat", bd=0,
                         padx=14, pady=6, font=FONT_UI_BOLD, cursor="hand2",
                         highlightthickness=0, **kwargs)
        self._normal_bg, self._normal_fg, self._hover_bg = bg, fg, hover
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)

    def _on_enter(self, _=None):
        if str(self["state"]) == "normal":
            self.config(bg=self._hover_bg)

    def _on_leave(self, _=None):
        if str(self["state"]) == "normal":
            self.config(bg=self._normal_bg)

    def set_enabled(self, enabled):
        if enabled:
            self.config(state="normal", bg=self._normal_bg,
                        fg=self._normal_fg, cursor="hand2")
        else:
            self.config(state="disabled", bg=BG_DISABLED, cursor="arrow")


def make_entry(parent, textvariable=None, width=None, **kwargs):
    e = tk.Entry(parent, textvariable=textvariable, bg=BG_INPUT, fg=TEXT,
                 insertbackground=ACCENT, relief="flat", bd=0,
                 highlightthickness=1, highlightbackground=BORDER,
                 highlightcolor=ACCENT, font=FONT_UI, **kwargs)
    if width:
        e.config(width=width)
    return e


def make_label(parent, text, kind="normal", **kwargs):
    colors = {"normal": TEXT, "secondary": TEXT_SECONDARY,
              "accent": ACCENT, "muted": TEXT_MUTED}
    return tk.Label(parent, text=text, bg=kwargs.pop("bg", BG_PANEL),
                    fg=colors.get(kind, TEXT),
                    font=kwargs.pop("font", FONT_UI), **kwargs)


class BasaltLauncherGUI:
    def __init__(self, host):
        self._host = host
        self.root = tk.Toplevel(host)
        self.root.title("Basalt · RTX40 Launcher")
        self.root.geometry("1000x840")
        self.root.minsize(860, 720)
        self.root.overrideredirect(True)
        self.root.configure(bg=BG)
        enable_double_buffer(self.root)
        self.root.withdraw()

        self.process = None
        self.reader_thread = None
        self._last_scroll = 0.0
        self._exited_handled = False
        self._proc_token = None
        self._stop_requested = False
        self._state = "stopped"
        self._tray_icon = None
        self._tray_warned = False
        self._last_rgn_call = 0.0

        self.config = self.load_config()
        setup_ttk_styles(self.root)
        self._build_vars()
        self._build_titlebar()
        self._build_preset_bar()
        self._build_cards()
        self._build_action_bar()
        self._build_console()

        self.refresh_preset_combo()
        self.load_preset_to_form(self.config.get("current_preset", "默认配置"))
        self._center_window()
        self.root.deiconify()
        self.root.lift()
        self.root.after(60, self._apply_appwindow)
        self.root.after(120, self._apply_appwindow)
        self.root.after(80, lambda: apply_rounded_corner(self.root, 18))
        self.root.bind("<Configure>", self._on_root_configure)
        self._set_state("stopped")
        self._ensure_tray()

    def _apply_appwindow(self):
        if os.name != "nt":
            return
        try:
            self.root.update_idletasks()
            hwnd = _get_top_hwnd(self.root)
            if hwnd:
                _set_exstyle(hwnd, 0x00040000, 0x00000080)
        except Exception:
            pass

    def _center_window(self):
        self.root.update_idletasks()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2)}")

    def _on_root_configure(self, e):
        if e.widget is not self.root:
            return
        now = time.monotonic()
        if now - self._last_rgn_call < 0.15:
            return
        self._last_rgn_call = now
        self.root.after_idle(lambda: apply_rounded_corner(self.root, 18))

    def load_config(self):
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data.get("presets"), dict) and data["presets"]:
                    return data
            except Exception:
                pass
        return {"current_preset": "默认配置",
                "presets": {"默认配置": dict(DEFAULT_PRESET)}}

    def save_config(self):
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(self.config, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self.append_log(f"[系统提示] 保存配置失败: {e}\n", "error")

    def _build_vars(self):
        self.exe_var = tk.StringVar()
        self.model_var = tk.StringVar()
        self.host_var = tk.StringVar()
        self.port_var = tk.StringVar()
        self.ctx_var = tk.StringVar()
        self.kv_var = tk.StringVar()
        self.vram_reserve_var = tk.StringVar()
        self.ram_reserve_var = tk.StringVar()
        self.extra_var = tk.StringVar()
        self.api_key_var = tk.StringVar()
        self.vision_var = tk.StringVar(value="")
        self.max_running_var = tk.StringVar()
        self.open_web_var = tk.BooleanVar(value=False)
        self.browser_var = tk.StringVar(value=find_chrome_path())
        self.lan_var = tk.BooleanVar(value=False)
        self.reasoning_var = tk.StringVar(value="")
        self.advanced_data = {}

    def _build_titlebar(self):
        titlebar = tk.Frame(self.root, bg=BG_PANEL, height=56)
        titlebar.pack(fill="x")
        titlebar.pack_propagate(False)
        drag = {"offset": None}

        def start_drag(e):
            drag["offset"] = (e.x_root - self.root.winfo_rootx(),
                              e.y_root - self.root.winfo_rooty())

        def do_drag(e):
            if drag["offset"] is None:
                return
            dx, dy = drag["offset"]
            self.root.geometry(f"+{e.x_root - dx}+{e.y_root - dy}")

        def end_drag(_=None):
            drag["offset"] = None

        for ev, fn in [("<ButtonPress-1>", start_drag),
                       ("<B1-Motion>", do_drag),
                       ("<ButtonRelease-1>", end_drag)]:
            titlebar.bind(ev, fn)

        left = tk.Frame(titlebar, bg=BG_PANEL)
        left.pack(side="left", padx=18, pady=10)
        tk.Frame(left, bg=ACCENT, width=4, height=30).pack(side="left", padx=(0, 12))
        tk.Label(left, text="BASALT", bg=BG_PANEL, fg=ACCENT,
                 font=("Segoe UI", 18, "bold")).pack(side="left")
        tk.Label(left, text="  ·  RTX40 图形启动器", bg=BG_PANEL, fg=TEXT,
                 font=("Microsoft YaHei UI", 11)).pack(side="left")
        for child in left.winfo_children():
            for ev, fn in [("<ButtonPress-1>", start_drag),
                           ("<B1-Motion>", do_drag),
                           ("<ButtonRelease-1>", end_drag)]:
                child.bind(ev, fn)

        btn_box = tk.Frame(titlebar, bg=BG_PANEL)
        btn_box.pack(side="right", padx=(0, 10), pady=10)

        def _win_btn(text, cmd, danger=False, tip=None):
            b = tk.Button(btn_box, text=text, command=cmd, bg=BG_PANEL,
                          fg=TEXT_SECONDARY,
                          activebackground="#3a1a1a" if danger else BG_HOVER,
                          activeforeground=DANGER if danger else ACCENT,
                          relief="flat", bd=0, padx=12, pady=2,
                          font=("Segoe UI", 12), cursor="hand2",
                          highlightthickness=0)
            b.pack(side="left", padx=2)
            if tip:
                Tooltip(b, tip)

        _win_btn("▾", self._hide_to_tray, tip="隐藏到系统托盘")
        _win_btn("✕", self.on_close, danger=True, tip="退出程序")

        status_box = tk.Frame(titlebar, bg=BG_PANEL)
        status_box.pack(side="right", padx=(0, 16), pady=10)
        self.status_dot = tk.Canvas(status_box, width=12, height=12,
                                    bg=BG_PANEL, highlightthickness=0)
        self.status_dot.pack(side="left", padx=(0, 8))
        self._dot_id = self.status_dot.create_oval(2, 2, 10, 10, fill=DANGER, outline="")
        self.status_label = tk.Label(status_box, text="已停止", bg=BG_PANEL,
                                     fg=TEXT_SECONDARY, font=FONT_UI)
        self.status_label.pack(side="left")

    def _build_preset_bar(self):
        bar = tk.Frame(self.root, bg=BG_PANEL)
        bar.pack(fill="x", padx=16, pady=(12, 6))
        inner = tk.Frame(bar, bg=BG_PANEL)
        inner.pack(fill="x", padx=14, pady=8)
        add_tip(make_label(inner, "预设", kind="secondary", font=FONT_UI_SMALL),
                "配置预设：保存不同的启动配置方案，方便切换。").pack(
            side="left", padx=(0, 8))
        self.preset_var = tk.StringVar()
        self.preset_combo = ttk.Combobox(inner, textvariable=self.preset_var,
                                         width=22, state="readonly",
                                         style="Accent.TCombobox")
        self.preset_combo.pack(side="left", padx=(0, 10))
        self.preset_combo.bind("<<ComboboxSelected>>", self.on_preset_selected)
        for text, cmd, tip in [
            ("保存", self.save_current_preset, "覆盖保存到当前预设"),
            ("另存为", self.save_as_new_preset, "保存为新的预设"),
            ("删除", self.delete_preset, "删除当前预设"),
        ]:
            b = AccentButton(inner, text, cmd, kind="secondary")
            b.pack(side="left", padx=4)
            Tooltip(b, tip)

    def _build_cards(self):
        cards = tk.Frame(self.root, bg=BG)
        cards.pack(fill="x", padx=16, pady=6)
        cards.grid_columnconfigure(0, weight=1, uniform="card")
        cards.grid_columnconfigure(1, weight=1, uniform="card")

        card1 = tk.Frame(cards, bg=BG_PANEL)
        card1.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self._card_header(card1, "程序与模型")
        body1 = tk.Frame(card1, bg=BG_PANEL)
        body1.pack(fill="x", padx=14, pady=(0, 14))
        self._row_path(body1, "Basalt 程序", self.exe_var, self.browse_exe,
                       "Basalt 可执行文件或启动脚本路径。\n支持 .exe / .bat / .cmd / .ps1 / .py",
                       "浏览并选择 Basalt 程序或启动脚本")
        self._row_path(body1, "模型文件", self.model_var, self.browse_model,
                       "Basalt 模型文件路径。\n支持 .basalt / .gguf / .bin / .safetensors",
                       "浏览并选择模型文件")
        r = tk.Frame(body1, bg=BG_PANEL); r.pack(fill="x", pady=4)
        add_tip(make_label(r, "视觉输入", kind="secondary", font=FONT_UI_SMALL,
                           width=11, anchor="w"),
                "视觉模型输入模式：\n• 留空 不传该参数（默认）\n"
                "• dynamic 动态加载\n• cpu 使用 CPU\n• off 关闭\n• 0/1 指定 GPU"
                ).pack(side="left")
        ttk.Combobox(r, textvariable=self.vision_var,
                     values=["", "off", "dynamic", "cpu", "0", "1"],
                     width=13, state="readonly",
                     style="Accent.TCombobox").pack(side="left", padx=(8, 0))
        r = tk.Frame(body1, bg=BG_PANEL); r.pack(fill="x", pady=4)
        add_tip(make_label(r, "额外参数", kind="secondary", font=FONT_UI_SMALL,
                           width=11, anchor="w"),
                "直接追加到命令行的额外参数，空格分隔。\n例：--debug --request-lines"
                ).pack(side="left")
        make_entry(r, self.extra_var).pack(side="left", fill="x", expand=True, padx=(8, 0))

        card2 = tk.Frame(cards, bg=BG_PANEL)
        card2.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self._card_header(card2, "服务参数")
        body2 = tk.Frame(card2, bg=BG_PANEL)
        body2.pack(fill="x", padx=14, pady=(0, 14))
        self._build_service_rows(body2)

    def _card_header(self, parent, text):
        hdr = tk.Frame(parent, bg=BG_PANEL)
        hdr.pack(fill="x", padx=14, pady=(12, 8))
        tk.Frame(hdr, bg=ACCENT, width=3, height=16).pack(side="left", padx=(0, 8))
        tk.Label(hdr, text=text, bg=BG_PANEL, fg=ACCENT,
                 font=FONT_CARD).pack(side="left")

    def _row_path(self, parent, label, var, cmd, tip_label, tip_btn):
        r = tk.Frame(parent, bg=BG_PANEL); r.pack(fill="x", pady=4)
        add_tip(make_label(r, label, kind="secondary", font=FONT_UI_SMALL,
                           width=11, anchor="w"), tip_label).pack(side="left")
        make_entry(r, var).pack(side="left", fill="x", expand=True, padx=(8, 6))
        b = AccentButton(r, "浏览", cmd, kind="secondary")
        b.pack(side="left")
        Tooltip(b, tip_btn)

    def _build_service_rows(self, body):
        r = tk.Frame(body, bg=BG_PANEL); r.pack(fill="x", pady=4)
        add_tip(make_label(r, "监听地址", kind="secondary", font=FONT_UI_SMALL,
                           width=11, anchor="w"),
                "服务监听地址：\n• 127.0.0.1 仅本机\n• 0.0.0.0 允许局域网访问"
                ).pack(side="left")
        make_entry(r, self.host_var, width=14).pack(side="left", padx=(8, 8))
        lan_chk = tk.Checkbutton(r, text="局域网访问", variable=self.lan_var,
                                 command=self._on_lan_toggle, bg=BG_PANEL,
                                 fg=TEXT_SECONDARY, activebackground=BG_PANEL,
                                 activeforeground=ACCENT, selectcolor=BG_INPUT,
                                 font=FONT_UI_SMALL, highlightthickness=0,
                                 bd=0, cursor="hand2")
        lan_chk.pack(side="left", padx=(0, 10))
        Tooltip(lan_chk, "勾选后监听地址自动切到 0.0.0.0。\n建议同时设置 API Key。")
        add_tip(make_label(r, "端口", kind="secondary", font=FONT_UI_SMALL),
                "HTTP 服务监听端口，默认 8080").pack(side="left", padx=(0, 6))
        make_entry(r, self.port_var, width=8).pack(side="left")

        r = tk.Frame(body, bg=BG_PANEL); r.pack(fill="x", pady=(0, 2))
        make_label(r, "", width=11).pack(side="left")
        self.lan_info_label = tk.Label(r, text="", bg=BG_PANEL, fg=TEXT_MUTED,
                                       font=FONT_UI_SMALL, anchor="w")
        self.lan_info_label.pack(side="left", fill="x", expand=True, padx=(8, 0))

        r = tk.Frame(body, bg=BG_PANEL); r.pack(fill="x", pady=4)
        add_tip(make_label(r, "API Key", kind="secondary", font=FONT_UI_SMALL,
                           width=11, anchor="w"),
                "局域网访问必备安全凭据。\n客户端需携带 Authorization: Bearer <key>"
                ).pack(side="left")
        make_entry(r, self.api_key_var).pack(side="left", fill="x", expand=True, padx=(8, 0))

        r = tk.Frame(body, bg=BG_PANEL); r.pack(fill="x", pady=4)
        add_tip(make_label(r, "上下文", kind="secondary", font=FONT_UI_SMALL,
                           width=11, anchor="w"),
                "模型最大上下文长度（token）。\n512K / 1M 需要模型和显存支持。"
                ).pack(side="left")
        ttk.Combobox(r, textvariable=self.ctx_var, values=CTX_OPTIONS,
                     state="readonly", width=10,
                     style="Accent.TCombobox").pack(side="left", padx=(8, 14))
        add_tip(make_label(r, "预留显存(MB)", kind="secondary", font=FONT_UI_SMALL),
                "主卡保持空闲的显存（MiB）。默认 1024。").pack(side="left", padx=(0, 6))
        make_entry(r, self.vram_reserve_var, width=8).pack(side="left")

        r = tk.Frame(body, bg=BG_PANEL); r.pack(fill="x", pady=4)
        add_tip(make_label(r, "KV Cache", kind="secondary", font=FONT_UI_SMALL,
                           width=11, anchor="w"),
                "KV 缓存量化类型：\n• int8 / fp8 / q8_0 压缩\n• f16 半精度\n• 默认由引擎决定"
                ).pack(side="left")
        ttk.Combobox(r, textvariable=self.kv_var,
                     values=["默认(不传)", "int8", "fp8", "q8_0", "f16"],
                     width=13, state="readonly",
                     style="Accent.TCombobox").pack(side="left", padx=(8, 14))
        add_tip(make_label(r, "预留内存(MB)", kind="secondary", font=FONT_UI_SMALL),
                "系统 RAM 保持空闲的内存（MiB）。留空则不设置。").pack(side="left", padx=(0, 6))
        make_entry(r, self.ram_reserve_var, width=8).pack(side="left")

        r = tk.Frame(body, bg=BG_PANEL); r.pack(fill="x", pady=4)
        add_tip(make_label(r, "最大并发", kind="secondary", font=FONT_UI_SMALL,
                           width=11, anchor="w"),
                "同时处理的最大请求数 1..64。1 等同不设。").pack(side="left")
        make_entry(r, self.max_running_var, width=6).pack(side="left", padx=(8, 14))
        web_chk = tk.Checkbutton(r, text="准备就绪后打开网页",
                                 variable=self.open_web_var, bg=BG_PANEL,
                                 fg=TEXT_SECONDARY, activebackground=BG_PANEL,
                                 activeforeground=ACCENT, selectcolor=BG_INPUT,
                                 font=FONT_UI_SMALL, highlightthickness=0,
                                 bd=0, cursor="hand2")
        web_chk.pack(side="left")
        Tooltip(web_chk, "服务就绪后自动用下方指定的浏览器打开网页界面。")

        r = tk.Frame(body, bg=BG_PANEL); r.pack(fill="x", pady=4)
        add_tip(make_label(r, "思考强度", kind="secondary", font=FONT_UI_SMALL,
                           width=11, anchor="w"),
                "推理强度（reasoning-effort）：\n"
                "• 留空 使用模型模板默认值\n"
                "• none 关闭思考\n"
                "• low / medium / high / xhigh / max 逐级增强"
                ).pack(side="left")
        ttk.Combobox(r, textvariable=self.reasoning_var,
                     values=["", "none", "low", "medium", "high", "xhigh", "max"],
                     width=13, state="readonly",
                     style="Accent.TCombobox").pack(side="left", padx=(8, 0))

        r = tk.Frame(body, bg=BG_PANEL); r.pack(fill="x", pady=4)
        add_tip(make_label(r, "打开网页用", kind="secondary", font=FONT_UI_SMALL,
                           width=11, anchor="w"),
                "准备就绪后用来打开网页的浏览器。\n"
                "留空则用系统默认浏览器；\n"
                "指定 Chrome 路径则强制用 Chrome 打开。"
                ).pack(side="left")
        make_entry(r, self.browser_var).pack(side="left", fill="x", expand=True, padx=(8, 6))
        b = AccentButton(r, "浏览", self.browse_browser, kind="secondary")
        b.pack(side="left")
        Tooltip(b, "选择浏览器可执行文件（如 chrome.exe）")

    def _build_action_bar(self):
        action = tk.Frame(self.root, bg=BG)
        action.pack(fill="x", padx=16, pady=(6, 6))
        self.start_btn = AccentButton(action, "▶  启动服务", self.start_server)
        self.start_btn.pack(side="left", padx=(0, 8))
        Tooltip(self.start_btn, "启动 Basalt server 并加载模型")
        self.unload_btn = AccentButton(action, "⬇  卸载模型", self.unload_model, "secondary")
        self.unload_btn.pack(side="left", padx=(0, 8))
        Tooltip(self.unload_btn, "卸载当前模型（server 保持运行）")
        self.close_btn = AccentButton(action, "■  关闭服务", self.close_server, "danger")
        self.close_btn.pack(side="left", padx=(0, 8))
        Tooltip(self.close_btn, "结束 Basalt server 进程树，回到已停止")
        b = AccentButton(action, "预览命令", self.preview_command, "secondary")
        b.pack(side="left", padx=(0, 8))
        Tooltip(b, "在日志区显示完整启动命令行，不实际启动")
        b = AccentButton(action, "清空日志", self.clear_log, "secondary")
        b.pack(side="right")
        Tooltip(b, "清空控制台输出")

    def _build_console(self):
        log_card = tk.Frame(self.root, bg=BG_PANEL)
        log_card.pack(fill="both", expand=True, padx=16, pady=(0, 14))
        hdr = tk.Frame(log_card, bg=BG_PANEL)
        hdr.pack(fill="x", padx=14, pady=(12, 6))
        tk.Frame(hdr, bg=ACCENT, width=3, height=16).pack(side="left", padx=(0, 8))
        tk.Label(hdr, text="控制台输出", bg=BG_PANEL, fg=ACCENT,
                 font=FONT_CARD).pack(side="left")
        log_inner = tk.Frame(log_card, bg=CONSOLE_BG)
        log_inner.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.log_text = tk.Text(log_inner, wrap="word", bg=CONSOLE_BG,
                                fg=CONSOLE_FG, insertbackground=ACCENT,
                                relief="flat", bd=0, highlightthickness=0,
                                font=FONT_MONO, state="disabled", padx=10, pady=8)
        sb = ttk.Scrollbar(log_inner, orient="vertical",
                           command=self.log_text.yview,
                           style="Console.Vertical.TScrollbar")
        self.log_text.config(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)
        for tag, color in [("system", ACCENT), ("error", DANGER),
                           ("success", SUCCESS), ("info", TEXT_SECONDARY),
                           ("cmd", "#6cb6ff"), ("dim", TEXT_MUTED)]:
            self.log_text.tag_configure(tag, foreground=color)
        self.host_var.trace_add("write", self._on_host_changed)
        self.port_var.trace_add("write", self._on_port_changed)

    def _on_lan_toggle(self):
        if self.lan_var.get():
            if self.host_var.get().strip() in ("", "127.0.0.1", "localhost"):
                self.host_var.set("0.0.0.0")
        else:
            if self.host_var.get().strip() in ("0.0.0.0", "::"):
                self.host_var.set("127.0.0.1")

    def _on_host_changed(self, *_):
        is_lan = self.host_var.get().strip() in ("0.0.0.0", "::")
        if self.lan_var.get() != is_lan:
            self.lan_var.set(is_lan)
        if is_lan:
            self._update_lan_info()
        else:
            self.lan_info_label.config(text="")

    def _on_port_changed(self, *_):
        if self.lan_var.get():
            self._update_lan_info()

    def _update_lan_info(self):
        ips = get_local_ips()
        port = self.port_var.get().strip() or "8080"
        if ips:
            urls = "  ".join(f"http://{ip}:{port}" for ip in ips)
            self.lan_info_label.config(text=f"局域网地址: {urls}", fg=ACCENT)
        else:
            self.lan_info_label.config(text="未检测到局域网 IP", fg=DANGER)

    # ---------- 托盘与窗口显隐 ----------
    def _state_tray_title(self):
        if self._state == "loaded":
            return "Basalt · 运行中"
        if self._state == "unloaded":
            return "Basalt · 模型已卸载"
        return "Basalt · 已停止"

    def _update_tray(self):
        if self._tray_icon is not None:
            try:
                self._tray_icon.title = self._state_tray_title()
                self._tray_icon.icon = make_tray_icon_image(self._state)
            except Exception:
                pass

    def _ensure_tray(self):
        if not _TRAY_AVAILABLE:
            return
        if self._tray_icon is not None:
            return
        try:
            img = make_tray_icon_image(self._state)
            menu = pystray.Menu(
                pystray.MenuItem("显示主窗口", self._tray_show, default=True),
                pystray.MenuItem("退出", self._tray_quit),
            )
            self._tray_icon = pystray.Icon(
                "basalt_launcher", img, self._state_tray_title(), menu)
            threading.Thread(target=self._tray_icon.run, daemon=True).start()
        except Exception:
            self._tray_icon = None

    def _tray_show(self, icon=None, item=None):
        try:
            self.root.after(0, self._restore_window)
        except Exception:
            pass

    def _tray_quit(self, icon=None, item=None):
        try:
            if self._tray_icon is not None:
                self._tray_icon.stop()
        except Exception:
            pass
        self._tray_icon = None
        try:
            self.root.after(0, self.on_close)
        except Exception:
            pass

    def _restore_window(self):
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
            self._apply_appwindow()
        except Exception:
            pass

    def _hide_to_tray(self):
        if not _TRAY_AVAILABLE:
            if not self._tray_warned:
                self._tray_warned = True
                messagebox.showwarning(
                    "提示",
                    "未安装 pystray / Pillow，无法隐藏到系统托盘。\n"
                    "请先执行: pip install pystray pillow",
                    parent=self.root)
            return
        self._ensure_tray()
        try:
            self.root.withdraw()
        except Exception:
            pass

    def refresh_preset_combo(self):
        self.preset_combo["values"] = list(self.config["presets"].keys())

    def on_preset_selected(self, _=None):
        name = self.preset_var.get()
        if name:
            self.load_preset_to_form(name)
            self.save_config()

    def load_preset_to_form(self, name):
        preset = self.config["presets"].get(name, DEFAULT_PRESET)
        self.preset_var.set(name)
        self.config["current_preset"] = name
        self.exe_var.set(preset.get("exe_path", ""))
        self.model_var.set(preset.get("model_path", ""))
        self.host_var.set(preset.get("host", "127.0.0.1"))
        self.port_var.set(preset.get("port", "8080"))
        self.ctx_var.set(preset.get("ctx_size", "32K"))
        self.kv_var.set(preset.get("kv_cache", "int8"))
        self.vram_reserve_var.set(preset.get("vram_reserve", "1024"))
        self.ram_reserve_var.set(preset.get("ram_reserve", ""))
        self.extra_var.set(preset.get("extra_args", ""))
        self.api_key_var.set(preset.get("api_key", ""))
        self.vision_var.set(preset.get("vision", ""))
        self.max_running_var.set(preset.get("max_running", ""))
        self.open_web_var.set(bool(preset.get("open_web", False)))
        self.browser_var.set(preset.get("browser_path", "") or find_chrome_path())
        self.reasoning_var.set(preset.get("reasoning_effort", ""))
        advanced = dict(preset.get("advanced", {}))
        for k in ("api-key", "gpu", "vision", "max-running", "open",
                  "lazy", "allowed-host", "grammar", "ram-reserve-mib",
                  "reasoning-effort"):
            advanced.pop(k, None)
        self.advanced_data = advanced

    def collect_form_data(self):
        return {
            "exe_path": self.exe_var.get().strip(),
            "model_path": self.model_var.get().strip(),
            "host": self.host_var.get().strip() or "127.0.0.1",
            "port": self.port_var.get().strip() or "8080",
            "ctx_size": self.ctx_var.get().strip() or "32K",
            "kv_cache": self.kv_var.get().strip(),
            "vram_reserve": self.vram_reserve_var.get().strip(),
            "ram_reserve": self.ram_reserve_var.get().strip(),
            "extra_args": self.extra_var.get().strip(),
            "api_key": self.api_key_var.get().strip(),
            "vision": self.vision_var.get().strip(),
            "max_running": self.max_running_var.get().strip(),
            "open_web": bool(self.open_web_var.get()),
            "browser_path": self.browser_var.get().strip(),
            "reasoning_effort": self.reasoning_var.get().strip(),
            "advanced": dict(self.advanced_data),
        }

    def save_current_preset(self):
        name = self.preset_var.get().strip() or "默认配置"
        self.config["presets"][name] = self.collect_form_data()
        self.config["current_preset"] = name
        self.refresh_preset_combo()
        self.save_config()
        self.append_log(f"[系统提示] 已保存预设: {name}\n", "system")

    def save_as_new_preset(self):
        win = tk.Toplevel(self.root)
        win.title("新建预设")
        win.geometry("340x150")
        win.configure(bg=BG_PANEL)
        win.transient(self.root)
        win.grab_set()
        tk.Label(win, text="输入新预设名称:", bg=BG_PANEL, fg=TEXT,
                 font=FONT_UI).pack(pady=(16, 4))
        name_var = tk.StringVar()
        entry = make_entry(win, name_var)
        entry.pack(fill="x", padx=20, pady=4)
        entry.focus_set()

        def confirm():
            new_name = name_var.get().strip()
            if not new_name:
                messagebox.showwarning("提示", "预设名称不能为空", parent=win)
                return
            if new_name in self.config["presets"]:
                if not messagebox.askyesno("覆盖确认",
                                           f"预设 '{new_name}' 已存在，是否覆盖？",
                                           parent=win):
                    return
            self.config["presets"][new_name] = self.collect_form_data()
            self.config["current_preset"] = new_name
            self.refresh_preset_combo()
            self.preset_var.set(new_name)
            self.save_config()
            self.append_log(f"[系统提示] 已创建并保存预设: {new_name}\n", "system")
            win.destroy()

        row = tk.Frame(win, bg=BG_PANEL)
        row.pack(pady=14)
        AccentButton(row, "确定", confirm, kind="primary").pack(side="left", padx=6)
        AccentButton(row, "取消", win.destroy, kind="secondary").pack(side="left", padx=6)

    def delete_preset(self):
        name = self.preset_var.get()
        if len(self.config["presets"]) <= 1:
            messagebox.showwarning("提示", "至少需要保留一个预设", parent=self.root)
            return
        if name in self.config["presets"]:
            if not messagebox.askyesno("删除确认", f"确定删除预设 '{name}' 吗？",
                                        parent=self.root):
                return
            del self.config["presets"][name]
            next_name = next(iter(self.config["presets"].keys()))
            self.save_config()
            self.refresh_preset_combo()
            self.load_preset_to_form(next_name)
            self.append_log(f"[系统提示] 已删除预设: {name}\n", "system")

    def browse_exe(self):
        path = filedialog.askopenfilename(
            title="选择 Basalt 可执行文件或脚本",
            filetypes=[("可执行/脚本文件", "*.exe *.bat *.cmd *.ps1 *.py"),
                       ("所有文件", "*.*")])
        if path:
            self.exe_var.set(path)

    def browse_model(self):
        path = filedialog.askopenfilename(
            title="选择模型文件",
            filetypes=[("Basalt/模型文件", "*.basalt *.gguf *.bin *.safetensors"),
                       ("所有文件", "*.*")])
        if path:
            self.model_var.set(path)

    def browse_browser(self):
        path = filedialog.askopenfilename(
            title="选择浏览器可执行文件",
            filetypes=[("可执行文件", "*.exe"), ("所有文件", "*.*")])
        if path:
            self.browser_var.set(path)

    def _get_python_interpreter(self, script_path):
        if not script_path.lower().endswith(".py"):
            return None
        exe = sys.executable or ""
        if os.name == "nt" and exe:
            candidate = os.path.join(os.path.dirname(exe), "pythonw.exe")
            if os.path.isfile(candidate):
                return candidate
        return exe or "python"

    def _build_advanced_args(self):
        args = []
        for key, stored in self.advanced_data.items():
            if not isinstance(stored, dict) or not stored.get("enabled"):
                continue
            value = stored.get("value", True)
            if value is True:
                args.append(f"--{key}")
            else:
                args.extend([f"--{key}", str(value)])
        return args

    def build_command(self):
        data = self.collect_form_data()
        exe = data["exe_path"]
        if not exe:
            raise ValueError("请先选择 Basalt 程序或启动脚本路径")
        cmd = []
        low = exe.lower()
        if low.endswith(".py"):
            cmd.extend([self._get_python_interpreter(exe) or sys.executable, exe])
        elif os.name == "nt" and low.endswith((".bat", ".cmd")):
            cmd.extend(["cmd.exe", "/c", exe])
        else:
            cmd.append(exe)
        cmd.append("serve")
        base_args = []
        if data["model_path"]:
            base_args.append(("model", data["model_path"]))
        if data["host"]:
            base_args.append(("host", data["host"]))
        if data["port"]:
            base_args.append(("port", data["port"]))
        ctx_token = CTX_VALUE.get(data["ctx_size"], data["ctx_size"])
        if ctx_token:
            base_args.append(("max-context", ctx_token))
        kv = data["kv_cache"]
        if kv and kv != "默认(不传)":
            base_args.append(("kv", kv))
        if data["vram_reserve"]:
            base_args.append(("vram-reserve-mib", data["vram_reserve"]))
        if data["ram_reserve"]:
            base_args.append(("ram-reserve-mib", data["ram_reserve"]))
        if data["api_key"]:
            base_args.append(("api-key", data["api_key"]))
        if data["vision"]:
            base_args.append(("vision", data["vision"]))
        if data["max_running"]:
            base_args.append(("max-running", data["max_running"]))
        if data["reasoning_effort"]:
            base_args.append(("reasoning-effort", data["reasoning_effort"]))
        extra_tokens = data["extra_args"].split() if data["extra_args"] else []
        adv_tokens = self._build_advanced_args()
        cmd.extend(extra_tokens)
        for k, v in base_args:
            cmd.extend([f"--{k}", v])
        cmd.extend(adv_tokens)
        return cmd

    def preview_command(self):
        try:
            cmd = self.build_command()
            self.append_log("[命令预览] " + subprocess.list2cmdline(cmd) + "\n", "cmd")
        except ValueError as e:
            messagebox.showwarning("参数提示", str(e), parent=self.root)
            return
        data = self.collect_form_data()

        def worker():
            try:
                occupied = get_port_pid(data["port"])
                if occupied:
                    try:
                        self.root.after(0, self.append_log,
                                        f"[端口检测] 端口 {data['port']} 已被占用，PID: "
                                        f"{', '.join(map(str, occupied))}\n", "error")
                    except Exception:
                        pass
                if data["host"] in ("0.0.0.0", "::"):
                    for ip in get_local_ips():
                        try:
                            self.root.after(0, self.append_log,
                                            f"[局域网访问] http://{ip}:{data['port']}/v1/\n",
                                            "info")
                        except Exception:
                            pass
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _subprocess_extra_kwargs(self):
        kwargs = {}
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
            kwargs["startupinfo"] = si
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        return kwargs

    def _set_state(self, state):
        """state: 'stopped' | 'loaded' | 'unloaded'"""
        changed = (state != self._state)
        self._state = state
        if state == "loaded":
            self.start_btn.set_enabled(False)
            self.unload_btn.set_enabled(True)
            self.close_btn.set_enabled(True)
            self.status_dot.itemconfig(self._dot_id, fill=SUCCESS)
            self.status_label.config(text="运行中", fg=SUCCESS)
        elif state == "unloaded":
            self.start_btn.set_enabled(False)
            self.unload_btn.set_enabled(False)
            self.close_btn.set_enabled(True)
            self.status_dot.itemconfig(self._dot_id, fill=ACCENT)
            self.status_label.config(text="服务运行·模型已卸载", fg=ACCENT)
        else:
            self.start_btn.set_enabled(True)
            self.unload_btn.set_enabled(False)
            self.close_btn.set_enabled(False)
            self.status_dot.itemconfig(self._dot_id, fill=DANGER)
            self.status_label.config(text="已停止", fg=TEXT_SECONDARY)
        if changed:
            self._update_tray()

    def _wait_port_and_open(self, host, port, browser):
        deadline = time.monotonic() + 60
        target_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
        connected = False
        while time.monotonic() < deadline:
            proc = self.process
            if proc is None or proc.poll() is not None:
                return
            try:
                with socket.create_connection((target_host, int(port)), timeout=1):
                    connected = True
                    break
            except Exception:
                time.sleep(0.5)
        if not connected:
            try:
                self.root.after(0, self.append_log,
                                "[提示] 等待服务端口超时，未自动打开网页\n", "error")
            except Exception:
                pass
            return
        time.sleep(1.5)
        proc = self.process
        if proc is None or proc.poll() is not None:
            try:
                self.root.after(0, self.append_log,
                                "[提示] 端口曾就绪但进程已退出，未打开网页\n", "error")
            except Exception:
                pass
            return
        url = f"http://{target_host}:{port}/"
        try:
            self.root.after(0, self.append_log,
                            f"[系统提示] 服务就绪，打开网页: {url}\n", "system")
        except Exception:
            pass
        try:
            if browser and os.path.isfile(browser):
                subprocess.Popen([browser, url])
            else:
                webbrowser.open(url)
        except Exception as e:
            try:
                self.root.after(0, self.append_log,
                                f"[提示] 打开网页失败: {e}\n", "error")
            except Exception:
                pass

    def start_server(self):
        if self.process is not None and self.process.poll() is None:
            messagebox.showinfo("提示", "服务已经在运行中", parent=self.root)
            return
        try:
            cmd = self.build_command()
        except ValueError as e:
            messagebox.showwarning("参数提示", str(e), parent=self.root)
            return

        data = self.collect_form_data()
        occupied = get_port_pid(data["port"])
        if occupied:
            self.append_log(
                f"[启动检测] 端口 {data['port']} 已被占用，PID: "
                f"{', '.join(map(str, occupied))}\n", "error")
            exe_path = data["exe_path"]
            basalt_pids = [p for p in occupied if is_basalt_process(p, exe_path)]
            others = [p for p in occupied if p not in basalt_pids]
            if basalt_pids and not others:
                if messagebox.askyesno(
                        "端口被占用",
                        f"端口 {data['port']} 被 Basalt 残留进程占用：\n"
                        f"PID {', '.join(map(str, basalt_pids))}\n"
                        f"是否结束这些进程后继续启动？",
                        parent=self.root):
                    for p in basalt_pids:
                        try:
                            subprocess.run(
                                ["taskkill", "/PID", str(p), "/T", "/F"],
                                capture_output=True, **_no_window_kwargs())
                        except Exception:
                            pass
                    time.sleep(0.8)
                else:
                    return
            else:
                messagebox.showwarning(
                    "端口被占用",
                    f"端口 {data['port']} 被其他程序占用（PID "
                    f"{', '.join(map(str, others or occupied))}），请更换端口。",
                    parent=self.root)
                return

        self.save_current_preset()
        try:
            work_dir = os.path.dirname(os.path.abspath(self.exe_var.get().strip()))
        except Exception:
            work_dir = None
        if not (work_dir and os.path.isdir(work_dir)):
            work_dir = None
        self.append_log(f"[启动命令] {subprocess.list2cmdline(cmd)}\n", "cmd")
        if work_dir:
            self.append_log(f"[工作目录] {work_dir}\n", "info")
        if data["host"] in ("0.0.0.0", "::"):
            ips = get_local_ips()
            if ips:
                for ip in ips:
                    self.append_log(
                        f"[局域网访问] http://{ip}:{data['port']}/v1/\n", "cmd")
            else:
                self.append_log("[警告] 未检测到局域网 IP，可能未连接网络\n", "error")
            if not data["api_key"]:
                self.append_log(
                    "[安全警告] 局域网模式未设置 API Key，任何设备均可访问！\n",
                    "error")

        self.process = None
        self._exited_handled = False
        self._stop_requested = False
        token = object()
        self._proc_token = token
        try:
            self.process = subprocess.Popen(
                cmd, cwd=work_dir, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                **self._subprocess_extra_kwargs())
        except Exception as e:
            self._proc_token = None
            self.append_log(f"[启动失败] {e}\n", "error")
            messagebox.showerror("启动失败", str(e), parent=self.root)
            return

        self._set_state("loaded")
        self.reader_thread = threading.Thread(
            target=self.read_process_output,
            args=(self.process, token), daemon=True)
        self.reader_thread.start()
        if data["open_web"]:
            threading.Thread(
                target=self._wait_port_and_open,
                args=(data["host"], data["port"], data["browser_path"]),
                daemon=True).start()

    def read_process_output(self, proc, token):
        if proc and proc.stdout:
            try:
                for line in proc.stdout:
                    try:
                        self.root.after(0, self.append_log, line)
                    except Exception:
                        pass
                    hint = hint_for_line(line)
                    if hint:
                        try:
                            self.root.after(
                                0, self.append_log,
                                f"    ↳ 建议：{hint}\n", "error")
                        except Exception:
                            pass
            except Exception:
                pass
            try:
                ret_code = proc.wait()
            except Exception:
                ret_code = -1
            try:
                self.root.after(0, self.on_process_exited, ret_code, token)
            except Exception:
                pass

    def on_process_exited(self, ret_code, token):
        if token is not self._proc_token:
            return
        if self._exited_handled:
            return
        self._exited_handled = True
        self._proc_token = None
        tag = "success" if ret_code == 0 else "error"
        self.append_log(f"\n[进程结束] 退出码: {ret_code}\n", tag)
        if ret_code != 0:
            self.append_log(
                "    ↳ 提示：常见原因包括模型参数不匹配（vision/kv）、端口被占用、"
                "显存或内存不足。请对照上方报错调整设置。\n", "error")
        self.process = None
        self._set_state("stopped")

    def _unload_model(self, host, port, api_key=""):
        target_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
        urls = [f"http://{target_host}:{port}/v1/unload",
                f"http://{target_host}:{port}/api/unload"]
        headers = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        for url in urls:
            try:
                req = urllib.request.Request(url, method="POST", headers=headers)
                with urllib.request.urlopen(req, timeout=3) as resp:
                    if 200 <= resp.status < 300:
                        return True
            except Exception:
                continue
        return False

    def _kill_process_tree(self):
        proc = self.process
        if proc is None or proc.poll() is not None:
            return
        self.append_log("[系统提示] 正在关闭服务...\n", "system")
        self._stop_requested = True
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               capture_output=True, **self._subprocess_extra_kwargs())
            else:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception as e:
            self.append_log(f"[停止警告] {e}\n", "error")
        try:
            if proc.stdout:
                proc.stdout.close()
        except Exception:
            pass
        self.process = None
        self._proc_token = None
        self._exited_handled = True
        self._set_state("stopped")

    def unload_model(self):
        if self.process is None or self.process.poll() is not None:
            self.append_log("[系统提示] 服务未在运行，无需卸载。\n", "info")
            self._set_state("stopped")
            return
        data = self.collect_form_data()
        self.append_log("[系统提示] 正在卸载模型（服务保持运行）...\n", "system")
        if self._unload_model(data["host"], data["port"], data["api_key"]):
            self.append_log("[系统提示] 模型已卸载，服务仍在运行。\n", "success")
            self._stop_requested = True
            self._set_state("unloaded")
            return
        self.append_log("[提示] 卸载接口不可用，改为结束当前模型引擎进程。\n", "error")
        proc = self.process
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               capture_output=True, **self._subprocess_extra_kwargs())
            else:
                proc.terminate()
        except Exception as e:
            self.append_log(f"[停止警告] {e}\n", "error")
        try:
            if proc.stdout:
                proc.stdout.close()
        except Exception:
            pass
        self.process = None
        self._proc_token = None
        self._exited_handled = True
        self._stop_requested = True
        self._set_state("stopped")

    def close_server(self):
        if self.process is None or self.process.poll() is not None:
            self.append_log("[系统提示] 服务未在运行。\n", "info")
            self.process = None
            self._proc_token = None
            self._set_state("stopped")
            return
        self._kill_process_tree()

    def append_log(self, text, tag=None):
        self.log_text.config(state="normal")
        if tag:
            self.log_text.insert("end", text, tag)
        else:
            self.log_text.insert("end", text)
        now = time.monotonic()
        if now - self._last_scroll >= 0.05:
            self.log_text.see("end")
            self._last_scroll = now
        self.log_text.config(state="disabled")

    def clear_log(self):
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.config(state="disabled")

    def on_close(self):
        if self.process is not None and self.process.poll() is None:
            if not messagebox.askyesno(
                "退出确认",
                "Basalt 服务仍在运行。\n退出将自动停止服务，确定要退出吗？",
                parent=self.root):
                return
            self._kill_process_tree()
            kill_basalt_processes()
        try:
            if self._tray_icon is not None:
                self._tray_icon.stop()
        except Exception:
            pass
        self._tray_icon = None
        try:
            self._host.destroy()
        except Exception:
            try:
                self.root.destroy()
            except Exception:
                pass


if __name__ == "__main__":
    if os.name == "nt" and "--show-console" not in sys.argv:
        hide_own_console()
    host = tk.Tk()
    host.title("Basalt · RTX40 Launcher")
    host.geometry("1x1+0+0")
    host.configure(bg="#0a0a0a")
    try:
        host.attributes("-alpha", 0.0)
    except Exception:
        host.geometry("1x1+-32000+-32000")
    host.withdraw()
    app = BasaltLauncherGUI(host)
    host.protocol("WM_DELETE_WINDOW", app.on_close)
    host.mainloop()