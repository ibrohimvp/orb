"""Orb - full manual control of a phone camera (Android or iPhone) from the PC.

The Orb phone app runs on the phone. This program connects to it over USB on two channels:
an H.264 video stream and a JSON control channel. Android: through adb forward.
iPhone: through Apple's usbmuxd (Apple Devices / iTunes), straight to the app's TCP ports.
"""
import json
import math
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
from PySide6.QtCore import QPoint, QPointF, QProcess, QRectF, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut, QTransform
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QButtonGroup, QComboBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
    QLabel, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPushButton, QRadioButton, QScrollArea,
    QSizePolicy, QSlider, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

import usbmux
from i18n import LANGS, lang, set_lang, tr, tr_phone

VERSION = "0.4"
FROZEN = getattr(sys, "frozen", False)
# APP_DIR: program files (adb, apk, icon). DATA_DIR: settings.
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
RES_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
if (APP_DIR / "portable.txt").exists():
    DATA_DIR = APP_DIR / "data"
elif FROZEN:
    DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "Orb"
    _old = DATA_DIR.parent / "ProCam"  # carry over settings saved under the old name
    if not DATA_DIR.exists() and _old.is_dir():
        shutil.copytree(_old, DATA_DIR)
else:
    DATA_DIR = APP_DIR
DATA_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE = DATA_DIR / "config.json"
PRESETS_FILE = DATA_DIR / "presets.json"
VIDEO_PORT, CTRL_PORT = 27183, 27184
PKG = "uz.procam"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# --------------------------------------------------------------------------- adb


def find_adb():
    env = os.environ.get("ORB_ADB")
    if env and Path(env).exists():
        return env
    for base in (APP_DIR, RES_DIR):
        bundled = base / "adb" / ("adb.exe" if os.name == "nt" else "adb")
        if bundled.exists():
            return str(bundled)
    p = shutil.which("adb")
    if p:
        return p
    cand = Path.home() / "Android" / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")
    return str(cand) if cand.exists() else None


def adb(*args, timeout=15):
    exe = find_adb()
    if not exe:
        return 1, tr("adb not found")
    try:
        r = subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW)
        return r.returncode, (r.stdout + r.stderr).strip()
    except Exception as e:  # noqa: BLE001
        return 1, str(e)


# How to reach the phone: ("adb", None) - localhost ports forwarded by adb, ("ios", device id) - usbmuxd.
LINK = ("adb", None)


def open_channel(port, timeout=3):
    kind, dev = LINK
    if kind == "ios":
        return usbmux.connect(dev, port, timeout)
    return socket.create_connection(("127.0.0.1", port), timeout=timeout)


def prepare_phone():
    """Checks that a phone is connected, forwards the ports and starts the phone service."""
    global LINK
    if os.environ.get("ORB_NO_ADB"):
        LINK = ("adb", None)
        return True, "adb skipped"
    iphones = usbmux.devices()
    if iphones:
        LINK = ("ios", iphones[0][0])
        return True, tr("Phone ready")
    LINK = ("adb", None)
    adb("start-server", timeout=30)  # the first adb start can take a few seconds
    code, out = adb("get-state", timeout=8)
    if code != 0 or "device" not in out:
        if "unauthorized" in out:
            return False, tr("Allow USB debugging on the phone")
        return False, tr("Phone not found. Android: check the USB cable and USB debugging. iPhone: install Apple Devices (or iTunes) and tap Trust on the phone")
    code, out = adb("shell", "pm", "path", PKG)
    if "package:" not in out:
        return False, tr("Orb app is not installed on the phone: install it from the Files section")
    adb("forward", f"tcp:{VIDEO_PORT}", "localabstract:procam_video")
    adb("forward", f"tcp:{CTRL_PORT}", "localabstract:procam_ctrl")
    code, out = adb("shell", "dumpsys", "activity", "services", f"{PKG}/.CamService")
    if "ServiceRecord" not in out:
        adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity")
        time.sleep(1.5)
    return True, tr("Phone ready")


# --------------------------------------------------------------------------- helpers

ISO_STOPS = [25, 32, 40, 50, 64, 80, 100, 125, 160, 200, 250, 320, 400, 500, 640, 800, 1000, 1250, 1600,
             2000, 2500, 3200, 4000, 5000, 6400, 8000, 10000, 12800]
SHUTTER_STOPS = [1 / 16000, 1 / 12800, 1 / 10000, 1 / 8000, 1 / 6400, 1 / 5000, 1 / 4000, 1 / 3200, 1 / 2500,
                 1 / 2000, 1 / 1600, 1 / 1250, 1 / 1000, 1 / 800, 1 / 640, 1 / 500, 1 / 400, 1 / 320, 1 / 250,
                 1 / 200, 1 / 160, 1 / 125, 1 / 100, 1 / 80, 1 / 60, 1 / 50, 1 / 40, 1 / 30, 1 / 25, 1 / 20,
                 1 / 15, 1 / 13, 1 / 10, 1 / 8, 1 / 6, 1 / 5, 1 / 4, 0.3, 0.4, 0.5, 0.6, 0.8, 1, 1.3, 1.6, 2, 2.5,
                 3.2, 4, 5, 6, 8, 10, 13, 15, 20, 25, 30, 32]


def fmt_shutter(ns):
    s = ns / 1e9
    if s >= 0.3:
        return f"{s:.1f} s".replace(".0 s", " s")
    return f"1/{round(1 / s)}"


def fmt_focus(d):
    if d is None:
        return "-"
    if d <= 0.01:
        return "∞"
    m = 1.0 / d
    return f"{m * 100:.0f} cm" if m < 1 else f"{m:.1f} m"


AWB_MODES = [("auto", "Auto"), ("daylight", "Daylight (~5500K)"), ("cloudy", "Cloudy (~6500K)"),
             ("shade", "Shade (~7500K)"), ("twilight", "Twilight"), ("fluorescent", "Fluorescent (~4000K)"),
             ("warm_fluorescent", "Warm fluorescent (~3000K)"), ("incandescent", "Incandescent (~2700K)"),
             ("manual", "Kelvin (manual)")]
AWB_CODE = {"off": 0, "auto": 1, "incandescent": 2, "fluorescent": 3, "warm_fluorescent": 4, "daylight": 5,
            "cloudy": 6, "twilight": 7, "shade": 8}
AF_STATE = {0: "", 1: "searching", 2: "in focus", 3: "searching", 4: "in focus", 5: "not found", 6: "not found"}


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def save_json(path, data):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def camera_label(cam, cams):
    if cam.get("kind"):
        name = cam["kind"]
    elif cam.get("facing") == "front":
        name = "Front"
    else:
        backs = [c for c in cams if c.get("facing") == "back" and not c.get("logical")]
        main = max(backs, key=lambda c: c["pixels"][0] * c["pixels"][1]) if backs else None
        if main and cam["id"] == main["id"]:
            name = "Main"
        elif main and cam.get("focal", 0) < main.get("focal", 0) * 0.5 and cam.get("min_focus", 0) == 0 \
                and cam["pixels"][0] * cam["pixels"][1] > 4_000_000:
            name = "Ultra wide"
        elif cam.get("min_focus", 0) >= 14:
            name = "Macro"
        elif cam.get("logical"):
            name = "Logical"
        else:
            name = "Depth/auxiliary"
    mp = cam["pixels"][0] * cam["pixels"][1] / 1e6 if cam.get("pixels") else 0
    if cam.get("focal_eq"):   # iPhone: 35 mm equivalent
        return f"{tr(name)} · {mp:.0f} MP · {cam.get('focal', 0):.0f} mm"
    return f"{tr(name)} · {mp:.0f} MP · {cam.get('focal', 0):.2f} mm"


# --------------------------------------------------------------------------- network


class IdleTimeout(Exception):
    pass


def recv_exact(sock, n, allow_idle=False):
    buf = bytearray(n)
    view = memoryview(buf)
    got = 0
    idle = 0
    while got < n:
        try:
            k = sock.recv_into(view[got:], n - got)
        except socket.timeout:
            if got == 0 and allow_idle:
                raise IdleTimeout()
            idle += 1
            if idle > 10:
                raise ConnectionError("vaqt tugadi")
            continue
        if k == 0:
            raise ConnectionError("uzildi")
        got += k
    return bytes(buf)


class ControlClient(QThread):
    message = Signal(dict)
    file_received = Signal(str, bytes)
    link = Signal(bool, str)

    def __init__(self):
        super().__init__()
        self.running = True
        self.sock = None
        self.lock = threading.Lock()

    def send(self, obj):
        data = (json.dumps(obj) + "\n").encode()
        with self.lock:
            if self.sock is None:
                return False
            try:
                self.sock.sendall(data)
                return True
            except OSError:
                return False

    def stop(self):
        self.running = False
        with self.lock:
            if self.sock:
                try:
                    self.sock.close()
                except OSError:
                    pass

    def run(self):
        last_msg = None
        while self.running:
            ok, msg = prepare_phone()
            if not ok:
                if msg != last_msg:
                    self.link.emit(False, msg)
                    last_msg = msg
                time.sleep(2)
                continue
            try:
                s = open_channel(CTRL_PORT)
            except OSError:
                if LINK[0] == "ios":
                    msg = tr("iPhone found: open the Orb app on it and keep it on the screen")
                    if msg != last_msg:
                        self.link.emit(False, msg)
                        last_msg = msg
                time.sleep(1)
                continue
            s.settimeout(None)
            f = s.makefile("rb")
            with self.lock:
                self.sock = s
            self.send({"cmd": "hello"})
            connected = False
            try:
                while self.running:
                    line = f.readline()
                    if not line:
                        break
                    try:
                        m = json.loads(line)
                    except ValueError:
                        continue
                    if not connected:
                        connected = True
                        last_msg = None
                        self.link.emit(True, tr("Connected"))
                    if m.get("type") == "file":
                        data = f.read(int(m["size"]))
                        if len(data) != int(m["size"]):
                            break
                        self.file_received.emit(m["name"], data)
                    else:
                        self.message.emit(m)
            except OSError:
                pass
            with self.lock:
                self.sock = None
            try:
                s.close()
            except OSError:
                pass
            if connected:
                self.link.emit(False, tr("Connection lost, reconnecting..."))
                last_msg = None
            time.sleep(1)


class Recorder:
    """Writes the phone's H.264 packets to MP4 without re-encoding; adds sound as AAC when present."""

    def __init__(self, path, w, h, csd, audio_fmt=None):
        self.path = path
        self.out = av.open(str(path), "w")
        self.st = self.out.add_stream("h264", rate=30)
        self.st.codec_context.width = w
        self.st.codec_context.height = h
        self.st.codec_context.pix_fmt = "yuv420p"
        self.st.time_base = Fraction(1, 1_000_000)
        self.st.codec_context.extradata = csd
        self.ast = None
        if audio_fmt:
            rate, ch = audio_fmt
            self.rate, self.ch = rate, ch
            self.layout = "stereo" if ch == 2 else "mono"
            self.ast = self.out.add_stream("aac", rate=rate, layout=self.layout)
            self.ast.codec_context.bit_rate = 192_000 if ch == 2 else 128_000
            self.ast.time_base = Fraction(1, rate)
            self.abuf = np.zeros((ch, 0), np.float32)
            self.a_next = None
        self.t0 = None
        self.last = -1
        self.first_rel = None

    def write(self, data, pts_us, key):
        if self.t0 is None:
            if not key:
                return
            self.t0 = pts_us
        t = pts_us - self.t0
        if t <= self.last:
            t = self.last + 1
        self.last = t
        p = av.Packet(data)
        p.pts = p.dts = t
        p.time_base = Fraction(1, 1_000_000)
        p.stream = self.st
        p.is_keyframe = key
        self.out.mux(p)

    def write_audio(self, pts_us, samples):
        """samples: (n, channels) float32 in -1..1. Nothing is written before the first video frame."""
        if self.ast is None or self.t0 is None or samples.shape[1] != self.ch:
            return
        if self.a_next is None:
            rel = pts_us - self.t0
            self.first_rel = rel
            if abs(rel) > 5_000_000:   # phone clocks disagree: align sound with the start of the video
                rel = 0
            start = int(round(rel * self.rate / 1e6))
            if start < 0:
                samples = samples[-start:]
                start = 0
                if not len(samples):
                    return
            self.a_next = start
        self.abuf = np.concatenate([self.abuf, samples.T.astype(np.float32)], axis=1)
        n = self.ast.codec_context.frame_size or 1024
        while self.abuf.shape[1] >= n:
            chunk = np.ascontiguousarray(self.abuf[:, :n])
            self.abuf = self.abuf[:, n:]
            fr = av.AudioFrame.from_ndarray(chunk, format="fltp", layout=self.layout)
            fr.sample_rate = self.rate
            fr.pts = self.a_next
            fr.time_base = Fraction(1, self.rate)
            self.a_next += n
            for pkt in self.ast.encode(fr):
                self.out.mux(pkt)

    def close(self):
        try:
            if self.ast is not None:
                for pkt in self.ast.encode(None):
                    self.out.mux(pkt)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.out.close()
        except Exception:  # noqa: BLE001
            pass


class Ring:
    """Small ring buffer for audio output (stereo float32)."""

    def __init__(self, rate=48000, seconds=2):
        self.buf = np.zeros((rate * seconds, 2), np.float32)
        self.r = self.w = self.fill = 0
        self.rate = rate
        self.lock = threading.Lock()
        self.primed = False

    def write(self, x):
        if x.shape[1] == 1:
            x = np.repeat(x, 2, axis=1)
        n = len(x)
        size = len(self.buf)
        with self.lock:
            if self.fill + n > size:
                drop = self.fill + n - size
                self.r = (self.r + drop) % size
                self.fill -= drop
            end = self.w + n
            if end <= size:
                self.buf[self.w:end] = x
            else:
                k = size - self.w
                self.buf[self.w:] = x[:k]
                self.buf[:n - k] = x[k:]
            self.w = end % size
            self.fill += n
            # if latency grows past 250 ms, drop back to 80 ms
            limit, keep = int(self.rate * 0.25), int(self.rate * 0.08)
            if self.fill > limit:
                drop = self.fill - keep
                self.r = (self.r + drop) % size
                self.fill = keep

    def read(self, out):
        n = len(out)
        size = len(self.buf)
        with self.lock:
            if not self.primed:
                if self.fill < int(self.rate * 0.06):
                    out.fill(0)
                    return
                self.primed = True
            k = min(n, self.fill)
            end = self.r + k
            if end <= size:
                out[:k] = self.buf[self.r:end]
            else:
                m = size - self.r
                out[:m] = self.buf[self.r:]
                out[m:k] = self.buf[:k - m]
            self.r = end % size
            self.fill -= k
            if k < n:
                out[k:] = 0
                self.primed = False

    def clear(self):
        with self.lock:
            self.r = self.w = self.fill = 0
            self.primed = False


