"""
YouTube Downloader - dark themed Tkinter app built on yt-dlp.

Features
  * Download a single video, or a channel (all videos, or ones you pick)
  * Video list (opens in the main window) with thumbnails, titles, upload dates, views and lengths
  * Channel mode creates a folder named after the channel inside the directory you pick
  * Shows the download size as soon as you paste a link
  * Quality choice: Best (MP4), 1080p, 720p, or Audio only (MP3)
  * "Skip already downloaded" keeps a record so re-runs only fetch new uploads
  * Progress bar, live log and a Cancel button

Requirements
  pip install -U yt-dlp pillow
  ffmpeg on your PATH (needed for best quality merging and MP3 conversion)
"""

import io
import os
import re
import shutil
import sys
import threading
import queue
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

try:
    import yt_dlp
    from yt_dlp.utils import DownloadCancelled
except ImportError:  # handled at startup with a friendly message
    yt_dlp = None
    DownloadCancelled = Exception

try:
    from PIL import Image, ImageTk
except ImportError:  # the picker still works, just without thumbnails
    Image = ImageTk = None

# ---------- colours ----------
BG = "#121212"
PANEL = "#1b1b1b"
FIELD = "#262626"
BORDER = "#333333"
FG = "#e8e8e8"
MUTED = "#9a9a9a"
ACCENT = "#e53935"
ACCENT_HOVER = "#ff5a52"
SELECTED = "#2b1c1c"
SUCCESS = "#66bb6a"
ERROR = "#ef5350"

FORMATS = ["Best quality (MP4)", "1080p (MP4)", "720p (MP4)", "Audio only (MP3)"]
CHANNEL_URL = re.compile(r"youtube\.com/(@[^/?#]+|channel/[^/?#]+|c/[^/?#]+|user/[^/?#]+)", re.I)
THUMB_W, THUMB_H = 128, 72


# ---------- helpers ----------
def safe_name(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip(" .")
    return name or "Channel"


def channel_videos_url(url: str) -> str:
    """Point a channel URL at its Videos tab so yt-dlp lists uploads directly."""
    url = url.strip().split("?")[0].rstrip("/")
    m = CHANNEL_URL.search(url)
    if not m:
        return url
    return url[: m.end()] + "/videos"


def watch_url(entry: dict) -> str:
    return entry.get("url") or f"https://www.youtube.com/watch?v={entry.get('id')}"


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def human_views(n) -> str:
    if n is None:
        return ""
    for div, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= div:
            return f"{n / div:.1f}".rstrip("0").rstrip(".") + f"{suffix} views"
    return f"{n} view" + ("" if n == 1 else "s")


def human_duration(sec) -> str:
    if not sec:
        return ""
    sec = int(sec)
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def human_date(upload_date=None, timestamp=None) -> str:
    try:
        if upload_date:
            d = datetime.strptime(upload_date, "%Y%m%d")
        elif timestamp:
            d = datetime.fromtimestamp(timestamp, tz=timezone.utc)
        else:
            return ""
        return f"{d.day} {d:%b %Y}"
    except (ValueError, OSError, OverflowError):
        return ""


def human_ago(timestamp) -> str:
    """'3 weeks ago' style text from YouTube's rough timestamp (only as precise as YouTube's own label)."""
    if not timestamp:
        return ""
    days = (datetime.now(timezone.utc).timestamp() - timestamp) / 86400
    for size, unit in ((365, "year"), (30, "month"), (7, "week"), (1, "day")):
        if days >= size:
            n = int(days // size)
            return f"{n} {unit}{'s' if n != 1 else ''} ago"
    return "today"


def estimate_size(info: dict, audio_mp3: bool):
    """Best guess at the file size yt-dlp will produce for this video, in bytes."""
    if not info:
        return None
    duration = info.get("duration")
    if audio_mp3:
        return duration * 192_000 / 8 if duration else None  # 192 kbps MP3
    total = 0
    for f in info.get("requested_formats") or [info]:
        size = f.get("filesize") or f.get("filesize_approx")
        if not size and f.get("tbr") and duration:
            size = f["tbr"] * 1000 / 8 * duration
        total += size or 0
    return total or None


def probe_channel(url: str, logger=None):
    """Fast listing of a channel's videos. Returns (channel name, list of entries)."""
    opts = {"extract_flat": "in_playlist", "quiet": True, "no_warnings": True,
            "skip_download": True,
            # gives each video an approximate date ("3 weeks ago") without opening it
            "extractor_args": {"youtubetab": {"approximate_date": [""]}}}
    if logger:
        opts["logger"] = logger
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise RuntimeError("Couldn't read that channel. Check the URL.")
    name = info.get("channel") or info.get("uploader") or info.get("title") or "Channel"
    name = re.sub(r"\s*-\s*(Videos|Shorts|Live)$", "", name)
    entries = [e for e in (info.get("entries") or []) if e and e.get("id")]
    return name, entries


def read_archive(path: str) -> set:
    if not os.path.isfile(path):
        return set()
    with open(path, encoding="utf-8") as f:
        return {line.split()[-1] for line in f if line.strip()}


class SilentLogger:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


class QueueLogger:
    """Routes yt-dlp's messages into the GUI log."""

    def __init__(self, q):
        self.q = q

    def debug(self, msg):
        if msg.startswith("[debug]") or msg.startswith("[download]  "):
            return
        self.q.put(("log", msg, None))

    def info(self, msg):
        self.debug(msg)

    def warning(self, msg):
        self.q.put(("log", "Warning: " + msg, "warn"))

    def error(self, msg):
        self.q.put(("log", msg, "error"))


def dark_title_bar(window):
    if sys.platform != "win32":
        return
    try:
        import ctypes
        window.update()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        val = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new / old builds)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), 4)
    except Exception:
        pass


