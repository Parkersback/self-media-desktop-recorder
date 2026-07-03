from __future__ import annotations

import ctypes
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
import winsound
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from tkinter import BooleanVar, DISABLED, END, IntVar, NORMAL, StringVar
from tkinter import filedialog, messagebox
import tkinter as tk
from tkinter import ttk

try:
    from PIL import Image, ImageDraw, ImageGrab, ImageTk

    PREVIEW_AVAILABLE = True
except Exception as preview_error:  # noqa: BLE001 - optional preview dependency.
    Image = None
    ImageDraw = None
    ImageGrab = None
    ImageTk = None
    PREVIEW_AVAILABLE = False
    PREVIEW_ERROR = str(preview_error)
else:
    PREVIEW_ERROR = ""

try:
    import numpy as np
    import sounddevice as sd

    AUDIO_MONITOR_AVAILABLE = True
except Exception as audio_error:  # noqa: BLE001 - optional audio meter dependency.
    np = None
    sd = None
    AUDIO_MONITOR_AVAILABLE = False
    AUDIO_MONITOR_ERROR = str(audio_error)
else:
    AUDIO_MONITOR_ERROR = ""


def get_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = get_app_dir()
DEFAULT_OUTPUT_ROOT = Path.home() / "Videos" / "自媒体录屏工具"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

PALETTE = {
    "bg": "#eef2ef",
    "panel": "#ffffff",
    "panel_alt": "#f7faf8",
    "ink": "#111c1a",
    "muted": "#69746f",
    "line": "#d8e0dc",
    "accent": "#0f8f7a",
    "accent_dark": "#0b6e61",
    "accent_soft": "#dff4ef",
    "accent_line": "#9fded2",
    "red": "#e43d4d",
    "red_soft": "#ffd7dc",
    "green": "#2dbd7f",
    "amber": "#f4a62a",
    "track": "#e4ebe7",
    "preview": "#0c1211",
    "preview_edge": "#1d2b28",
    "shadow": "#dfe7e2",
    "icon_bg": "#edf8f5",
}


def resource_path(name: str) -> Path:
    bases = [
        Path(getattr(sys, "_MEIPASS", APP_DIR)),
        APP_DIR,
        Path(sys.executable).resolve().parent,
    ]
    for base in bases:
        candidate = base / name
        if candidate.exists():
            return candidate
        exe_candidate = base / f"{name}.exe"
        if exe_candidate.exists():
            return exe_candidate
    return Path(shutil.which(name) or name)


FFMPEG = str(resource_path("ffmpeg"))
FFPROBE = str(resource_path("ffprobe"))


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    @property
    def display_name(self) -> str:
        suffix = f"{self.width}x{self.height}" if self.width and self.height else "size unknown"
        return f"{self.title} [{suffix}]"


@dataclass
class CaptureRegion:
    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    @property
    def display_name(self) -> str:
        return f"{self.left},{self.top}  {self.width}x{self.height}"


@dataclass
class MeterDevice:
    index: int
    name: str
    channels: int
    is_system: bool = False