def output_devices():
    """Windows audio output devices (WASAPI): [(index, name)]."""
    try:
        import sounddevice as sd
        apis = sd.query_hostapis()
        api = next((i for i, a in enumerate(apis) if "WASAPI" in a["name"]), sd.default.hostapi)
        out = []
        for i, d in enumerate(sd.query_devices()):
            if d["hostapi"] == api and d["max_output_channels"] > 0:
                out.append((i, d["name"]))
        default = apis[api].get("default_output_device", -1)
        return out, default
    except Exception:  # noqa: BLE001
        return [], -1


class AudioEngine:
    """Phone audio: level metering, gain, output to speakers / virtual mic, and samples for recording."""

    def __init__(self):
        self.rate, self.ch = 0, 0
        self.gain = 1.0
        self.mute = False
        self.level = (-90.0, -90.0)   # (peak dBFS, rms dBFS)
        self.level_t = 0
        self.clip_t = 0
        self.outputs = {}            # "monitor"/"vmic" -> (stream, ring, device)
        self.lock = threading.Lock()
        self.error = None

    def set_format(self, rate, ch):
        self.rate, self.ch = rate, ch

    def process(self, data):
        a = np.frombuffer(data, dtype="<i2")
        ch = self.ch or 1
        a = a[: len(a) // ch * ch].reshape(-1, ch).astype(np.float32) / 32768.0
        if self.gain != 1.0:
            a = a * self.gain
        peak = float(np.abs(a).max()) if len(a) else 0.0
        if peak >= 0.999:
            self.clip_t = time.time()
        np.clip(a, -1.0, 1.0, out=a)
        rms = float(np.sqrt(np.mean(a * a))) if len(a) else 0.0
        db = lambda v: 20 * math.log10(v) if v > 1e-5 else -90.0  # noqa: E731
        self.level = (db(min(peak, 1.0)), db(rms))
        self.level_t = time.time()
        if self.mute:
            a = np.zeros_like(a)
        with self.lock:
            for _stream, ring, _dev in self.outputs.values():
                ring.write(a)
        return a

    def set_output(self, kind, device):
        """kind: "monitor" or "vmic"; device: sounddevice index, or None to turn it off."""
        with self.lock:
            old = self.outputs.pop(kind, None)
        if old:
            try:
                old[0].stop()
                old[0].close()
            except Exception:  # noqa: BLE001
                pass
        if device is None:
            return None
        try:
            import sounddevice as sd
            ring = Ring(48000)

            def cb(outdata, frames, _time, _status):
                ring.read(outdata)

            extra = None
            try:
                if "WASAPI" in sd.query_hostapis(sd.query_devices(device)["hostapi"])["name"]:
                    extra = sd.WasapiSettings(auto_convert=True)
            except Exception:  # noqa: BLE001
                pass
            st = sd.OutputStream(samplerate=48000, channels=2, dtype="float32", device=device, callback=cb,
                                 latency="low", blocksize=480, extra_settings=extra)
            st.start()
            with self.lock:
                self.outputs[kind] = (st, ring, device)
            return None
        except Exception as e:  # noqa: BLE001
            return str(e)

    def close(self):
        for k in list(self.outputs):
            self.set_output(k, None)

class VideoClient(QThread):
    frame_ready = Signal()
    info = Signal(dict)
    vcam_status = Signal(str)
    record_status = Signal(str)

    def __init__(self, opts, audio):
        super().__init__()
        self.opts = opts
        self.audio = audio
        self.audio_fmt = None
        self.audio_seen = 0
        self.running = True
        self.latest = None
        self.pending = False
        self.lock = threading.Lock()
        self.size = (0, 0)
        self.csd = None
        self.rec = None
        self.rec_request = None   # ("start", path) | ("stop",)
        self.vcam = None
        self.bytes = 0
        self.frames = 0
        self.t_stat = time.time()
        self.last_hist = 0
        self.sock = None

    def take(self):
        with self.lock:
            p = self.latest
            self.pending = False
        return p

    def stop(self):
        self.running = False
        s = self.sock
        if s:
            try:
                s.close()
            except OSError:
                pass

    def new_decoder(self):
        codec = av.CodecContext.create("h264", "r")
        w, h = self.size
        if w * h > 2_500_000:
            codec.thread_type = "AUTO"
            codec.thread_count = 4
        else:
            codec.thread_type = "SLICE"
        try:
            codec.flags |= av.codec.context.Flags.low_delay
        except Exception:  # noqa: BLE001
            pass
        return codec

    def run(self):
        while self.running:
            try:
                s = open_channel(VIDEO_PORT)
            except OSError:
                time.sleep(1)
                continue
            self.sock = s
            s.settimeout(2)
            codec = None
            got_key = False
            try:
                while self.running:
                    self.handle_record_request()
                    try:
                        t = recv_exact(s, 1, allow_idle=True)[0]
                    except IdleTimeout:
                        continue
                    if t == 4:
                        w, h = struct.unpack(">ii", recv_exact(s, 8))
                        self.size = (w, h)
                        codec = self.new_decoder()
                        got_key = False
                        self.csd = None
                        self.stop_record(tr("Video size changed, recording stopped"))
                        continue
                    if t == 6:
                        rate, ch = struct.unpack(">ii", recv_exact(s, 8))
                        self.audio_fmt = (rate, ch)
                        self.audio.set_format(rate, ch)
                        continue
                    pts, n = struct.unpack(">qi", recv_exact(s, 12))
                    data = recv_exact(s, n)
                    if t == 5:
                        self.audio_seen = time.time()
                        self.last_apts = pts
                        samples = self.audio.process(data)
                        if self.rec is not None and self.opts.get("rec_audio", True):
                            try:
                                self.rec.write_audio(pts, samples)
                            except Exception as e:  # noqa: BLE001
                                self.stop_record(tr("Recording error: {e}", e=e))
                        continue
                    self.bytes += n + 13
                    if codec is None:
                        codec = self.new_decoder()
                    if t == 1:
                        self.csd = data
                        self.decode(codec, data, pts)
                        continue
                    key = t == 3
                    self.last_vpts = pts
                    if key:
                        got_key = True
                    if not got_key:
                        continue
                    if self.rec is not None:
                        try:
                            self.rec.write(data, pts, key)
                        except Exception as e:  # noqa: BLE001
                            self.stop_record(tr("Recording error: {e}", e=e))
                    self.decode(codec, data, pts)
            except (OSError, ConnectionError):
                pass
            self.sock = None
            try:
                s.close()
            except OSError:
                pass
            time.sleep(0.5)
        self.stop_record(None)
        self.close_vcam()

    # --- recording
    def handle_record_request(self):
        req = self.rec_request
        if req is None:
            return
        self.rec_request = None
        if req[0] == "start":
            if self.csd is None or self.size[0] == 0:
                self.record_status.emit(tr("No video yet"))
                return
            try:
                fmt = self.audio_fmt if (self.opts.get("rec_audio", True) and time.time() - self.audio_seen < 1) else None
                self.rec = Recorder(req[1], self.size[0], self.size[1], self.csd, fmt)
                self.record_status.emit(f"REC: {Path(req[1]).name}")
            except Exception as e:  # noqa: BLE001
                self.rec = None
                self.record_status.emit(tr("Could not record: {e}", e=e))
        else:
            self.stop_record("stop")

    def stop_record(self, why):
        if self.rec is None:
            return
        r = self.rec
        self.rec = None
        self.last_audio_rel = r.first_rel
        r.close()
        if why == "stop":
            self.record_status.emit(tr("Saved: {name}", name=Path(r.path).name))
        elif why:
            self.record_status.emit(why)

    # --- decoding and analysis
    def decode(self, codec, data, pts):
        try:
            frames = codec.decode(av.Packet(data))
        except av.error.FFmpegError:
            return
        for fr in frames:
            self.on_frame(fr)

    def on_frame(self, fr):
        rgb = fr.to_ndarray(format="rgb24")
        h, w, _ = rgb.shape
        o = self.opts
        payload = {"rgb": rgb, "w": w, "h": h}
        # downscaled copy for analysis
        step = max(1, w // 960)
        small = rgb[::step, ::step]
        hist_due = o.get("hist") and time.time() - self.last_hist > 0.15
        if o.get("peaking") or o.get("zebra") or hist_due:
            luma = (small[..., 0] * 0.299 + small[..., 1] * 0.587 + small[..., 2] * 0.114).astype(np.float32)
            if o.get("peaking"):
                gx = np.abs(np.diff(luma, axis=1, append=luma[:, -1:]))
                gy = np.abs(np.diff(luma, axis=0, append=luma[-1:, :]))
                mask = (gx + gy) > float(o.get("peak_thresh", 40))
                ov = np.zeros(mask.shape + (4,), np.uint8)
                c = o.get("peak_color", (255, 40, 40))
                ov[mask] = (c[0], c[1], c[2], 255)
                payload["peak"] = QImage(ov.data, ov.shape[1], ov.shape[0], ov.shape[1] * 4,
                                         QImage.Format.Format_RGBA8888).copy()
            if o.get("zebra"):
                hh, ww = luma.shape
                yy, xx = np.mgrid[0:hh, 0:ww]
                stripes = ((xx + yy) // 4) % 2 == 0
                mask = (luma >= 250) & stripes
                ov = np.zeros(mask.shape + (4,), np.uint8)
                ov[mask] = (255, 255, 255, 230)
                payload["zebra"] = QImage(ov.data, ov.shape[1], ov.shape[0], ov.shape[1] * 4,
                                          QImage.Format.Format_RGBA8888).copy()
            if hist_due:
                self.last_hist = time.time()
                sub = small[::2, ::2]
                hist = {"l": np.bincount(luma[::2, ::2].astype(np.uint8).ravel(), minlength=256)}
                for i, k in enumerate("rgb"):
                    hist[k] = np.bincount(sub[..., i].ravel(), minlength=256)
                payload["hist"] = hist
        self.feed_vcam(rgb)
        self.frames += 1
        now = time.time()
        if now - self.t_stat >= 1:
            dt = now - self.t_stat
            self.info.emit({"fps": self.frames / dt, "mbps": self.bytes * 8 / dt / 1e6, "w": w, "h": h})
            self.frames = 0
            self.bytes = 0
            self.t_stat = now
        with self.lock:
            self.latest = payload
            emit = not self.pending
            self.pending = True
        if emit:
            self.frame_ready.emit()

    # --- virtual camera
    def feed_vcam(self, rgb):
        if not self.opts.get("vcam"):
            self.close_vcam()
            return
        rot = self.opts.get("rotation", 0) % 360
        out = np.rot90(rgb, k=-(rot // 90)) if rot else rgb
        if self.opts.get("vcam_mirror"):
            out = out[:, ::-1]
        out = np.ascontiguousarray(out)
        h, w, _ = out.shape
        if self.vcam is not None and (self.vcam.width != w or self.vcam.height != h):
            self.close_vcam()
        if self.vcam is None:
            try:
                import pyvirtualcam
                self.vcam = pyvirtualcam.Camera(width=w, height=h, fps=int(self.opts.get("fps", 30)),
                                                fmt=pyvirtualcam.PixelFormat.RGB)
                self.vcam_status.emit(tr("Virtual camera on: {dev} ({w}x{h})", dev=self.vcam.device, w=w, h=h))
            except Exception as e:  # noqa: BLE001
                self.opts["vcam"] = False
                self.vcam_status.emit(f"ERR:{e}")
                return
        try:
            self.vcam.send(out)
        except Exception as e:  # noqa: BLE001
            self.close_vcam()
            self.vcam_status.emit(f"ERR:{e}")

    def close_vcam(self):
        if self.vcam is not None:
            try:
                self.vcam.close()
            except Exception:  # noqa: BLE001
                pass
            self.vcam = None
            self.vcam_status.emit(tr("Virtual camera off"))


# --------------------------------------------------------------------------- theme (from the Orbita icon)

BG = "#0B1226"
PANEL = "#111A33"
LINE = "#1E2A4A"
BLUE = "#3B82F6"
BLUE_D = "#1D4ED8"
ORANGE = "#FFA000"
TEXT = "#E6ECF8"
MUTED = "#93A3C0"
GREEN = "#4ADE80"
RED = "#F0524F"

ICONS = {
    "camera": "M3 7h4l2-3h6l2 3h4v13H3zM12 17a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
    "color": "M12 3a9 9 0 1 0 0 18c1.5 0 2-1 2-2s-1-1.5-1-2.5S14 15 15.5 15H18a3 3 0 0 0 3-3 9 9 0 0 0-9-9z",
    "audio": "M9 3h6v11H9zM5 11a7 7 0 0 0 14 0M12 18v3",
    "view": "M3 3h18v18H3zM9 3v18M15 3v18M3 9h18M3 15h18",
    "presets": "M5 4h14v17l-7-4-7 4z",
    "files": "M3 6h6l2 2h10v12H3z",
}


def svg_icon(d, color, size=22, width=1.8):
    from PySide6.QtCore import QByteArray
    from PySide6.QtSvg import QSvgRenderer
    src = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"><path d="{d}"/></svg>')
    r = QSvgRenderer(QByteArray(src.encode()))
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    r.render(p)
    p.end()
    pm.setDevicePixelRatio(2)
    return pm


def find_icon_file():
    for p in (RES_DIR / "orb.ico", APP_DIR / "orb.ico", APP_DIR.parent / "windows" / "orb.ico"):
        if p.exists():
            return p
    return None


def camera_kind(cam, cams):
    """English name of the camera type (not translated)."""
    if cam.get("kind"):
        return cam["kind"]
    if cam.get("facing") == "front":
        return "Front"
    backs = [c for c in cams if c.get("facing") == "back" and not c.get("logical")]
    main = max(backs, key=lambda c: c["pixels"][0] * c["pixels"][1]) if backs else None
    if main and cam["id"] == main["id"]:
        return "Main"
    if main and cam.get("focal", 0) < main.get("focal", 0) * 0.5 and cam.get("min_focus", 0) == 0 \
            and cam["pixels"][0] * cam["pixels"][1] > 4_000_000:
        return "Ultra wide"
    if cam.get("min_focus", 0) >= 14:
        return "Macro"
    return "Other"


# --------------------------------------------------------------------------- widgets


class VideoView(QWidget):
    tapped = Signal(float, float)

    def __init__(self, opts):
        super().__init__()
        self.opts = opts
        self.payload = None
        self.img = None
        self.tap_pos = None
        self.tap_time = 0
        self.message = tr("Waiting for phone...")
        self.setMinimumSize(320, 180)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def set_payload(self, p):
        self.payload = p
        rgb = p["rgb"]
        self.img = QImage(rgb.data, p["w"], p["h"], p["w"] * 3, QImage.Format.Format_RGB888)
        self.update()

    def transform(self):
        if self.img is None:
            return None
        w, h = self.img.width(), self.img.height()
        rot = self.opts.get("rotation", 0) % 360
        rw, rh = (h, w) if rot in (90, 270) else (w, h)
        s = min(self.width() / rw, self.height() / rh)
        t = QTransform()
        t.translate(self.width() / 2, self.height() / 2)
        t.rotate(rot)
        t.scale(-s if self.opts.get("mirror") else s, s)
        t.translate(-w / 2, -h / 2)
        return t

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(5, 8, 18))
        t = self.transform()
        if t is None:
            icon = find_icon_file()
            if icon:
                pm = QIcon(str(icon)).pixmap(96, 96)
                p.setOpacity(0.35)
                p.drawPixmap(int(self.width() / 2 - 48), int(self.height() / 2 - 110), pm)
                p.setOpacity(1)
            p.setPen(QColor(MUTED))
            f = QFont("Segoe UI", 12)
            p.setFont(f)
            p.drawText(QRectF(0, self.height() / 2, self.width(), 60), Qt.AlignmentFlag.AlignHCenter, self.message)
            return
        w, h = self.img.width(), self.img.height()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setTransform(t)
        p.drawImage(QRectF(0, 0, w, h), self.img)
        for k in ("zebra", "peak"):
            ov = self.payload.get(k)
            if ov is not None:
                p.drawImage(QRectF(0, 0, w, h), ov)
        if self.opts.get("grid"):
            pen = QPen(QColor(255, 255, 255, 110))
            pen.setCosmetic(True)
            p.setPen(pen)
            for i in (1, 2):
                p.drawLine(QPointF(w * i / 3, 0), QPointF(w * i / 3, h))
                p.drawLine(QPointF(0, h * i / 3), QPointF(w, h * i / 3))
        if self.tap_pos is not None and time.time() - self.tap_time < 2.5:
            pen = QPen(QColor(ORANGE), 2)
            pen.setCosmetic(True)
            p.setPen(pen)
            x, y = self.tap_pos[0] * w, self.tap_pos[1] * h
            r = min(w, h) * 0.07
            p.drawRoundedRect(QRectF(x - r, y - r, 2 * r, 2 * r), r * 0.08, r * 0.08)
            QTimer.singleShot(2600, self.update)

    def mousePressEvent(self, e):
        t = self.transform()
        if t is None or e.button() != Qt.MouseButton.LeftButton:
            return
        inv, ok = t.inverted()
        if not ok:
            return
        pt = inv.map(e.position())
        x, y = pt.x() / self.img.width(), pt.y() / self.img.height()
        if 0 <= x <= 1 and 0 <= y <= 1:
            self.tap_pos = (x, y)
            self.tap_time = time.time()
            self.update()
            self.tapped.emit(x, y)


class Histogram(QWidget):
    def __init__(self):
        super().__init__()
        self.hist = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_hist(self, h):
        self.hist = h
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(11, 18, 38, 200))
        p.drawRoundedRect(QRectF(self.rect()), 10, 10)
        if not self.hist:
            return
        W, H = self.width() - 16, self.height() - 14
        for key, col in (("r", QColor(255, 90, 90, 140)), ("g", QColor(90, 220, 120, 140)),
                         ("b", QColor(100, 150, 255, 150)), ("l", QColor(230, 236, 248, 230))):
            arr = np.sqrt(self.hist[key].astype(np.float64))
            mx = arr[2:-2].max() if arr[2:-2].max() > 0 else 1
            p.setPen(QPen(col, 1.2))
            pts = [QPointF(8 + i * W / 255, 7 + H - min(1.0, arr[i] / mx) * H) for i in range(0, 256, 2)]
            for a, b in zip(pts, pts[1:]):
                p.drawLine(a, b)


class Switch(QAbstractButton):
    """On/off switch."""

    def __init__(self, checked=False):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(40, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isChecked()
        col = QColor(BLUE) if on else QColor("#33405F")
        if not self.isEnabled():
            col.setAlpha(90)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(0, 0, 40, 22), 11, 11)
        p.setBrush(QColor("#FFFFFF") if self.isEnabled() else QColor("#7C879F"))
        p.drawEllipse(QRectF(21 if on else 3, 3, 16, 16))


class ParamTile(QAbstractButton):
    """Bottom bar parameter: name, mode badge and large value."""

    def __init__(self, key, label):
        super().__init__()
        self.key = key
        self.label = label
        self.value = "-"
        self.mode = ""
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumSize(118, 66)

    def set_value(self, value, mode=""):
        if value != self.value or mode != self.mode:
            self.value, self.mode = value, mode
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.isChecked():
            p.setPen(QPen(QColor(BLUE), 1.5))
            p.setBrush(QColor(59, 130, 246, 36))
        elif self.underMouse() and self.isEnabled():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 14))
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 10, 10)
        f = QFont("Segoe UI", 8)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(QColor(MUTED))
        p.drawText(QRectF(12, 7, r.width() - 20, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.label)
        if self.mode:
            p.setPen(QColor(ORANGE) if self.mode == "M" else QColor(MUTED))
            p.drawText(QRectF(12, 7, r.width() - 20, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       tr("MANUAL") if self.mode == "M" else tr("AUTO"))
        f = QFont("Consolas", 16)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(QColor(TEXT) if self.isEnabled() else QColor("#55627F"))
        p.drawText(QRectF(12, 26, r.width() - 16, 34), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.value)

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)


class ScaleWidget(QWidget):
    """Camera-dial style scale: mouse wheel, drag, arrow keys or click."""
    changed = Signal(int)

    STEP = 70

    def __init__(self):
        super().__init__()
        self.items = []
        self.index = 0
        self.drag_x = None
        self.drag_i = 0
        self.moved = False
        self.setMinimumHeight(52)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.SizeHorCursor)

    def set_items(self, items, index):
        self.items = list(items)
        self.index = max(0, min(index, len(self.items) - 1)) if self.items else 0
        self.update()

    def set_index(self, i):
        if not self.items or not self.isEnabled():
            return
        i = max(0, min(i, len(self.items) - 1))
        if i != self.index:
            self.index = i
            self.update()
            self.changed.emit(i)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        cx = W / 2
        p.setPen(QPen(QColor(LINE), 1))
        p.drawLine(QPointF(8, H - 8), QPointF(W - 8, H - 8))
        if not self.items:
            return
        span = int(cx // self.STEP) + 1
        for k in range(-span, span + 1):
            i = self.index + k
            if not 0 <= i < len(self.items):
                continue
            x = cx + k * self.STEP
            fade = max(0.25, 1 - abs(k) / (span + 0.5))
            if k == 0:
                f = QFont("Consolas", 15)
                f.setWeight(QFont.Weight.Bold)
                p.setFont(f)
                p.setPen(QColor(BLUE) if self.isEnabled() else QColor(MUTED))
            else:
                p.setFont(QFont("Consolas", 10))
                c = QColor(MUTED)
                c.setAlphaF(fade)
                p.setPen(c)
            p.drawText(QRectF(x - self.STEP / 2, 0, self.STEP, H - 14), Qt.AlignmentFlag.AlignCenter, self.items[i])
            tick = QColor(BLUE) if k == 0 else QColor(MUTED)
            tick.setAlphaF(1 if k == 0 else fade * 0.7)
            p.setPen(QPen(tick, 2 if k == 0 else 1))
            p.drawLine(QPointF(x, H - (14 if k == 0 else 11)), QPointF(x, H - 8))

    def wheelEvent(self, e):
        d = e.angleDelta().y() or e.angleDelta().x()
        if d:
            self.set_index(self.index + (1 if d < 0 else -1))

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Left, Qt.Key.Key_Down):
            self.set_index(self.index - 1)
        elif e.key() in (Qt.Key.Key_Right, Qt.Key.Key_Up):
            self.set_index(self.index + 1)
        else:
            super().keyPressEvent(e)

    def mousePressEvent(self, e):
        self.setFocus()
        self.drag_x = e.position().x()
        self.drag_i = self.index
        self.moved = False

    def mouseMoveEvent(self, e):
        if self.drag_x is None:
            return
        dx = e.position().x() - self.drag_x
        if abs(dx) > 4:
            self.moved = True
        if self.moved:
            self.set_index(self.drag_i - int(round(dx / (self.STEP * 0.6))))

    def mouseReleaseEvent(self, e):
        if self.drag_x is not None and not self.moved:
            k = int(round((e.position().x() - self.width() / 2) / self.STEP))
            self.set_index(self.index + k)
        self.drag_x = None