# ---------- joined tab buttons ----------
class Segmented(tk.Frame):
    """A row of joined tab buttons. The selected one is filled red."""

    def __init__(self, parent, variable, options, command=None):
        super().__init__(parent, bg=BORDER, padx=1, pady=1)
        self.var = variable
        self.command = command
        self.btns = {}
        for i, (value, label) in enumerate(options):
            b = tk.Label(self, text=label, bg=FIELD, fg=FG, padx=14, pady=5, cursor="hand2",
                         font=("Segoe UI", 10))
            b.pack(side="left", padx=(0 if i == 0 else 1, 0))
            b.bind("<Button-1>", lambda e, v=value: self._pick(v))
            b.bind("<Enter>", lambda e, v=value: self._hover(v, True))
            b.bind("<Leave>", lambda e, v=value: self._hover(v, False))
            self.btns[value] = b
        variable.trace_add("write", lambda *_: self._paint())
        self._paint()

    def _pick(self, value):
        if self.var.get() != value:
            self.var.set(value)
            if self.command:
                self.command()

    def _hover(self, value, on):
        if value != self.var.get():
            self.btns[value].configure(bg="#333333" if on else FIELD)

    def _paint(self):
        for value, b in self.btns.items():
            on = value == self.var.get()
            b.configure(bg=ACCENT if on else FIELD, fg="white" if on else FG,
                        font=("Segoe UI", 10, "bold" if on else "normal"))