@dataclass
class CaptureProcess:
    role: str
    label: str
    output_path: Path
    log_path: Path
    command: list[str]
    process: subprocess.Popen | None = None
    log_handle: object | None = None
    started_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    stopped_at: str | None = None
    return_code: int | None = None
    error: str | None = None

    def to_asset(self, session_dir: Path) -> dict:
        size_bytes = self.output_path.stat().st_size if self.output_path.exists() else 0
        return {
            "role": self.role,
            "label": self.label,
            "path": self.output_path.relative_to(session_dir).as_posix(),
            "log": self.log_path.relative_to(session_dir).as_posix(),
            "size_bytes": size_bytes,
            "duration_seconds": probe_duration(self.output_path),
            "started_at": self.started_at,
            "stopped_at": self.stopped_at,
            "return_code": self.return_code,
            "error": self.error,
        }


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def safe_slug(value: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff.-]+", "-", value.strip(), flags=re.UNICODE)
    cleaned = cleaned.strip(".-_")
    return cleaned or "recording"


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def ffmpeg_available() -> bool:
    try:
        subprocess.run(
            [FFMPEG, "-hide_banner", "-version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            creationflags=CREATE_NO_WINDOW,
        )
        return True
    except OSError:
        return False


def play_cue(kind: str) -> None:
    alias = "SystemAsterisk" if kind == "start" else "SystemExclamation"
    try:
        winsound.PlaySound(alias, winsound.SND_ALIAS | winsound.SND_ASYNC)
    except RuntimeError:
        try:
            winsound.MessageBeep(winsound.MB_OK)
        except RuntimeError:
            pass


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    index = 2
    while True:
        candidate = parent / f"{stem}-{index}{suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def probe_duration(path: Path) -> float | None:
    if not path.exists() or path.stat().st_size == 0:
        return None
    try:
        result = subprocess.run(
            [
                FFPROBE,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=CREATE_NO_WINDOW,
        )
        if result.returncode != 0:
            return None
        return round(float(result.stdout.strip()), 3)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def probe_video_size(path: Path) -> tuple[int, int] | None:
    if not path.exists() or path.stat().st_size == 0:
        return None
    try:
        result = subprocess.run(
            [
                FFPROBE,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=s=x:p=0",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=CREATE_NO_WINDOW,
        )
        if result.returncode != 0:
            return None
        width_text, height_text = result.stdout.strip().split("x", 1)
        width = int(width_text)
        height = int(height_text)
        if width <= 0 or height <= 0:
            return None
        return width, height
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def list_directshow_devices() -> tuple[list[str], list[str], str]:
    try:
        result = subprocess.run(
            [FFMPEG, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], [], str(exc)

    text = f"{result.stdout}\n{result.stderr}"
    video_devices: list[str] = []
    audio_devices: list[str] = []

    for line in text.splitlines():
        match = re.search(r'\]\s+"(.+?)"\s+\((video|audio|none)\)', line)
        if not match:
            continue
        name, kind = match.groups()
        if kind == "video" and name not in video_devices:
            video_devices.append(name)
        if kind == "audio" and name not in audio_devices:
            audio_devices.append(name)

    return video_devices, audio_devices, text


def list_meter_devices() -> list[MeterDevice]:
    if not AUDIO_MONITOR_AVAILABLE:
        return []

    devices: list[MeterDevice] = []
    try:
        for index, device in enumerate(sd.query_devices()):
            channels = int(device.get("max_input_channels", 0) or 0)
            if channels <= 0:
                continue
            name = str(device.get("name", ""))
            lower_name = name.casefold()
            is_system = any(
                keyword in lower_name
                for keyword in ["stereo mix", "立体声混音", "what u hear", "loopback", "cable output"]
            )
            devices.append(MeterDevice(index=index, name=name, channels=channels, is_system=is_system))
    except Exception:
        return []
    return devices


def match_meter_device(source_name: str, devices: list[MeterDevice]) -> MeterDevice | None:
    source = source_name.casefold().strip()
    if not source:
        return None

    for device in devices:
        if device.name.casefold() == source:
            return device
    for device in devices:
        target = device.name.casefold()
        if source in target or target in source:
            return device
    source_tokens = {token for token in re.split(r"[\s()（）-]+", source) if len(token) >= 3}
    best: tuple[int, MeterDevice] | None = None
    for device in devices:
        target = device.name.casefold()
        score = sum(1 for token in source_tokens if token in target)
        if score and (best is None or score > best[0]):
            best = (score, device)
    return best[1] if best else None


def find_system_meter_device(devices: list[MeterDevice]) -> MeterDevice | None:
    for device in devices:
        if device.is_system:
            return device
    return None


def enum_windows() -> list[WindowInfo]:
    user32 = ctypes.windll.user32
    windows: list[WindowInfo] = []
    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True

        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True

        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value.strip()
        if not title or title in {"Program Manager", "Windows Input Experience"}:
            return True

        rect = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        if rect.right - rect.left < 80 or rect.bottom - rect.top < 60:
            return True

        windows.append(
            WindowInfo(
                hwnd=int(hwnd),
                title=title,
                left=int(rect.left),
                top=int(rect.top),
                right=int(rect.right),
                bottom=int(rect.bottom),
            )
        )
        return True

    user32.EnumWindows(enum_proc_type(_callback), 0)
    windows.sort(key=lambda item: item.title.casefold())
    return windows


def get_virtual_screen_rect() -> tuple[int, int, int, int]:
    user32 = ctypes.windll.user32
    left = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
    top = int(user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
    width = int(user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
    height = int(user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
    if width <= 0 or height <= 0:
        width = int(user32.GetSystemMetrics(0))
        height = int(user32.GetSystemMetrics(1))
        left = 0
        top = 0
    return left, top, width, height


class AudioLevelMonitor:
    def __init__(self, name: str, log_callback) -> None:
        self.name = name
        self.log_callback = log_callback
        self.stream = None
        self.device: MeterDevice | None = None
        self.level = 0.0
        self.error: str | None = None
        self.active = False
        self._lock = threading.Lock()

    def start(self, device: MeterDevice | None) -> None:
        self.stop()
        self.device = device
        self.level = 0.0
        self.error = None
        if not AUDIO_MONITOR_AVAILABLE:
            self.error = f"缺少音频电平依赖：{AUDIO_MONITOR_ERROR}"
            return
        if not device:
            self.error = "没有匹配到可监测的音频输入"
            return
        try:
            info = sd.query_devices(device.index)
            channels = max(1, min(2, int(info.get("max_input_channels", device.channels) or 1)))
            samplerate = int(info.get("default_samplerate") or 48000)
            self.stream = sd.InputStream(
                device=device.index,
                channels=channels,
                samplerate=samplerate,
                blocksize=1024,
                callback=self._callback,
            )
            self.stream.start()
            self.active = True
        except Exception as exc:  # noqa: BLE001 - device access failure should not crash the app.
            self.error = str(exc)
            self.active = False
            self.log_callback(f"{self.name}电平监测不可用：{exc}")

    def _callback(self, indata, _frames, _time_info, _status) -> None:
        if np is None:
            return
        try:
            rms = float(np.sqrt(np.mean(np.square(indata.astype("float64")))))
            db = 20 * math.log10(max(rms, 1e-9))
            normalized = min(1.0, max(0.0, (db + 60) / 52))
            with self._lock:
                self.level = self.level * 0.72 + normalized * 0.28
        except Exception:
            with self._lock:
                self.level *= 0.85

    def get_level(self) -> float:
        with self._lock:
            return self.level

    def stop(self) -> None:
        stream = self.stream
        self.stream = None
        self.active = False
        if stream:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass


class SounddeviceWavRecorder:
    def __init__(self, role: str, label: str, device: MeterDevice, output_path: Path) -> None:
        self.role = role
        self.label = label
        self.device = device
        self.output_path = output_path
        self.started_at = datetime.now().isoformat(timespec="seconds")
        self.stopped_at: str | None = None
        self.return_code: int | None = None
        self.error: str | None = None
        self.level = 0.0
        self.stream = None
        self.wave_file: wave.Wave_write | None = None
        self.queue: queue.Queue[bytes | None] = queue.Queue()
        self.writer_thread: threading.Thread | None = None
        self.channels = 2
        self.samplerate = 48000
        self._lock = threading.Lock()

    def start(self) -> None:
        if not AUDIO_MONITOR_AVAILABLE:
            raise RuntimeError(f"缺少系统声音录制依赖：{AUDIO_MONITOR_ERROR}")
        info = sd.query_devices(self.device.index)
        self.channels = max(1, min(2, int(info.get("max_input_channels", self.device.channels) or 1)))
        self.samplerate = int(info.get("default_samplerate") or 48000)
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self.wave_file = wave.open(str(self.output_path), "wb")
        self.wave_file.setnchannels(self.channels)
        self.wave_file.setsampwidth(2)
        self.wave_file.setframerate(self.samplerate)
        self.writer_thread = threading.Thread(target=self._writer, daemon=True)
        self.writer_thread.start()
        self.stream = sd.InputStream(
            device=self.device.index,
            channels=self.channels,
            samplerate=self.samplerate,
            blocksize=1024,
            callback=self._callback,
        )
        self.stream.start()

    def _callback(self, indata, _frames, _time_info, _status) -> None:
        if np is None:
            return
        clipped = np.clip(indata, -1.0, 1.0)
        pcm = (clipped * 32767).astype("<i2")
        try:
            rms = float(np.sqrt(np.mean(np.square(clipped.astype("float64")))))
            db = 20 * math.log10(max(rms, 1e-9))
            normalized = min(1.0, max(0.0, (db + 60) / 52))
            with self._lock:
                self.level = self.level * 0.72 + normalized * 0.28
        except Exception:
            pass
        self.queue.put(pcm.tobytes())

    def _writer(self) -> None:
        while True:
            chunk = self.queue.get()
            if chunk is None:
                break
            if self.wave_file:
                self.wave_file.writeframes(chunk)

    def get_level(self) -> float:
        with self._lock:
            return self.level

    def stop(self) -> None:
        try:
            if self.stream:
                self.stream.stop()
                self.stream.close()
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
        self.stream = None
        self.queue.put(None)
        if self.writer_thread:
            self.writer_thread.join(timeout=3)
        if self.wave_file:
            self.wave_file.close()
        self.wave_file = None
        self.stopped_at = datetime.now().isoformat(timespec="seconds")
        self.return_code = 0 if not self.error else 1

    def to_asset(self, session_dir: Path) -> dict:
        size_bytes = self.output_path.stat().st_size if self.output_path.exists() else 0
        return {
            "role": self.role,
            "label": self.label,
            "path": self.output_path.relative_to(session_dir).as_posix(),
            "log": None,
            "size_bytes": size_bytes,
            "duration_seconds": probe_duration(self.output_path),
            "started_at": self.started_at,
            "stopped_at": self.stopped_at,
            "return_code": self.return_code,
            "error": self.error,
        }


class RecorderApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("自媒体桌面录屏工具")
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        window_width = max(1160, min(1320, screen_width - 80))
        window_height = max(760, min(840, screen_height - 90))
        self.root.geometry(f"{window_width}x{window_height}")
        self.root.minsize(1120, 760)
        self.root.configure(bg=PALETTE["bg"])

        icon_path = APP_DIR / "recorder.ico"
        self.default_icon_path = icon_path if icon_path.exists() else None
        self.recording_icon_path: Path | None = None
        if icon_path.exists():
            try:
                self.root.iconbitmap(str(icon_path))
            except tk.TclError:
                pass

        self.output_root = DEFAULT_OUTPUT_ROOT
        self.session_dir: Path | None = None
        self.manifest_path: Path | None = None
        self.processes: list[CaptureProcess] = []
        self.aux_recorders: list[SounddeviceWavRecorder] = []
        self.final_asset: CaptureProcess | None = None
        self.final_video_path: Path | None = None
        self.windows: list[WindowInfo] = []
        self.window_lookup: dict[str, WindowInfo] = {}
        self.selected_region: CaptureRegion | None = None
        self.meter_devices: list[MeterDevice] = []
        self.system_meter_device: MeterDevice | None = None
        self.message_queue: queue.Queue[str] = queue.Queue()
        self.ui_queue: queue.Queue[object] = queue.Queue()
        self.recording = False
        self.saving = False
        self.active_mode: str | None = None
        self.active_target_window: WindowInfo | None = None
        self.active_region: CaptureRegion | None = None
        self.session_started_at: str | None = None
        self.active_project_name: str | None = None
        self.active_fps = 30
        self.active_crf = 18
        self.active_draw_mouse = True
        self.active_camera_position = "右上"
        self.active_camera_width = 320
        self.active_camera_x_ratio = 0.94
        self.active_camera_y_ratio = 0.05
        self.active_mic_gain = 4.0
        self.active_system_gain = 5.0
        self.recording_started_at: float | None = None
        self.stopped_timer_text = "00:00"
        self.preview_photo = None
        self.preview_image_box: tuple[int, int, int, int] | None = None
        self.preview_source_size: tuple[int, int] | None = None
        self.camera_overlay_preview_box: tuple[float, float, float, float] | None = None
        self.camera_overlay_x_ratio = 0.94
        self.camera_overlay_y_ratio = 0.05
        self.camera_overlay_drag_mode: str | None = None
        self.camera_overlay_drag_offset: tuple[float, float] = (0.0, 0.0)
        self.camera_overlay_anchor: tuple[float, float] = (0.0, 0.0)
        self._syncing_camera_controls = False
        self.countdown_active = False
        self.countdown_window: tk.Toplevel | None = None
        self.countdown_label: tk.Label | None = None
        self.region_selector_window: tk.Toplevel | None = None
        self.region_selector_canvas: tk.Canvas | None = None
        self.region_selection_start: tuple[int, int] | None = None
        self.region_selection_rect: int | None = None

        self.mic_monitor = AudioLevelMonitor("麦克风", self.log)
        self.system_monitor = AudioLevelMonitor("系统声音", self.log)

        self.project_var = StringVar(value=f"recording-{now_stamp()}")
        self.capture_mode_var = StringVar(value="desktop")
        self.window_var = StringVar()
        self.region_var = StringVar(value="未选择区域")
        self.camera_enabled_var = BooleanVar(value=False)
        self.mic_enabled_var = BooleanVar(value=True)
        self.system_audio_enabled_var = BooleanVar(value=True)
        self.camera_var = StringVar()
        self.mic_var = StringVar()
        self.fps_var = IntVar(value=30)
        self.crf_var = IntVar(value=18)
        self.mouse_var = BooleanVar(value=True)
        self.camera_position_var = StringVar(value="右上")
        self.camera_width_var = IntVar(value=320)
        self.camera_size_label_var = StringVar(value="320 px")
        self.mic_gain_var = IntVar(value=4)
        self.system_gain_var = IntVar(value=5)
        self.status_var = StringVar(value="就绪")
        self.timer_var = StringVar(value="00:00")
        self.final_video_var = StringVar(value="尚未生成最终视频")
        self.system_status_var = StringVar(value="系统声音检测中")
        self.mic_status_var = StringVar(value="麦克风检测中")
        self.preview_status_var = StringVar(value="预览等待中")
        self.portability_var = StringVar(value="开发模式：Python + FFmpeg；发布给普通用户请使用 build-windows.ps1 打包")

        self._build_ui()
        self.refresh_all()
        self.root.after(180, self._drain_messages)
        self.root.after(120, self._ui_tick)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure(".", font=("Microsoft YaHei UI", 10))
        style.configure("TFrame", background=PALETTE["bg"])
        style.configure("Card.TFrame", background=PALETTE["panel"])
        style.configure("Soft.TFrame", background=PALETTE["panel_alt"])
        style.configure("PreviewTools.TFrame", background=PALETTE["panel_alt"])
        style.configure("TLabel", background=PALETTE["panel"], foreground=PALETTE["ink"])
        style.configure("Muted.TLabel", background=PALETTE["panel"], foreground=PALETTE["muted"])
        style.configure("Soft.TLabel", background=PALETTE["panel_alt"], foreground=PALETTE["muted"])
        style.configure("Hero.TLabel", background=PALETTE["bg"], foreground=PALETTE["ink"], font=("Microsoft YaHei UI", 22, "bold"))
        style.configure("Sub.TLabel", background=PALETTE["bg"], foreground=PALETTE["muted"])
        style.configure("Accent.TButton", background=PALETTE["accent"], foreground="#ffffff", borderwidth=0, focusthickness=0, padding=(16, 10))
        style.map("Accent.TButton", background=[("active", PALETTE["accent_dark"])])
        style.configure("Stop.TButton", background=PALETTE["red"], foreground="#ffffff", borderwidth=0, focusthickness=0, padding=(16, 10))
        style.map("Stop.TButton", background=[("active", "#bd2637")])
        style.configure("TButton", padding=(12, 8), borderwidth=1)
        style.configure("TCheckbutton", background=PALETTE["panel"], foreground=PALETTE["ink"])
        style.configure("TRadiobutton", background=PALETTE["panel"], foreground=PALETTE["ink"])

        shell = tk.Frame(self.root, bg=PALETTE["bg"], padx=22, pady=18)
        shell.pack(fill="both", expand=True)
        shell.columnconfigure(0, weight=0, minsize=430)
        shell.columnconfigure(1, weight=1)
        shell.rowconfigure(1, weight=1)

        header = tk.Frame(shell, bg=PALETTE["bg"])
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 16))
        header.columnconfigure(1, weight=1)

        self.record_dot = tk.Canvas(header, width=28, height=28, bg=PALETTE["bg"], highlightthickness=0)
        self.record_dot.grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, 10))
        ttk.Label(header, text="自媒体录屏工作台", style="Hero.TLabel").grid(row=0, column=1, sticky="w")
        ttk.Label(header, textvariable=self.portability_var, style="Sub.TLabel").grid(row=1, column=1, sticky="w", pady=(2, 0))
        self.start_button = ttk.Button(header, text="● 开始录制", style="Accent.TButton", command=self.start_recording)
        self.start_button.grid(row=0, column=2, rowspan=2, sticky="e", padx=(12, 8))
        self.stop_button = ttk.Button(header, text="■ 停止录制", style="Stop.TButton", command=self.stop_recording, state=DISABLED)
        self.stop_button.grid(row=0, column=3, rowspan=2, sticky="e", padx=(0, 8))
        ttk.Button(header, text="打开素材目录", command=self.open_output_folder).grid(row=0, column=4, rowspan=2, sticky="e")
        tk.Frame(header, bg=PALETTE["accent"], height=3).grid(row=2, column=0, columnspan=5, sticky="ew", pady=(12, 0))

        left = tk.Frame(shell, bg=PALETTE["bg"])
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 16))
        left.columnconfigure(0, weight=1)

        right = tk.Frame(shell, bg=PALETTE["bg"])
        right.grid(row=1, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=0)
        right.rowconfigure(1, weight=1)

        project_card, project = self._card(left, "项目与输出", "project")
        project_card.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        project.columnconfigure(1, weight=1)
        ttk.Label(project, text="项目名").grid(row=0, column=0, sticky="w", padx=14, pady=(12, 8))
        ttk.Entry(project, textvariable=self.project_var).grid(row=0, column=1, sticky="ew", padx=(0, 14), pady=(12, 8))
        ttk.Label(project, text="输出目录").grid(row=1, column=0, sticky="w", padx=14, pady=(0, 12))
        self.output_label = ttk.Label(project, text=str(self.output_root), style="Muted.TLabel")
        self.output_label.grid(row=1, column=1, sticky="ew", padx=(0, 8), pady=(0, 12))
        ttk.Button(project, text="更换", command=self.choose_output_root).grid(row=1, column=2, padx=(0, 14), pady=(0, 8))
        ttk.Label(project, text="最终视频").grid(row=2, column=0, sticky="w", padx=14, pady=(0, 12))
        self.final_video_label = ttk.Label(project, textvariable=self.final_video_var, style="Muted.TLabel", cursor="hand2")
        self.final_video_label.grid(row=2, column=1, sticky="ew", padx=(0, 8), pady=(0, 12))
        self.final_video_label.bind("<Button-1>", lambda _event: self.open_final_video_folder())
        self.copy_video_button = ttk.Button(project, text="复制路径", command=self.copy_final_video_path, state=DISABLED)
        self.copy_video_button.grid(row=2, column=2, padx=(0, 14), pady=(0, 12))

        source_card, source = self._card(left, "录制源", "source")
        source_card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        source.columnconfigure(1, weight=1)
        ttk.Label(source, text="范围").grid(row=0, column=0, sticky="w", padx=14, pady=(12, 8))
        mode_frame = ttk.Frame(source, style="Card.TFrame")
        mode_frame.grid(row=0, column=1, columnspan=2, sticky="w", pady=(12, 8))
        ttk.Radiobutton(
            mode_frame,
            text="全屏",
            variable=self.capture_mode_var,
            value="desktop",
            command=self.update_preview,
        ).pack(side="left", padx=(0, 14))
        ttk.Radiobutton(
            mode_frame,
            text="指定窗口",
            variable=self.capture_mode_var,
            value="window",
            command=self.update_preview,
        ).pack(side="left")
        ttk.Radiobutton(
            mode_frame,
            text="区域",
            variable=self.capture_mode_var,
            value="region",
            command=self.update_preview,
        ).pack(side="left", padx=(14, 0))

        ttk.Label(source, text="窗口").grid(row=1, column=0, sticky="w", padx=14, pady=8)
        self.window_combo = ttk.Combobox(source, textvariable=self.window_var, state="readonly", height=12)
        self.window_combo.grid(row=1, column=1, sticky="ew", pady=8)
        self.window_combo.bind("<<ComboboxSelected>>", lambda _event: self.update_preview())
        ttk.Button(source, text="刷新", command=self.refresh_windows).grid(row=1, column=2, padx=14, pady=8)
        ttk.Label(source, text="区域").grid(row=2, column=0, sticky="w", padx=14, pady=8)
        ttk.Label(source, textvariable=self.region_var, style="Muted.TLabel").grid(row=2, column=1, sticky="ew", pady=8)
        ttk.Button(source, text="选择区域", command=self.select_region).grid(row=2, column=2, padx=14, pady=8)
        ttk.Label(source, textvariable=self.preview_status_var, style="Muted.TLabel").grid(
            row=3, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 12)
        )

        devices_card, devices = self._card(left, "摄像头与声音", "devices")
        devices_card.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        devices.columnconfigure(1, weight=1)
        self.camera_toggle_button = tk.Button(
            devices,
            text="摄像头：关闭",
            command=self.toggle_camera,
            relief="flat",
            padx=10,
            pady=7,
            cursor="hand2",
        )
        self.camera_toggle_button.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 8))
        self.camera_combo = ttk.Combobox(devices, textvariable=self.camera_var, state="readonly")
        self.camera_combo.grid(row=0, column=1, sticky="ew", padx=(0, 14), pady=(12, 8))

        camera_options = ttk.Frame(devices, style="Card.TFrame")
        camera_options.grid(row=1, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 8))
        camera_options.columnconfigure(1, weight=1)
        ttk.Label(camera_options, text="快速归位").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.camera_position_combo = ttk.Combobox(
            camera_options,
            textvariable=self.camera_position_var,
            state="readonly",
            width=8,
            values=["右上", "右下", "左上", "左下"],
        )
        self.camera_position_combo.grid(row=0, column=1, sticky="w", padx=(0, 16))
        self.camera_position_combo.bind("<<ComboboxSelected>>", self._on_camera_position_selected)
        ttk.Label(
            camera_options,
            text="预览中拖动，右下角缩放",
            style="Muted.TLabel",
        ).grid(row=0, column=2, sticky="w")
        self.camera_width_var.trace_add("write", lambda *_args: self._on_camera_width_changed())

        self.mic_toggle_button = tk.Button(
            devices,
            text="麦克风：开启",
            command=self.toggle_mic,
            relief="flat",
            padx=10,
            pady=7,
            cursor="hand2",
        )
        self.mic_toggle_button.grid(row=2, column=0, sticky="ew", padx=14, pady=8)
        self.mic_combo = ttk.Combobox(devices, textvariable=self.mic_var, state="readonly")
        self.mic_combo.grid(row=2, column=1, sticky="ew", padx=(0, 14), pady=8)
        self.mic_combo.bind("<<ComboboxSelected>>", lambda _event: self.restart_audio_monitors())
        self.mic_meter = tk.Canvas(devices, height=32, bg=PALETTE["panel"], highlightthickness=0)
        self.mic_meter.grid(row=3, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 4))
        ttk.Label(devices, textvariable=self.mic_status_var, style="Muted.TLabel").grid(
            row=4, column=0, columnspan=2, sticky="w", padx=14, pady=(0, 4)
        )
        gain_options = ttk.Frame(devices, style="Card.TFrame")
        gain_options.grid(row=5, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 8))
        ttk.Label(gain_options, text="人声增强").pack(side="left", padx=(0, 8))
        ttk.Spinbox(gain_options, from_=1, to=8, increment=1, textvariable=self.mic_gain_var, width=6).pack(side="left")
        ttk.Label(gain_options, text="默认 4；声音小可调到 5-6", style="Muted.TLabel").pack(side="left", padx=(10, 0))

        self.system_toggle_button = tk.Button(
            devices,
            text="系统声音：检测",
            command=self.restart_audio_monitors,
            relief="flat",
            padx=10,
            pady=7,
            cursor="hand2",
        )
        self.system_toggle_button.configure(command=self.toggle_system_audio)
        self.system_toggle_button.grid(row=6, column=0, sticky="ew", padx=14, pady=8)
        self.system_meter = tk.Canvas(devices, height=32, bg=PALETTE["panel"], highlightthickness=0)
        self.system_meter.grid(row=6, column=1, sticky="ew", padx=(0, 14), pady=8)
        ttk.Label(devices, textvariable=self.system_status_var, style="Muted.TLabel").grid(
            row=7, column=0, columnspan=2, sticky="w", padx=14, pady=(0, 8)
        )
        system_gain_options = ttk.Frame(devices, style="Card.TFrame")
        system_gain_options.grid(row=8, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 8))
        ttk.Label(system_gain_options, text="系统声音增强").pack(side="left", padx=(0, 8))
        ttk.Spinbox(system_gain_options, from_=1, to=8, increment=1, textvariable=self.system_gain_var, width=6).pack(side="left")
        ttk.Label(system_gain_options, text="默认 5；太小调高，太响调低", style="Muted.TLabel").pack(side="left", padx=(10, 0))
        ttk.Button(devices, text="刷新设备", command=self.refresh_devices).grid(
            row=9, column=0, columnspan=2, sticky="ew", padx=14, pady=(2, 14)
        )
        self.update_toggle_buttons()

        preview_card, preview = self._card(right, "窗口预览", "preview")
        preview_card.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        preview.columnconfigure(0, weight=1)
        self.preview_canvas = tk.Canvas(
            preview,
            height=330,
            bg=PALETTE["preview"],
            highlightthickness=1,
            highlightbackground=PALETTE["preview_edge"],
        )
        self.preview_canvas.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 8))
        self.preview_canvas.bind("<ButtonPress-1>", self._on_preview_press)
        self.preview_canvas.bind("<B1-Motion>", self._on_preview_drag)
        self.preview_canvas.bind("<ButtonRelease-1>", self._on_preview_release)
        preview_tools = ttk.Frame(preview, style="PreviewTools.TFrame")
        preview_tools.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 12))
        preview_tools.columnconfigure(2, weight=1)
        ttk.Label(preview_tools, text="摄像头大小", style="Soft.TLabel").grid(row=0, column=0, sticky="w", padx=(10, 8), pady=10)
        ttk.Label(preview_tools, textvariable=self.camera_size_label_var, style="Soft.TLabel").grid(
            row=0, column=1, sticky="w", padx=(0, 10), pady=10
        )
        self.camera_size_scale = ttk.Scale(
            preview_tools,
            from_=140,
            to=720,
            orient="horizontal",
            command=self._on_camera_size_scale,
        )
        self.camera_size_scale.set(self.camera_width_var.get())
        self.camera_size_scale.grid(row=0, column=2, sticky="ew", padx=(0, 12), pady=10)
        ttk.Button(preview_tools, text="刷新预览", command=self.update_preview).grid(row=0, column=3, sticky="e", padx=(0, 10), pady=7)

        activity_card, activity = self._card(right, "录制状态", "status")
        activity_card.grid(row=1, column=0, sticky="nsew")
        activity.columnconfigure(0, weight=1)
        activity.rowconfigure(1, weight=1)

        status_row = ttk.Frame(activity, style="Card.TFrame")
        status_row.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 8))
        status_row.columnconfigure(1, weight=1)
        ttk.Label(status_row, textvariable=self.timer_var, font=("Consolas", 22, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(status_row, textvariable=self.status_var, style="Muted.TLabel").grid(row=0, column=1, sticky="w", padx=(14, 0))

        self.log_box = tk.Text(
            activity,
            height=10,
            wrap="word",
            state=DISABLED,
            bg=PALETTE["panel_alt"],
            fg=PALETTE["ink"],
            insertbackground=PALETTE["ink"],
            relief="flat",
            padx=10,
            pady=10,
        )
        self.log_box.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 12))

    def _card(self, parent: tk.Widget, title: str, icon: str) -> tuple[tk.Frame, tk.Frame]:
        outer = tk.Frame(parent, bg=PALETTE["shadow"], bd=0)
        panel = tk.Frame(
            outer,
            bg=PALETTE["panel"],
            highlightbackground=PALETTE["line"],
            highlightthickness=1,
            bd=0,
        )
        panel.grid(row=0, column=0, sticky="nsew", padx=(0, 2), pady=(0, 2))
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)

        header = tk.Frame(panel, bg=PALETTE["panel"])
        header.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 4))
        header.columnconfigure(1, weight=1)
        icon_canvas = tk.Canvas(header, width=28, height=28, bg=PALETTE["panel"], highlightthickness=0)
        icon_canvas.grid(row=0, column=0, sticky="w", padx=(0, 8))
        self._draw_card_icon(icon_canvas, icon)
        label = tk.Label(
            header,
            text=title,
            bg=PALETTE["panel"],
            fg=PALETTE["ink"],
            font=("Microsoft YaHei UI", 11, "bold"),
        )
        label.grid(row=0, column=1, sticky="w")
        tk.Frame(panel, bg=PALETTE["accent_soft"], height=1).grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 2))
        body = tk.Frame(panel, bg=PALETTE["panel"])
        body.grid(row=2, column=0, sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)
        return outer, body

    def _draw_card_icon(self, canvas: tk.Canvas, icon: str) -> None:
        canvas.delete("all")
        canvas.create_rectangle(1, 1, 27, 27, fill=PALETTE["icon_bg"], outline=PALETTE["accent_line"], width=1)
        ink = PALETTE["accent_dark"]
        accent = PALETTE["accent"]
        if icon == "project":
            canvas.create_rectangle(7, 9, 22, 20, outline=ink, width=2)
            canvas.create_line(7, 11, 12, 6, 22, 6, fill=ink, width=2)
            canvas.create_line(10, 14, 19, 14, fill=accent, width=2)
        elif icon == "source":
            canvas.create_rectangle(6, 7, 22, 19, outline=ink, width=2)
            canvas.create_line(10, 22, 18, 22, fill=ink, width=2)
            canvas.create_line(14, 19, 14, 22, fill=ink, width=2)
            canvas.create_rectangle(9, 10, 19, 16, outline=accent, width=2)
        elif icon == "devices":
            canvas.create_rectangle(7, 8, 18, 18, outline=ink, width=2)
            canvas.create_oval(10, 11, 15, 16, fill=accent, outline=accent)
            canvas.create_line(19, 11, 23, 9, fill=ink, width=2)
            canvas.create_line(19, 16, 23, 18, fill=ink, width=2)
            canvas.create_line(9, 22, 19, 22, fill=accent, width=2)
        elif icon == "preview":
            canvas.create_rectangle(6, 8, 22, 18, outline=ink, width=2)
            canvas.create_polygon(12, 11, 12, 16, 17, 13.5, fill=accent, outline=accent)
            canvas.create_line(10, 22, 18, 22, fill=ink, width=2)
        elif icon == "status":
            canvas.create_oval(6, 6, 22, 22, outline=ink, width=2)
            canvas.create_oval(11, 11, 17, 17, fill=PALETTE["red"], outline=PALETTE["red"])
            canvas.create_line(14, 4, 14, 7, fill=accent, width=2)
        else:
            canvas.create_oval(8, 8, 20, 20, outline=ink, width=2)
            canvas.create_oval(12, 12, 16, 16, fill=accent, outline=accent)

    def log(self, message: str) -> None:
        self.message_queue.put(f"[{datetime.now().strftime('%H:%M:%S')}] {message}")

    def _drain_messages(self) -> None:
        while True:
            try:
                message = self.message_queue.get_nowait()
            except queue.Empty:
                break
            self.log_box.configure(state=NORMAL)
            self.log_box.insert(END, message + "\n")
            self.log_box.see(END)
            self.log_box.configure(state=DISABLED)
        self.root.after(180, self._drain_messages)

    def _ui_tick(self) -> None:
        self._drain_ui_actions()
        mic_level = self.mic_monitor.get_level() if self.mic_monitor.active else 0.0
        system_level = self._active_system_level()
        self._draw_meter(self.mic_meter, "MIC", mic_level, self.mic_monitor.error)
        self._draw_meter(self.system_meter, "SYS", system_level, self.system_monitor.error)
        self._draw_record_dot()
        if self.recording and self.recording_started_at:
            elapsed = max(0, int(time.monotonic() - self.recording_started_at))
            timer_text = f"{elapsed // 60:02d}:{elapsed % 60:02d}"
            self.timer_var.set(timer_text)
            self.root.title(f"● REC {timer_text} - 自媒体桌面录屏工具")
        elif self.saving:
            self.timer_var.set(self.stopped_timer_text)
            self.root.title("正在保存 - 自媒体桌面录屏工具")
        else:
            self.timer_var.set(self.stopped_timer_text)
            self.root.title("自媒体桌面录屏工具")
        self.root.after(120, self._ui_tick)

    def _queue_ui(self, callback) -> None:
        self.ui_queue.put(callback)

    def _drain_ui_actions(self) -> None:
        while True:
            try:
                callback = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception as exc:  # noqa: BLE001
                self.log(f"UI 更新失败：{exc}")

    def _active_system_level(self) -> float:
        for recorder in self.aux_recorders:
            if recorder.role == "system_audio":
                return recorder.get_level()
        return self.system_monitor.get_level() if self.system_monitor.active else 0.0

    def _draw_meter(self, canvas: tk.Canvas, label: str, level: float, error: str | None) -> None:
        canvas.delete("all")
        width = max(220, canvas.winfo_width())
        height = max(28, canvas.winfo_height())
        canvas.create_text(8, height // 2, text=label, anchor="w", fill=PALETTE["muted"], font=("Consolas", 9, "bold"))
        x0 = 48
        y0 = height // 2 - 5
        x1 = width - 8
        y1 = height // 2 + 5
        canvas.create_rectangle(x0, y0, x1, y1, fill=PALETTE["track"], outline="")
        color = PALETTE["green"]
        if level > 0.72:
            color = PALETTE["red"]
        elif level > 0.48:
            color = PALETTE["amber"]
        fill_width = int((x1 - x0) * min(1.0, max(0.0, level)))
        if fill_width > 2:
            canvas.create_rectangle(x0, y0, x0 + fill_width, y1, fill=color, outline="")
        if error:
            canvas.create_text(x1, height // 2, text="不可用", anchor="e", fill=PALETTE["red"], font=("Microsoft YaHei UI", 9))

    def _draw_record_dot(self) -> None:
        self.record_dot.delete("all")
        if self.recording:
            phase = (time.monotonic() * 2.4) % 1
            outer = 10 + int(5 * phase)
            self.record_dot.create_oval(14 - outer, 14 - outer, 14 + outer, 14 + outer, fill=PALETTE["red_soft"], outline="")
            self.record_dot.create_oval(6, 6, 22, 22, fill=PALETTE["red"], outline="")
        elif self.saving:
            self.record_dot.create_oval(6, 6, 22, 22, fill=PALETTE["amber"], outline="")
        else:
            self.record_dot.create_oval(7, 7, 21, 21, fill="#cfd7d0", outline="")

    def _ensure_recording_icon(self) -> Path | None:
        if self.recording_icon_path and self.recording_icon_path.exists():
            return self.recording_icon_path
        if Image is None or ImageDraw is None:
            return None
        try:
            icon_path = Path(tempfile.gettempdir()) / "selfmedia-recorder-recording.ico"
            base = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
            draw = ImageDraw.Draw(base)
            draw.rounded_rectangle((10, 10, 118, 118), radius=28, fill=(228, 61, 77, 255))
            draw.ellipse((43, 43, 85, 85), fill=(255, 255, 255, 255))
            draw.ellipse((54, 54, 74, 74), fill=(228, 61, 77, 255))
            base.save(icon_path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128)])
            self.recording_icon_path = icon_path
            return icon_path
        except Exception as exc:  # noqa: BLE001
            self.log(f"录制状态图标生成失败：{exc}")
            return None

    def _set_recording_icon(self, active: bool) -> None:
        icon_path = self._ensure_recording_icon() if active else self.default_icon_path
        if not icon_path:
            return
        try:
            self.root.iconbitmap(str(icon_path))
        except tk.TclError:
            pass

    def refresh_all(self) -> None:
        self.refresh_windows()
        self.refresh_devices()
        self.update_preview()

    def refresh_windows(self) -> None:
        self.windows = enum_windows()
        self.window_lookup = {item.display_name: item for item in self.windows}
        names = list(self.window_lookup.keys())
        self.window_combo["values"] = names
        if names and self.window_var.get() not in names:
            self.window_var.set(names[0])
        self.log(f"已刷新窗口列表：{len(names)} 个可见窗口")
        self.update_preview()

    def select_region(self) -> None:
        if self.recording or self.saving or self.countdown_active:
            return

        self.capture_mode_var.set("region")
        left, top, width, height = get_virtual_screen_rect()
        self.region_selection_start = None
        self.region_selection_rect = None

        try:
            self.root.withdraw()
            self.root.update_idletasks()
        except tk.TclError:
            pass

        overlay = tk.Toplevel(self.root)
        self.region_selector_window = overlay
        overlay.title("选择录制区域")
        overlay.overrideredirect(True)
        overlay.attributes("-topmost", True)
        try:
            overlay.attributes("-alpha", 0.34)
        except tk.TclError:
            pass
        overlay.configure(bg="#000000")
        overlay.geometry(f"{width}x{height}{left:+d}{top:+d}")

        canvas = tk.Canvas(overlay, bg="#000000", highlightthickness=0, cursor="crosshair")
        canvas.pack(fill="both", expand=True)
        self.region_selector_canvas = canvas
        canvas.create_text(
            max(220, width // 2),
            54,
            text="拖动选择要录制的区域，按 Esc 取消",
            fill="#ffffff",
            font=("Microsoft YaHei UI", 18, "bold"),
        )
        canvas.bind("<ButtonPress-1>", lambda event: self._region_press(event, left, top))
        canvas.bind("<B1-Motion>", self._region_drag)
        canvas.bind("<ButtonRelease-1>", lambda event: self._region_release(event, left, top))
        overlay.bind("<Escape>", lambda _event: self._cancel_region_selection())
        overlay.focus_force()

    def _region_press(self, event: tk.Event, _left: int, _top: int) -> None:
        self.region_selection_start = (int(event.x), int(event.y))
        canvas = self.region_selector_canvas
        if not canvas:
            return
        if self.region_selection_rect:
            canvas.delete(self.region_selection_rect)
        self.region_selection_rect = canvas.create_rectangle(
            event.x,
            event.y,
            event.x,
            event.y,
            outline=PALETTE["red"],
            width=3,
            fill=PALETTE["red_soft"],
        )

    def _region_drag(self, event: tk.Event) -> None:
        if not self.region_selection_start or not self.region_selection_rect or not self.region_selector_canvas:
            return
        x0, y0 = self.region_selection_start
        self.region_selector_canvas.coords(self.region_selection_rect, x0, y0, event.x, event.y)

    def _region_release(self, event: tk.Event, virtual_left: int, virtual_top: int) -> None:
        if not self.region_selection_start:
            self._cancel_region_selection()
            return
        x0, y0 = self.region_selection_start
        x1, y1 = int(event.x), int(event.y)
        left = min(x0, x1)
        top = min(y0, y1)
        width = abs(x1 - x0)
        height = abs(y1 - y0)
        if width < 80 or height < 80:
            self._cancel_region_selection()
            self.log("区域太小，已取消选择")
            return

        self.selected_region = CaptureRegion(virtual_left + left, virtual_top + top, width, height)
        self.region_var.set(self.selected_region.display_name)
        self.log(f"已选择录制区域：{self.selected_region.display_name}")
        self._close_region_selector(restore_root=True)
        self.update_preview()

    def _cancel_region_selection(self) -> None:
        self._close_region_selector(restore_root=True)
        self.update_preview()

    def _close_region_selector(self, restore_root: bool) -> None:
        overlay = self.region_selector_window
        self.region_selector_window = None
        self.region_selector_canvas = None
        self.region_selection_start = None
        self.region_selection_rect = None
        if overlay:
            try:
                overlay.destroy()
            except tk.TclError:
                pass
        if restore_root:
            try:
                self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
            except tk.TclError:
                pass

    def refresh_devices(self) -> None:
        video_devices, audio_devices, _raw = list_directshow_devices()
        self.meter_devices = list_meter_devices()
        self.system_meter_device = find_system_meter_device(self.meter_devices)

        self.camera_combo["values"] = video_devices
        self.mic_combo["values"] = audio_devices

        if video_devices and self.camera_var.get() not in video_devices:
            self.camera_var.set(self._pick_preferred(video_devices, ["HP Wide Vision", "Iriun", "OBS Virtual"]))
        if not video_devices:
            self.camera_enabled_var.set(False)

        if audio_devices and self.mic_var.get() not in audio_devices:
            self.mic_var.set(self._pick_preferred(audio_devices, ["麦克风阵列", "Microphone", "OMEN"]))
        if not audio_devices:
            self.mic_enabled_var.set(False)

        if self.system_meter_device:
            self.system_status_var.set(f"系统声音回采：{self.system_meter_device.name}")
            self.system_audio_enabled_var.set(True)
        else:
            self.system_status_var.set("未发现系统回采输入；可启用“立体声混音”或虚拟声卡后再刷新")
            self.system_audio_enabled_var.set(False)

        self.restart_audio_monitors()
        self.update_toggle_buttons()
        self.log(
            f"已刷新设备：摄像头 {len(video_devices)} 个，麦克风 {len(audio_devices)} 个，电平设备 {len(self.meter_devices)} 个"
        )

    @staticmethod
    def _pick_preferred(values: list[str], keywords: list[str]) -> str:
        for keyword in keywords:
            for value in values:
                if keyword.casefold() in value.casefold():
                    return value
        return values[0]

    def toggle_camera(self) -> None:
        self.camera_enabled_var.set(not self.camera_enabled_var.get())
        self.update_toggle_buttons()
        self.update_preview()

    def toggle_mic(self) -> None:
        self.mic_enabled_var.set(not self.mic_enabled_var.get())
        self.restart_audio_monitors()
        self.update_toggle_buttons()

    def toggle_system_audio(self) -> None:
        if not self.system_meter_device:
            self.system_audio_enabled_var.set(False)
        else:
            self.system_audio_enabled_var.set(not self.system_audio_enabled_var.get())
        self.restart_audio_monitors()
        self.update_toggle_buttons()

    def update_toggle_buttons(self) -> None:
        if hasattr(self, "camera_toggle_button"):
            self._style_toggle(self.camera_toggle_button, "摄像头", self.camera_enabled_var.get(), available=True)
        if hasattr(self, "mic_toggle_button"):
            self._style_toggle(self.mic_toggle_button, "麦克风", self.mic_enabled_var.get(), available=bool(self.mic_var.get()))
        if hasattr(self, "system_toggle_button"):
            self._style_toggle(
                self.system_toggle_button,
                "系统声音",
                self.system_audio_enabled_var.get(),
                available=bool(self.system_meter_device),
            )

    @staticmethod
    def _style_toggle(button: tk.Button, label: str, enabled: bool, available: bool) -> None:
        if not available:
            button.configure(text=f"{label}：不可用", bg="#e8ece8", fg="#8a928d", activebackground="#e8ece8")
        elif enabled:
            button.configure(text=f"{label}：开启", bg=PALETTE["accent"], fg="#ffffff", activebackground=PALETTE["accent_dark"])
        else:
            button.configure(text=f"{label}：关闭", bg="#e6e9e6", fg=PALETTE["ink"], activebackground="#d9dfd8")

    def restart_audio_monitors(self) -> None:
        if self.mic_enabled_var.get():
            mic_device = match_meter_device(self.mic_var.get(), self.meter_devices)
            self.mic_monitor.start(mic_device)
            if mic_device:
                self.mic_status_var.set(f"麦克风电平：{mic_device.name}")
            else:
                self.mic_status_var.set("麦克风电平不可用：没有匹配到监测设备")
        else:
            self.mic_monitor.stop()
            self.mic_status_var.set("麦克风已关闭")

        if self.system_audio_enabled_var.get() and self.system_meter_device:
            self.system_monitor.start(self.system_meter_device)
            self.system_status_var.set(f"系统声音回采：{self.system_meter_device.name}")
        else:
            self.system_monitor.stop()
        self.update_toggle_buttons()

    def update_preview(self) -> None:
        self.preview_canvas.delete("all")
        self.preview_image_box = None
        self.preview_source_size = None
        self.camera_overlay_preview_box = None
        width = max(520, self.preview_canvas.winfo_width())
        height = max(300, self.preview_canvas.winfo_height())
        self.preview_canvas.create_rectangle(0, 0, width, height, fill=PALETTE["preview"], outline="")

        if not PREVIEW_AVAILABLE:
            self.preview_status_var.set(f"窗口预览不可用：缺少 Pillow。{PREVIEW_ERROR}")
            self.preview_canvas.create_text(
                width // 2,
                height // 2,
                text="缺少 Pillow，无法显示预览",
                fill="#dfe7e3",
                font=("Microsoft YaHei UI", 13, "bold"),
            )
            return

        try:
            mode = self.capture_mode_var.get()
            if mode == "window":
                window = self.window_lookup.get(self.window_var.get())
                if not window:
                    self.preview_status_var.set("请选择窗口后预览")
                    return
                bbox = (window.left, window.top, window.right, window.bottom)
                image = ImageGrab.grab(bbox=bbox)
                label = f"正在预览：{window.title}"
            elif mode == "region":
                region = self.selected_region
                if not region:
                    self.preview_status_var.set("请选择录制区域后预览")
                    self.preview_canvas.create_text(
                        width // 2,
                        height // 2,
                        text="点击左侧“选择区域”",
                        fill="#dfe7e3",
                        font=("Microsoft YaHei UI", 13, "bold"),
                    )
                    return
                bbox = (region.left, region.top, region.right, region.bottom)
                try:
                    image = ImageGrab.grab(bbox=bbox, all_screens=True)
                except TypeError:
                    image = ImageGrab.grab(bbox=bbox)
                label = f"正在预览：区域 {region.display_name}"
            else:
                try:
                    image = ImageGrab.grab(all_screens=True)
                except TypeError:
                    image = ImageGrab.grab()
                label = "正在预览：全屏桌面"

            image = image.convert("RGB")
            source_width, source_height = image.size
            image.thumbnail((width - 34, height - 44), Image.Resampling.LANCZOS)
            frame = Image.new("RGB", (width, height), PALETTE["preview"])
            x = (width - image.width) // 2
            y = (height - image.height) // 2
            frame.paste(image, (x, y))
            self.preview_image_box = (x, y, image.width, image.height)
            self.preview_source_size = (source_width, source_height)
            self.preview_photo = ImageTk.PhotoImage(frame)
            self.preview_canvas.create_image(0, 0, image=self.preview_photo, anchor="nw")
            self._draw_camera_overlay()
            self.preview_status_var.set(label)
        except Exception as exc:  # noqa: BLE001
            self.preview_status_var.set(f"预览失败：{exc}")
            self.preview_canvas.create_text(
                width // 2,
                height // 2,
                text="预览失败，请确认窗口没有最小化",
                fill="#dfe7e3",
                font=("Microsoft YaHei UI", 13, "bold"),
            )

    def _on_camera_width_changed(self) -> None:
        was_syncing = self._syncing_camera_controls
        width = self._current_camera_width()
        self.camera_size_label_var.set(f"{width} px")
        if hasattr(self, "camera_size_scale"):
            try:
                if abs(float(self.camera_size_scale.get()) - width) > 1:
                    self._syncing_camera_controls = True
                    self.camera_size_scale.set(width)
            finally:
                self._syncing_camera_controls = False
        if was_syncing:
            return
        self._draw_camera_overlay()

    def _on_camera_size_scale(self, value: str) -> None:
        if self._syncing_camera_controls:
            return
        width = max(120, min(720, int(round(float(value)))))
        self.camera_width_var.set(width)

    def _current_camera_width(self) -> int:
        try:
            return max(120, min(720, int(float(self.camera_width_var.get()))))
        except (tk.TclError, ValueError):
            return 320

    def _on_camera_position_selected(self, _event: object | None = None) -> None:
        position = self.camera_position_var.get()
        if "左" in position:
            self.camera_overlay_x_ratio = 0.0
        elif "右" in position:
            self.camera_overlay_x_ratio = 1.0
        if "上" in position:
            self.camera_overlay_y_ratio = 0.0
        elif "下" in position:
            self.camera_overlay_y_ratio = 1.0
        self._draw_camera_overlay()

    def _camera_overlay_preview_size(self) -> tuple[float, float]:
        if not self.preview_image_box or not self.preview_source_size:
            return 150.0, 84.0

        _x, _y, preview_width, preview_height = self.preview_image_box
        source_width, source_height = self.preview_source_size
        source_width = max(1, source_width)
        camera_width = self._current_camera_width()
        overlay_width = preview_width * camera_width / source_width
        min_preview_width = max(58.0, preview_width * 0.14)
        overlay_width = max(min_preview_width, min(overlay_width, preview_width * 0.62))
        overlay_height = overlay_width * 9 / 16
        if overlay_height > preview_height * 0.62:
            overlay_height = preview_height * 0.62
            overlay_width = overlay_height * 16 / 9
        return overlay_width, overlay_height

    @staticmethod
    def _clamp_ratio(value: float) -> float:
        return max(0.0, min(1.0, value))

    @staticmethod
    def _rounded_rect_points(x0: float, y0: float, x1: float, y1: float, radius: float) -> list[float]:
        radius = max(0.0, min(radius, (x1 - x0) / 2, (y1 - y0) / 2))
        return [
            x0 + radius,
            y0,
            x1 - radius,
            y0,
            x1,
            y0,
            x1,
            y0 + radius,
            x1,
            y1 - radius,
            x1,
            y1,
            x1 - radius,
            y1,
            x0 + radius,
            y1,
            x0,
            y1,
            x0,
            y1 - radius,
            x0,
            y0 + radius,
            x0,
            y0,
        ]

    def _create_rounded_rect(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        radius: float,
        *,
        fill: str,
        outline: str = "",
        width: int = 1,
        tags: tuple[str, ...] = ("camera_overlay",),
    ) -> None:
        self.preview_canvas.create_polygon(
            self._rounded_rect_points(x0, y0, x1, y1, radius),
            smooth=True,
            splinesteps=18,
            fill=fill,
            outline=outline,
            width=width,
            tags=tags,
        )

    def _draw_camera_overlay(self) -> None:
        if not hasattr(self, "preview_canvas"):
            return
        self.preview_canvas.delete("camera_overlay")
        self.camera_overlay_preview_box = None
        if not self.camera_enabled_var.get() or not self.preview_image_box:
            return

        image_x, image_y, image_width, image_height = self.preview_image_box
        overlay_width, overlay_height = self._camera_overlay_preview_size()
        max_x = max(1.0, image_width - overlay_width)
        max_y = max(1.0, image_height - overlay_height)
        self.camera_overlay_x_ratio = self._clamp_ratio(self.camera_overlay_x_ratio)
        self.camera_overlay_y_ratio = self._clamp_ratio(self.camera_overlay_y_ratio)
        x0 = image_x + max_x * self.camera_overlay_x_ratio
        y0 = image_y + max_y * self.camera_overlay_y_ratio
        x1 = x0 + overlay_width
        y1 = y0 + overlay_height
        self.camera_overlay_preview_box = (x0, y0, x1, y1)

        radius = max(16.0, min(34.0, overlay_width * 0.12))
        self._create_rounded_rect(x0 + 5, y0 + 7, x1 + 5, y1 + 7, radius, fill="#060908", tags=("camera_overlay",))
        self._create_rounded_rect(x0, y0, x1, y1, radius, fill="#f6fbf9", outline="#ffffff", width=2)
        inner_pad = 7
        self._create_rounded_rect(
            x0 + inner_pad,
            y0 + inner_pad,
            x1 - inner_pad,
            y1 - inner_pad,
            max(10.0, radius - 6),
            fill="#111817",
            outline="#23312e",
            width=1,
        )
        self.preview_canvas.create_text(
            (x0 + x1) / 2,
            (y0 + y1) / 2,
            text="摄像头",
            fill="#dfe8e3",
            font=("Microsoft YaHei UI", 10, "bold"),
            tags=("camera_overlay",),
        )
        handle_size = 22
        hx0 = x1 - handle_size - 8
        hy0 = y1 - handle_size - 8
        self._create_rounded_rect(hx0, hy0, x1 - 8, y1 - 8, 7, fill="#0f8f7a", outline="#8de4d1", tags=("camera_overlay",))
        self.preview_canvas.create_line(
            hx0 + 6,
            y1 - 13,
            x1 - 13,
            hy0 + 6,
            fill="#ffffff",
            width=2,
            tags=("camera_overlay",),
        )
        self.preview_canvas.create_line(
            hx0 + 6,
            y1 - 18,
            x1 - 18,
            hy0 + 6,
            fill="#dff4ef",
            width=2,
            tags=("camera_overlay",),
        )

    def _on_preview_press(self, event: tk.Event) -> None:
        if not self.camera_enabled_var.get() or not self.camera_overlay_preview_box:
            return
        x0, y0, x1, y1 = self.camera_overlay_preview_box
        if not (x0 <= event.x <= x1 and y0 <= event.y <= y1):
            return
        near_resize = event.x >= x1 - 38 and event.y >= y1 - 38
        self.camera_overlay_drag_mode = "resize" if near_resize else "move"
        self.camera_overlay_drag_offset = (event.x - x0, event.y - y0)
        self.camera_overlay_anchor = (x0, y0)

    def _on_preview_drag(self, event: tk.Event) -> None:
        if not self.camera_overlay_drag_mode or not self.preview_image_box or not self.camera_overlay_preview_box:
            return
        image_x, image_y, image_width, image_height = self.preview_image_box
        x0, y0, x1, y1 = self.camera_overlay_preview_box

        if self.camera_overlay_drag_mode == "resize":
            desired_width = max(84.0, event.x - x0)
            desired_width = min(desired_width, image_width * 0.62)
            if self.preview_source_size:
                source_width, _source_height = self.preview_source_size
                camera_width = int(round(desired_width / max(1, image_width) * source_width))
                camera_width = max(120, min(720, camera_width))
                self._syncing_camera_controls = True
                try:
                    self.camera_width_var.set(camera_width)
                finally:
                    self._syncing_camera_controls = False
            overlay_width, overlay_height = self._camera_overlay_preview_size()
            max_x = max(1.0, image_width - overlay_width)
            max_y = max(1.0, image_height - overlay_height)
            self.camera_overlay_x_ratio = self._clamp_ratio((x0 - image_x) / max_x)
            self.camera_overlay_y_ratio = self._clamp_ratio((y0 - image_y) / max_y)
        else:
            offset_x, offset_y = self.camera_overlay_drag_offset
            overlay_width = x1 - x0
            overlay_height = y1 - y0
            max_x = max(1.0, image_width - overlay_width)
            max_y = max(1.0, image_height - overlay_height)
            next_x = max(image_x, min(event.x - offset_x, image_x + max_x))
            next_y = max(image_y, min(event.y - offset_y, image_y + max_y))
            self.camera_overlay_x_ratio = self._clamp_ratio((next_x - image_x) / max_x)
            self.camera_overlay_y_ratio = self._clamp_ratio((next_y - image_y) / max_y)

        self._draw_camera_overlay()

    def _on_preview_release(self, _event: tk.Event) -> None:
        self.camera_overlay_drag_mode = None

    def choose_output_root(self) -> None:
        selected = filedialog.askdirectory(initialdir=str(self.output_root), title="选择素材输出目录")
        if selected:
            self.output_root = Path(selected)
            self.output_label.configure(text=str(self.output_root))
            self.log(f"输出目录已设置为：{self.output_root}")

    def open_output_folder(self) -> None:
        target = self.session_dir if self.session_dir and self.session_dir.exists() else self.output_root
        target.mkdir(parents=True, exist_ok=True)
        os.startfile(target)

    def open_final_video_folder(self) -> None:
        if self.final_video_path and self.final_video_path.exists():
            os.startfile(self.final_video_path.parent)
        else:
            self.open_output_folder()

    def copy_final_video_path(self) -> None:
        if not self.final_video_path:
            self.log("还没有最终视频路径可复制")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(str(self.final_video_path))
        self.root.update_idletasks()
        self.status_var.set("最终视频路径已复制，可直接粘贴给 Codex")
        self.log(f"已复制最终视频路径：{self.final_video_path}")

    def start_recording(self) -> None:
        if self.recording or self.saving or self.countdown_active:
            return
        if not ffmpeg_available():
            messagebox.showerror("缺少 FFmpeg", "没有找到 ffmpeg。请安装 FFmpeg，或使用 build-windows.ps1 打包带 FFmpeg 的版本。")
            return

        try:
            self._validate_recording_ready()
        except RuntimeError as exc:
            messagebox.showwarning("无法开始录制", str(exc))
            self.log(f"无法开始录制：{exc}")
            return

        self.stopped_timer_text = "00:00"
        self.start_button.configure(state=DISABLED)
        self.stop_button.configure(state=DISABLED)
        self.status_var.set("准备录制：3 秒后开始")
        self._start_countdown(3)

    def _validate_recording_ready(self) -> None:
        mode = self.capture_mode_var.get()
        if mode == "window" and not self.window_lookup.get(self.window_var.get()):
            raise RuntimeError("请选择一个要录制的窗口。")
        if mode == "region" and not self.selected_region:
            raise RuntimeError("请选择一个要录制的区域。")

    def _start_countdown(self, number: int) -> None:
        self.countdown_active = True
        overlay = tk.Toplevel(self.root)
        self.countdown_window = overlay
        overlay.overrideredirect(True)
        overlay.attributes("-topmost", True)
        try:
            overlay.attributes("-alpha", 0.9)
        except tk.TclError:
            pass
        overlay.configure(bg="#0c1211")
        width, height = 280, 220
        self.root.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - width) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - height) // 2)
        overlay.geometry(f"{width}x{height}+{x}+{y}")
        self.countdown_label = tk.Label(
            overlay,
            text="3",
            bg="#0c1211",
            fg="#ffffff",
            font=("Microsoft YaHei UI", 72, "bold"),
        )
        self.countdown_label.pack(expand=True, fill="both")
        self._countdown_tick(number)

    def _countdown_tick(self, number: int) -> None:
        if not self.countdown_active:
            return
        if number <= 0:
            self._finish_countdown_and_start()
            return
        if self.countdown_label:
            self.countdown_label.configure(text=str(number))
        self.status_var.set(f"准备录制：{number} 秒后开始")
        try:
            winsound.MessageBeep(winsound.MB_OK)
        except RuntimeError:
            pass
        self.root.after(1000, lambda: self._countdown_tick(number - 1))

    def _finish_countdown_and_start(self) -> None:
        self._destroy_countdown()
        try:
            self._start_recording_inner()
        except Exception as exc:  # noqa: BLE001 - surface startup failures in the GUI.
            self._terminate_running_processes()
            self._stop_aux_recorders()
            self._cleanup_process_handles()
            self.recording = False
            self.saving = False
            self.recording_started_at = None
            self._set_recording_icon(False)
            self.start_button.configure(state=NORMAL)
            self.stop_button.configure(state=DISABLED)
            messagebox.showerror("启动失败", str(exc))
            self.log(f"启动失败：{exc}")

    def _destroy_countdown(self) -> None:
        self.countdown_active = False
        overlay = self.countdown_window
        self.countdown_window = None
        self.countdown_label = None
        if overlay:
            try:
                overlay.destroy()
            except tk.TclError:
                pass

    def _start_recording_inner(self) -> None:
        project = safe_slug(self.project_var.get())
        self.session_dir = self.output_root / f"{now_stamp()}-{project}"
        self.session_dir.mkdir(parents=True, exist_ok=False)
        (self.session_dir / "logs").mkdir(exist_ok=True)
        self.manifest_path = self.session_dir / "manifest.json"
        self.processes = []
        self.aux_recorders = []
        self.final_asset = None
        self.final_video_path = None
        self.final_video_var.set("正在准备录制...")
        self.copy_video_button.configure(state=DISABLED)
        self.active_mode = None
        self.active_target_window = None
        self.active_region = None
        self.session_started_at = datetime.now().isoformat(timespec="seconds")
        self.active_project_name = self.project_var.get()

        fps = max(1, int(self.fps_var.get()))
        crf = max(12, min(35, int(self.crf_var.get())))
        draw_mouse = "1" if self.mouse_var.get() else "0"
        mode = self.capture_mode_var.get()
        target_window: WindowInfo | None = None
        target_region: CaptureRegion | None = None
        screen_options: list[str] = []

        if mode == "window":
            target_window = self.window_lookup.get(self.window_var.get())
            if not target_window:
                raise RuntimeError("请选择一个要录制的窗口。")
            screen_input = f"title={target_window.title}"
            screen_label = f"窗口：{target_window.title}"
        elif mode == "region":
            target_region = self.selected_region
            if not target_region:
                raise RuntimeError("请选择一个要录制的区域。")
            screen_input = "desktop"
            screen_options = [
                "-offset_x",
                str(target_region.left),
                "-offset_y",
                str(target_region.top),
                "-video_size",
                f"{target_region.width}x{target_region.height}",
            ]
            screen_label = f"区域：{target_region.display_name}"
        else:
            screen_input = "desktop"
            screen_label = "全屏桌面"

        self.active_mode = mode
        self.active_target_window = target_window
        self.active_region = target_region
        self.active_fps = fps
        self.active_crf = crf
        self.active_draw_mouse = self.mouse_var.get()
        self.active_camera_position = self.camera_position_var.get()
        self.active_camera_width = self._current_camera_width()
        self.active_camera_x_ratio = self._clamp_ratio(self.camera_overlay_x_ratio)
        self.active_camera_y_ratio = self._clamp_ratio(self.camera_overlay_y_ratio)
        self.active_mic_gain = max(1.0, min(10.0, float(self.mic_gain_var.get())))
        self.active_system_gain = max(1.0, min(10.0, float(self.system_gain_var.get())))

        self.processes.append(
            self._build_process(
                role="screen",
                label=screen_label,
                output_name="screen.mp4",
                log_name="screen.log",
                command=[
                    FFMPEG,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "info",
                    "-f",
                    "gdigrab",
                    "-framerate",
                    str(fps),
                    "-draw_mouse",
                    draw_mouse,
                    *screen_options,
                    "-i",
                    screen_input,
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    str(crf),
                    "-pix_fmt",
                    "yuv420p",
                    "screen.mp4",
                ],
            )
        )

        if self.camera_enabled_var.get():
            camera = self.camera_var.get().strip()
            if not camera:
                raise RuntimeError("已勾选摄像头录制，但没有选择摄像头。")
            self.processes.append(
                self._build_process(
                    role="camera",
                    label=camera,
                    output_name="camera.mp4",
                    log_name="camera.log",
                    command=[
                        FFMPEG,
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "info",
                        "-f",
                        "dshow",
                        "-rtbufsize",
                        "512M",
                        "-i",
                        f"video={camera}",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "veryfast",
                        "-crf",
                        str(max(crf, 20)),
                        "-pix_fmt",
                        "yuv420p",
                        "camera.mp4",
                    ],
                )
            )

        if self.mic_enabled_var.get():
            mic = self.mic_var.get().strip()
            if not mic:
                raise RuntimeError("已勾选麦克风录制，但没有选择音频输入。")
            self.processes.append(
                self._build_process(
                    role="microphone",
                    label=mic,
                    output_name="microphone.wav",
                    log_name="microphone.log",
                    command=[
                        FFMPEG,
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "info",
                        "-f",
                        "dshow",
                        "-i",
                        f"audio={mic}",
                        "-ac",
                        "1",
                        "-ar",
                        "48000",
                        "-c:a",
                        "pcm_s16le",
                        "microphone.wav",
                    ],
                )
            )

        if self.system_audio_enabled_var.get() and self.system_meter_device:
            recorder = SounddeviceWavRecorder(
                role="system_audio",
                label=self.system_meter_device.name,
                device=self.system_meter_device,
                output_path=self.session_dir / "system_audio.wav",
            )
            try:
                recorder.start()
                self.aux_recorders.append(recorder)
                self.system_monitor.stop()
                self.log("已启动系统声音独立 WAV 录制")
            except Exception as exc:  # noqa: BLE001
                recorder.error = str(exc)
                self.aux_recorders.append(recorder)
                self.log(f"系统声音录制不可用，已跳过：{exc}")

        self._write_codex_prompt(mode, target_window)
        self._write_manifest(status="starting", mode=mode, target_window=target_window)

        for capture in self.processes:
            capture.log_handle = capture.log_path.open("w", encoding="utf-8", errors="replace")
            capture.process = subprocess.Popen(
                capture.command,
                cwd=str(self.session_dir),
                stdin=subprocess.PIPE,
                stdout=capture.log_handle,
                stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW,
            )
            self.log(f"已启动 {capture.role} 录制：{capture.output_path.name}")

        self.recording = True
        self.recording_started_at = time.monotonic()
        self._set_recording_icon(True)
        self.start_button.configure(state=DISABLED)
        self.stop_button.configure(state=NORMAL)
        self.status_var.set(f"正在录制：{self.session_dir.name}")
        self._write_manifest(status="recording", mode=mode, target_window=target_window)
        play_cue("start")
        threading.Thread(target=self._watch_processes, daemon=True).start()

    def _build_process(
        self,
        role: str,
        label: str,
        output_name: str,
        log_name: str,
        command: list[str],
    ) -> CaptureProcess:
        if not self.session_dir:
            raise RuntimeError("Session directory is not ready.")
        return CaptureProcess(
            role=role,
            label=label,
            output_path=self.session_dir / output_name,
            log_path=self.session_dir / "logs" / log_name,
            command=command,
        )

    def _camera_overlay_expr(self) -> tuple[str, str]:
        x_ratio = self._clamp_ratio(self.active_camera_x_ratio)
        y_ratio = self._clamp_ratio(self.active_camera_y_ratio)
        return f"(W-w)*{x_ratio:.6f}", f"(H-h)*{y_ratio:.6f}"

    def _camera_render_size(self, camera_path: Path) -> tuple[int, int] | None:
        size = probe_video_size(camera_path)
        if not size:
            return None
        source_width, source_height = size
        width = max(120, min(720, int(self.active_camera_width)))
        height = max(2, int(round(width * source_height / max(1, source_width))))
        if height % 2:
            height += 1
        return width, height

    def _create_camera_mask(self, width: int, height: int) -> Path | None:
        if Image is None or not self.session_dir:
            return None
        try:
            mask_path = self.session_dir / "logs" / "camera-rounded-mask.png"
            radius = max(20, min(width, height) // 7)
            mask = Image.new("L", (width, height), 0)
            draw = ImageDraw.Draw(mask)
            draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
            mask.save(mask_path)
            return mask_path
        except Exception as exc:  # noqa: BLE001
            self.log(f"圆角摄像头遮罩生成失败，使用普通画中画：{exc}")
            return None

    def _render_final_video(self) -> None:
        if not self.session_dir:
            return

        screen = self.session_dir / "screen.mp4"
        if not screen.exists() or screen.stat().st_size == 0:
            self.log("没有找到 screen.mp4，跳过最终视频合成")
            return

        project = safe_slug(self.active_project_name or self.session_dir.name)
        output_path = unique_path(self.session_dir / f"{project}.mp4")
        log_path = self.session_dir / "logs" / "final-render.log"

        inputs: list[Path] = [screen]
        camera_path = self.session_dir / "camera.mp4"
        camera_size: tuple[int, int] | None = None
        camera_mask_index: int | None = None
        if camera_path.exists() and camera_path.stat().st_size > 0:
            camera_index = len(inputs)
            inputs.append(camera_path)
            camera_size = self._camera_render_size(camera_path)
            if camera_size:
                mask_path = self._create_camera_mask(*camera_size)
                if mask_path:
                    camera_mask_index = len(inputs)
                    inputs.append(mask_path)
        else:
            camera_index = None

        audio_sources: list[tuple[int, str]] = []
        for audio_name in ["microphone.wav", "system_audio.wav"]:
            audio_path = self.session_dir / audio_name
            if audio_path.exists() and audio_path.stat().st_size > 44:
                audio_sources.append((len(inputs), audio_name))
                inputs.append(audio_path)

        cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "info"]
        for index, path in enumerate(inputs):
            if camera_mask_index is not None and index == camera_mask_index:
                cmd.extend(["-loop", "1"])
            cmd.extend(["-i", str(path)])

        filter_parts: list[str] = []
        video_map = "0:v:0"
        if camera_index is not None:
            x_expr, y_expr = self._camera_overlay_expr()
            if camera_mask_index is not None and camera_size:
                camera_width, camera_height = camera_size
                filter_parts.append(f"[{camera_index}:v]scale={camera_width}:{camera_height},format=rgba[camraw]")
                filter_parts.append(f"[{camera_mask_index}:v]format=gray[mask]")
                filter_parts.append("[camraw][mask]alphamerge[cam]")
            else:
                filter_parts.append(f"[{camera_index}:v]scale={self.active_camera_width}:-2[cam]")
            filter_parts.append(f"[0:v][cam]overlay={x_expr}:{y_expr}[vout]")
            video_map = "[vout]"

        audio_map: str | None = None
        if audio_sources:
            audio_labels = []
            for idx, (audio_index, audio_name) in enumerate(audio_sources):
                label = f"a{idx}"
                audio_labels.append(f"[{label}]")
                if audio_name == "microphone.wav":
                    filter_parts.append(
                        f"[{audio_index}:a]"
                        f"highpass=f=80,volume={self.active_mic_gain:.2f},"
                        "dynaudnorm=f=150:g=15:p=0.95,"
                        "alimiter=limit=0.95,"
                        f"aresample=async=1:first_pts=0[{label}]"
                    )
                else:
                    filter_parts.append(
                        f"[{audio_index}:a]"
                        f"volume={self.active_system_gain:.2f},"
                        "dynaudnorm=f=150:g=13:p=0.92,"
                        "alimiter=limit=0.95,"
                        f"aresample=async=1:first_pts=0[{label}]"
                    )
            if len(audio_labels) == 1:
                filter_parts.append(f"{audio_labels[0]}loudnorm=I=-16:LRA=11:TP=-1.5,alimiter=limit=0.95[aout]")
            else:
                filter_parts.append(
                    "".join(audio_labels)
                    + f"amix=inputs={len(audio_labels)}:duration=longest:dropout_transition=0:normalize=0,"
                    "loudnorm=I=-16:LRA=11:TP=-1.5,"
                    "alimiter=limit=0.95[aout]"
                )
            audio_map = "[aout]"

        if filter_parts:
            cmd.extend(["-filter_complex", ";".join(filter_parts)])

        cmd.extend(["-map", video_map])
        if audio_map:
            cmd.extend(["-map", audio_map])

        if camera_index is None:
            cmd.extend(["-c:v", "copy"])
        else:
            cmd.extend([
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                str(self.active_crf),
                "-pix_fmt",
                "yuv420p",
            ])
        if audio_map:
            cmd.extend(["-c:a", "aac", "-b:a", "192k", "-shortest"])
        cmd.append(str(output_path))

        asset = CaptureProcess(
            role="final_video",
            label="最终视频",
            output_path=output_path,
            log_path=log_path,
            command=cmd,
        )
        self.final_asset = asset
        self.final_video_path = output_path
        asset.started_at = datetime.now().isoformat(timespec="seconds")
        with log_path.open("w", encoding="utf-8", errors="replace") as log_handle:
            result = subprocess.run(
                cmd,
                cwd=str(self.session_dir),
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                text=True,
                creationflags=CREATE_NO_WINDOW,
            )
        asset.return_code = result.returncode
        asset.stopped_at = datetime.now().isoformat(timespec="seconds")
        if result.returncode != 0:
            asset.error = "最终视频合成失败，请查看 logs/final-render.log"
            self.log(asset.error)
            return

        self.log(f"最终视频已生成：{output_path.name}")

    def stop_recording(self) -> None:
        if not self.recording:
            return
        if self.recording_started_at:
            elapsed = max(0, int(time.monotonic() - self.recording_started_at))
            self.stopped_timer_text = f"{elapsed // 60:02d}:{elapsed % 60:02d}"
        self.recording = False
        self.saving = True
        self._set_recording_icon(False)
        self.stop_button.configure(state=DISABLED)
        self.start_button.configure(state=DISABLED)
        self.status_var.set("已停止录制，正在保存最终视频...")
        self._signal_ffmpeg_stop()
        threading.Thread(target=self._stop_recording_worker, daemon=True).start()

    def _signal_ffmpeg_stop(self) -> None:
        for capture in self.processes:
            proc = capture.process
            if proc and proc.poll() is None and proc.stdin:
                try:
                    proc.stdin.write(b"q\n")
                    proc.stdin.flush()
                except OSError:
                    pass

    def _stop_recording_worker(self) -> None:
        self.log("正在通知 FFmpeg 保存文件...")
        self._signal_ffmpeg_stop()

        for capture in self.processes:
            proc = capture.process
            if not proc:
                continue
            try:
                proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                self.log(f"{capture.role} 未及时退出，正在终止进程")
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            capture.return_code = proc.returncode
            capture.stopped_at = datetime.now().isoformat(timespec="seconds")

        self._stop_aux_recorders()
        self._cleanup_process_handles()
        self.log("正在生成最终视频...")
        self._render_final_video()
        self._write_codex_prompt(self.active_mode or "desktop", self.active_target_window)
        self._write_manifest(
            status="stopped",
            mode=self.active_mode or "desktop",
            target_window=self.active_target_window,
        )
        self._cleanup_successful_session()
        self.recording = False
        self.saving = False
        self.recording_started_at = None
        self.log("录制已停止，素材清单已更新")
        self._queue_ui(self._recording_stopped_ui)

    def _watch_processes(self) -> None:
        while self.recording:
            time.sleep(1)
            failed = []
            for capture in self.processes:
                proc = capture.process
                if proc and proc.poll() is not None and proc.returncode not in (0, None):
                    failed.append(f"{capture.role}={proc.returncode}")
            if failed:
                self.log("检测到录制进程退出：" + ", ".join(failed))
                self._queue_ui(self.stop_recording)
                return

    def _recording_stopped_ui(self) -> None:
        self._set_recording_icon(False)
        self.start_button.configure(state=NORMAL)
        self.stop_button.configure(state=DISABLED)
        self.restart_audio_monitors()
        if self.session_dir:
            if self.final_video_path and self.final_video_path.exists():
                self.final_video_var.set(str(self.final_video_path))
                self.copy_video_button.configure(state=NORMAL)
                self.status_var.set("最终视频已生成，路径可复制")
            else:
                self.final_video_var.set("最终视频生成失败，请查看日志")
                self.status_var.set(f"素材已保存：{self.session_dir}")
            play_cue("stop")
            try:
                os.startfile(self.session_dir)
            except OSError:
                pass
            messagebox.showinfo("录制完成", f"已打开输出文件夹：\n{self.session_dir}")
        else:
            self.status_var.set("已停止")

    def _cleanup_process_handles(self) -> None:
        for capture in self.processes:
            if capture.log_handle:
                try:
                    capture.log_handle.close()
                except OSError:
                    pass
                capture.log_handle = None

    def _terminate_running_processes(self) -> None:
        for capture in self.processes:
            proc = capture.process
            if not proc or proc.poll() is not None:
                continue
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                    proc.wait(timeout=3)
                except OSError:
                    pass
            capture.return_code = proc.returncode
            capture.stopped_at = datetime.now().isoformat(timespec="seconds")

    def _stop_aux_recorders(self) -> None:
        for recorder in self.aux_recorders:
            if recorder.return_code is not None:
                continue
            try:
                recorder.stop()
            except Exception as exc:  # noqa: BLE001
                recorder.error = str(exc)
                recorder.return_code = 1
                recorder.stopped_at = datetime.now().isoformat(timespec="seconds")

    def _final_video_ready(self) -> bool:
        return bool(
            self.final_asset
            and self.final_asset.return_code == 0
            and self.final_video_path
            and self.final_video_path.exists()
            and self.final_video_path.stat().st_size > 0
        )

    def _cleanup_successful_session(self) -> None:
        if not self.session_dir or not self._final_video_ready():
            return
        for name in [
            "screen.mp4",
            "camera.mp4",
            "microphone.wav",
            "system_audio.wav",
            "manifest.json",
            "codex_edit_prompt.md",
        ]:
            path = self.session_dir / name
            if path.exists() and path.resolve() != self.final_video_path.resolve():
                try:
                    path.unlink()
                except OSError as exc:
                    self.log(f"临时文件清理失败：{path.name} - {exc}")
        logs_dir = self.session_dir / "logs"
        if logs_dir.exists():
            try:
                shutil.rmtree(logs_dir)
            except OSError as exc:
                self.log(f"日志目录清理失败：{exc}")
        self.log("已清理临时素材，输出目录只保留最终视频")

    def _manifest_assets(self) -> list[dict]:
        if not self.session_dir:
            return []
        assets = []
        if self.final_asset:
            assets.append(self.final_asset.to_asset(self.session_dir))
        assets.extend(capture.to_asset(self.session_dir) for capture in self.processes)
        assets.extend(recorder.to_asset(self.session_dir) for recorder in self.aux_recorders)
        return assets

    def _write_manifest(self, status: str, mode: str, target_window: WindowInfo | None) -> None:
        if not self.session_dir or not self.manifest_path:
            return

        data = {
            "schema": "codex-desktop-recorder.v2",
            "status": status,
            "project_name": self.active_project_name,
            "session_dir": str(self.session_dir),
            "created_at": self.session_started_at,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "capture": {
                "mode": mode,
                "target_window": {
                    "title": target_window.title,
                    "hwnd": target_window.hwnd,
                    "left": target_window.left,
                    "top": target_window.top,
                    "right": target_window.right,
                    "bottom": target_window.bottom,
                    "width": target_window.width,
                    "height": target_window.height,
                }
                if target_window
                else None,
                "target_region": {
                    "left": self.active_region.left,
                    "top": self.active_region.top,
                    "right": self.active_region.right,
                    "bottom": self.active_region.bottom,
                    "width": self.active_region.width,
                    "height": self.active_region.height,
                }
                if self.active_region
                else None,
                "fps": self.active_fps,
                "crf": self.active_crf,
                "draw_mouse": self.active_draw_mouse,
            },
            "assets": self._manifest_assets(),
            "codex_editing": {
                "final_video": self.final_video_path.name if self.final_video_path else None,
                "base_track": "screen.mp4",
                "recommended_audio": "microphone.wav",
                "system_audio": "system_audio.wav",
                "camera_overlay": "camera.mp4",
                "prompt_file": "codex_edit_prompt.md",
                "notes": [
                    "Use final_video first. Successful sessions keep only the final MP4 by default.",
                    "Use the manifest timestamps and durations when aligning tracks.",
                    "If system_audio.wav is missing or silent, the Windows machine did not provide a usable loopback input.",
                ],
            },
        }
        self.manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _write_codex_prompt(self, mode: str, target_window: WindowInfo | None) -> None:
        if not self.session_dir:
            return
        if target_window:
            target = target_window.title
        elif self.active_region:
            target = f"区域 {self.active_region.display_name}"
        else:
            target = "全屏桌面"
        final_video_name = self.final_video_path.name if self.final_video_path else f"{safe_slug(self.active_project_name or 'recording')}.mp4"
        prompt = f"""# Codex 剪辑提示

本文件夹是一批录屏素材，请先读取 `manifest.json`。

- 最终视频：`{final_video_name}`，优先使用这个文件
- 原始主画面：`screen.mp4`
- 摄像头原始轨：`camera.mp4`，如存在已经按预览位置合成到最终视频
- 麦克风原始音频：`microphone.wav`
- 系统声音原始音频：`system_audio.wav`
- 录制范围：{target}
- 录制模式：{mode}

剪辑时请优先保证口播清晰、画面节奏紧凑；可以去掉开头/结尾的等待时间，保留关键操作步骤。
"""
        (self.session_dir / "codex_edit_prompt.md").write_text(prompt, encoding="utf-8")

    def _on_close(self) -> None:
        if self.countdown_active:
            self._destroy_countdown()
            self.start_button.configure(state=NORMAL)
            self.status_var.set("已取消录制倒计时")
            return
        if self.recording:
            should_stop = messagebox.askyesno("正在录制", "当前正在录制，是否停止并退出？")
            if not should_stop:
                return
            self.stop_recording()
            self.root.after(1500, self._on_close)
            return
        if self.saving:
            messagebox.showinfo("正在保存", "最终视频正在保存，请稍等几秒后再关闭。")
            return
        self.mic_monitor.stop()
        self.system_monitor.stop()
        self._stop_aux_recorders()
        self.root.destroy()


def main() -> None:
    DEFAULT_OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    root = tk.Tk()
    app = RecorderApp(root)
    if not ffmpeg_available():
        app.log("未检测到 FFmpeg，录制按钮会在启动时提示安装。")
    root.mainloop()


if __name__ == "__main__":
    main()