class RoundButton(QAbstractButton):
    """Photo (white circle) and record (red) buttons."""

    def __init__(self, kind, size):
        super().__init__()
        self.kind = kind
        self.setFixedSize(size, size)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.width()
        ring = QColor(TEXT) if self.isEnabled() else QColor("#4A5675")
        p.setPen(QPen(ring, 3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(2.5, 2.5, s - 5, s - 5))
        p.setPen(Qt.PenStyle.NoPen)
        if self.kind == "photo":
            p.setBrush(ring if not self.isDown() else QColor(MUTED))
            m = s * 0.17
            p.drawEllipse(QRectF(m, m, s - 2 * m, s - 2 * m))
        else:
            p.setBrush(QColor(RED) if self.isEnabled() else QColor("#5A2B35"))
            if self.isChecked():
                m = s * 0.32
                p.drawRoundedRect(QRectF(m, m, s - 2 * m, s - 2 * m), 5, 5)
            else:
                m = s * 0.2
                p.drawEllipse(QRectF(m, m, s - 2 * m, s - 2 * m))


class AudioMeter(QAbstractButton):
    """Audio level meter: green-yellow-red bar with a peak marker."""

    def __init__(self, compact=False):
        super().__init__()
        self.compact = compact
        self.peak = self.rms = -90.0
        self.hold = -90.0
        self.hold_t = 0
        self.muted = False
        self.active = False
        if compact:
            self.setFixedSize(150, 40)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setFixedHeight(16)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_level(self, peak, rms, active, muted):
        now = time.time()
        if peak >= self.hold or now - self.hold_t > 1.5:
            self.hold, self.hold_t = peak, now
        self.peak = max(peak, self.peak - 2.5)   # smooth fall-off
        self.rms, self.active, self.muted = rms, active, muted
        self.update()

    @staticmethod
    def pos(db):
        return max(0.0, min(1.0, (db + 60) / 60))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.compact:
            p.drawPixmap(4, 9, svg_icon(ICONS["audio"], RED if self.muted else (TEXT if self.active else "#55627F"), 22))
            r = QRectF(34, 16, self.width() - 40, 8)
        else:
            r = QRectF(0, 4, self.width(), 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#1A2547"))
        p.drawRoundedRect(r, 4, 4)
        if self.active and not self.muted:
            w = r.width() * self.pos(self.peak)
            grad_end = r.width() * self.pos(-12)
            p.setBrush(QColor(GREEN))
            p.drawRoundedRect(QRectF(r.x(), r.y(), min(w, grad_end), r.height()), 4, 4)
            if w > grad_end:
                p.setBrush(QColor(ORANGE))
                p.drawRect(QRectF(r.x() + grad_end, r.y(), min(w, r.width() * self.pos(-3)) - grad_end, r.height()))
            if w > r.width() * self.pos(-3):
                p.setBrush(QColor(RED))
                p.drawRect(QRectF(r.x() + r.width() * self.pos(-3), r.y(), w - r.width() * self.pos(-3), r.height()))
            hx = r.x() + r.width() * self.pos(self.hold)
            p.setBrush(QColor(TEXT))
            p.drawRect(QRectF(hx - 1, r.y() - 1, 2, r.height() + 2))

class Stage(QWidget):
    """Central area: the video and the overlays on top of it are positioned by hand."""
    resized = Signal()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.resized.emit()


def make_slider(lo, hi, val=0):
    s = QSlider(Qt.Orientation.Horizontal)
    s.setRange(lo, hi)
    s.setValue(val)
    return s


def chip(text="", obj="chip"):
    lab = QLabel(text)
    lab.setObjectName(obj)
    return lab


def section_title(text):
    lab = QLabel(text.upper())
    lab.setObjectName("section")
    return lab


def hint_label(text, obj="hint"):
    lab = QLabel(text)
    lab.setObjectName(obj)
    lab.setWordWrap(True)
    lab.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return lab


def form_row(label, widget, stretch=True):
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    lab = QLabel(label)
    lab.setObjectName("rowlabel")
    if stretch:
        h.addWidget(lab, 0)
        h.addSpacing(8)
        h.addWidget(widget, 1)
    else:
        lab.setWordWrap(True)
        lab.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lab.setMinimumWidth(60)
        h.addWidget(lab, 1)
        h.addWidget(widget, 0, Qt.AlignmentFlag.AlignRight)
    return w


# --------------------------------------------------------------------------- main window

RAIL_W = 76
BAR_H = 108
DRAWER_W = 340


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Orb {VERSION}")
        ico = find_icon_file()
        if ico:
            self.setWindowIcon(QIcon(str(ico)))
        self.cfg = load_json(CONFIG_FILE, {})
        self.fit_to_screen()
        self.cfg.setdefault("save_dir", str(Path.home() / "Pictures" / "Orb"))
        self.opts = {
            "grid": self.cfg.get("grid", False), "peaking": self.cfg.get("peaking", False),
            "zebra": self.cfg.get("zebra", False), "hist": self.cfg.get("hist", True),
            "peak_thresh": self.cfg.get("peak_thresh", 40),
            "rotation": self.cfg.get("rotation", 0), "mirror": self.cfg.get("mirror", False),
            "vcam": False, "vcam_mirror": False, "fps": 30,
        }
        self.presets = load_json(PRESETS_FILE, None)
        if self.presets is None:
            self.presets = {
                tr("Lecture recording"): {"camera": "0", "width": 1920, "height": 1080, "fps": 30, "ae": "auto",
                                          "ev": 0, "af": "continuous", "awb": "auto", "zoom": 1.0, "torch": False,
                                          "stab": False, "nr": "fast", "edge": "fast", "antibanding": "50"},
                tr("Product photo"): {"camera": "0", "width": 1920, "height": 1080, "fps": 30, "ae": "manual",
                                      "iso": 100, "exposure": 33333333, "af": "auto", "awb": "manual",
                                      "kelvin": 5500, "tint": 0, "zoom": 1.0, "torch": False, "nr": "hq",
                                      "edge": "hq", "antibanding": "50"},
            }
            save_json(PRESETS_FILE, self.presets)
        self.caps = {}
        self.cams = []
        self.state = {}
        self.status = {}
        self.vinfo = None
        self.updating = False
        self.pending_set = {}
        self.first_state = True
        self.connected = False
        self.isos = [100]
        self.shutters = [16666666]
        self.ev_step = 1 / 6
        self.popup_key = None
        self.drawer_page = None
        self.rec_started = None
        self.rec_path = None

        self.audio = AudioEngine()
        self.opts["rec_audio"] = self.cfg.get("rec_audio", True)
        self.ctrl = ControlClient()
        self.video = VideoClient(self.opts, self.audio)
        self.mics = []

        self.send_timer = QTimer(self)
        self.send_timer.setSingleShot(True)
        self.send_timer.setInterval(40)
        self.send_timer.timeout.connect(self.flush_set)
        self.toast_timer = QTimer(self)
        self.toast_timer.setSingleShot(True)
        self.build_ui()
        self.toast_timer.timeout.connect(self.toast.hide)
        self.clock = QTimer(self)
        self.clock.setInterval(500)
        self.clock.timeout.connect(self.tick)
        self.clock.start()
        self.meter_timer = QTimer(self)
        self.meter_timer.setInterval(40)
        self.meter_timer.timeout.connect(self.update_meters)
        self.meter_timer.start()

        self.ctrl.message.connect(self.on_message)
        self.ctrl.file_received.connect(self.on_file)
        self.ctrl.link.connect(self.on_link)
        self.video.frame_ready.connect(self.on_frame)
        self.video.info.connect(self.on_video_info)
        self.video.vcam_status.connect(self.on_vcam_status)
        self.video.record_status.connect(self.on_record_status)
        self.ctrl.start()
        self.video.start()

    def fit_to_screen(self):
        """Fit the window on screen (respecting Windows scaling); restore the saved position if there is one."""
        self.setMinimumSize(980, 600)
        scr = QApplication.primaryScreen().availableGeometry()
        geo = self.cfg.get("geometry")
        if geo:
            from PySide6.QtCore import QByteArray
            if self.restoreGeometry(QByteArray.fromBase64(geo.encode())):
                g = self.frameGeometry()
                if scr.contains(g.topLeft()) and g.width() <= scr.width() and g.height() <= scr.height():
                    return
        w, h = min(1480, int(scr.width() * 0.94)), min(900, int(scr.height() * 0.92))
        self.resize(w, h)
        self.move(scr.x() + (scr.width() - w) // 2, scr.y() + max(0, (scr.height() - h) // 2 - 10))
        if scr.width() < 1600 or scr.height() < 900:
            self.setWindowState(Qt.WindowState.WindowMaximized)

    def showEvent(self, e):
        super().showEvent(e)
        dark_title_bar(self)

    # ------------------------------------------------------------ UI construction
    def build_ui(self):
        self.stage = Stage()
        self.stage.setObjectName("stage")
        self.setCentralWidget(self.stage)
        self.view = VideoView(self.opts)
        self.view.setParent(self.stage)
        self.view.tapped.connect(self.on_tap)

        self.build_models()
        self.build_rail()
        self.build_drawer()
        self.build_bar()
        self.build_overlays()
        self.build_popup()
        self.stage.resized.connect(self.layout_overlays)

        for key, fn in (("Space", self.capture), ("G", lambda: self.sw_grid.toggle()),
                        ("P", lambda: self.sw_peaking.toggle()), ("Z", lambda: self.sw_zebra.toggle()),
                        ("R", self.rotate), ("T", lambda: self.torch.isEnabled() and self.torch.toggle()),
                        ("F11", self.toggle_fullscreen), ("Escape", self.on_escape),
                        ("Ctrl+R", lambda: self.rec_btn.isEnabled() and self.rec_btn.toggle())):
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(fn)
        self.set_enabled(False)
        self.refresh_tiles()
        self.layout_overlays()

    def build_models(self):
        """Value model: hidden sliders. The scale popup and the drawer pages work through them."""
        self.ae_auto = QRadioButton()
        self.ae_manual = QRadioButton()
        bg = QButtonGroup(self)
        bg.addButton(self.ae_auto)
        bg.addButton(self.ae_manual)
        self.ae_auto.setChecked(True)
        self.ae_auto.toggled.connect(self.on_ae_mode)
        self.iso_slider = make_slider(0, 0)
        self.iso_slider.valueChanged.connect(self.on_iso)
        self.sh_slider = make_slider(0, 0)
        self.sh_slider.valueChanged.connect(self.on_shutter)
        self.ev_slider = make_slider(-24, 12)
        self.ev_slider.valueChanged.connect(self.on_ev)
        self.focus_slider = make_slider(0, 1000)
        self.focus_slider.valueChanged.connect(self.on_focus)
        self.zoom_slider = make_slider(10, 100, 10)
        self.zoom_slider.valueChanged.connect(self.on_zoom)
        self.k_slider = make_slider(40, 200, 110)   # x50 K
        self.k_slider.valueChanged.connect(self.on_kelvin)
        self.tint_slider = make_slider(-50, 50, 0)
        self.tint_slider.valueChanged.connect(self.on_tint)

    def build_rail(self):
        rail = QFrame(self.stage)
        rail.setObjectName("rail")
        v = QVBoxLayout(rail)
        v.setContentsMargins(7, 14, 7, 14)
        v.setSpacing(4)
        logo = QLabel()
        ico = find_icon_file()
        if ico:
            logo.setPixmap(QIcon(str(ico)).pixmap(38, 38))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setToolTip(f"Orb {VERSION}")
        v.addWidget(logo)
        v.addSpacing(12)
        self.rail_btns = {}
        for key in ("camera", "color", "audio", "view", "presets", "files"):
            b = QToolButton()
            b.setObjectName("railbtn")
            b.setText(tr(self.PAGE_TITLES[key]))
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            ic = QIcon()
            ic.addPixmap(svg_icon(ICONS[key], "#C9D3E6"), QIcon.Mode.Normal, QIcon.State.Off)
            ic.addPixmap(svg_icon(ICONS[key], "#FFFFFF"), QIcon.Mode.Normal, QIcon.State.On)
            b.setIcon(ic)
            b.setIconSize(QSize(22, 22))
            b.setFixedSize(64, 60)
            b.clicked.connect(lambda _=False, k=key: self.toggle_drawer(k))
            v.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
            self.rail_btns[key] = b
        v.addStretch(1)
        self.rail = rail

    PAGE_TITLES = {"camera": "Camera", "color": "Color", "audio": "Audio", "view": "View",
                   "presets": "Presets", "files": "Files"}

    @staticmethod
    def page():
        w = QWidget()
        w.setObjectName("page")
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 6, 0)
        v.setSpacing(10)
        return w, v

    def build_drawer(self):
        d = QFrame(self.stage)
        d.setObjectName("drawer")
        v = QVBoxLayout(d)
        v.setContentsMargins(20, 16, 12, 16)
        v.setSpacing(12)
        head = QHBoxLayout()
        self.drawer_title = QLabel("")
        self.drawer_title.setObjectName("drawertitle")
        head.addWidget(self.drawer_title, 1)
        close = QToolButton()
        close.setObjectName("closebtn")
        close.setText("✕")
        close.setToolTip(tr("Close (Esc)"))
        close.clicked.connect(lambda: self.toggle_drawer(None))
        head.addWidget(close)
        v.addLayout(head)
        self.pages = QStackedWidget()
        self.page_index = {}
        for key, builder in (("camera", self.page_camera), ("color", self.page_color), ("audio", self.page_audio),
                             ("view", self.page_view), ("presets", self.page_presets), ("files", self.page_files)):
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            sc.setFrameShape(QFrame.Shape.NoFrame)
            sc.setWidget(builder())
            self.page_index[key] = self.pages.addWidget(sc)
        v.addWidget(self.pages, 1)
        # keep long combo box items from widening the drawer and clipping the switches
        for cb in d.findChildren(QComboBox):
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(6)
            cb.setMinimumWidth(90)
            cb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        d.hide()
        self.drawer = d

    def page_camera(self):
        w, v = self.page()
        self.cam_combo = QComboBox()
        self.cam_combo.activated.connect(lambda _: self.queue_set(camera=self.cam_combo.currentData()))
        v.addWidget(form_row(tr("Lens"), self.cam_combo))
        self.size_combo = QComboBox()
        self.size_combo.activated.connect(self.on_size)
        v.addWidget(form_row(tr("Resolution"), self.size_combo))
        self.fps_combo = QComboBox()
        self.fps_combo.activated.connect(lambda _: self.queue_set(fps=self.fps_combo.currentData()))
        v.addWidget(form_row("FPS", self.fps_combo))
        self.bitrate_combo = QComboBox()
        for mb in (4, 8, 12, 16, 24, 32, 48):
            self.bitrate_combo.addItem(f"{mb} Mbit/s", mb * 1_000_000)
        self.bitrate_combo.activated.connect(lambda _: self.queue_set(bitrate=self.bitrate_combo.currentData()))
        v.addWidget(form_row(tr("Bitrate"), self.bitrate_combo))

        v.addWidget(section_title(tr("Exposure")))
        self.ae_lock = Switch()
        self.ae_lock.toggled.connect(lambda val: self.queue_set(ae_lock=val))
        v.addWidget(form_row(tr("Lock auto exposure"), self.ae_lock, False))
        self.ab_combo = QComboBox()
        for k, t in (("auto", "Auto"), ("50", "50 Hz (Europe, Asia)"), ("60", "60 Hz"), ("off", "Off")):
            self.ab_combo.addItem(tr(t), k)
        self.ab_combo.activated.connect(lambda _: self.queue_set(antibanding=self.ab_combo.currentData()))
        v.addWidget(form_row(tr("Anti-flicker"), self.ab_combo))
        self.sh_warn = hint_label("", "warn")
        self.sh_warn.hide()
        v.addWidget(self.sh_warn)

        v.addWidget(section_title(tr("Focus")))
        self.af_combo = QComboBox()
        for k, t in (("continuous", "Continuous auto"), ("auto", "Tap to focus"), ("manual", "Manual")):
            self.af_combo.addItem(tr(t), k)
        self.af_combo.activated.connect(self.on_af_mode)
        v.addWidget(form_row(tr("Mode"), self.af_combo))
        v.addWidget(hint_label(tr("Click the picture: focus and metering on that point.")))

        v.addWidget(section_title(tr("Other")))
        self.torch = Switch()
        self.torch.toggled.connect(lambda val: self.queue_set(torch=val))
        v.addWidget(form_row(tr("Torch  [T]"), self.torch, False))
        self.stab = Switch()
        self.stab.toggled.connect(lambda val: self.queue_set(stab=val))
        v.addWidget(form_row(tr("Stabilization"), self.stab, False))
        self.nr_combo = QComboBox()
        for k, t in (("off", "Off"), ("fast", "Fast"), ("hq", "High quality"), ("minimal", "Minimal")):
            self.nr_combo.addItem(tr(t), k)
        self.nr_combo.activated.connect(lambda _: self.queue_set(nr=self.nr_combo.currentData()))
        v.addWidget(form_row(tr("Noise reduction"), self.nr_combo))
        self.edge_combo = QComboBox()
        for k, t in (("off", "Off"), ("fast", "Fast"), ("hq", "High quality")):
            self.edge_combo.addItem(tr(t), k)
        self.edge_combo.activated.connect(lambda _: self.queue_set(edge=self.edge_combo.currentData()))
        v.addWidget(form_row(tr("Sharpening"), self.edge_combo))
        v.addStretch(1)
        return w

    def page_color(self):
        w, v = self.page()
        self.awb_combo = QComboBox()
        for k, t in AWB_MODES:
            self.awb_combo.addItem(tr(t), k)
        self.awb_combo.activated.connect(self.on_awb_mode)
        v.addWidget(form_row(tr("White balance"), self.awb_combo))
        self.awb_lock = Switch()
        self.awb_lock.toggled.connect(lambda val: self.queue_set(awb_lock=val))
        v.addWidget(form_row(tr("Lock auto white balance"), self.awb_lock, False))
        self.k_label = QLabel("5500 K")
        self.k_label.setObjectName("rowlabel")
        v.addWidget(self.k_label)
        self.k_view = make_slider(40, 200, 110)
        self.k_view.valueChanged.connect(self.k_slider.setValue)
        v.addWidget(self.k_view)
        self.tint_label = QLabel("Tint 0")
        self.tint_label.setObjectName("rowlabel")
        v.addWidget(self.tint_label)
        self.tint_view = make_slider(-50, 50, 0)
        self.tint_view.valueChanged.connect(self.tint_slider.setValue)
        v.addWidget(self.tint_view)
        v.addWidget(hint_label(tr("Lower Kelvin makes the picture bluer, higher makes it warmer. "
                                  "You can also click the White balance card below.")))
        v.addStretch(1)
        return w

    def page_audio(self):
        w, v = self.page()
        self.audio_sw = Switch(True)
        self.audio_sw.toggled.connect(lambda val: self.queue_set(audio=val))
        v.addWidget(form_row(tr("Phone microphone to PC"), self.audio_sw, False))
        self.meter = AudioMeter()
        v.addWidget(self.meter)
        self.level_label = hint_label("")
        v.addWidget(self.level_label)
        self.mic_combo = QComboBox()
        self.mic_combo.activated.connect(lambda _: self.queue_set(mic=self.mic_combo.currentData()))
        v.addWidget(form_row(tr("Microphone"), self.mic_combo))
        self.src_combo = QComboBox()
        for k, t in (("camcorder", "Video (balanced)"), ("mic", "Standard"), ("voice", "Voice"),
                     ("raw", "Raw (no processing)")):
            self.src_combo.addItem(tr(t), k)
        self.src_combo.activated.connect(lambda _: self.queue_set(audio_src=self.src_combo.currentData()))
        v.addWidget(form_row(tr("Processing"), self.src_combo))
        self.stereo_sw = Switch()
        self.stereo_sw.toggled.connect(lambda val: self.queue_set(stereo=val))
        v.addWidget(form_row(tr("Stereo (if the microphone supports it)"), self.stereo_sw, False))
        self.ns_sw = Switch()
        self.ns_sw.toggled.connect(lambda val: self.queue_set(ns=val))
        v.addWidget(form_row(tr("Noise suppression"), self.ns_sw, False))
        self.agc_sw = Switch()
        self.agc_sw.toggled.connect(lambda val: self.queue_set(agc=val))
        v.addWidget(form_row(tr("Automatic gain"), self.agc_sw, False))

        v.addWidget(section_title(tr("On this PC")))
        self.gain_label = QLabel("")
        self.gain_label.setObjectName("rowlabel")
        v.addWidget(self.gain_label)
        self.gain_slider = make_slider(-12, 24, int(self.cfg.get("gain_db", 0)))
        self.gain_slider.valueChanged.connect(self.on_gain)
        v.addWidget(self.gain_slider)
        self.mute_sw = Switch(False)
        self.mute_sw.toggled.connect(self.on_mute)
        v.addWidget(form_row(tr("Mute"), self.mute_sw, False))
        self.rec_audio_sw = Switch(bool(self.cfg.get("rec_audio", True)))
        self.rec_audio_sw.toggled.connect(lambda val: (self.opts.__setitem__("rec_audio", val), self.save_cfg()))
        v.addWidget(form_row(tr("Record sound into MP4"), self.rec_audio_sw, False))
        self.monitor_sw = Switch(False)
        self.monitor_sw.toggled.connect(lambda val: self.apply_output("monitor"))
        v.addWidget(form_row(tr("Listen on this PC"), self.monitor_sw, False))
        self.out_combo = QComboBox()
        self.out_combo.activated.connect(lambda _: (self.save_cfg(), self.apply_output("monitor")))
        v.addWidget(form_row(tr("Output"), self.out_combo))

        v.addWidget(section_title(tr("Virtual microphone")))
        self.vmic_sw = Switch(False)
        self.vmic_sw.toggled.connect(lambda val: self.apply_output("vmic"))
        v.addWidget(form_row(tr("Send to virtual microphone"), self.vmic_sw, False))
        self.vmic_label = hint_label("")
        v.addWidget(self.vmic_label)
        self.vmic_btn = QPushButton(tr("Get VB-CABLE (free)"))
        self.vmic_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://vb-audio.com/Cable/")))
        v.addWidget(self.vmic_btn)
        self.audio_err = hint_label("", "warn")
        self.audio_err.hide()
        v.addWidget(self.audio_err)
        v.addStretch(1)
        self.on_gain(self.gain_slider.value())
        self.refresh_outputs()
        return w

    def refresh_outputs(self):
        outs, default = output_devices()
        self.outs = outs
        self.out_combo.clear()
        want = self.cfg.get("monitor_dev", "")
        for idx, name in outs:
            if "CABLE" in name.upper() and "INPUT" in name.upper():
                continue
            self.out_combo.addItem(name, name)
        i = self.out_combo.findData(want)
        if i < 0:
            i = max(0, self.out_combo.findData(next((n for k, n in outs if k == default), "")))
        self.out_combo.setCurrentIndex(i)
        self.vmic_dev = next((k for k, n in outs if "CABLE" in n.upper() and "INPUT" in n.upper()), None)
        self.vmic_sw.setEnabled(self.vmic_dev is not None)
        self.vmic_btn.setVisible(self.vmic_dev is None)
        self.vmic_label.setText(
            tr("Zoom, Telegram and other apps will see it as the \"CABLE Output\" microphone.")
            if self.vmic_dev is not None else
            tr("To use the phone as a microphone in other apps, install the free VB-CABLE driver, then restart Orb."))

    def apply_output(self, kind):
        if kind == "monitor":
            name = self.out_combo.currentData()
            dev = next((k for k, n in self.outs if n == name), None) if self.monitor_sw.isChecked() else None
        else:
            dev = self.vmic_dev if self.vmic_sw.isChecked() else None
        err = self.audio.set_output(kind, dev)
        if err:
            sw = self.monitor_sw if kind == "monitor" else self.vmic_sw
            sw.blockSignals(True)
            sw.setChecked(False)
            sw.blockSignals(False)
            self.audio_err.setText(tr("Audio output error: {e}", e=err))
            self.audio_err.show()
        else:
            self.audio_err.hide()

    def on_gain(self, v):
        self.audio.gain = 10 ** (v / 20)
        self.gain_label.setText(tr("Gain") + f": {v:+d} dB")
        self.cfg["gain_db"] = v

    def on_mute(self, val):
        self.audio.mute = val
        self.update_meters()

    def update_meters(self):
        a = self.audio
        active = self.connected and time.time() - a.level_t < 0.5
        peak, rms = a.level if active else (-90.0, -90.0)
        for m in (self.meter, self.mini_meter):
            m.set_level(peak, rms, active, a.mute)
        if not active:
            self.level_label.setText(tr("No sound from the phone") if self.connected and self.state.get("audio", True)
                                     else "")
        else:
            clip = "  ·  " + tr("CLIPPING, lower the gain") if time.time() - a.clip_t < 1.5 else ""
            self.level_label.setText(f"{peak:.0f} dBFS  ·  {a.rate // 1000} kHz {'stereo' if a.ch == 2 else 'mono'}{clip}")

    def fill_mics(self, mics):
        self.mics = mics
        self.updating = True
        self.mic_combo.clear()
        self.mic_combo.addItem(tr("Default"), "")
        names = {"builtin": "Built-in microphone", "wired": "Wired headset (3.5 mm)", "usb": "USB microphone",
                 "bluetooth": "Bluetooth headset"}
        seen = {}
        for m in mics:
            base = tr(names.get(m.get("type"), "Microphone"))
            seen[base] = seen.get(base, 0) + 1
            label = base if seen[base] == 1 else f"{base} {seen[base]}"
            if m.get("type") in ("usb", "bluetooth") and m.get("name"):
                label += f" · {m['name']}"
            self.mic_combo.addItem(label, m["id"])
        i = self.mic_combo.findData(str(self.state.get("mic", "")))
        self.mic_combo.setCurrentIndex(max(0, i))
        self.updating = False
    def page_view(self):
        w, v = self.page()
        self.sw_grid = Switch(bool(self.opts["grid"]))
        self.sw_grid.toggled.connect(lambda val: self.set_opt("grid", val))
        v.addWidget(form_row(tr("Grid  [G]"), self.sw_grid, False))
        self.sw_peaking = Switch(bool(self.opts["peaking"]))
        self.sw_peaking.toggled.connect(lambda val: self.set_opt("peaking", val))
        v.addWidget(form_row(tr("Focus peaking  [P]"), self.sw_peaking, False))
        lab = QLabel(tr("Peaking sensitivity"))
        lab.setObjectName("rowlabel")
        v.addWidget(lab)
        self.peak_slider = make_slider(10, 120, int(self.opts["peak_thresh"]))
        self.peak_slider.setInvertedAppearance(True)
        self.peak_slider.valueChanged.connect(lambda val: self.set_opt("peak_thresh", val))
        v.addWidget(self.peak_slider)
        self.sw_zebra = Switch(bool(self.opts["zebra"]))
        self.sw_zebra.toggled.connect(lambda val: self.set_opt("zebra", val))
        v.addWidget(form_row(tr("Zebra (overexposed areas)  [Z]"), self.sw_zebra, False))
        self.sw_hist = Switch(bool(self.opts["hist"]))
        self.sw_hist.toggled.connect(lambda val: self.set_opt("hist", val))
        v.addWidget(form_row(tr("Histogram"), self.sw_hist, False))
        self.mirror_sw = Switch(bool(self.opts["mirror"]))
        self.mirror_sw.toggled.connect(lambda val: self.set_opt("mirror", val))
        v.addWidget(form_row(tr("Mirror"), self.mirror_sw, False))
        rot = QPushButton(tr("Rotate 90°  [R]"))
        rot.clicked.connect(self.rotate)
        v.addWidget(rot)

        v.addWidget(section_title(tr("Virtual camera")))
        self.vcam_cb = Switch()
        self.vcam_cb.toggled.connect(self.toggle_vcam)
        v.addWidget(form_row(tr("For Zoom, Meet, Telegram"), self.vcam_cb, False))
        self.vcam_mirror_cb = Switch()
        self.vcam_mirror_cb.toggled.connect(lambda val: self.set_opt("vcam_mirror", val))
        v.addWidget(form_row(tr("Mirror the output"), self.vcam_mirror_cb, False))
        self.vcam_label = hint_label(tr("Works through the OBS Studio virtual camera if OBS is installed."))
        v.addWidget(self.vcam_label)
        v.addStretch(1)
        return w

    def page_presets(self):
        w, v = self.page()
        self.preset_list = QListWidget()
        self.preset_list.setMinimumHeight(220)
        self.preset_list.itemDoubleClicked.connect(lambda _: self.apply_preset())
        v.addWidget(self.preset_list, 1)
        row = QHBoxLayout()
        for text, fn, primary in (("Apply", self.apply_preset, True), ("Save", self.save_preset, False),
                                  ("Delete", self.delete_preset, False)):
            b = QPushButton(tr(text))
            if primary:
                b.setObjectName("primary")
            b.clicked.connect(fn)
            row.addWidget(b)
        v.addLayout(row)
        v.addWidget(hint_label(tr("\"Save\" stores the current settings (lens, exposure, focus, white balance, "
                                  "zoom) under a name.")))
        self.refresh_presets()
        return w

    def page_files(self):
        w, v = self.page()
        v.addWidget(section_title(tr("Save folder")))
        self.dir_label = hint_label(self.cfg["save_dir"])
        v.addWidget(self.dir_label)
        row = QHBoxLayout()
        b = QPushButton(tr("Choose folder"))
        b.clicked.connect(self.choose_dir)
        b2 = QPushButton(tr("Open"))
        b2.clicked.connect(lambda: os.startfile(self.save_dir()) if os.name == "nt" else None)
        row.addWidget(b)
        row.addWidget(b2)
        v.addLayout(row)
        self.frame_btn = QPushButton(tr("Save current frame as PNG"))
        self.frame_btn.clicked.connect(self.save_frame)
        v.addWidget(self.frame_btn)
        v.addWidget(section_title(tr("Recent files")))
        self.recent = QListWidget()
        self.recent.setMinimumHeight(140)
        self.recent.itemDoubleClicked.connect(self.open_recent)
        v.addWidget(self.recent)
        v.addWidget(section_title(tr("Phone")))
        self.link_label = hint_label(tr("Waiting for phone..."))
        v.addWidget(self.link_label)
        self.install_btn = QPushButton(tr("Install the Orb app on the phone"))
        self.install_btn.clicked.connect(self.install_apk)
        v.addWidget(self.install_btn)
        v.addWidget(section_title(tr("Language")))
        self.lang_combo = QComboBox()
        for code, name in LANGS:
            self.lang_combo.addItem(name, code)
        self.lang_combo.setCurrentIndex(max(0, self.lang_combo.findData(lang())))
        self.lang_combo.activated.connect(self.on_lang)
        v.addWidget(self.lang_combo)
        v.addStretch(1)
        return w

    def build_bar(self):
        bar = QFrame(self.stage)
        bar.setObjectName("bar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(18, 8, 22, 8)
        h.setSpacing(6)
        self.tiles = {}
        groups = (("EXPOSURE", (("iso", "ISO"), ("shutter", "SHUTTER"), ("ev", "EV"))),
                  ("OPTICS", (("focus", "FOCUS"), ("zoom", "ZOOM"))),
                  ("COLOR", (("wb", "WHITE BAL."),)))
        for gi, (title, items) in enumerate(groups):
            if gi:
                sep = QFrame()
                sep.setObjectName("vsep")
                sep.setFixedWidth(1)
                h.addWidget(sep)
            g = QVBoxLayout()
            g.setSpacing(2)
            t = QLabel(tr(title))
            t.setObjectName("grouptitle")
            g.addWidget(t)
            row = QHBoxLayout()
            row.setSpacing(2)
            for key, label in items:
                tile = ParamTile(key, tr(label))
                tile.clicked.connect(lambda _=False, k=key: self.toggle_popup(k))
                row.addWidget(tile)
                self.tiles[key] = tile
            g.addLayout(row)
            h.addLayout(g)
        h.addStretch(1)
        self.raw_check = QPushButton("RAW")
        self.raw_check.setObjectName("toggle")
        self.raw_check.setCheckable(True)
        self.raw_check.setToolTip(tr("Also save a DNG (RAW) file with the photo"))
        self.raw_check.setChecked(self.cfg.get("raw", False))
        self.raw_check.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.raw_check.toggled.connect(lambda _: self.save_cfg())
        self.hires_check = QPushButton("64MP")
        self.hires_check.setObjectName("toggle")
        self.hires_check.setCheckable(True)
        self.hires_check.setToolTip(tr("Full-resolution photo from the main camera (takes a few seconds)"))
        self.hires_check.setChecked(self.cfg.get("hires", False))
        self.hires_check.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hires_check.setEnabled(False)
        self.hires_check.toggled.connect(lambda _: (self.update_capture_toggles(), self.save_cfg()))
        self.mini_meter = AudioMeter(compact=True)
        self.mini_meter.setToolTip(tr("Audio"))
        self.mini_meter.clicked.connect(lambda: self.toggle_drawer("audio"))
        h.addWidget(self.mini_meter)
        h.addSpacing(14)
        tg = QVBoxLayout()
        tg.setSpacing(6)
        tg.addWidget(self.raw_check)
        tg.addWidget(self.hires_check)
        h.addLayout(tg)
        h.addSpacing(12)
        self.shot_btn = RoundButton("photo", 58)
        self.shot_btn.setToolTip(tr("Take photo  [Space]"))
        self.shot_btn.clicked.connect(self.capture)
        h.addWidget(self.shot_btn)
        h.addSpacing(12)
        self.rec_btn = RoundButton("rec", 72)
        self.rec_btn.setCheckable(True)
        self.rec_btn.setToolTip(tr("Record video  [Ctrl+R]"))
        self.rec_btn.toggled.connect(self.toggle_record)
        h.addWidget(self.rec_btn)
        self.bar = bar

    def build_overlays(self):
        s = self.stage
        self.top_left = QWidget(s)
        tl = QHBoxLayout(self.top_left)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(8)
        self.rec_chip = chip("", "recchip")
        self.rec_chip.hide()
        self.fmt_chip = chip("—", "chip")
        self.aids_chip = chip("", "accentchip")
        self.aids_chip.hide()
        for c in (self.rec_chip, self.fmt_chip, self.aids_chip):
            tl.addWidget(c)
        self.top_right = QWidget(s)
        tr_l = QHBoxLayout(self.top_right)
        tr_l.setContentsMargins(0, 0, 0, 0)
        tr_l.setSpacing(8)
        self.live_chip = chip("", "chip")
        self.live_chip.hide()
        self.dev_chip = chip(tr("Waiting for phone"), "chip")
        self.bat_chip = chip("", "chip")
        self.bat_chip.hide()
        for c in (self.live_chip, self.dev_chip, self.bat_chip):
            tr_l.addWidget(c)
        self.histw = Histogram()
        self.histw.setParent(s)
        self.lens_box = QFrame(s)
        self.lens_box.setObjectName("lensbox")
        self.lens_layout = QHBoxLayout(self.lens_box)
        self.lens_layout.setContentsMargins(5, 5, 5, 5)
        self.lens_layout.setSpacing(4)
        self.lens_btns = []
        self.lens_box.hide()
        self.toast = QLabel(s)
        self.toast.setObjectName("toast")
        self.toast.hide()

    def build_popup(self):
        p = QFrame(self.stage)
        p.setObjectName("popup")
        v = QVBoxLayout(p)
        v.setContentsMargins(16, 12, 16, 10)
        v.setSpacing(6)
        head = QHBoxLayout()
        self.pop_title = QLabel("")
        self.pop_title.setObjectName("poptitle")
        head.addWidget(self.pop_title, 1)
        self.pop_modes = QHBoxLayout()
        self.pop_modes.setSpacing(4)
        head.addLayout(self.pop_modes)
        v.addLayout(head)
        self.scale = ScaleWidget()
        self.scale.changed.connect(self.on_scale)
        v.addWidget(self.scale)
        hint = QLabel(tr("Wheel, drag or ← → to change"))
        hint.setObjectName("hint")
        v.addWidget(hint)
        p.setFixedSize(540, 136)
        p.hide()
        self.popup = p

    # ------------------------------------------------------------ layout
    def layout_overlays(self):
        W, H = self.stage.width(), self.stage.height()
        dw = DRAWER_W if self.drawer.isVisible() else 0
        self.rail.setGeometry(0, 0, RAIL_W, H)
        self.mini_meter.setVisible(W > 1250)
        self.bar.setGeometry(RAIL_W, H - BAR_H, W - RAIL_W, BAR_H)
        self.drawer.setGeometry(W - DRAWER_W, 0, DRAWER_W, H - BAR_H)
        vx, vw, vh = RAIL_W, max(200, W - RAIL_W - dw), H - BAR_H
        self.view.setGeometry(vx, 0, vw, vh)
        self.top_left.adjustSize()
        self.top_left.move(vx + 16, 14)
        self.top_right.adjustSize()
        self.top_right.move(vx + vw - self.top_right.width() - 16, 14)
        self.histw.setGeometry(vx + 16, 56, 230, 96)
        self.histw.setVisible(bool(self.opts.get("hist")) and self.view.img is not None)
        self.lens_box.setVisible(bool(self.lens_btns) and not self.popup.isVisible())
        self.lens_box.adjustSize()
        self.lens_box.move(vx + (vw - self.lens_box.width()) // 2, vh - self.lens_box.height() - 14)
        if self.popup.isVisible() and self.popup_key in self.tiles:
            t = self.tiles[self.popup_key]
            x = t.mapTo(self.stage, QPoint(0, 0)).x() - 10
            x = max(vx + 12, min(x, vx + vw - self.popup.width() - 12))
            self.popup.move(x, H - BAR_H - self.popup.height() - 10)
        if self.toast.isVisible():
            self.toast.adjustSize()
            self.toast.move(vx + (vw - self.toast.width()) // 2, 60)
        for wdg in (self.top_left, self.top_right, self.histw, self.lens_box, self.popup, self.toast):
            wdg.raise_()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def on_escape(self):
        if self.popup.isVisible():
            self.toggle_popup(None)
        elif self.drawer.isVisible():
            self.toggle_drawer(None)
        elif self.isFullScreen():
            self.showNormal()

    def toggle_drawer(self, key):
        if key is None or (self.drawer.isVisible() and self.drawer_page == key):
            self.drawer.hide()
            self.drawer_page = None
        else:
            self.pages.setCurrentIndex(self.page_index[key])
            self.drawer_title.setText(tr(self.PAGE_TITLES[key]))
            self.drawer_page = key
            self.drawer.show()
            self.drawer.raise_()
        for k, b in self.rail_btns.items():
            b.setChecked(k == self.drawer_page)
        self.layout_overlays()

    def show_toast(self, text, kind="info", ms=4000):
        self.toast.setProperty("kind", kind)
        self.toast.style().unpolish(self.toast)
        self.toast.style().polish(self.toast)
        self.toast.setText(text)
        self.toast.show()
        self.toast_timer.start(ms)
        self.layout_overlays()

    # ------------------------------------------------------------ parameter scale
    def scale_model(self, key):
        """Returns (title, mode buttons, scale labels, current index)."""
        st = self.state
        cam = self.cam() or {}
        ae_manual = st.get("ae") == "manual"
        ae_modes = [(tr("Auto"), not ae_manual, lambda: self.ae_auto.setChecked(True)),
                    (tr("Manual"), ae_manual, lambda: self.ae_manual.setChecked(True))]
        if key == "iso":
            idx = self.iso_slider.value()
            if not ae_manual and self.status.get("iso"):
                idx = min(range(len(self.isos)), key=lambda k: abs(self.isos[k] - self.status["iso"]))
            return "ISO", ae_modes, [str(v) for v in self.isos], idx
        if key == "shutter":
            idx = self.sh_slider.value()
            if not ae_manual and self.status.get("exposure"):
                ex = self.status["exposure"]
                idx = min(range(len(self.shutters)), key=lambda k: abs(math.log(self.shutters[k] / ex)))
            return tr("Shutter (exposure time)"), ae_modes, [fmt_shutter(v) for v in self.shutters], idx
        if key == "ev":
            lo, hi = self.ev_slider.minimum(), self.ev_slider.maximum()
            title = tr("EV (exposure compensation)") + ("  ·  " + tr("only in auto mode") if ae_manual else "")
            return title, [], [f"{v * self.ev_step:+.1f}" for v in range(lo, hi + 1)], self.ev_slider.value() - lo
        if key == "focus":
            mf = cam.get("min_focus", 0) or 0
            mode = st.get("af", "continuous")
            items = [fmt_focus(i / 1000 * mf) for i in range(0, 1001, 25)] if mf > 0 else [tr("fixed")]
            title = tr("Focus distance") + ("" if cam.get("focus_calibrated") else " " + tr("(approximate)"))
            modes = [(tr("Continuous"), mode == "continuous", lambda: self.set_af("continuous")),
                     (tr("Tap"), mode == "auto", lambda: self.set_af("auto")),
                     (tr("Manual"), mode == "manual", lambda: self.set_af("manual"))] if mf > 0 else []
            return title, modes, items, int(round(self.focus_slider.value() / 25))
        if key == "zoom":
            lo, hi = self.zoom_slider.minimum(), self.zoom_slider.maximum()
            return tr("Zoom"), [], [f"{v / 10:.1f}×" for v in range(lo, hi + 1)], self.zoom_slider.value() - lo
        if key == "wb":
            mode = st.get("awb", "auto")
            return (tr("White balance (Kelvin)"),
                    [(tr("Auto"), mode != "manual", lambda: self.set_awb("auto")),
                     (tr("Kelvin"), mode == "manual", lambda: self.set_awb("manual"))],
                    [f"{v * 50}K" for v in range(40, 201, 2)],
                    (self.k_slider.value() - 40) // 2 if mode == "manual" or not self.status.get("cct")
                    else max(0, min(80, (round(self.status["cct"] / 50) - 40) // 2)))
        return "", [], [], 0

    def toggle_popup(self, key):
        if key is None or (self.popup.isVisible() and self.popup_key == key):
            self.popup.hide()
            self.popup_key = None
        else:
            self.popup_key = key
            self.refresh_popup()
            self.popup.show()
            self.scale.setFocus()
        for k, t in self.tiles.items():
            t.setChecked(k == self.popup_key)
        self.layout_overlays()

    def refresh_popup(self):
        key = self.popup_key
        if key is None:
            return
        title, modes, items, idx = self.scale_model(key)
        self.pop_title.setText(title)
        while self.pop_modes.count():
            it = self.pop_modes.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for text, on, fn in modes:
            b = QPushButton(text)
            b.setObjectName("segon" if on else "seg")
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, f=fn: (f(), QTimer.singleShot(80, self.refresh_popup)))
            self.pop_modes.addWidget(b)
        self.scale.blockSignals(True)
        self.scale.set_items(items, idx)
        self.scale.blockSignals(False)
        self.scale.setEnabled(not (key == "ev" and self.state.get("ae") == "manual"))

    def on_scale(self, i):
        key = self.popup_key
        st = self.state
        if key in ("iso", "shutter"):
            if st.get("ae") != "manual":
                self.ae_manual.setChecked(True)
            (self.iso_slider if key == "iso" else self.sh_slider).setValue(i)
        elif key == "ev":
            self.ev_slider.setValue(self.ev_slider.minimum() + i)
        elif key == "focus":
            if st.get("af") != "manual":
                self.set_af("manual")
            self.focus_slider.setValue(i * 25)
        elif key == "zoom":
            self.zoom_slider.setValue(self.zoom_slider.minimum() + i)
        elif key == "wb":
            if st.get("awb") != "manual":
                self.set_awb("manual")
            self.k_slider.setValue(40 + i * 2)
        self.refresh_tiles()
        QTimer.singleShot(0, self.refresh_popup_modes)

    def refresh_popup_modes(self):
        if self.popup_key is None:
            return
        _, modes, _, _ = self.scale_model(self.popup_key)
        for i, (_text, on, _fn) in enumerate(modes):
            it = self.pop_modes.itemAt(i)
            if it and it.widget():
                w = it.widget()
                w.setObjectName("segon" if on else "seg")
                w.style().unpolish(w)
                w.style().polish(w)

    def set_af(self, mode):
        i = self.af_combo.findData(mode)
        if i >= 0 and self.af_combo.isEnabled():
            self.af_combo.setCurrentIndex(i)
            self.on_af_mode(i)

    def set_awb(self, mode):
        i = self.awb_combo.findData(mode)
        if i >= 0:
            self.awb_combo.setCurrentIndex(i)
            self.on_awb_mode(i)

    def refresh_tiles(self):
        st, s = self.state, self.status
        man = st.get("ae") == "manual"
        if man:
            iso = self.isos[self.iso_slider.value()] if self.isos else st.get("iso")
            ex = self.shutters[self.sh_slider.value()] if self.shutters else st.get("exposure")
        else:
            iso, ex = s.get("iso"), s.get("exposure")
        self.tiles["iso"].set_value(str(iso) if iso else "-", "M" if man else "A")
        self.tiles["shutter"].set_value(fmt_shutter(ex) if ex else "-", "M" if man else "A")
        self.tiles["ev"].set_value(f"{self.ev_slider.value() * self.ev_step:+.1f}" if not man else "—")
        cam = self.cam() or {}
        af = st.get("af", "continuous")
        if cam.get("min_focus", 0) > 0:
            d = self.focus_slider.value() / 1000 * cam["min_focus"] if af == "manual" else s.get("focus")
            self.tiles["focus"].set_value(fmt_focus(d), "M" if af == "manual" else "A")
        else:
            self.tiles["focus"].set_value(tr("fixed"), "")
        self.tiles["zoom"].set_value(f"{self.zoom_slider.value() / 10:.1f}×")
        if st.get("awb") == "manual":
            self.tiles["wb"].set_value(f"{self.k_slider.value() * 50}K", "M")
        else:
            self.tiles["wb"].set_value(f"~{s['cct']}K" if s.get("cct") else tr("Auto"), "A")
        self.k_label.setText(f"{self.k_slider.value() * 50} K")
        self.tint_label.setText(f"Tint {self.tint_slider.value():+d}")
        for sl, view in ((self.k_slider, self.k_view), (self.tint_slider, self.tint_view)):
            if view.value() != sl.value():
                view.blockSignals(True)
                view.setValue(sl.value())
                view.blockSignals(False)
            view.setEnabled(sl.isEnabled())
        fps = st.get("fps", 30)
        if man and ex and ex > 1e9 / fps * 1.01:
            self.sh_warn.setText(tr("Shutter longer than 1/{fps}: video drops to {f} fps.", fps=fps, f=f"{1e9 / ex:.2g}"))
            self.sh_warn.show()
        else:
            self.sh_warn.hide()

    # ------------------------------------------------------------ lenses
    def rebuild_lenses(self):
        for b in self.lens_btns:
            b.deleteLater()
        self.lens_btns = []
        kinds = [(camera_kind(c, self.cams), c) for c in self.cams]
        main = next((c for k, c in kinds if k == "Main"), None)
        entries = [(tr("Wide"), c["id"], 1.0) for k, c in kinds if k == "Ultra wide"]
        if main:
            entries.append(("1×", main["id"], 1.0))
            if (main.get("zoom") or [1, 1])[1] >= 2:
                entries.append(("2×", main["id"], 2.0))
        for k, c in kinds:
            if k == "Tele" and main and main.get("focal"):
                entries.append((f"{c.get('focal', 0) / main['focal']:.0f}×", c["id"], 1.0))
        entries += [(tr("Macro"), c["id"], 1.0) for k, c in kinds if k == "Macro"]
        entries += [(tr("Front"), c["id"], 1.0) for k, c in kinds if k == "Front"]
        for text, cid, zoom in entries:
            b = QPushButton(text)
            b.setObjectName("lens")
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, c=cid, z=zoom: self.pick_lens(c, z))
            b.lens = (cid, zoom)
            self.lens_layout.addWidget(b)
            self.lens_btns.append(b)
        self.lens_box.setVisible(bool(entries))
        self.update_lenses()
        self.layout_overlays()

    def pick_lens(self, cid, zoom):
        if str(self.state.get("camera")) != str(cid):
            self.queue_set(camera=cid, zoom=zoom)
        else:
            self.zoom_slider.setValue(int(round(zoom * 10)))
        self.update_lenses()

    def update_lenses(self):
        cur = str(self.state.get("camera"))
        z = self.zoom_slider.value() / 10
        best = None
        for b in self.lens_btns:
            cid, zoom = b.lens
            if str(cid) == cur and (best is None or abs(zoom - z) < abs(best.lens[1] - z)):
                best = b
        for b in self.lens_btns:
            b.setChecked(b is best)

    # ------------------------------------------------------------ status
    def set_enabled(self, on):
        self.connected = on
        for w in (self.cam_combo, self.size_combo, self.fps_combo, self.bitrate_combo, self.shot_btn, self.rec_btn,
                  self.lens_box):
            w.setEnabled(on)
        for t in self.tiles.values():
            t.setEnabled(on)
        if not on and self.popup.isVisible():
            self.toggle_popup(None)

    def update_capture_toggles(self):
        cam = self.cam() or {}
        has_hires = bool(cam.get("hires"))
        self.hires_check.setEnabled(has_hires)
        if has_hires:
            w64, h64 = cam["hires"]
            self.hires_check.setText(f"{round(w64 * h64 / 1e6)}MP")
        self.raw_check.setEnabled(bool(cam.get("raw")) and not (has_hires and self.hires_check.isChecked()))

    # ------------------------------------------------------------ phone app
    @staticmethod
    def find_apk():
        for p in (APP_DIR / "Orb.apk", RES_DIR / "Orb.apk", APP_DIR.parent / "Orb.apk"):
            if p.exists():
                return p
        return None

    def install_apk(self):
        apk = self.find_apk()
        if apk is None:
            QMessageBox.warning(self, "Orb", tr("Orb.apk was not found in the program folder."))
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            code, out = adb("install", "-r", "-g", str(apk), timeout=120)
            if code == 0 and "Success" in out:
                adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity")
                msg = tr("The app was installed and opened on the phone.")
            else:
                pc, _ = adb("push", str(apk), "/sdcard/Download/Orb.apk", timeout=120)
                if "USER_RESTRICTED" in out:
                    why = tr("The phone (MIUI) did not allow installing over USB.")
                elif "no devices" in out or "not found" in out:
                    why = tr("Phone not found.")
                else:
                    why = tr("Could not install: {out}", out=out[-300:])
                if pc == 0:
                    msg = why + "\n\n" + tr(
                        "The APK was copied to the phone's Download folder. On the phone open Files → Download → "
                        "Orb.apk, install it, then open Orb once.\n\nTo automate this on Xiaomi: Developer options → "
                        "turn on 'Install via USB'.")
                else:
                    msg = why
        finally:
            QApplication.restoreOverrideCursor()
        QMessageBox.information(self, "Orb", msg)

    def on_lang(self, _):
        code = self.lang_combo.currentData()
        if code == lang():
            return
        self.cfg["lang"] = code
        self.save_cfg()
        set_lang(code)
        if QMessageBox.question(self, "Orb", tr("Restart Orb now to switch the language?")) == \
                QMessageBox.StandardButton.Yes:
            args = sys.argv[1:] if FROZEN else [str(Path(__file__).resolve()), *sys.argv[1:]]
            self.close()
            QProcess.startDetached(sys.executable, args)

    # ------------------------------------------------------------ helpers
    def cam(self):
        cid = str(self.state.get("camera", "0"))
        for c in self.cams:
            if c["id"] == cid:
                return c
        return None

    def save_dir(self):
        d = Path(self.cfg["save_dir"])
        d.mkdir(parents=True, exist_ok=True)
        return str(d)

    def save_cfg(self):
        self.cfg.update({k: self.opts[k] for k in ("grid", "peaking", "zebra", "hist", "peak_thresh", "rotation",
                                                   "mirror")})
        self.cfg["raw"] = self.raw_check.isChecked()
        self.cfg["hires"] = self.hires_check.isChecked()
        self.cfg["rec_audio"] = self.opts.get("rec_audio", True)
        if hasattr(self, "out_combo") and self.out_combo.currentData():
            self.cfg["monitor_dev"] = self.out_combo.currentData()
        save_json(CONFIG_FILE, self.cfg)

    def set_opt(self, k, v):
        self.opts[k] = v
        self.view.update()
        self.save_cfg()
        self.update_aids()
        self.layout_overlays()

    def update_aids(self):
        names = [n for k, n in (("peaking", "PEAKING"), ("zebra", "ZEBRA"), ("grid", "GRID")) if self.opts.get(k)]
        self.aids_chip.setText(" · ".join(names))
        self.aids_chip.setVisible(bool(names))

    def queue_set(self, **kw):
        if self.updating:
            return
        self.pending_set.update(kw)
        self.state.update(kw)
        self.send_timer.start()

    def flush_set(self):
        if not self.pending_set:
            return
        msg = {"cmd": "set", **self.pending_set}
        self.pending_set = {}
        self.ctrl.send(msg)

    def tick(self):
        if self.rec_started is not None:
            t = int(time.time() - self.rec_started)
            self.rec_chip.setText(f"●  REC  {t // 60:02d}:{t % 60:02d}")
            self.layout_overlays()

    # ------------------------------------------------------------ events
    def on_link(self, ok, msg):
        self.link_label.setText(msg)
        self.set_enabled(ok)
        if not ok:
            self.view.message = msg
            self.view.img = None
            self.view.update()
            self.first_state = True
            self.dev_chip.setText(tr("Waiting for phone"))
            self.dev_chip.setProperty("ok", False)
            for c in (self.live_chip, self.bat_chip):
                c.hide()
            self.fmt_chip.setText("—")
        else:
            self.dev_chip.setProperty("ok", True)
        self.dev_chip.style().unpolish(self.dev_chip)
        self.dev_chip.style().polish(self.dev_chip)
        self.layout_overlays()

    def on_message(self, m):
        t = m.get("type")
        if t == "caps":
            self.caps = m
            self.cams = [c for c in m.get("cameras", []) if not c.get("logical")]
            if m.get("platform") == "ios":
                self.link_label.setText(tr("Connected: {model} (iOS {ios})", model=m.get("model"), ios=m.get("ios")))
            else:
                self.link_label.setText(tr("Connected: {model} (Android {android})", model=m.get("model"),
                                           android=m.get("android")))
            self.dev_chip.setText(f"●  {m.get('model', '')} · USB")
            self.updating = True
            self.cam_combo.clear()
            for c in self.cams:
                self.cam_combo.addItem(camera_label(c, self.cams), c["id"])
            self.updating = False
            self.rebuild_lenses()
            self.fill_mics(m.get("mics", []))
        elif t == "mics":
            self.fill_mics(m.get("mics", []))
        elif t == "state":
            first = self.first_state
            self.first_state = False
            self.state = m
            self.apply_state()
            last = self.cfg.get("last")
            if first and last:
                diff = {k: v for k, v in last.items() if m.get(k) != v}
                if diff:
                    self.ctrl.send({"cmd": "set", **diff})
        elif t == "status":
            self.status = m
            self.update_live()
        elif t == "error":
            self.show_toast(tr_phone(m.get("msg", "")), "error", 6000)
        elif t == "info":
            self.show_toast(tr_phone(m.get("msg", "")))

    def apply_state(self):
        st = self.state
        cam = self.cam()
        self.updating = True
        try:
            i = self.cam_combo.findData(str(st.get("camera")))
            if i >= 0:
                self.cam_combo.setCurrentIndex(i)
            if cam:
                self.size_combo.clear()
                for w, h in cam.get("video_sizes", []):
                    g = math.gcd(w, h)
                    self.size_combo.addItem(f"{w}×{h}  ({w // g}:{h // g})", f"{w}x{h}")
                i = self.size_combo.findData(f"{st.get('width')}x{st.get('height')}")
                if i >= 0:
                    self.size_combo.setCurrentIndex(i)
                self.fps_combo.clear()
                for v in sorted({r[1] for r in cam.get("fps_ranges", [])}):
                    self.fps_combo.addItem(f"{v} fps", v)
                i = self.fps_combo.findData(st.get("fps"))
                if i >= 0:
                    self.fps_combo.setCurrentIndex(i)
                lo, hi = cam.get("iso", [100, 3200])
                self.isos = sorted({lo, hi, *[v for v in ISO_STOPS if lo <= v <= hi]})
                self.iso_slider.setRange(0, len(self.isos) - 1)
                iso = st.get("iso", 100)
                self.iso_slider.setValue(min(range(len(self.isos)), key=lambda k: abs(self.isos[k] - iso)))
                elo, ehi = cam.get("exposure", [100000, 1000000000])
                self.shutters = sorted({int(v * 1e9) for v in SHUTTER_STOPS if elo <= v * 1e9 <= ehi} | {elo, ehi})
                self.sh_slider.setRange(0, len(self.shutters) - 1)
                ex = st.get("exposure", 16666666)
                self.sh_slider.setValue(min(range(len(self.shutters)),
                                            key=lambda k: abs(math.log(self.shutters[k] / ex))))
                evlo, evhi = cam.get("ev", [-24, 12])
                self.ev_slider.setRange(evlo, evhi)
                self.ev_step = cam.get("ev_step", 1 / 6) or 1 / 6
                zlo, zhi = cam.get("zoom", [1, 1])
                self.zoom_slider.setRange(int(round(zlo * 10)), max(int(round(zlo * 10)), int(round(zhi * 10))))
                can_focus = cam.get("min_focus", 0) > 0
                self.af_combo.setEnabled(can_focus)
                self.focus_slider.setEnabled(can_focus and st.get("af") == "manual")
                self.torch.setEnabled(bool(cam.get("flash")))
                self.update_capture_toggles()
            self.bitrate_combo.setCurrentIndex(max(0, self.bitrate_combo.findData(st.get("bitrate"))))
            manual = st.get("ae") == "manual"
            self.ae_manual.setChecked(manual)
            self.ae_auto.setChecked(not manual)
            self.ae_lock.setEnabled(not manual)
            self.ae_lock.setChecked(bool(st.get("ae_lock")))
            self.ev_slider.setValue(int(st.get("ev", 0)))
            self.ab_combo.setCurrentIndex(max(0, self.ab_combo.findData(st.get("antibanding"))))
            self.af_combo.setCurrentIndex(max(0, self.af_combo.findData(st.get("af"))))
            if cam and cam.get("min_focus", 0) > 0:
                self.focus_slider.setValue(int(round(float(st.get("focus", 0)) / cam["min_focus"] * 1000)))
            self.awb_combo.setCurrentIndex(max(0, self.awb_combo.findData(st.get("awb"))))
            man_wb = st.get("awb") == "manual"
            self.k_slider.setEnabled(man_wb)
            self.tint_slider.setEnabled(man_wb)
            self.awb_lock.setEnabled(not man_wb)
            self.awb_lock.setChecked(bool(st.get("awb_lock")))
            self.k_slider.setValue(int(round(st.get("kelvin", 5500) / 50)))
            self.tint_slider.setValue(int(st.get("tint", 0)))
            self.zoom_slider.setValue(int(round(float(st.get("zoom", 1)) * 10)))
            self.torch.setChecked(bool(st.get("torch")))
            self.stab.setChecked(bool(st.get("stab")))
            self.nr_combo.setCurrentIndex(max(0, self.nr_combo.findData(st.get("nr"))))
            self.edge_combo.setCurrentIndex(max(0, self.edge_combo.findData(st.get("edge"))))
            self.audio_sw.setChecked(bool(st.get("audio", True)))
            self.mic_combo.setCurrentIndex(max(0, self.mic_combo.findData(str(st.get("mic", "")))))
            self.src_combo.setCurrentIndex(max(0, self.src_combo.findData(st.get("audio_src", "camcorder"))))
            self.stereo_sw.setChecked(bool(st.get("stereo")))
            self.ns_sw.setChecked(bool(st.get("ns")))
            self.agc_sw.setChecked(bool(st.get("agc")))
            self.opts["fps"] = st.get("fps", 30)
        finally:
            self.updating = False
        self.refresh_tiles()
        self.update_lenses()
        self.refresh_popup()
        self.cfg["last"] = {k: st[k] for k in ("camera", "width", "height", "fps", "bitrate", "audio", "mic",
                                               "audio_src", "stereo", "ns", "agc") if k in st}
        self.save_cfg()

    def update_live(self):
        s = self.status
        self.refresh_tiles()
        if "focus" in s and self.state.get("af") != "manual":
            af = AF_STATE.get(s.get("af_state", 0), "")
            self.live_chip.setText(("AF · " + tr(af)) if af else "")
            self.live_chip.setVisible(bool(af))
        else:
            self.live_chip.hide()
        if s.get("battery", -1) >= 0:
            if "battery_temp" in s:
                self.bat_chip.setText(f"{s['battery']}%  ·  {s.get('battery_temp', 0):.0f}°C")
            elif s.get("thermal") in ("serious", "critical"):
                self.bat_chip.setText(f"{s['battery']}%  ·  {tr('Phone is hot')}")
            else:
                self.bat_chip.setText(f"{s['battery']}%")
            self.bat_chip.show()
        v = self.vinfo
        if v:
            self.fmt_chip.setText(f"{v['w']}×{v['h']}  ·  {v['fps']:.0f}/{s.get('fps', 0):.0f} fps  ·  "
                                  f"{v['mbps']:.1f} Mbit/s")
        self.layout_overlays()

    def on_video_info(self, info):
        self.vinfo = info
        self.update_live()

    def on_frame(self):
        p = self.video.take()
        if p is None:
            return
        first = self.view.img is None
        self.view.set_payload(p)
        if "hist" in p:
            self.histw.set_hist(p["hist"])
        if first:
            self.layout_overlays()

    # --- control events
    def on_size(self, _):
        w, h = (int(v) for v in self.size_combo.currentData().split("x"))
        self.queue_set(width=w, height=h)

    def on_ae_mode(self, auto):
        if self.updating:
            return
        if not auto:
            # start from the current auto values so the picture doesn't jump
            if self.status.get("iso") and self.isos:
                iso = self.status["iso"]
                self.updating = True
                self.iso_slider.setValue(min(range(len(self.isos)), key=lambda k: abs(self.isos[k] - iso)))
                ex = self.status.get("exposure", 16666666)
                self.sh_slider.setValue(min(range(len(self.shutters)),
                                            key=lambda k: abs(math.log(self.shutters[k] / ex))))
                self.updating = False
            self.queue_set(ae="manual", iso=self.isos[self.iso_slider.value()],
                           exposure=self.shutters[self.sh_slider.value()])
        else:
            self.queue_set(ae="auto")
        self.ae_lock.setEnabled(auto)
        self.refresh_tiles()

    def on_iso(self, i):
        self.refresh_tiles()
        self.queue_set(iso=self.isos[i])

    def on_shutter(self, i):
        self.refresh_tiles()
        self.queue_set(exposure=self.shutters[i])

    def on_ev(self, v):
        self.refresh_tiles()
        self.queue_set(ev=v)

    def on_af_mode(self, _):
        mode = self.af_combo.currentData()
        cam = self.cam()
        if mode == "manual" and cam and "focus" in self.status and cam.get("min_focus"):
            self.updating = True
            self.focus_slider.setValue(int(round(self.status["focus"] / cam["min_focus"] * 1000)))
            self.updating = False
            self.queue_set(af="manual", focus=self.status["focus"])
        else:
            self.queue_set(af=mode)
        self.focus_slider.setEnabled(mode == "manual")
        self.refresh_tiles()

    def on_focus(self, v):
        self.refresh_tiles()
        cam = self.cam()
        if cam:
            self.queue_set(focus=round(v / 1000 * cam["min_focus"], 4))

    def on_awb_mode(self, _):
        mode = self.awb_combo.currentData()
        if mode == "manual" and self.status.get("cct") and self.state.get("awb") != "manual":
            self.updating = True
            self.k_slider.setValue(int(round(self.status["cct"] / 50)))
            self.updating = False
        if mode == "manual":
            self.queue_set(awb="manual", kelvin=self.k_slider.value() * 50, tint=self.tint_slider.value())
        else:
            self.queue_set(awb=mode)
        self.k_slider.setEnabled(mode == "manual")
        self.tint_slider.setEnabled(mode == "manual")
        self.awb_lock.setEnabled(mode != "manual")
        self.refresh_tiles()

    def on_kelvin(self, v):
        self.refresh_tiles()
        self.queue_set(kelvin=v * 50)

    def on_tint(self, v):
        self.refresh_tiles()
        self.queue_set(tint=v)

    def on_zoom(self, v):
        self.refresh_tiles()
        self.update_lenses()
        self.queue_set(zoom=v / 10)

    def on_tap(self, x, y):
        self.ctrl.send({"cmd": "tap", "x": x, "y": y})

    def rotate(self):
        self.set_opt("rotation", (self.opts.get("rotation", 0) + 90) % 360)

    # --- photo / video
    def capture(self):
        if not self.shot_btn.isEnabled():
            return
        hires = self.hires_check.isChecked() and self.hires_check.isEnabled()
        if not self.ctrl.send({"cmd": "capture", "hires": hires,
                               "raw": self.raw_check.isChecked() and self.raw_check.isEnabled() and not hires}):
            self.show_toast(tr("Phone not connected"), "error")
        self.save_cfg()

    def add_recent(self, path):
        it = QListWidgetItem(Path(path).name)
        it.setData(Qt.ItemDataRole.UserRole, str(path))
        self.recent.insertItem(0, it)
        while self.recent.count() > 30:
            self.recent.takeItem(self.recent.count() - 1)

    def open_recent(self, item):
        p = item.data(Qt.ItemDataRole.UserRole)
        if p and Path(p).exists() and os.name == "nt":
            os.startfile(p)

    def on_file(self, name, data):
        path = Path(self.save_dir()) / name
        path.write_bytes(data)
        self.add_recent(path)
        self.show_toast(tr("Saved: {name} ({mb:.1f} MB)", name=path.name, mb=len(data) / 1e6), "ok")

    def save_frame(self):
        p = self.view.payload
        if p is None:
            return
        img = QImage(p["rgb"].data, p["w"], p["h"], p["w"] * 3, QImage.Format.Format_RGB888).copy()
        rot = self.opts.get("rotation", 0)
        if rot:
            img = img.transformed(QTransform().rotate(rot))
        path = Path(self.save_dir()) / time.strftime("FRAME_%Y%m%d_%H%M%S.png")
        img.save(str(path))
        self.add_recent(path)
        self.show_toast(tr("Saved: {name}", name=path.name), "ok")

    def toggle_record(self, on):
        if on:
            path = Path(self.save_dir()) / time.strftime("VID_%Y%m%d_%H%M%S.mp4")
            self.rec_path = path
            self.video.rec_request = ("start", str(path))
        else:
            self.video.rec_request = ("stop",)
        self.rec_btn.update()

    def on_record_status(self, msg):
        if msg.startswith("REC:"):
            self.rec_started = time.time()
            self.rec_chip.show()
            self.tick()
            return
        self.rec_started = None
        self.rec_chip.hide()
        if self.rec_btn.isChecked():
            self.rec_btn.blockSignals(True)
            self.rec_btn.setChecked(False)
            self.rec_btn.blockSignals(False)
            self.rec_btn.update()
        if getattr(self, "rec_path", None) and Path(self.rec_path).exists() and self.rec_path.name in msg:
            self.add_recent(self.rec_path)
        self.show_toast(msg, "ok" if self.rec_path and self.rec_path.name in msg else "info")
        self.layout_overlays()

    def choose_dir(self):
        d = QFileDialog.getExistingDirectory(self, tr("Save folder"), self.cfg["save_dir"])
        if d:
            self.cfg["save_dir"] = d
            self.dir_label.setText(d)
            self.save_cfg()

    # --- virtual camera
    def toggle_vcam(self, on):
        self.opts["vcam"] = on

    def on_vcam_status(self, msg):
        if msg.startswith("ERR:"):
            self.vcam_cb.blockSignals(True)
            self.vcam_cb.setChecked(False)
            self.vcam_cb.blockSignals(False)
            self.vcam_label.setText(tr("Virtual camera not found. Install OBS Studio (it adds its own virtual camera "
                                       "driver), then turn it on again.") + f"\n({msg[4:]})")
        else:
            self.vcam_label.setText(msg)

    # --- presets
    PRESET_KEYS = ("camera", "width", "height", "fps", "bitrate", "ae", "iso", "exposure", "ev", "af", "focus",
                   "awb", "kelvin", "tint", "zoom", "torch", "stab", "antibanding", "nr", "edge")

    def refresh_presets(self, select=None):
        self.preset_list.clear()
        for name in self.presets:
            self.preset_list.addItem(name)
        if select:
            items = self.preset_list.findItems(select, Qt.MatchFlag.MatchExactly)
            if items:
                self.preset_list.setCurrentItem(items[0])

    def current_preset(self):
        it = self.preset_list.currentItem()
        return it.text() if it else ""

    def apply_preset(self):
        p = self.presets.get(self.current_preset())
        if p:
            self.ctrl.send({"cmd": "set", **p})

    def save_preset(self):
        name, ok = QInputDialog.getText(self, tr("Save preset"), tr("Name:"), text=self.current_preset())
        if ok and name.strip():
            self.presets[name.strip()] = {k: self.state[k] for k in self.PRESET_KEYS if k in self.state}
            save_json(PRESETS_FILE, self.presets)
            self.refresh_presets(name.strip())

    def delete_preset(self):
        name = self.current_preset()
        if name and QMessageBox.question(self, tr("Delete"), tr("Delete preset '{name}'?", name=name)) == \
                QMessageBox.StandardButton.Yes:
            self.presets.pop(name, None)
            save_json(PRESETS_FILE, self.presets)
            self.refresh_presets()

    def closeEvent(self, e):
        self.cfg["geometry"] = bytes(self.saveGeometry().toBase64()).decode()
        self.save_cfg()
        self.video.rec_request = ("stop",)
        time.sleep(0.1)
        self.ctrl.stop()
        self.video.stop()
        self.ctrl.wait(3000)
        self.video.wait(3000)
        self.audio.close()
        super().closeEvent(e)


QSS = f"""
* {{ font-family: 'Segoe UI'; font-size: 10pt; color: {TEXT}; }}
QMainWindow, #stage {{ background: #05080F; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {LINE}; padding: 4px 6px; }}
#rail {{ background: {BG}; border-right: 1px solid {LINE}; }}
#railbtn {{ background: transparent; border: none; border-radius: 10px; color: #B8C3D9; font-size: 8pt; padding-top: 4px; }}
#railbtn:hover {{ background: rgba(255,255,255,0.06); }}
#railbtn:checked {{ background: {BLUE}; color: white; }}
#drawer {{ background: {PANEL}; border-left: 1px solid {LINE}; }}
#page, QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; }}
#drawertitle {{ font-size: 14pt; font-weight: 600; }}
#closebtn {{ background: transparent; border: none; color: {MUTED}; font-size: 12pt; padding: 2px 6px; }}
#closebtn:hover {{ color: white; }}
#section {{ color: {MUTED}; font-size: 8pt; font-weight: 700; letter-spacing: 1px; padding-top: 10px; }}
#rowlabel {{ color: #C9D3E6; }}
#hint {{ color: {MUTED}; font-size: 9pt; }}
#warn {{ color: {ORANGE}; font-size: 9pt; }}
#bar {{ background: {BG}; border-top: 1px solid {LINE}; }}
#vsep {{ background: {LINE}; margin: 6px 8px; }}
#grouptitle {{ color: #6D7C99; font-size: 7pt; font-weight: 700; letter-spacing: 1px; padding-left: 12px; }}
#toggle {{ background: transparent; border: 1px solid {LINE}; border-radius: 8px; padding: 4px 10px; color: {MUTED};
           font-weight: 600; font-size: 9pt; min-width: 44px; }}
#toggle:checked {{ border-color: {ORANGE}; color: {ORANGE}; background: rgba(255,160,0,0.10); }}
#toggle:disabled {{ color: #46526D; border-color: #1A2440; }}
#chip, #accentchip, #recchip {{ background: rgba(11,18,38,0.82); border-radius: 13px; padding: 4px 12px;
                                font-size: 9pt; font-weight: 600; }}
#chip[ok="true"] {{ color: {GREEN}; }}
#accentchip {{ color: {ORANGE}; }}
#recchip {{ background: {RED}; color: white; }}
#lensbox {{ background: rgba(11,18,38,0.86); border-radius: 22px; }}
#lens {{ background: transparent; border: none; border-radius: 17px; min-width: 34px; min-height: 34px;
         padding: 0 10px; font-weight: 600; color: #C9D3E6; }}
#lens:hover {{ background: rgba(255,255,255,0.08); }}
#lens:checked {{ background: {BLUE}; color: white; }}
#popup {{ background: rgba(17,26,51,0.97); border: 1px solid {LINE}; border-radius: 14px; }}
#poptitle {{ font-weight: 600; }}
#seg, #segon {{ border-radius: 8px; padding: 3px 10px; font-size: 9pt; border: 1px solid {LINE}; background: transparent; }}
#segon {{ background: {BLUE}; border-color: {BLUE}; color: white; }}
#seg:hover {{ border-color: {BLUE}; }}
#toast {{ background: rgba(17,26,51,0.96); border: 1px solid {LINE}; border-radius: 12px; padding: 8px 16px; }}
#toast[kind="error"] {{ border-color: {RED}; color: #FFC9C8; }}
#toast[kind="ok"] {{ border-color: {GREEN}; }}
QPushButton {{ background: #18234A; border: 1px solid {LINE}; border-radius: 8px; padding: 6px 12px; }}
QPushButton:hover {{ border-color: {BLUE}; }}
QPushButton:disabled {{ color: #55627F; }}
QPushButton#primary {{ background: {BLUE}; border-color: {BLUE}; color: white; font-weight: 600; }}
QComboBox {{ background: #0D1530; border: 1px solid {LINE}; border-radius: 8px; padding: 5px 10px; min-height: 20px; }}
QComboBox:hover {{ border-color: {BLUE}; }}
QComboBox:disabled {{ color: #55627F; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {PANEL}; border: 1px solid {LINE}; selection-background-color: {BLUE};
                               outline: none; }}
QListWidget {{ background: #0D1530; border: 1px solid {LINE}; border-radius: 8px; padding: 4px; outline: none; }}
QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}
QListWidget::item:selected {{ background: {BLUE}; color: white; }}
QListWidget::item:hover:!selected {{ background: rgba(255,255,255,0.05); }}
QSlider::groove:horizontal {{ height: 4px; background: #24335A; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {BLUE}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; }}
QSlider::sub-page:horizontal:disabled {{ background: #33405F; }}
QSlider::handle:horizontal:disabled {{ background: #55627F; }}
QScrollBar:vertical {{ background: transparent; width: 8px; }}
QScrollBar::handle:vertical {{ background: #2A3A63; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QMessageBox, QInputDialog, QFileDialog {{ background: {PANEL}; }}
QLineEdit {{ background: #0D1530; border: 1px solid {LINE}; border-radius: 6px; padding: 5px; }}
"""


def dark_title_bar(win):
    """Matches the Windows 10/11 title bar to the app colours (dark background, light text)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        hwnd = ctypes.c_void_p(int(win.winId()))
        dwm = ctypes.windll.dwmapi

        def setattr_(attr, value):
            v = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))

        def colorref(hexstr):
            r, g, b = int(hexstr[1:3], 16), int(hexstr[3:5], 16), int(hexstr[5:7], 16)
            return r | (g << 8) | (b << 16)

        setattr_(20, 1)                      # DWMWA_USE_IMMERSIVE_DARK_MODE
        setattr_(35, colorref(BG))           # DWMWA_CAPTION_COLOR (Windows 11)
        setattr_(36, colorref(TEXT))         # DWMWA_TEXT_COLOR
        setattr_(34, colorref(LINE))         # DWMWA_BORDER_COLOR
    except Exception:  # noqa: BLE001
        pass


def style_app(app):
    app.setStyle("Fusion")
    from PySide6.QtGui import QPalette
    pal = QPalette()
    for role, col in ((QPalette.ColorRole.Window, PANEL), (QPalette.ColorRole.WindowText, TEXT),
                      (QPalette.ColorRole.Base, "#0D1530"), (QPalette.ColorRole.AlternateBase, PANEL),
                      (QPalette.ColorRole.Text, TEXT), (QPalette.ColorRole.Button, "#18234A"),
                      (QPalette.ColorRole.ButtonText, TEXT), (QPalette.ColorRole.Highlight, BLUE),
                      (QPalette.ColorRole.HighlightedText, "#FFFFFF")):
        pal.setColor(role, QColor(col))
    if hasattr(QPalette.ColorRole, "Accent"):
        pal.setColor(QPalette.ColorRole.Accent, QColor(BLUE))
    app.setPalette(pal)
    app.setStyleSheet(QSS)
    app.setFont(QFont("Segoe UI", 10))


def main():
    set_lang(load_json(CONFIG_FILE, {}).get("lang", "en"))
    if os.environ.get("ORB_LANG"):
        set_lang(os.environ["ORB_LANG"])
    app = QApplication(sys.argv)
    app.setApplicationName("Orb")
    style_app(app)
    w = MainWindow()
    w.show()
    shot = os.environ.get("ORB_SELFTEST")
    if shot:  # self-test of a build: saves a screenshot of the window and exits
        if os.environ.get("ORB_SELFTEST_PAGE"):
            QTimer.singleShot(1500, lambda: w.toggle_drawer(os.environ["ORB_SELFTEST_PAGE"]))
        if os.environ.get("ORB_SELFTEST_VMIC"):
            QTimer.singleShot(2000, lambda: w.vmic_sw.setChecked(True))
        if os.environ.get("ORB_SELFTEST_REC"):
            QTimer.singleShot(4000, lambda: w.rec_btn.setChecked(True))

        def done():
            if w.rec_btn.isChecked():
                w.rec_btn.setChecked(False)
                t_end = time.time() + 1.5
                while time.time() < t_end:
                    QApplication.processEvents()
                    time.sleep(0.02)
            pop = os.environ.get("ORB_SELFTEST_POPUP")
            if pop and w.connected:
                w.toggle_popup(pop)
            QApplication.processEvents()
            w.grab().save(shot)
            Path(shot + ".txt").write_text("\n".join([w.dev_chip.text(), w.fmt_chip.text(), w.link_label.text(),
                                                     w.level_label.text(), "audio_rel_us=" + str(getattr(w.video, "last_audio_rel", None)),
                                                     "v-a_us=" + str(getattr(w.video, "last_vpts", 0) - getattr(w.video, "last_apts", 0)),
                                                     str(getattr(w, "rec_path", ""))]),
                                           encoding="utf-8")
            w.close()
        QTimer.singleShot(int(os.environ.get("ORB_SELFTEST_MS", "10000")), done)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