# ---------- video list (opens under the Videos tabs) ----------
class VideoList(tk.Frame):
    """Every row is drawn straight onto one canvas, so fast scrolling stays clean (no tearing)."""
    LIST_HEIGHT = 270
    PAD = 8          # space between rows
    TEXT_X = 46 + THUMB_W + 14

    def __init__(self, parent, app):
        super().__init__(parent, bg=PANEL)
        self.app = app
        self.key = None
        self.token = 0                # bumps on every reload so old thumbnails are ignored
        self.entries = []
        self.downloaded = set()
        self.selected = set()
        self.images = {}
        self.thumb_q = queue.Queue()
        self.pool = ThreadPoolExecutor(max_workers=8) if Image is not None else None
        self.date_pool = ThreadPoolExecutor(max_workers=4) if yt_dlp is not None else None
        self.date_q = queue.Queue()
        self._local = threading.local()
        self.by_id = {}
        self._layout_job = None
        self._width = 0

        tools = tk.Frame(self, bg=PANEL)
        tools.pack(fill="x", pady=(0, 8))
        ttk.Label(tools, text="Search", style="Card.TLabel").pack(side="left", padx=(0, 8))
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self._layout(scroll_top=True))
        ttk.Entry(tools, textvariable=self.search, width=28).pack(side="left")
        self.count_var = tk.StringVar()
        ttk.Label(tools, textvariable=self.count_var, style="Muted.TLabel").pack(side="left", padx=12)
        ttk.Button(tools, text="Select none", style="Small.TButton",
                   command=lambda: self._set_all(False)).pack(side="right")
        ttk.Button(tools, text="Select all", style="Small.TButton",
                   command=lambda: self._set_all(True)).pack(side="right", padx=6)

        box = tk.Frame(self, bg=BORDER, padx=1, pady=1)
        box.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(box, bg=BG, highlightthickness=0, bd=0, height=self.LIST_HEIGHT,
                                yscrollincrement=24)
        sb = ttk.Scrollbar(box, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", self._resized)
        self.canvas.bind("<Enter>", lambda e: self._wheel(True))
        self.canvas.bind("<Leave>", lambda e: self._wheel(False))
        self.canvas.tag_bind("row", "<Button-1>", self._clicked)
        self.canvas.tag_bind("row", "<Enter>", lambda e: self.canvas.configure(cursor="hand2"))
        self.canvas.tag_bind("row", "<Leave>", lambda e: self.canvas.configure(cursor=""))

        if Image is None:
            ttk.Label(self, text="Install Pillow to see thumbnails:  pip install pillow",
                      style="Muted.TLabel").pack(anchor="w", pady=(6, 0))
        self.message = None
        self.show_message("Paste a channel link above to see its videos")
        self.after(60, self._poll_thumbs)

    # ----- filling the list -----
    def show_message(self, text):
        self.token += 1
        self.key = None
        self.entries = []
        self.message = text
        self.count_var.set("")
        self._layout(scroll_top=True)

    def load(self, key, entries, selected, downloaded):
        self.token += 1
        self.key = key
        self.entries = entries
        self.selected = set(selected)
        self.downloaded = downloaded
        self.by_id = {e["id"]: e for e in entries}
        self.message = None if entries else "No videos found on this channel"
        self._layout(scroll_top=True)
        if self.date_pool:
            for e in entries:
                if not self._exact_date(e):
                    self.date_pool.submit(self._fetch_date, e["id"], self.token)
        if self.pool:
            for e in entries:
                if e["id"] not in self.images:
                    self.pool.submit(self._fetch_thumb, e["id"], self.token)

    def _visible(self):
        term = self.search.get().strip().lower()
        return [e for e in self.entries if not term or term in (e.get("title") or "").lower()]

    def _resized(self, e):
        if e.width != self._width:
            self._width = e.width
            if self._layout_job:
                self.after_cancel(self._layout_job)
            self._layout_job = self.after(80, self._layout)

    def _layout(self, scroll_top=False):
        """Draw every visible row onto the canvas."""
        self._layout_job = None
        c = self.canvas
        c.delete("all")
        width = max(c.winfo_width(), 400)
        if self.message:
            c.create_text(width // 2, 60, text=self.message, fill=MUTED, font=("Segoe UI", 10))
            c.configure(scrollregion=(0, 0, width, 120))
            return
        wrap = max(width - self.TEXT_X - 16, 150)
        y = self.PAD
        for e in self._visible():
            vid = e["id"]
            on = vid in self.selected
            t = ("row", f"v:{vid}")
            bg = c.create_rectangle(self.PAD, y, width - self.PAD, y + 10, fill=SELECTED if on else PANEL,
                                    outline="", tags=t + (f"bg:{vid}",))
            title = c.create_text(self.TEXT_X, y + 8, anchor="nw", text=e.get("title") or vid, fill=FG,
                                  font=("Segoe UI", 10, "bold"), width=wrap, tags=t)
            ty = c.bbox(title)[3] + 4

            meta = c.create_text(self.TEXT_X, ty, anchor="nw", text=self._meta_text(e), fill=MUTED,
                                 font=("Segoe UI", 9), tags=t + (f"meta:{vid}",))
            ty = c.bbox(meta)[3] + 3
            if vid in self.downloaded:
                done = c.create_text(self.TEXT_X, ty, anchor="nw", text="Already downloaded", fill=SUCCESS,
                                     font=("Segoe UI", 9), tags=t)
                ty = c.bbox(done)[3] + 3

            h = max(THUMB_H + 16, ty - y + 6)
            c.coords(bg, self.PAD, y, width - self.PAD, y + h)
            mid = y + h // 2
            tx = 46
            c.create_rectangle(tx, mid - THUMB_H // 2, tx + THUMB_W, mid + THUMB_H // 2,
                               fill=FIELD, outline="", tags=t)
            if vid in self.images:
                c.create_image(tx, mid - THUMB_H // 2, anchor="nw", image=self.images[vid],
                               tags=t + (f"img:{vid}",))
            bx = 20
            c.create_rectangle(bx, mid - 7, bx + 14, mid + 7, fill=ACCENT if on else FIELD,
                               outline=ACCENT if on else "#555555", tags=t + (f"box:{vid}",))
            c.create_line(bx + 3, mid, bx + 6, mid + 4, bx + 11, mid - 4, fill="white", width=2,
                          state="normal" if on else "hidden", tags=t + (f"tick:{vid}",))
            y += h + self.PAD
        c.configure(scrollregion=(0, 0, width, y))
        if scroll_top:
            c.yview_moveto(0)
        self._update_count()

    def _exact_date(self, e):
        return self.app.details.get(e["id"], {}).get("upload_date") or e.get("upload_date")

    def _meta_text(self, e):
        # the date only appears once the exact upload date has been looked up
        date = human_date(self._exact_date(e))
        bits = [b for b in (date, human_views(e.get("view_count")), human_duration(e.get("duration"))) if b]
        return "  ·  ".join(bits)

    def _fetch_date(self, vid, token):
        """Look up one video's exact upload date (runs on a background thread)."""
        if token != self.token:
            return
        try:
            ydl = getattr(self._local, "ydl", None)
            if ydl is None:
                ydl = self._local.ydl = yt_dlp.YoutubeDL(
                    {"quiet": True, "no_warnings": True, "logger": SilentLogger(), "skip_download": True})
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False, process=False)
            if info and info.get("upload_date"):
                self.date_q.put((vid, info["upload_date"]))
        except Exception:
            pass

    def shutdown(self):
        self.token += 1
        for pool in (self.pool, self.date_pool):
            if pool:
                pool.shutdown(wait=False, cancel_futures=True)

    # ----- selecting -----
    def _clicked(self, _event):
        for tag in self.canvas.gettags("current"):
            if tag.startswith("v:"):
                vid = tag[2:]
                self._set(vid, vid not in self.selected)
                self._changed()
                return

    def _set(self, vid, on):
        (self.selected.add if on else self.selected.discard)(vid)
        c = self.canvas
        c.itemconfigure(f"bg:{vid}", fill=SELECTED if on else PANEL)
        c.itemconfigure(f"box:{vid}", fill=ACCENT if on else FIELD, outline=ACCENT if on else "#555555")
        c.itemconfigure(f"tick:{vid}", state="normal" if on else "hidden")

    def _set_all(self, on):
        for e in self._visible():
            self._set(e["id"], on)
        self._changed()

    def _changed(self):
        self._update_count()
        if self.key:
            self.app.set_selection(self.selected, self.key)

    def _update_count(self):
        if not self.key:
            return
        shown = f"  ·  showing {len(self._visible())}" if self.search.get().strip() else ""
        self.count_var.set(f"{len(self.selected)} of {len(self.entries)} selected{shown}")

    # ----- thumbnails: downloaded in the background, turned into images on the main thread -----
    def _fetch_thumb(self, vid, token):
        if token != self.token:
            return
        try:
            url = f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                self.thumb_q.put((vid, r.read()))
        except Exception:
            pass

    def _poll_thumbs(self):
        c = self.canvas
        try:
            while True:
                vid, date = self.date_q.get_nowait()
                self.app.details.setdefault(vid, {})["upload_date"] = date
                if vid in self.by_id:
                    c.itemconfigure(f"meta:{vid}", text=self._meta_text(self.by_id[vid]))
        except queue.Empty:
            pass
        try:
            for _ in range(30):
                vid, data = self.thumb_q.get_nowait()
                try:
                    img = Image.open(io.BytesIO(data)).convert("RGB").resize((THUMB_W, THUMB_H))
                    self.images[vid] = ImageTk.PhotoImage(img)
                except Exception:
                    continue
                # put the thumbnail onto its row, if that row is currently drawn
                box = c.find_withtag(f"bg:{vid}")
                if box and not c.find_withtag(f"img:{vid}"):
                    x1, y1, x2, y2 = c.coords(box[0])
                    mid = (y1 + y2) // 2
                    c.create_image(46, mid - THUMB_H // 2, anchor="nw", image=self.images[vid],
                                   tags=("row", f"v:{vid}", f"img:{vid}"))
        except queue.Empty:
            pass
        self.after(60, self._poll_thumbs)

    def _wheel(self, on):
        if on:
            self.bind_all("<MouseWheel>", self._on_wheel)
            self.bind_all("<Button-4>", lambda e: self.canvas.yview_scroll(-2, "units"))
            self.bind_all("<Button-5>", lambda e: self.canvas.yview_scroll(2, "units"))
        else:
            for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.unbind_all(ev)

    def _on_wheel(self, e):
        if sys.platform == "darwin":
            step = -e.delta
        else:
            step = -e.delta // 120 * 2
        self.canvas.yview_scroll(int(step) or (-1 if e.delta > 0 else 1), "units")

# ---------- main window ----------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("YouTube Downloader")
        self.geometry("780x640")
        self.minsize(680, 560)
        self.configure(bg=BG)

        self.q = queue.Queue()
        self.cancel_flag = threading.Event()
        self.worker = None
        self.last_finished = None
        self.cur_prefix = ""
        self.size_gen = 0          # bumps each time inputs change, so stale size checks stop
        self._size_job = None
        self.channels = {}         # channel URL -> (name, entries), so it's only listed once
        self.details = {}          # video id -> {"upload_date": ...} from full lookups
        self.sizes = {}            # (video id, quality) -> bytes
        self.selected_ids = set()
        self.selected_for = None   # channel URL the selection belongs to
        self.has_ffmpeg = shutil.which("ffmpeg") is not None

        self._style()
        self._build()
        dark_title_bar(self)
        self.after(100, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._quit)

        if yt_dlp is None:
            messagebox.showerror("yt-dlp missing",
                                 "yt-dlp isn't installed.\n\nRun:  pip install -U yt-dlp")
        if not self.has_ffmpeg:
            self._log("ffmpeg not found: downloads will use the best single-file format "
                      "(often 720p) and MP3 conversion is unavailable. Install ffmpeg for full quality.",
                      "warn")

    def _quit(self):
        self.cancel_flag.set()
        self.video_list.shutdown()
        self.destroy()

    # ---------- look ----------
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, fieldbackground=FIELD,
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                    troughcolor=FIELD, focuscolor=ACCENT, font=("Segoe UI", 10))
        s.configure("TFrame", background=BG)
        s.configure("Card.TFrame", background=PANEL)
        s.configure("TLabel", background=BG, foreground=FG)
        s.configure("Card.TLabel", background=PANEL, foreground=FG)
        s.configure("Muted.TLabel", background=PANEL, foreground=MUTED)
        s.configure("Title.TLabel", background=BG, foreground=FG, font=("Segoe UI", 16, "bold"))
        s.configure("Sub.TLabel", background=BG, foreground=MUTED)

        s.configure("TEntry", fieldbackground=FIELD, foreground=FG, insertcolor=FG, padding=6)
        s.map("TEntry", bordercolor=[("focus", ACCENT)])

        s.configure("TButton", background=FIELD, foreground=FG, padding=(12, 6), borderwidth=1)
        s.map("TButton", background=[("disabled", PANEL), ("active", "#333333")],
              foreground=[("disabled", "#555555")])
        s.configure("Accent.TButton", background=ACCENT, foreground="white",
                    font=("Segoe UI", 10, "bold"), borderwidth=0)
        s.map("Accent.TButton", background=[("disabled", "#5a2a2a"), ("active", ACCENT_HOVER)],
              foreground=[("disabled", "#aaaaaa")])
        s.configure("Small.TButton", padding=(8, 3))

        for name, bg in (("TRadiobutton", PANEL), ("TCheckbutton", PANEL),
                         ("Row.TCheckbutton", PANEL), ("RowSel.TCheckbutton", SELECTED)):
            s.configure(name, background=bg, foreground=FG, indicatorcolor=FIELD,
                        indicatorbackground=FIELD, indicatorforeground="white",
                        upperbordercolor=BORDER, lowerbordercolor=BORDER)
            s.map(name, background=[("active", bg)],
                  indicatorcolor=[("selected", ACCENT), ("pressed", ACCENT)],
                  indicatorbackground=[("selected", ACCENT), ("pressed", ACCENT)])

        s.configure("TCombobox", fieldbackground=FIELD, background=FIELD, foreground=FG,
                    arrowcolor=FG, padding=5)
        s.map("TCombobox", fieldbackground=[("readonly", FIELD)],
              foreground=[("readonly", FG)], selectbackground=[("readonly", FIELD)],
              selectforeground=[("readonly", FG)])
        self.option_add("*TCombobox*Listbox.background", FIELD)
        self.option_add("*TCombobox*Listbox.foreground", FG)
        self.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.option_add("*TCombobox*Listbox.selectForeground", "white")

        s.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=FIELD,
                    bordercolor=BORDER, thickness=10)
        s.configure("Vertical.TScrollbar", background=FIELD, troughcolor=PANEL, arrowcolor=MUTED,
                    bordercolor=PANEL, lightcolor=FIELD, darkcolor=FIELD, gripcount=0, arrowsize=12)
        s.map("Vertical.TScrollbar", background=[("active", "#3a3a3a")])

    # ---------- layout ----------
    def _build(self):
        root = ttk.Frame(self, padding=18)
        root.pack(fill="both", expand=True)

        ttk.Label(root, text="YouTube Downloader", style="Title.TLabel").pack(anchor="w")
        ttk.Label(root, text="Download a video or a whole channel", style="Sub.TLabel").pack(anchor="w", pady=(0, 12))

        card = ttk.Frame(root, style="Card.TFrame", padding=14)
        card.pack(fill="x")
        card.columnconfigure(1, weight=1)
        card.columnconfigure(0, minsize=100)  # keeps the tabs from shifting when labels change

        # mode
        ttk.Label(card, text="Mode", style="Card.TLabel").grid(row=0, column=0, sticky="w", pady=6, padx=(0, 12))
        self.mode = tk.StringVar(value="single")
        Segmented(card, self.mode, [("single", "Single video"), ("channel", "Entire channel")],
                  command=self._mode_changed).grid(row=0, column=1, columnspan=2, sticky="w", pady=6)

        # url
        self.url_label = ttk.Label(card, text="Video URL", style="Card.TLabel")
        self.url_label.grid(row=1, column=0, sticky="w", pady=6)
        self.url = tk.StringVar()
        ttk.Entry(card, textvariable=self.url).grid(row=1, column=1, columnspan=2, sticky="ew", pady=6)

        # folder
        ttk.Label(card, text="Save to", style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=6)
        self.folder = tk.StringVar(value=os.path.join(os.path.expanduser("~"), "Downloads"))
        ttk.Entry(card, textvariable=self.folder).grid(row=2, column=1, sticky="ew", pady=6)
        ttk.Button(card, text="Browse…", command=self._browse).grid(row=2, column=2, padx=(8, 0))

        # quality
        ttk.Label(card, text="Quality", style="Card.TLabel").grid(row=3, column=0, sticky="w", pady=6)
        self.fmt = tk.StringVar(value=FORMATS[0])
        Segmented(card, self.fmt, list(zip(FORMATS, ["Best (MP4)", "1080p", "720p", "Audio (MP3)"]))
                  ).grid(row=3, column=1, columnspan=2, sticky="w", pady=6)

        # channel: all videos, or choose from a list that opens underneath
        self.videos_label = ttk.Label(card, text="Videos", style="Card.TLabel")
        self.pick = tk.StringVar(value="all")
        self.videos_tabs = Segmented(card, self.pick, [("all", "All videos"), ("choose", "Choose videos")],
                                     command=self._pick_changed)
        self.video_list = VideoList(card, self)
        self._list_shown = False
        self._grown = 0
        self._list_job = None

        self.skip_existing = tk.BooleanVar(value=True)
        self.skip_check = ttk.Checkbutton(card, text="Skip videos already downloaded",
                                          variable=self.skip_existing)
        self.hint = ttk.Label(card, style="Muted.TLabel",
                              text="A folder named after the channel is created inside 'Save to'.")

        # size (filled in automatically once a link is pasted)
        ttk.Label(card, text="Size", style="Card.TLabel").grid(row=8, column=0, sticky="w", pady=(10, 0))
        self.size_var = tk.StringVar(value="Paste a link to see the download size")
        ttk.Label(card, textvariable=self.size_var, style="Muted.TLabel").grid(
            row=8, column=1, columnspan=2, sticky="w", pady=(10, 0))

        self._mode_changed()

        for var in (self.url, self.fmt, self.skip_existing, self.folder):
            var.trace_add("write", lambda *_: self._schedule_size())
        self.url.trace_add("write", lambda *_: self._schedule_list())
        self.folder.trace_add("write", lambda *_: self._schedule_list(force=True))

        # buttons
        btns = ttk.Frame(root)
        btns.pack(fill="x", pady=(14, 8))
        self.dl_btn = ttk.Button(btns, text="Download", style="Accent.TButton", command=self._start)
        self.dl_btn.pack(side="left")
        self.cancel_btn = ttk.Button(btns, text="Cancel", command=self._cancel, state="disabled")
        self.cancel_btn.pack(side="left", padx=8)
        ttk.Button(btns, text="Open folder", command=self._open_folder).pack(side="right")

        # progress
        self.status = tk.StringVar(value="Ready")
        ttk.Label(root, textvariable=self.status).pack(anchor="w")
        self.bar = ttk.Progressbar(root, maximum=100)
        self.bar.pack(fill="x", pady=(4, 10))

        # log
        log_frame = ttk.Frame(root, style="Card.TFrame")
        log_frame.pack(fill="both", expand=True)
        self.log = tk.Text(log_frame, bg=PANEL, fg=FG, insertbackground=FG, relief="flat",
                           wrap="word", font=("Consolas", 9), padx=10, pady=8, height=6,
                           highlightthickness=0, state="disabled")
        sb = ttk.Scrollbar(log_frame, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.tag_configure("ok", foreground=SUCCESS)
        self.log.tag_configure("error", foreground=ERROR)
        self.log.tag_configure("warn", foreground="#ffb74d")

        self.last_folder = None

    def _mode_changed(self):
        if self.mode.get() == "channel":
            self.url_label.configure(text="Channel URL")
            self.videos_label.grid(row=4, column=0, sticky="w", pady=6)
            self.videos_tabs.grid(row=4, column=1, columnspan=2, sticky="w", pady=6)
            self.skip_check.grid(row=6, column=1, columnspan=2, sticky="w", pady=(6, 0))
            self.hint.grid(row=7, column=1, columnspan=2, sticky="w", pady=(2, 0))
        else:
            self.url_label.configure(text="Video URL")
            for w in (self.videos_label, self.videos_tabs, self.skip_check, self.hint):
                w.grid_remove()
        self._pick_changed()

    def _pick_changed(self):
        self._show_list(self._choosing())
        if self._choosing():
            self._refresh_list()
        self._schedule_size()

    # ---------- choosing videos ----------
    def _channel_key(self):
        return channel_videos_url(self.url.get())

    def _choosing(self):
        return self.mode.get() == "channel" and self.pick.get() == "choose"

    def _has_selection(self):
        return self.selected_for == self._channel_key() and bool(self.selected_ids)

    def _show_list(self, show):
        """Slide the video list open under the Videos tabs, growing the window to fit."""
        if show == self._list_shown:
            return
        self._list_shown = show
        self.update_idletasks()
        w, h = self.winfo_width(), self.winfo_height()
        if show:
            self.video_list.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(4, 4))
            self.update_idletasks()
            want = self.video_list.winfo_reqheight() + 8
            room = self.winfo_screenheight() - 80 - h
            self._grown = max(0, min(want, room))
            if self._grown:
                self.geometry(f"{w}x{h + self._grown}")
        else:
            self.video_list.grid_remove()
            if self._grown:
                self.geometry(f"{w}x{max(h - self._grown, 400)}")
            self._grown = 0

    def _schedule_list(self, force=False):
        if self._list_job:
            self.after_cancel(self._list_job)
            self._list_job = None
        if self._choosing():
            self._list_job = self.after(700, lambda: self._refresh_list(force))

    def _refresh_list(self, force=False):
        self._list_job = None
        if yt_dlp is None or not self._choosing():
            return
        url = self.url.get().strip()
        if not CHANNEL_URL.search(url):
            self.video_list.show_message("Paste a channel link above to see its videos")
            return
        key = channel_videos_url(url)
        if self.video_list.key == key and not force:
            return
        if key in self.channels:
            self._fill_list(key)
            return
        self.video_list.show_message("Loading channel videos…")

        def work():
            try:
                self.channels[key] = probe_channel(key)
                self.q.put(("picker", key, None))
            except Exception as e:
                self.q.put(("picker", key, str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _fill_list(self, key):
        name, entries = self.channels[key]
        selected = self.selected_ids if self.selected_for == key else set()
        archive = os.path.join(self.folder.get().strip(), safe_name(name), "downloaded.txt")
        self.video_list.load(key, entries, selected, read_archive(archive))

    def set_selection(self, ids, key):
        self.selected_ids = set(ids)
        self.selected_for = key
        self._schedule_size()

    def _browse(self):
        d = filedialog.askdirectory(initialdir=self.folder.get() or os.path.expanduser("~"))
        if d:
            self.folder.set(d)

    def _open_folder(self):
        path = self.last_folder or self.folder.get()
        if not os.path.isdir(path):
            return
        if sys.platform == "win32":
            os.startfile(path)
        elif sys.platform == "darwin":
            os.system(f'open "{path}"')
        else:
            os.system(f'xdg-open "{path}"')

    def _log(self, msg, tag=None):
        self.log.configure(state="normal")
        self.log.insert("end", msg + "\n", tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    # ---------- size check ----------
    def _schedule_size(self):
        """Wait until typing/pasting settles, then check the size in the background."""
        if not hasattr(self, "size_var"):
            return
        self.size_gen += 1  # stops any check that's already running
        if self._size_job:
            self.after_cancel(self._size_job)
            self._size_job = None
        url = self.url.get().strip()
        if not url:
            self.size_var.set("Paste a link to see the download size")
            return
        if yt_dlp is None or not re.search(r"(youtube\.com|youtu\.be)/", url, re.I):
            self.size_var.set("—")
            return
        if self._choosing() and not self._has_selection():
            self.size_var.set("Choose videos to see the size")
            return
        self.size_var.set("Checking size…")
        self._size_job = self.after(700, self._start_size_check)

    def _start_size_check(self):
        self._size_job = None
        chosen = set(self.selected_ids) if self._choosing() else None
        args = (self.size_gen, self.url.get().strip(), self.mode.get(), self.fmt.get(),
                self.skip_existing.get(), self.folder.get().strip(), chosen)
        threading.Thread(target=self._size_worker, args=args, daemon=True).start()

    def _size_worker(self, gen, url, mode, choice, skip_existing, folder, chosen):
        def post(text):
            self.q.put(("size", text, gen))

        def stale():
            return gen != self.size_gen

        audio = choice.startswith("Audio")
        opts = {"logger": SilentLogger(), "quiet": True, "no_warnings": True,
                "skip_download": True, "ignoreerrors": True,
                "format": self._format_opts(choice)["format"]}
        try:
            if mode != "channel":
                opts["noplaylist"] = True
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                if stale():
                    return
                size = estimate_size(info, audio)
                if not info:
                    post("Couldn't read that video. Check the link.")
                elif size:
                    post(f"≈ {human_size(size)}  ({info.get('title', 'video')})")
                else:
                    post("Size not available for this video")
                return

            # channel: list videos quickly, then check each one and add them up
            key = channel_videos_url(url)
            if key not in self.channels:
                self.channels[key] = probe_channel(key)
            name, entries = self.channels[key]
            if stale():
                return
            if chosen is not None:
                entries = [e for e in entries if e["id"] in chosen]
            skipped = 0
            if skip_existing:
                done_ids = read_archive(os.path.join(folder, safe_name(name), "downloaded.txt"))
                before = len(entries)
                entries = [e for e in entries if e["id"] not in done_ids]
                skipped = before - len(entries)
            skip_note = f", {skipped} already downloaded" if skipped else ""
            n = len(entries)
            word = "chosen video" if chosen is not None else "video"
            if n == 0:
                post(f"Nothing new to download{skip_note}")
                return

            total_duration = sum(e.get("duration") or 0 for e in entries)
            known = known_duration = 0
            post(f"Checking {n} {word}s…{skip_note}")
            with yt_dlp.YoutubeDL(opts) as ydl:
                for i, e in enumerate(entries, 1):
                    if stale():
                        return
                    size = self.sizes.get((e["id"], choice))
                    duration = e.get("duration")
                    if size is None:
                        info = ydl.extract_info(watch_url(e), download=False)
                        size = estimate_size(info, audio)
                        if info:
                            if info.get("upload_date"):
                                self.details.setdefault(e["id"], {})["upload_date"] = info["upload_date"]
                            duration = info.get("duration") or duration
                        if size:
                            self.sizes[(e["id"], choice)] = size
                    if size:
                        known += size
                        known_duration += duration or 0
                    if stale():
                        return
                    plural = f"{n} {word}" + ("s" if n != 1 else "")
                    if i == n:
                        post(f"≈ {human_size(known)} for {plural}{skip_note}")
                    elif known_duration and total_duration:
                        guess = known / known_duration * total_duration
                        post(f"≈ {human_size(guess)} for {plural} (estimate, checked {i} of {n}…){skip_note}")
                    else:
                        post(f"{human_size(known)} so far (checked {i} of {n}…){skip_note}")
        except Exception as ex:
            if not stale():
                post(f"Couldn't check size: {ex}")

    # ---------- download ----------
    def _start(self):
        if yt_dlp is None:
            messagebox.showerror("yt-dlp missing", "Run:  pip install -U yt-dlp")
            return
        url, folder = self.url.get().strip(), self.folder.get().strip()
        if not url:
            messagebox.showwarning("Missing URL", "Paste a YouTube URL first.")
            return
        if not os.path.isdir(folder):
            messagebox.showwarning("Folder not found", "Choose a folder that exists.")
            return
        if self.fmt.get().startswith("Audio") and not self.has_ffmpeg:
            messagebox.showwarning("ffmpeg needed", "MP3 conversion needs ffmpeg installed on your PATH.")
            return
        chosen = None
        if self._choosing():
            if not self._has_selection():
                messagebox.showinfo("No videos chosen", "Tick the videos you want in the list under Videos.")
                return
            chosen = set(self.selected_ids)

        self.cancel_flag.clear()
        self.last_finished = None
        self.bar["value"] = 0
        self.dl_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        args = (url, folder, self.mode.get(), self.fmt.get(), self.skip_existing.get(), chosen)
        self.worker = threading.Thread(target=self._run, args=args, daemon=True)
        self.worker.start()

    def _cancel(self):
        self.cancel_flag.set()
        self.status.set("Cancelling…")
        self.cancel_btn.configure(state="disabled")

    def _format_opts(self, choice):
        ff = self.has_ffmpeg
        if choice.startswith("Audio"):
            return {"format": "bestaudio/best",
                    "postprocessors": [{"key": "FFmpegExtractAudio",
                                        "preferredcodec": "mp3", "preferredquality": "192"}]}
        if choice.startswith("1080"):
            fmt = "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]" if ff \
                else "b[height<=1080][ext=mp4]/b[height<=1080]"
        elif choice.startswith("720"):
            fmt = "bv*[height<=720][ext=mp4]+ba[ext=m4a]/bv*[height<=720]+ba/b[height<=720]" if ff \
                else "b[height<=720][ext=mp4]/b[height<=720]"
        else:
            fmt = "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b" if ff else "b[ext=mp4]/b"
        opts = {"format": fmt}
        if ff:
            opts["merge_output_format"] = "mp4"
        return opts

    def _hook(self, d):
        if self.cancel_flag.is_set():
            raise DownloadCancelled("Cancelled by user")
        info = d.get("info_dict", {})
        title = info.get("title", "")
        idx, total = info.get("playlist_index"), info.get("n_entries")
        prefix = f"Video {idx} of {total}: " if idx and total else self.cur_prefix

        if d["status"] == "downloading":
            done = d.get("downloaded_bytes") or 0
            size = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            pct = done / size * 100 if size else 0
            speed = d.get("speed")
            eta = d.get("eta")
            extra = ""
            if speed:
                extra += f"  •  {speed / 1_048_576:.1f} MB/s"
            if eta is not None:
                extra += f"  •  {int(eta) // 60}:{int(eta) % 60:02d} left"
            self.q.put(("progress", pct, f"{prefix}{title}  ({pct:.0f}%){extra}"))
        elif d["status"] == "finished":
            vid = info.get("id")
            if vid != self.last_finished:
                self.last_finished = vid
                self.q.put(("log", f"✓ {title}", "ok"))

    def _cancel_filter(self, info, *, incomplete=False):
        # Called before each video; stops the rest of a channel once Cancel is pressed.
        if self.cancel_flag.is_set():
            raise DownloadCancelled("Cancelled by user")
        return None

    def _run(self, url, folder, mode, choice, skip_existing, chosen):
        logger = QueueLogger(self.q)
        self.cur_prefix = ""
        try:
            opts = {
                "logger": logger,
                "noprogress": True,
                "progress_hooks": [self._hook],
                "match_filter": self._cancel_filter,
                "ignoreerrors": True,
                "windowsfilenames": True,
                **self._format_opts(choice),
            }
            urls = [url]

            if mode == "channel":
                url = channel_videos_url(url)
                urls = [url]
                self.q.put(("status", "Reading channel…", None))
                if url not in self.channels:
                    self.channels[url] = probe_channel(url, logger)
                name, entries = self.channels[url]

                target = os.path.join(folder, safe_name(name))
                created = not os.path.isdir(target)
                os.makedirs(target, exist_ok=True)
                self.last_folder = target
                self.q.put(("log", f"{'Created' if created else 'Using'} folder: {target}", "ok"))

                if chosen is not None:
                    picked = [e for e in entries if e["id"] in chosen]
                    urls = [watch_url(e) for e in picked]
                    self.q.put(("log", f"Downloading {len(urls)} chosen videos from {name}", None))
                else:
                    self.q.put(("log", f"Found {len(entries)} videos on {name}", None))

                opts["outtmpl"] = os.path.join(target, "%(upload_date>%Y-%m-%d)s - %(title)s [%(id)s].%(ext)s")
                if skip_existing:
                    opts["download_archive"] = os.path.join(target, "downloaded.txt")
            else:
                self.last_folder = folder
                opts["outtmpl"] = os.path.join(folder, "%(title)s [%(id)s].%(ext)s")
                opts["noplaylist"] = True

            self.q.put(("status", "Starting…", None))
            with yt_dlp.YoutubeDL(opts) as ydl:
                if chosen is not None:
                    for i, u in enumerate(urls, 1):
                        if self.cancel_flag.is_set():
                            raise DownloadCancelled("Cancelled by user")
                        self.cur_prefix = f"Video {i} of {len(urls)}: "
                        ydl.download([u])
                else:
                    ydl.download(urls)

            self.q.put(("done", "Finished", "ok"))
        except DownloadCancelled:
            self.q.put(("done", "Cancelled", "warn"))
        except Exception as e:
            self.q.put(("done", f"Error: {e}", "error"))

    def _poll(self):
        try:
            while True:
                kind, a, b = self.q.get_nowait()
                if kind == "size":
                    if b == self.size_gen:  # ignore results for a link that's since changed
                        self.size_var.set(a)
                elif kind == "picker":
                    if a == self._channel_key() and self._choosing():
                        if b:
                            self.video_list.show_message(f"Couldn't load channel: {b}")
                        else:
                            self._fill_list(a)
                elif kind == "log":
                    self._log(a, b)
                elif kind == "progress":
                    self.bar["value"] = a
                    self.status.set(b)
                elif kind == "status":
                    self.status.set(a)
                elif kind == "done":
                    self.status.set(a)
                    self._log(a, b)
                    if b == "ok":
                        self.bar["value"] = 100
                    self.dl_btn.configure(state="normal")
                    self.cancel_btn.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(100, self._poll)


if __name__ == "__main__":
    App().mainloop()
