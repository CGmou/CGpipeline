"""Muffin Review — the pipeline's own review player (no RV / xStudio needed).

Kitsu-style: opened on a TASK, it shows that task's revisions (r001, r002 … submitted
from the DCCs via "Submit for Review") and its history thread of comments, status
changes and drawn-over frames (core/reviews.py). Nothing to pick by hand. Supervisors
get a queue of every task Waiting For Approval; Approve / Retake posts to the history and
moves on to the next task. Loose files can still be played (Tools > Muffin Review).

Plays EXR sequences (float, exposure + linear->sRGB), PNG/JPG/TIF/DPX/TGA sequences,
MOV/MP4 (OpenCV) and stills. Playback, A/B wipe, zoom/pan, channels, drawing.
Decoders are optional imports: OpenImageIO -> OpenEXR -> imageio for EXR; OpenCV for
movies; Qt for 8-bit.

Run standalone:  python -m ui.review_player <file-or-folder> [...]
"""

import os
import sys
import threading
from collections import OrderedDict
from datetime import datetime

if __name__ == "__main__":   # standalone: use the bundled packages in vendor/
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import vendor_path
    vendor_path.activate()

import numpy as np
from PySide6.QtCore import Qt, QTimer, QPointF, QRectF, Signal, QSize, QEvent
from PySide6.QtGui import (QImage, QPainter, QPen, QColor, QKeySequence, QShortcut,
                           QPainterPath, QFont)
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                               QSlider, QPushButton, QLabel, QListWidget, QListWidgetItem,
                               QSplitter, QDoubleSpinBox, QFrame, QComboBox, QCheckBox,
                               QMessageBox, QInputDialog, QAbstractItemView,
                               QTextBrowser, QPlainTextEdit, QMenu,
                               QColorDialog, QFileDialog)

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import review, reviews  # noqa: E402

CACHE_BYTES = 1024 * 1024 * 1024    # decoded-frame cache budget
DISPLAY_CACHE_BYTES = 768 * 1024 * 1024   # display-ready image cache budget
PREFETCH = 24                       # frames prepared ahead of the playhead
PREFETCH_WORKERS = 3

# Who is reviewing (set by the app on login) — used for Approve / Retake.
SESSION = {"user": "", "role": ""}


def set_session(user, role):
    SESSION["user"], SESSION["role"] = user or "", role or ""


# =====================================================================================
# Decoding
# =====================================================================================

def _read_float_image(path):
    """HxWxC float32 for EXR/HDR via the best decoder available."""
    try:
        import OpenImageIO as oiio
        inp = oiio.ImageInput.open(path)
        if inp:
            try:
                spec = inp.spec()
                nch = min(spec.nchannels, 4)
                px = inp.read_image(0, 0, 0, nch, "float")
            finally:
                inp.close()
            if px is not None:
                return np.asarray(px, dtype=np.float32).reshape(spec.height, spec.width, nch)
    except ImportError:
        pass
    try:
        import OpenEXR
        with OpenEXR.File(path) as f:
            ch = f.channels()
            if "RGBA" in ch:
                return np.asarray(ch["RGBA"].pixels, dtype=np.float32)
            if "RGB" in ch:
                return np.asarray(ch["RGB"].pixels, dtype=np.float32)
            planes = [np.asarray(ch[c].pixels, dtype=np.float32) for c in ("R", "G", "B", "A") if c in ch]
            if planes:
                return np.dstack(planes)
    except Exception:
        pass
    import imageio.v3 as iio
    return np.asarray(iio.imread(path), dtype=np.float32)


def _qimage_to_array(img):
    img = img.convertToFormat(QImage.Format_RGBA8888)
    w, h = img.width(), img.height()
    buf = np.frombuffer(img.constBits(), dtype=np.uint8, count=img.sizeInBytes())
    return buf.reshape(h, img.bytesPerLine())[:, : w * 4].reshape(h, w, 4).copy()


def read_frame(path):
    """Decode one image file -> (array, is_float). Float arrays are scene-linear."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".exr", ".hdr"):
        return _read_float_image(path), True
    img = QImage(path)
    if not img.isNull():
        return _qimage_to_array(img), False
    # Qt couldn't (e.g. DPX / 16-bit TIFF): try OIIO as float.
    arr = _read_float_image(path)
    if arr.dtype != np.float32 or arr.max() > 1.5:   # integer data read raw
        arr = arr / (65535.0 if arr.max() > 255 else 255.0)
    return arr.astype(np.float32), False


class Source:
    """One playable item: a sequence, a movie or a still. Frames are 0-based indexes;
    `frame_number(i)` gives the file's real frame number for display."""

    def __init__(self, item):
        self.item = item
        self.kind = item["kind"]
        self.lock = threading.Lock()
        self._cap = None
        self._cap_pos = -1
        self.fps = 24.0
        if self.kind == "sequence":
            self.files, self.numbers = self._sequence_files(item)
            self.first = self.numbers[0] if self.numbers else item["first"]
        elif self.kind == "movie":
            self.files = []
            self.first = 1
            self._open_movie()
        else:
            self.files = [item["path"]]
            self.first = 1

    @staticmethod
    def _sequence_files(item):
        """(files, frame_numbers) from ONE directory listing — never one exists() per
        frame number. A real frame range holds the previous frame over gaps; numbers that
        are far apart (e.g. screenshots named ...145132 / ...224205, which older builds
        grouped as a 79,074-frame "sequence") play as just the files that exist."""
        found = {}
        pre, ext, pad = item["prefix"], item["ext"].lower(), item["pad"]
        try:
            names = os.listdir(item["dir"])
        except OSError:
            names = []
        for f in names:
            if f.startswith(pre) and f.lower().endswith(ext):
                mid = f[len(pre):len(f) - len(ext)]
                if mid.isdigit() and len(mid) == pad:
                    found[int(mid)] = os.path.join(item["dir"], f)
        if not found:
            return [item["path"]], [item["first"]]
        nums = sorted(found)
        span = nums[-1] - nums[0] + 1
        if span > max(4, 2 * len(nums)):
            return [found[n] for n in nums], nums
        files, last = [], None
        for n in range(nums[0], nums[-1] + 1):
            last = found.get(n, last)      # hold the previous frame over a gap
            files.append(last)
        return files, list(range(nums[0], nums[-1] + 1))

    def _open_movie(self):
        try:
            import cv2
        except ImportError:
            raise RuntimeError("Playing movies needs OpenCV (pip install opencv-python).")
        cap = cv2.VideoCapture(self.item["path"])
        if not cap.isOpened():
            raise RuntimeError(f"Could not open movie: {self.item['path']}")
        self._cap = cap
        self.fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
        self._count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1

    @property
    def length(self):
        return self._count if self.kind == "movie" else len(self.files)

    @property
    def threaded(self):
        return self.kind != "movie"   # VideoCapture isn't thread-safe; decode on demand

    def frame_number(self, i):
        if self.kind == "sequence" and self.numbers:
            return self.numbers[max(0, min(i, len(self.numbers) - 1))]
        return self.first + i

    def index_of(self, number):
        """Frame index for a frame number (nearest earlier one)."""
        if self.kind == "sequence" and self.numbers:
            import bisect
            return max(0, bisect.bisect_right(self.numbers, int(number)) - 1)
        return max(0, int(number) - self.first)

    def name(self):
        return review.label(self.item).split("   —   ")[0]

    def decode(self, i):
        i = max(0, min(i, self.length - 1))
        if self.kind == "movie":
            import cv2
            with self.lock:
                if i != self._cap_pos + 1:
                    self._cap.set(cv2.CAP_PROP_POS_FRAMES, i)
                ok, bgr = self._cap.read()
                self._cap_pos = i if ok else -1
            if not ok:
                return None, False
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGBA)
            return rgb, False
        path = self.files[i]   # gaps were already filled with the previous frame
        if path is None:
            return None, False
        arr, is_float = read_frame(path)
        if is_float:
            arr = arr.astype(np.float16)   # halve cache memory
        return arr, is_float

    def close(self):
        if self._cap is not None:
            self._cap.release()


def _raw_size(value):
    return value[0].nbytes if value and value[0] is not None else 0


def _img_size(img):
    return img.sizeInBytes() if img is not None else 0


class FrameCache:
    """Thread-safe LRU with a byte budget. Used twice: decoded arrays (so exposure
    changes don't re-read files) and display-ready QImages (so playback only paints)."""

    def __init__(self, budget=CACHE_BYTES, sizer=_raw_size):
        self.budget = budget
        self.sizer = sizer
        self.data = OrderedDict()
        self.size = 0
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            v = self.data.get(key)
            if v is not None:
                self.data.move_to_end(key)
            return v

    def put(self, key, value):
        n = self.sizer(value)
        with self.lock:
            if key in self.data:
                return
            self.data[key] = value
            self.size += n
            while self.size > self.budget and len(self.data) > 1:
                _, old = self.data.popitem(last=False)
                self.size -= self.sizer(old)

    def __contains__(self, key):
        with self.lock:
            return key in self.data

    def clear(self):
        with self.lock:
            self.data.clear()
            self.size = 0


class Prefetcher:
    """A few worker threads that decode frames ahead of the playhead AND convert them
    for display with the current view settings, so playback only has to paint.
    (Movies decode on demand instead: VideoCapture isn't thread-safe.)"""

    def __init__(self, cache, dcache, workers=PREFETCH_WORKERS):
        self.cache = cache
        self.dcache = dcache
        self.want = []          # [(source, index, view)]
        self.busy = set()
        self.cond = threading.Condition()
        self.running = True
        self.threads = [threading.Thread(target=self._run, daemon=True) for _ in range(workers)]

    def start(self):
        for t in self.threads:
            t.start()

    def request(self, jobs):
        with self.cond:
            self.want = [j for j in jobs if (id(j[0]), j[1], j[2]) not in self.busy]
            self.cond.notify_all()

    def stop(self):
        with self.cond:
            self.running = False
            self.want = []
            self.cond.notify_all()
        for t in self.threads:
            t.join(2.0)

    def _run(self):
        while True:
            with self.cond:
                while self.running and not self.want:
                    self.cond.wait()
                if not self.running:
                    return
                src, i, view = self.want.pop(0)
                dkey = (id(src), i, view)
                if dkey in self.busy:
                    continue
                self.busy.add(dkey)
            try:
                if dkey in self.dcache:
                    continue
                key = (id(src), i)
                raw = self.cache.get(key)
                if raw is None:
                    raw = src.decode(i)
                    self.cache.put(key, raw)
                self.dcache.put(dkey, to_display(raw[0], raw[1], *view))
            except Exception as e:
                print(f"Muffin Review: decode failed ({e})")
            finally:
                with self.cond:
                    self.busy.discard(dkey)


# =====================================================================================
# Display transform
# =====================================================================================

_LUTS = {}


def _half_lut(exposure, srgb):
    """65536-entry table: every float16 bit pattern -> display uint8. Turns the per-pixel
    exposure + pow() into one indexed lookup (~10x faster for 1080p+)."""
    key = (round(exposure, 4), srgb)
    lut = _LUTS.get(key)
    if lut is None:
        x = np.arange(65536, dtype=np.uint16).view(np.float16).astype(np.float32)
        x = np.nan_to_num(x, nan=0.0, posinf=1.0, neginf=0.0) * (2.0 ** exposure)
        x = np.clip(x, 0.0, None)
        if srgb:
            x = np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055)
        lut = (np.clip(x, 0, 1) * 255 + 0.5).astype(np.uint8)
        if len(_LUTS) > 16:
            _LUTS.clear()
        _LUTS[key] = lut
    return lut


def to_display(arr, is_float, exposure=0.0, channel="RGB", srgb=True):
    """Decoded array -> 8-bit RGBA QImage. Float data is treated as scene-linear:
    exposure (stops) then the sRGB curve. 8-bit data only gets exposure if non-zero."""
    if arr is None:
        return QImage()
    if is_float and arr.dtype == np.float16 and arr.ndim == 3:
        # Fast path via lookup table (decoded EXRs are cached as float16).
        lut = _half_lut(exposure, srgb)
        h, w, c = arr.shape
        out = np.empty((h, w, 4), np.uint8)
        bits = arr.view(np.uint16)
        if channel in ("R", "G", "B") and c >= 3:
            out[:, :, :3] = lut[bits[:, :, "RGB".index(channel)]][:, :, None]
        elif channel == "A":
            if c >= 4:
                a = np.clip(arr[:, :, 3].astype(np.float32), 0, 1)
                out[:, :, :3] = (a * 255 + 0.5).astype(np.uint8)[:, :, None]
            else:
                out[:, :, :3] = 255
        elif c >= 3:
            out[:, :, :3] = lut[bits[:, :, :3]]
        else:
            out[:, :, :3] = lut[bits[:, :, 0]][:, :, None]
        out[:, :, 3] = 255
        return QImage(out.data, w, h, w * 4, QImage.Format_RGBA8888).copy()
    a = arr
    if a.ndim == 2:
        a = a[:, :, None]
    c = a.shape[2]
    if c == 1:
        rgb = np.repeat(a, 3, axis=2)
        alpha = None
    else:
        rgb = a[:, :, :3] if c >= 3 else np.repeat(a[:, :, :1], 3, axis=2)
        alpha = a[:, :, 3] if c >= 4 else None

    if is_float:
        x = rgb.astype(np.float32)
        if exposure:
            x = x * (2.0 ** exposure)
        if srgb:
            x = np.clip(x, 0.0, None)
            x = np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055)
        rgb8 = (np.clip(x, 0, 1) * 255 + 0.5).astype(np.uint8)
        a8 = None if alpha is None else (np.clip(alpha.astype(np.float32), 0, 1) * 255).astype(np.uint8)
    else:
        rgb8 = rgb.astype(np.uint8)
        if exposure:
            rgb8 = np.clip(rgb8.astype(np.float32) * (2.0 ** exposure), 0, 255).astype(np.uint8)
        a8 = None if alpha is None else alpha.astype(np.uint8)

    if channel in ("R", "G", "B"):
        k = "RGB".index(channel)
        rgb8 = np.repeat(rgb8[:, :, k:k + 1], 3, axis=2)
    elif channel == "A":
        mono = a8 if a8 is not None else np.full(rgb8.shape[:2], 255, np.uint8)
        rgb8 = np.repeat(mono[:, :, None], 3, axis=2)

    h, w = rgb8.shape[:2]
    out = np.empty((h, w, 4), np.uint8)
    out[:, :, :3] = rgb8
    out[:, :, 3] = 255
    return QImage(out.data, w, h, w * 4, QImage.Format_RGBA8888).copy()


# =====================================================================================
# Viewer
# =====================================================================================

class Viewer(QWidget):
    """Draws image A (and B for wipe compare) with zoom/pan, the wipe handle, and
    annotation strokes. Strokes are stored in image pixel coordinates."""
    strokes_changed = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(480, 270)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.img_a = QImage()
        self.img_b = QImage()
        self._pix = {}            # "a"/"b" -> (source image key, size, QPixmap) — rescale once
        self.compare = False
        self.wipe = 0.5
        self.zoom = None          # None = fit
        self.pan = QPointF(0, 0)
        self.draw_mode = False
        self.pen_color = QColor("#FF3B3B")
        self.pen_width = 4
        self.strokes = []         # your editable (draft) strokes on this frame: [(color, width, [QPointF...])]
        self.posted_strokes = []  # strokes from posted comments on this frame (read-only)
        self._drag = None
        self._hud = ""

    # --- geometry --------------------------------------------------------------
    def _scale(self):
        if self.img_a.isNull():
            return 1.0
        if self.zoom is None:
            return min(self.width() / self.img_a.width(), self.height() / self.img_a.height())
        return self.zoom

    def _image_rect(self):
        s = self._scale()
        w, h = self.img_a.width() * s, self.img_a.height() * s
        x = (self.width() - w) / 2 + self.pan.x()
        y = (self.height() - h) / 2 + self.pan.y()
        return QRectF(x, y, w, h)

    def to_image(self, pos):
        r = self._image_rect()
        s = self._scale() or 1.0
        return QPointF((pos.x() - r.x()) / s, (pos.y() - r.y()) / s)

    def set_images(self, a, b=None):
        self.img_a = a
        self.img_b = b if b is not None else QImage()
        self.update()

    def _scaled(self, slot, img, r):
        """The image scaled to the on-screen rect, cached: repainting for every pen stroke,
        wipe drag or HUD change no longer rescales a full-resolution frame."""
        size = (max(1, int(round(r.width()))), max(1, int(round(r.height()))))
        key = img.cacheKey()
        hit = self._pix.get(slot)
        if hit and hit[0] == key and hit[1] == size:
            return hit[2]
        from PySide6.QtGui import QPixmap
        mode = Qt.SmoothTransformation if size[0] < img.width() else Qt.FastTransformation
        pm = QPixmap.fromImage(img.scaled(size[0], size[1], Qt.IgnoreAspectRatio, mode))
        self._pix[slot] = (key, size, pm)
        return pm

    def set_hud(self, text):
        self._hud = text
        self.update()

    def fit(self):
        self.zoom = None
        self.pan = QPointF(0, 0)
        self.update()

    def zoom_100(self):
        self.zoom = 1.0
        self.pan = QPointF(0, 0)
        self.update()

    # --- painting --------------------------------------------------------------
    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#111"))
        if self.img_a.isNull():
            p.setPen(QColor("#666"))
            p.drawText(self.rect(), Qt.AlignCenter, "No media")
            return
        r = self._image_rect()
        p.drawPixmap(r.topLeft(), self._scaled("a", self.img_a, r))
        if self.compare and not self.img_b.isNull():
            split = r.x() + r.width() * self.wipe
            p.save()
            p.setClipRect(QRectF(split, r.y(), r.right() - split, r.height()))
            p.drawPixmap(r.topLeft(), self._scaled("b", self.img_b, r))
            p.restore()
            p.setPen(QPen(QColor("#FFD24A"), 2))
            p.drawLine(QPointF(split, r.y()), QPointF(split, r.bottom()))
            for txt, left in ((getattr(self, "label_a", "") or "A", True), (getattr(self, "label_b", "") or "B", False)):
                f = QFont(self.font())
                f.setPixelSize(11)
                f.setWeight(QFont.DemiBold)
                p.setFont(f)
                w = p.fontMetrics().horizontalAdvance(txt) + 16
                bx = r.x() + 10 if left else r.right() - 10 - w
                box = QRectF(bx, r.y() + 10, w, 20)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(11, 12, 14, 200))
                p.drawRoundedRect(box, 6, 6)
                p.setPen(QColor("#ECEEF2"))
                p.drawText(box, Qt.AlignCenter, txt)
        # annotations
        s = self._scale()
        p.setRenderHint(QPainter.Antialiasing, True)
        for color, width, pts in list(self.posted_strokes) + list(self.strokes):
            if len(pts) < 2:
                continue
            path = QPainterPath(QPointF(r.x() + pts[0].x() * s, r.y() + pts[0].y() * s))
            for q in pts[1:]:
                path.lineTo(QPointF(r.x() + q.x() * s, r.y() + q.y() * s))
            p.setPen(QPen(color, max(1.0, width * s), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(path)
        if self._hud:
            p.setPen(QColor("#DDD"))
            p.setFont(QFont("Consolas", 10))
            p.drawText(self.rect().adjusted(10, 6, -10, -6), Qt.AlignTop | Qt.AlignRight, self._hud)

    # --- interaction -----------------------------------------------------------
    def mousePressEvent(self, e):
        pos = e.position()
        if e.button() == Qt.MiddleButton or (e.button() == Qt.LeftButton and e.modifiers() & Qt.AltModifier):
            self._drag = ("pan", pos, QPointF(self.pan))
        elif e.button() == Qt.LeftButton and self.draw_mode:
            self.strokes.append((QColor(self.pen_color), self.pen_width, [self.to_image(pos)]))
            self._drag = ("draw",)
        elif e.button() == Qt.LeftButton and self.compare:
            self._drag = ("wipe",)
            self._set_wipe(pos)

    def mouseMoveEvent(self, e):
        if not self._drag:
            return
        pos = e.position()
        kind = self._drag[0]
        if kind == "pan":
            self.pan = self._drag[2] + (pos - self._drag[1])
        elif kind == "draw":
            self.strokes[-1][2].append(self.to_image(pos))
        elif kind == "wipe":
            self._set_wipe(pos)
        self.update()

    def mouseReleaseEvent(self, _e):
        if self._drag and self._drag[0] == "draw":
            self.strokes_changed.emit()
        self._drag = None

    def _set_wipe(self, pos):
        r = self._image_rect()
        if r.width() > 0:
            self.wipe = min(1.0, max(0.0, (pos.x() - r.x()) / r.width()))

    def wheelEvent(self, e):
        if self.img_a.isNull():
            return
        old = self._scale()
        factor = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
        new = max(0.05, min(32.0, old * factor))
        # keep the point under the cursor fixed
        pos = e.position()
        c = QPointF(self.width() / 2, self.height() / 2) + self.pan
        self.pan += (pos - c) * (1 - new / old)
        self.zoom = new
        self.update()

    def render_annotated(self):
        """Current A image at full resolution with strokes burned in (for notes)."""
        if self.img_a.isNull():
            return QImage()
        img = self.img_a.convertToFormat(QImage.Format_RGB32)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        for color, width, pts in list(self.posted_strokes) + list(self.strokes):
            if len(pts) < 2:
                continue
            path = QPainterPath(pts[0])
            for q in pts[1:]:
                path.lineTo(q)
            p.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(path)
        p.end()
        return img


# =====================================================================================
# Main window
# =====================================================================================

from ui import theme  # noqa: E402
STATUS_COLORS = {k: v[1] for k, v in theme.STATUS.items()}   # status -> Graphite pill text colour


class TimelineSlider(QSlider):
    """Graphite timeline: track, amber played part, white playhead, red dots on frames that
    have drawings (`markers`, frame indexes). Click or drag anywhere to scrub."""

    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.markers = []
        self.setFixedHeight(26)
        self.setCursor(Qt.PointingHandCursor)

    def set_markers(self, idx):
        self.markers = sorted(set(idx))
        self.update()

    def _x(self, v):
        span = max(1, self.maximum() - self.minimum())
        return 6 + (self.width() - 12) * (v - self.minimum()) / span

    def _value_at(self, x):
        span = self.maximum() - self.minimum()
        f = min(1.0, max(0.0, (x - 6) / max(1, self.width() - 12)))
        return self.minimum() + int(round(f * span))

    def mousePressEvent(self, e):
        self.setValue(self._value_at(e.position().x()))

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self.setValue(self._value_at(e.position().x()))

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        y = 15
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.LINE))
        p.drawRoundedRect(QRectF(6, y - 2, self.width() - 12, 4), 2, 2)
        x = self._x(self.value())
        p.setBrush(QColor(theme.AMBER))
        p.drawRoundedRect(QRectF(6, y - 2, max(0.0, x - 6), 4), 2, 2)
        p.setBrush(QColor("#FF5A4A"))
        for m in self.markers:
            p.drawEllipse(QPointF(self._x(m), 4), 3.5, 3.5)
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(x - 2, y - 8, 4, 16), 2, 2)
        p.end()


def _media_name(item):
    """Stable name for a media item (sequence pattern or file name) used in drawing keys."""
    if item.get("kind") == "sequence":
        return f"{item['prefix']}{'#' * item['pad']}{item['ext']}"
    return os.path.basename(item.get("path", ""))


def _ser(strokes):
    """Runtime strokes -> JSON: [[color, width, [[x, y], ...]], ...]."""
    return [[c.name(), w, [[round(p.x(), 1), round(p.y(), 1)] for p in pts]] for c, w, pts in strokes]


def _deser(data):
    out = []
    for item in data or []:
        try:
            c, w, pts = item
            out.append((QColor(c), float(w), [QPointF(x, y) for x, y in pts]))
        except (TypeError, ValueError):
            continue
    return out


def _is_reviewer():
    from core.constants import can_review
    return can_review(SESSION.get("role"))


def _esc(s):
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("\n", "<br>"))


def _when(iso):
    try:
        return datetime.fromisoformat(iso).strftime("%d %b %Y  %H:%M")
    except (TypeError, ValueError):
        return iso or ""


class ReviewPlayer(QMainWindow):
    """Kitsu-style review window.

    * task mode  (project_path + task_id): left = the task's revisions from its review
      history, right = the history thread + comment box. Nothing to pick by hand.
    * queue mode (queue=True): an extra "To review" list of every task Waiting For
      Approval across the given projects; Approve / Retake moves on to the next one.
    * loose mode (items only): just play files (Tools > Muffin Review)."""
    status_changed = Signal(str)   # project_path, after a status change from here

    def __init__(self, *args, **kwargs):
        # The review window is always dark (footage is judged against a dark surround),
        # even when the hub is in light mode.
        from ui import theme
        with theme.dark_scope():
            self._init(*args, **kwargs)

    def _init(self, items=None, project_path="", task=None, parent=None,
              task_id=None, queue_projects=None):
        super().__init__(parent)
        from ui import theme
        self.setProperty("muffinDark", True)
        if theme.MODE == "light":
            self.setStyleSheet(theme.stylesheet(dark=True))
            self.setPalette(theme.dark_palette(self.palette()))
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("Muffin Review")
        self.resize(1560, 900)

        self.project_path = project_path
        self.task = None
        self.task_id = task_id or (task or {}).get("id")
        self.queue_projects = queue_projects
        self.queue_rows = []           # [(project_path, task, latest_rev)]

        self.cache = FrameCache()
        self.dcache = FrameCache(DISPLAY_CACHE_BYTES, _img_size)
        self.prefetch = Prefetcher(self.cache, self.dcache)
        self.prefetch.start()
        self.sources = []              # parallel to playlist rows
        self.row_rev = []              # revision number per playlist row (None = loose)
        self.src_a = None
        self.src_b = None
        self.frame = 0
        self.row_media = []            # media file name per playlist row (for drawing keys)
        self.row_text = []             # base label per row (the [A]/[B] tags are added on top)
        self.a_row = -1                # the row shown as A — only changed by "Set as A"
        self.annotations = {}          # YOUR drawings: ann_key -> strokes (saved to the shared file)
        self.unposted = set()          # your drawing keys not yet attached to a comment
        self.posted = {}               # everyone else's drawings: ann_key -> strokes
        self._drawers_by_key = {}      # ann_key -> [users who drew there]
        self._drawers = []
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)   # default coarse timer runs ~15% slow on Windows
        self.timer.timeout.connect(self._tick)

        self._build_ui()
        self._shortcuts()

        if queue_projects is not None:
            self.refresh_queue(select_first=not self.task_id)
        if self.task_id and self.project_path:
            self.load_task(self.project_path, self.task_id)
        elif items:
            for it in items:
                self._add_source(it, None)
            self._set_a(0)
        self._update_review_controls()

    # ================================================================== UI
    def _section(self, text):
        lbl = QLabel(text)
        lbl.setObjectName("Section")
        return lbl

    def _build_ui(self):
        from ui.shell import icon
        page = QWidget()
        page_l = QVBoxLayout(page)
        page_l.setContentsMargins(0, 0, 0, 0)
        page_l.setSpacing(0)
        self.setCentralWidget(page)

        # ---- top bar: where you are, the task, Retake / Approve ----
        top = QFrame()
        top.setStyleSheet(f"QFrame#TopBar {{ background: {theme.SIDEBAR}; border-bottom: 1px solid {theme.LINE_SOFT}; }}")
        top.setObjectName("TopBar")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(18, 10, 18, 10)
        tl.setSpacing(12)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.crumb = theme.label("", "muted")
        self.crumb.setStyleSheet("font-size: 11px;")
        titles.addWidget(self.crumb)
        trow = QHBoxLayout()
        trow.setSpacing(8)
        self.task_header = QLabel("Muffin Review")
        self.task_header.setStyleSheet("font-size: 16px; font-weight: 600;")
        trow.addWidget(self.task_header)
        self.status_pill = QLabel("")
        trow.addWidget(self.status_pill)
        trow.addStretch()
        titles.addLayout(trow)
        tl.addLayout(titles, 1)
        self.artist_lbl = theme.label("", "muted")
        tl.addWidget(self.artist_lbl)
        self.retake_btn = theme.button("Retake", "retake")
        self.retake_btn.clicked.connect(lambda: self.post_comment("Retake"))
        tl.addWidget(self.retake_btn)
        self.approve_btn = theme.button("  Approve", "approve")
        self.approve_btn.setIcon(icon("check", "#07210F", 14, 2.5))
        self.approve_btn.clicked.connect(lambda: self.post_comment("Done"))
        tl.addWidget(self.approve_btn)
        page_l.addWidget(top)

        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(1)
        page_l.addWidget(split, 1)

        def column(title=None):
            w = QFrame()
            w.setObjectName("Col")
            w.setStyleSheet("QFrame#Col { background: #111215; }")
            lay = QVBoxLayout(w)
            lay.setContentsMargins(12, 12, 12, 12)
            lay.setSpacing(10)
            return w, lay

        # ---- queue column (supervisors) ----
        self.queue_panel, ql = column()
        self.queue_title = theme.label("TO REVIEW", "section")
        ql.addWidget(self.queue_title)
        frow = QHBoxLayout()
        frow.addWidget(theme.label("Show", "muted"))
        self.queue_filter = QComboBox()
        self.queue_filter.addItems(list(reviews.QUEUE_FILTERS))
        self.queue_filter.setToolTip("Waiting For Approval = still to review. 'All with versions' "
                                     "lists every task that has submissions, whatever its status.")
        self.queue_filter.currentTextChanged.connect(lambda _t: self.refresh_queue(select_first=True))
        frow.addWidget(self.queue_filter, 1)
        ql.addLayout(frow)
        self.queue_list = QListWidget()
        self.queue_list.currentRowChanged.connect(self._on_queue_row)
        ql.addWidget(self.queue_list, 1)
        self.queue_empty = theme.label("", "muted")
        self.queue_empty.setWordWrap(True)
        ql.addWidget(self.queue_empty)
        self.queue_all_btn = theme.button("Show all tasks with versions", "quiet")
        self.queue_all_btn.clicked.connect(lambda: self.queue_filter.setCurrentText("All with versions"))
        ql.addWidget(self.queue_all_btn)
        self.queue_panel.setMinimumWidth(210)
        split.addWidget(self.queue_panel)
        self.queue_panel.setVisible(self.queue_projects is not None)

        # ---- versions column ----
        side, sl = column()
        vrow = QHBoxLayout()
        vrow.addWidget(theme.label("VERSIONS", "section"), 1)
        refresh_btn = QPushButton()
        refresh_btn.setIcon(icon("refresh", theme.MUTED, 14))
        refresh_btn.setToolTip("Reload versions, history and the queue (F5)")
        refresh_btn.setFixedSize(30, 28)
        refresh_btn.setStyleSheet("QPushButton { border: none; background: transparent; min-height: 0; padding: 0; }"
                                  f"QPushButton:hover {{ background: {theme.RAISED}; }}")
        refresh_btn.clicked.connect(self.refresh_all)
        vrow.addWidget(refresh_btn)
        sl.addLayout(vrow)
        self.playlist = QListWidget()
        self.playlist.setIconSize(QSize(64, 36))
        self.playlist.setSelectionMode(QAbstractItemView.SingleSelection)
        self.playlist.setContextMenuPolicy(Qt.CustomContextMenu)
        self.playlist.customContextMenuRequested.connect(self._playlist_menu)
        # A left-click just highlights. Double-click jumps to that version (sets A) —
        # except during an A/B compare, when only right-click > Set as A / B changes them.
        self.playlist.itemDoubleClicked.connect(self._on_double_click)
        sl.addWidget(self.playlist, 1)
        hint = theme.label("Right-click a version: Set as A · Set as B.\nDouble-click to jump.", "muted")
        hint.setStyleSheet("font-size: 11px;")
        sl.addWidget(hint)
        add_btn = theme.button("Add media…", "quiet")
        add_btn.setToolTip("Play extra files alongside (not saved to the task)")
        add_btn.clicked.connect(self._add_media_dialog)
        sl.addWidget(add_btn)
        side.setMinimumWidth(220)
        split.addWidget(side)

        # ---- viewer ----
        main = QWidget()
        ml = QVBoxLayout(main)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(0)
        self.viewer = Viewer()
        self.viewer.strokes_changed.connect(self._store_strokes)
        ml.addWidget(self.viewer, 1)

        # floating drawing toolbar over the viewer
        self.draw_bar = QFrame(self.viewer)
        self.draw_bar.setObjectName("DrawBar")
        self.draw_bar.setStyleSheet(f"QFrame#DrawBar {{ background: {theme.PANEL}; border: 1px solid {theme.LINE}; border-radius: 10px; }}"
                                    "QFrame#DrawBar QPushButton { min-height: 30px; border: none; background: transparent; padding: 0 8px; }"
                                    f"QFrame#DrawBar QPushButton:hover {{ background: {theme.RAISED}; }}"
                                    f"QFrame#DrawBar QPushButton:checked {{ background: {theme.AMBER_SOFT_BG}; color: {theme.AMBER_SOFT_FG}; }}")
        db = QHBoxLayout(self.draw_bar)
        db.setContentsMargins(4, 4, 4, 4)
        db.setSpacing(2)
        self.draw_btn = QPushButton("✎ Draw")
        self.draw_btn.setCheckable(True)
        self.draw_btn.setToolTip("Draw on this frame — attached to your next note (D)")
        self.draw_btn.clicked.connect(self._toggle_draw)
        db.addWidget(self.draw_btn)
        self._swatches = []
        for col in ("#FF5A4A", "#F2D33A", "#4AD7FF"):
            sw = QPushButton()
            sw.setFixedSize(30, 30)
            sw.setToolTip("Pen colour")
            sw.clicked.connect(lambda _=False, c=col: self._set_pen(c))
            self._swatches.append((sw, col))
            db.addWidget(sw)
        self.color_btn = QPushButton("…")
        self.color_btn.setToolTip("Other pen colour")
        self.color_btn.clicked.connect(self._pick_color)
        db.addWidget(self.color_btn)
        sep = QFrame()
        sep.setFixedSize(1, 20)
        sep.setStyleSheet(f"background: {theme.LINE};")
        db.addWidget(sep)
        clear = QPushButton("Clear frame")
        clear.setToolTip("Clear your drawing on this frame")
        clear.clicked.connect(self._clear_strokes)
        db.addWidget(clear)
        self._set_pen("#FF5A4A")
        self.viewer.installEventFilter(self)

        # transport
        bar = QFrame()
        bar.setObjectName("Transport")
        bar.setStyleSheet(f"QFrame#Transport {{ background: {theme.SIDEBAR}; border-top: 1px solid {theme.LINE_SOFT}; }}")
        bl = QVBoxLayout(bar)
        bl.setContentsMargins(16, 8, 16, 12)
        bl.setSpacing(8)
        self.slider = TimelineSlider()
        self.slider.valueChanged.connect(self._on_slider)
        bl.addWidget(self.slider)
        ctl = QHBoxLayout()
        ctl.setSpacing(6)
        self.start_lbl = QLabel("")   # kept for compatibility; the frame counter shows the range

        def tb(text, tip, slot, checkable=False, variant=None, width=36):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            if variant:
                b.setProperty("variant", variant)
            if width:
                b.setFixedWidth(width)
            b.clicked.connect(slot)
            ctl.addWidget(b)
            return b

        b = tb("", "Step back (←) · first frame: Home", lambda: self.step(-1))
        b.setIcon(icon("step_back", theme.TEXT, 14))
        self.play_btn = tb("", "Play / pause (Space)", self.toggle_play, variant="primary", width=44)
        self._play_icons = (icon("play", theme.AMBER_INK, 14, 2.5), icon("pause", theme.AMBER_INK, 14, 3))
        self.play_btn.setIcon(self._play_icons[0])
        b = tb("", "Step forward (→) · last frame: End", lambda: self.step(1))
        b.setIcon(icon("step_fwd", theme.TEXT, 14))
        self.frame_lbl = QLabel("")
        self.frame_lbl.setFont(theme.mono_font(13))
        self.frame_lbl.setMinimumWidth(96)
        self.frame_lbl.setContentsMargins(10, 0, 6, 0)
        ctl.addWidget(self.frame_lbl)
        self.fps_spin = QDoubleSpinBox()
        self.fps_spin.setRange(1, 120)
        self.fps_spin.setValue(24)
        self.fps_spin.setSuffix(" fps")
        self.fps_spin.setFixedWidth(100)
        self.fps_spin.valueChanged.connect(self._restart_timer)
        ctl.addWidget(self.fps_spin)
        self.loop_chk = QCheckBox("Loop")
        self.loop_chk.setChecked(True)
        ctl.addWidget(self.loop_chk)
        ctl.addStretch()
        self.exp_spin = QDoubleSpinBox()
        self.exp_spin.setRange(-10, 10)
        self.exp_spin.setSingleStep(0.5)
        self.exp_spin.setPrefix("EV ")
        self.exp_spin.setFixedWidth(92)
        self.exp_spin.setToolTip("Stops (float images are shown linear → sRGB)")
        self.exp_spin.valueChanged.connect(self.refresh)
        ctl.addWidget(self.exp_spin)
        self.chan_combo = QComboBox()
        self.chan_combo.addItems(["RGB", "R", "G", "B", "A"])
        self.chan_combo.setFixedWidth(88)
        self.chan_combo.currentTextChanged.connect(self.refresh)
        ctl.addWidget(self.chan_combo)
        self.cmp_btn = tb("A|B  W", "Wipe compare A and B (W) — right-click a version → Set as B",
                          self._toggle_compare, True, width=None)
        tb("Fit", "Fit to window (F)", self.viewer.fit, width=None)
        tb("1:1", "Actual pixels (1)", self.viewer.zoom_100, width=None)
        bl.addLayout(ctl)
        ml.addWidget(bar)
        split.addWidget(main)

        # ---- history + note column ----
        self.hist_panel, hl = column()
        hl.addWidget(theme.label("HISTORY", "section"))
        self.history_view = QTextBrowser()
        self.history_view.setOpenLinks(False)
        self.history_view.setStyleSheet("QTextBrowser { background: transparent; border: none; }")
        self.history_view.anchorClicked.connect(self._on_history_link)
        hl.addWidget(self.history_view, 1)
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {theme.LINE_SOFT};")
        hl.addWidget(line)
        self.note_label = theme.label("Note", "muted")
        self.note_label.setStyleSheet("font-size: 11px;")
        hl.addWidget(self.note_label)
        self.comment_edit = QPlainTextEdit()
        self.comment_edit.setPlaceholderText("Write a note… drawings on this version are attached")
        self.comment_edit.setMaximumHeight(96)
        hl.addWidget(self.comment_edit)
        crow = QHBoxLayout()
        self.status_combo = QComboBox()
        crow.addWidget(self.status_combo, 1)
        self.post_btn = theme.button("Post", "primary")
        self.post_btn.clicked.connect(lambda: self.post_comment())
        crow.addWidget(self.post_btn)
        hl.addLayout(crow)
        self.hist_panel.setMinimumWidth(300)
        split.addWidget(self.hist_panel)
        for i in (0, 1, 3):
            split.setStretchFactor(i, 0)
        split.setStretchFactor(2, 1)   # the viewer takes the extra space

        if self.queue_projects is not None:
            split.setSizes([240, 260, 700, 340])
        else:
            split.setSizes([0, 270, 920, 350])

    # ---------------------------------------------------------------- small UI helpers
    def eventFilter(self, obj, ev):
        if obj is self.viewer and ev.type() == QEvent.Resize:
            self.draw_bar.adjustSize()
            self.draw_bar.move((self.viewer.width() - self.draw_bar.width()) // 2, 12)
        return False

    def _set_pen(self, color):
        self.viewer.pen_color = QColor(color)
        for sw, col in self._swatches:
            ring = f"border: 2px solid {theme.TEXT};" if col.lower() == color.lower() else "border: none;"
            sw.setStyleSheet(f"QPushButton {{ background: {col}; border-radius: 8px; margin: 7px; {ring} "
                             f"min-height: 0; padding: 0; }}")

    def _update_note_label(self):
        rev = self.current_rev()
        where = []
        if rev is not None:
            where.append(reviews.vlabel(rev))
        if self.src_a is not None:
            where.append(f"frame {self.src_a.frame_number(self.frame)}")
        self.note_label.setText("Note on " + " · ".join(where) if where else "Note")
        # red dots on the timeline: frames of A that carry a drawing (yours or posted)
        if self.src_a is not None and 0 <= self.a_row < len(self.sources):
            keys = set(self.annotations) | set(self.posted)
            rev_s = str(self.row_rev[self.a_row]) if self.row_rev[self.a_row] is not None else "-"
            media = self.row_media[self.a_row]
            idx = []
            for k in keys:
                r, m, f = k.split("|", 2)
                if r == rev_s and m == media and f.lstrip("-").isdigit():
                    idx.append(self.src_a.index_of(int(f)))
            self.slider.set_markers(idx)
        self.viewer.label_a = f"A · {reviews.vlabel(rev)}" if rev is not None else "A"
        if self.src_b is not None and self.src_b in self.sources:
            rb = self.row_rev[self.sources.index(self.src_b)]
            self.viewer.label_b = f"B · {reviews.vlabel(rb)}" if rb is not None else "B"

    def _make_thumbnails(self):
        """Small version thumbnails, decoded off the UI thread and applied as they finish."""
        import threading
        srcs = list(enumerate(self.sources))
        done = []
        state = {"finished": False}
        token = object()
        self._thumb_token = token

        def work():
            try:
                _work()
            finally:
                state["finished"] = True

        def _work():
            for i, src in srcs:
                if self._thumb_token is not token:
                    return
                try:
                    arr, fl = src.decode(0) if src.kind != "movie" else (None, False)
                    if arr is None and src.kind == "movie":
                        arr, fl = src.decode(min(10, src.length - 1))
                    img = to_display(arr, fl, 0.0, "RGB", True)
                    if not img.isNull():
                        done.append((i, img.scaled(128, 72, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)))
                except Exception:
                    pass

        threading.Thread(target=work, daemon=True).start()

        def apply():
            if self._thumb_token is not token:
                return   # window closed or another task loaded
            try:
                while done:
                    i, img = done.pop(0)
                    if i < self.playlist.count():
                        from PySide6.QtGui import QPixmap, QIcon
                        pm = QPixmap.fromImage(img.copy((img.width() - 128) // 2, (img.height() - 72) // 2, 128, 72))
                        self.playlist.item(i).setIcon(QIcon(pm))
            except RuntimeError:
                return   # the list was deleted under us
            if not state["finished"] or done:
                QTimer.singleShot(150, apply)

        QTimer.singleShot(150, apply)

    def _shortcuts(self):
        for key, fn in (("Space", self.toggle_play), ("Left", lambda: self.step(-1)),
                        ("Right", lambda: self.step(1)), ("Home", lambda: self.goto(0)),
                        ("End", lambda: self.goto(10 ** 9)), ("F", self.viewer.fit),
                        ("1", self.viewer.zoom_100), ("D", lambda: self.draw_btn.click()),
                        ("Up", lambda: self._cycle(-1)), ("Down", lambda: self._cycle(1)),
                        ("F5", self.refresh_all), ("W", lambda: self.cmp_btn.click())):
            sc = QShortcut(QKeySequence(key), self, activated=fn)
            sc.setContext(Qt.WindowShortcut)

    # ================================================================== queue
    def refresh_queue(self, select_first=False):
        if self.queue_projects is None:
            return
        keep = self.task_id
        show = self.queue_filter.currentText()
        self.queue_rows = reviews.queue(self.queue_projects, show=show)
        self.queue_list.blockSignals(True)
        self.queue_list.clear()
        sel = -1
        for i, (p, t, rev) in enumerate(self.queue_rows):
            when = _when(rev["time"]) if rev else "no revision"
            r = reviews.vlabel(rev['rev']) if rev else "—"
            st = t.get("status", "")
            it = QListWidgetItem(f"{t.get('name')} · {t.get('type')}   {r}\n    "
                                 f"{t.get('assigned_to', '-')}  ·  {when}\n    {os.path.basename(p)}  ·  {st}")
            it.setForeground(QColor(STATUS_COLORS.get(st, "#CCCCCC")) if show != reviews.STATUS_WFA
                             else QColor("#DDDDDD"))
            self.queue_list.addItem(it)
            if t.get("id") == keep:
                sel = i
        self.queue_list.blockSignals(False)
        self.queue_title.setText(("TO REVIEW" if show == reviews.STATUS_WFA else show.upper())
                                 + f"  ({len(self.queue_rows)})")
        empty = not self.queue_rows
        self.queue_empty.setVisible(empty)
        self.queue_all_btn.setVisible(empty and show != "All with versions")
        if empty:
            self.queue_empty.setText(
                "Nothing is Waiting For Approval right now. A task leaves this list when its "
                "status changes (approved, retake, or set back to Todo / WIP)."
                if show == reviews.STATUS_WFA else f"No tasks with versions under '{show}'.")
        if sel >= 0:
            self.queue_list.setCurrentRow(sel)
        elif select_first and self.queue_rows:
            self.queue_list.setCurrentRow(0)

    def _on_queue_row(self, row):
        if 0 <= row < len(self.queue_rows):
            p, t, _rev = self.queue_rows[row]
            self.load_task(p, t["id"])

    def _advance_queue(self):
        if self.queue_projects is None:
            return
        row = self.queue_list.currentRow()
        self.refresh_queue()
        if self.queue_rows:
            self.queue_list.setCurrentRow(min(max(row, 0), len(self.queue_rows) - 1))

    # ================================================================== task loading
    def _clear_sources(self):
        self.pause()
        for s in self.sources:
            s.close()
        self.sources, self.row_rev, self.row_media, self.row_text = [], [], [], []
        self.src_a = self.src_b = None
        self.a_row = -1
        self.cache.clear()
        self.dcache.clear()
        self.playlist.clear()
        self.cmp_btn.setChecked(False)
        self.viewer.compare = False

    def load_task(self, project_path, task_id):
        """Show a task's revisions (newest first) and history. Falls back to media found
        in its folders when nothing was submitted yet."""
        self._clear_sources()
        self.project_path = os.path.normpath(project_path)
        self.task_id = task_id
        self.task = reviews.load_task(self.project_path, task_id)
        if not self.task:
            self.task_header.setText("Task not found.")
            self.history_view.clear()
            return
        self.setWindowTitle(f"Muffin Review — {self.task.get('name')} · {self.task.get('type')}")
        self._load_drawings()
        revs = reviews.revisions(self.project_path, task_id)
        for e in revs:
            for m in e.get("media", []):
                if os.path.exists(m.get("path", "")):
                    self._add_source(m, e)
        if not self.sources:
            for m in review.find_media(self.project_path, self.task):
                self._add_source(m, None)
        self._render_header()
        self._render_history()
        self._update_review_controls()
        if self.sources:
            self._set_a(0)
        else:
            self.viewer.set_images(QImage())
            self.frame_lbl.setText("")
        self._make_thumbnails()

    def refresh_all(self):
        """Refresh button / F5: reload the queue (if shown) and the current task."""
        if self.queue_projects is not None:
            self.refresh_queue()
        self.reload()

    def reload(self):
        if self.task_id and self.project_path:
            keep_a = self.a_row
            keep_b = self.sources.index(self.src_b) if self.src_b in self.sources else -1
            keep_f = self.frame
            self.load_task(self.project_path, self.task_id)
            if 0 <= keep_a < len(self.sources):
                self._set_a(keep_a)
                self.goto(keep_f)
            if 0 <= keep_b < len(self.sources):
                self.set_b(keep_b)

    def _render_header(self):
        t = self.task or {}
        st = t.get("status", "")
        self.task_header.setText(f"{t.get('name', '')} · {t.get('type', '')}" if t else "Muffin Review")
        self.status_pill.setText(st)
        self.status_pill.setStyleSheet(theme.pill_css(st) if st else "")
        self.status_pill.setVisible(bool(st))
        crumb = [os.path.basename(self.project_path)] if self.project_path else []
        if self.queue_projects is not None:
            row = self.queue_list.currentRow()
            crumb.append(f"Review · {row + 1} of {len(self.queue_rows)}" if row >= 0 and self.queue_rows
                         else "Review")
        self.crumb.setText("  ·  ".join(crumb))
        artist = t.get("assigned_to", "")
        team = ""
        try:   # teams live on the user records of the app window that opened us
            app_win = self.parent()
            users = getattr(getattr(app_win, "auth", None), "users", []) if app_win else []
            u = next((u for u in users if u.get("username") == artist), None)
            team = ", ".join((u or {}).get("teams") or [])
        except Exception:
            pass
        self.artist_lbl.setText(f"Artist  <b style='color:{theme.TEXT}'>{_esc(artist)}</b>"
                                + (f"  ·  {_esc(team)}" if team else "") if artist else "")

    def _render_history(self):
        if not self.task:
            self.history_view.clear()
            return
        entries = reviews.history(self.project_path, self.task_id)["entries"]
        if not entries:
            self.history_view.setHtml(f"<p style='color:{theme.MUTED}'>No submissions or notes yet.</p>"
                                      f"<p style='color:{theme.MUTED}'>The artist submits from the DCC: "
                                      "Publish → Submit for Review.</p>")
            return

        def chip(text, bg, fg, href=None):
            inner = f"<span style='background-color:{bg}; color:{fg}; font-weight:600'>&nbsp;{text}&nbsp;</span>"
            return f"<a href='{href}' style='text-decoration:none'>{inner}</a>" if href else inner

        html = ["<table width='100%' cellspacing='0' cellpadding='0'>"]
        for e in reversed(entries):   # newest on top
            who = e.get("author") or "?"
            bg, fg = theme.avatar_colors(who)
            avatar = (f"<td width='34' valign='top'><table cellspacing='0' cellpadding='0'><tr>"
                      f"<td width='28' height='28' align='center' style='background-color:{bg}; color:{fg}; "
                      f"font-size:11px; font-weight:600'>{_esc(theme.initials(who))}</td></tr></table></td>")
            when = f"<span style='color:{theme.MUTED}; font-size:11px'>{_when(e.get('time'))}</span>"
            head = f"<b>{_esc(who)}</b>&nbsp;&nbsp;"
            body = ""
            if e.get("type") == "submit":
                head += chip(reviews.vlabel(e["rev"]), theme.AMBER_SOFT_BG, theme.AMBER_SOFT_FG, f"rev:{e['rev']}")
                if e.get("note"):
                    body = _esc(e["note"])
            else:
                st = e.get("status")
                if st:
                    sbg, sfg, _ = theme.status_colors(st)
                    head += chip(_esc(st), sbg, sfg)
                else:
                    head += chip("note", theme.RAISED, theme.TEXT2)
                if e.get("rev"):
                    head += f"&nbsp;<span style='color:{theme.MUTED}'>on</span>&nbsp;" + chip(
                        reviews.vlabel(e["rev"]), theme.RAISED, theme.TEXT2, f"rev:{e['rev']}")
                body = _esc(e.get("text") or "")
                anns = "&nbsp;&nbsp;".join(
                    f"<a href='ann:{a.get('rev', e.get('rev'))}|{_esc(a.get('media', ''))}|{a.get('frame', '')}'"
                    f" style='color:#FFB3A8; text-decoration:none'>✎ frame {a.get('frame', '?')}</a>"
                    for a in e.get("annotations", []) or [])
                if anns:
                    body += ("<br>" if body else "") + anns
            html.append(f"<tr>{avatar}<td valign='top' style='padding-bottom:16px'>{head}&nbsp;&nbsp;{when}"
                        + (f"<br><span style='color:#C9CDD4'>{body}</span>" if body else "") + "</td></tr>")
        html.append("</table>")
        self.history_view.setHtml("".join(html))

    def _on_history_link(self, url):
        s = url.toString()
        if s.startswith("rev:"):
            n = int(s[4:])
            for i, r in enumerate(self.row_rev):
                if r == n:
                    self.request_a(i)
                    return
        elif s.startswith("ann:"):
            # jump to the version + frame; its drawing is shown on top of the image
            rev, media, frame = (s[4:].split("|") + ["", "", ""])[:3]
            for i, (r, m) in enumerate(zip(self.row_rev, self.row_media)):
                if str(r) == rev and (not media or m == media):
                    if i != self.a_row and not self.request_a(i):
                        return
                    try:
                        self.goto(self.sources[i].index_of(int(frame)))
                    except ValueError:
                        pass
                    return

    def can_comment(self):
        """Reviewers (admin / supervisor / lead) on any task; others only on their own."""
        from core.constants import can_comment
        return bool(self.task) and can_comment(SESSION.get("role"), SESSION.get("user"), self.task)

    def _update_review_controls(self):
        has_task = bool(self.task)
        self.hist_panel.setVisible(has_task)
        reviewer = _is_reviewer()
        allowed = self.can_comment()
        for w in (self.comment_edit, self.post_btn, self.status_combo):
            w.setEnabled(allowed)
        for w in (self.draw_btn, self.color_btn):
            w.setEnabled(allowed or not has_task)
        if has_task and not allowed:
            if self.draw_btn.isChecked():
                self.draw_btn.click()
            self.comment_edit.setPlaceholderText(
                f"Only reviewers and {self.task.get('assigned_to') or 'the assigned artist'} "
                f"can write notes on this task.")
        else:
            self.comment_edit.setPlaceholderText("Write a note… (frames you drew on are attached)")
        pending = has_task and self.task.get("status") == reviews.STATUS_WFA
        self.status_combo.clear()
        self.status_combo.addItem("No status change", None)
        if reviewer:
            self.status_combo.addItem("→ Retake", "Retake")
            self.status_combo.addItem("→ Done (approve)", "Done")
        for b in (self.approve_btn, self.retake_btn):
            b.setVisible(reviewer)
            b.setEnabled(pending)
        self.approve_btn.setToolTip("" if pending else "Only tasks Waiting For Approval can be approved.")

    # ================================================================== media list
    def _add_source(self, item, rev_entry, label=None):
        try:
            src = Source(item)
        except Exception as e:
            QMessageBox.warning(self, "Muffin Review", str(e))
            return
        self.sources.append(src)
        self.row_rev.append(rev_entry.get("rev") if rev_entry else None)
        self.row_media.append(_media_name(item))
        name, _, where = review.label(item).partition("   —   ")
        if label:
            text = f"{label}\n    {os.path.basename(item['path'])}"
        elif rev_entry:
            text = (f"{reviews.vlabel(rev_entry['rev'])}  ·  {rev_entry.get('author', '')}\n"
                    f"{_when(rev_entry.get('time'))}")
        else:
            root = review.entity_root(self.project_path, self.task) if self.task else ""
            name, _, where = review.label(item, root).partition("   —   ")
            text = f"(not submitted)  {name}\n    {where}"
        self.row_text.append(text)
        lw = QListWidgetItem(text)
        lw.setToolTip(item["path"])
        self.playlist.addItem(lw)

    def add_item(self, item):   # loose media
        self._add_source(item, None)

    def _add_media_dialog(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add media", self.project_path or "",
                                                "Media (*.exr *.png *.jpg *.jpeg *.tif *.tiff *.dpx *.tga "
                                                "*.mov *.mp4 *.mkv *.avi *.webm);;All files (*)")
        for it in review.items_from_paths(paths):
            self._add_source(it, None)
        if self.src_a is None and self.sources:
            self._set_a(0)

    def _playlist_menu(self, pos):
        lw = self.playlist.itemAt(pos)
        if lw is None:
            return
        row = self.playlist.row(lw)
        menu = QMenu(self)
        a = menu.addAction("Set as A")
        b = menu.addAction("Set as B  (compare)")
        c = menu.addAction("Clear B") if self.src_b is not None else None
        chosen = menu.exec(self.playlist.viewport().mapToGlobal(pos))
        if chosen is a:
            self._set_a(row)
        elif chosen is b:
            self.set_b(row)
        elif c is not None and chosen is c:
            self.clear_b()

    def clear_b(self):
        """End the A/B compare; A can be changed again."""
        self.src_b = None
        self.cmp_btn.setChecked(False)
        self.viewer.compare = False
        self._mark_b()
        self.refresh()

    def _on_double_click(self, lw):
        if self.src_b is not None:
            return   # comparing: keep A and B exactly as set
        self._set_a(self.playlist.row(lw))

    def request_a(self, row):
        """Change A from a shortcut (history link, Up/Down). While an A/B compare is on,
        shortcuts leave A alone — right-click › Set as A always works."""
        if self.src_b is not None:
            self.statusBar().showMessage("Comparing A/B — right-click a version › Set as A to "
                                         "change A.", 4000)
            return False
        self._set_a(row)
        return True

    def set_b(self, row):
        if not 0 <= row < len(self.sources):
            return
        self.src_b = self.sources[row]
        self.cmp_btn.setChecked(True)
        self.viewer.compare = True
        self._mark_b()
        self.refresh()

    def _mark_b(self):
        """Tag the A and B rows ([A] / [B], bold A) — the highlight is just a selection."""
        for i, s in enumerate(self.sources):
            it = self.playlist.item(i)
            tag = "[A] " if i == self.a_row else ("[B] " if s is self.src_b else "")
            it.setText(tag + self.row_text[i])
            f = it.font()
            f.setBold(i == self.a_row)
            it.setFont(f)

    def _set_a(self, row):
        if row < 0 or row >= len(self.sources):
            return
        self.a_row = row
        self.src_a = self.sources[row]
        if self.src_b is self.src_a:
            self.src_b = None
        self.playlist.blockSignals(True)
        self.playlist.setCurrentRow(row)
        self.playlist.blockSignals(False)
        self._mark_b()
        if self.src_a.kind == "movie":
            self.fps_spin.setValue(round(self.src_a.fps, 3))
        n = self.src_a.length
        self.slider.blockSignals(True)
        self.slider.setRange(0, max(0, n - 1))
        self.slider.blockSignals(False)
        self.start_lbl.setText(str(self.src_a.frame_number(0)))
        self.goto(min(self.frame, n - 1))

    def _cycle(self, d):
        if self.sources:
            self.request_a((self.a_row + d) % len(self.sources))

    # ================================================================== playback
    def _get(self, src, i):
        if src is None:
            return None, False
        i = max(0, min(i, src.length - 1))
        key = (id(src), i)
        v = self.cache.get(key)
        if v is None:
            v = src.decode(i)
            self.cache.put(key, v)
        return v

    def _view(self):
        return (self.exp_spin.value(), self.chan_combo.currentText(), True)

    def _display(self, src, i, view):
        i = max(0, min(i, src.length - 1))
        key = (id(src), i, view)
        img = self.dcache.get(key)
        if img is None:
            arr, fl = self._get(src, i)
            img = to_display(arr, fl, *view)
            self.dcache.put(key, img)
        return img

    def refresh(self, *_):
        if self.src_a is None:
            self.viewer.set_images(QImage())
            return
        view = self._view()
        img_a = self._display(self.src_a, self.frame, view)
        raw = self.cache.get((id(self.src_a), min(self.frame, self.src_a.length - 1)))
        arr, fl = raw if raw else (None, False)
        img_b = None
        if self.viewer.compare and self.src_b is not None:
            img_b = self._display(self.src_b, self.frame, view)
            if not img_a.isNull() and img_b.size() != img_a.size():
                img_b = img_b.scaled(img_a.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        key = self._ann_key()
        self.viewer.strokes = list(self.annotations.get(key, []))
        self.viewer.posted_strokes = self.posted.get(key, [])
        self._drawers = self._drawers_by_key.get(key, [])
        self.viewer.set_images(img_a, img_b)
        n = self.src_a.length
        self.frame_lbl.setText(f"<b>{self.src_a.frame_number(self.frame)}</b>"
                               f"<span style='color:{theme.MUTED}'> / {self.src_a.frame_number(n - 1)}</span>")
        self._update_note_label()
        hud = []   # no resolution / bit-depth readout — just who drew on this frame
        if self.annotations.get(key):
            hud.append("✎ your drawing" + (" (attached to your next comment)" if key in self.unposted else ""))
        if self._drawers:
            hud.append("✎ drawn by " + ", ".join(self._drawers))
        self.viewer.set_hud("\n".join(hud))
        self._prefetch_ahead()

    def _prefetch_ahead(self):
        jobs = []
        view = self._view()
        for k in range(1, PREFETCH + 1):
            for src in (self.src_a, self.src_b if self.viewer.compare else None):
                if src is None or not src.threaded:
                    continue
                i = self.frame + k
                if i >= src.length:
                    if not self.loop_chk.isChecked():
                        continue
                    i %= src.length
                if (id(src), i, view) not in self.dcache:
                    jobs.append((src, i, view))
        self.prefetch.request(jobs)

    def goto(self, i):
        if self.src_a is None:
            return
        self.frame = max(0, min(i, self.src_a.length - 1))
        self.slider.blockSignals(True)
        self.slider.setValue(self.frame)
        self.slider.blockSignals(False)
        self.refresh()

    def _on_slider(self, v):
        self.frame = v
        self.refresh()

    def step(self, d):
        if self.src_a is None:
            return
        n = self.src_a.length
        nxt = self.frame + d
        if nxt >= n or nxt < 0:
            if not self.loop_chk.isChecked():
                self.pause()
                return
            nxt %= n
        self.goto(nxt)

    def toggle_play(self):
        if self.timer.isActive():
            self.pause()
        else:
            self.play()

    def play(self):
        if self.src_a is None or self.src_a.length < 2:
            return
        self.timer.start(self._interval())
        self.play_btn.setIcon(self._play_icons[1])

    def pause(self):
        self.timer.stop()
        self.play_btn.setIcon(self._play_icons[0])

    def _interval(self):
        return int(round(1000 / max(1.0, self.fps_spin.value())))

    def _restart_timer(self, *_):
        if self.timer.isActive():   # FPS changed: re-time a running playback; never start one
            self.timer.start(self._interval())

    def _tick(self):
        if self.src_a is None:
            return
        n = self.src_a.length
        nxt = self.frame + 1
        if nxt >= n:
            if not self.loop_chk.isChecked():
                self.pause()
                return
            nxt = 0
        self.goto(nxt)

    # ================================================================== tools
    def _toggle_compare(self):
        if not self.cmp_btn.isChecked():
            self.clear_b()        # turning A|B off ends the compare and unlocks A
            return
        self.viewer.compare = True
        if self.viewer.compare and self.src_b is None and len(self.sources) > 1:
            # default B = the next-older revision
            idx = self.a_row if self.a_row >= 0 else 0
            self.src_b = self.sources[(idx + 1) % len(self.sources)]
            self._mark_b()
        self.refresh()

    def _toggle_draw(self):
        self.viewer.draw_mode = self.draw_btn.isChecked()
        if self.viewer.draw_mode:
            self.pause()
        self.viewer.setCursor(Qt.CrossCursor if self.viewer.draw_mode else Qt.ArrowCursor)

    def _pick_color(self):
        c = QColorDialog.getColor(self.viewer.pen_color, self, "Pen colour")
        if c.isValid():
            self.viewer.pen_color = c
            self.color_btn.setStyleSheet(f"color: {c.name()};")

    def _ann_key(self, row=None, frame=None):
        """Drawing key for a row's frame: survives reloads (version + media + frame number)."""
        row = self.a_row if row is None else row
        if not 0 <= row < len(self.sources):
            return None
        src = self.sources[row]
        f = self.frame if frame is None else frame
        return reviews.ann_key(self.row_rev[row], self.row_media[row], src.frame_number(f))

    def _me(self):
        return SESSION.get("user") or "Unknown"

    def _load_drawings(self):
        """Everyone's drawings on this task: yours are editable, others' are shown."""
        self.annotations, self.unposted, self.posted, self._drawers_by_key = {}, set(), {}, {}
        self._drawers = []
        if not (self.task_id and self.project_path):
            return
        me = self._me()
        for key, by_user in reviews.load_drawings(self.project_path, self.task_id).items():
            for user, d in by_user.items():
                strokes = _deser(d.get("strokes"))
                if not strokes:
                    continue
                if user == me:
                    self.annotations[key] = strokes
                    if not d.get("posted"):
                        self.unposted.add(key)
                else:
                    self.posted.setdefault(key, []).extend(strokes)
                    self._drawers_by_key.setdefault(key, []).append(user)

    def _save_drawing(self, key):
        if self.task_id and self.project_path and key:
            reviews.save_drawing(self.project_path, self.task_id, self._me(), key,
                                 _ser(self.annotations.get(key, [])))

    def _store_strokes(self):
        key = self._ann_key()
        if self.task and not self.can_comment():
            return
        if key:
            self.annotations[key] = list(self.viewer.strokes)
            self.unposted.add(key)
            self._save_drawing(key)   # shared right away: other users see it when they open

    def _clear_strokes(self):
        key = self._ann_key()
        if key and self.annotations.pop(key, None) is not None:
            self.unposted.discard(key)
            self._save_drawing(key)
        self.refresh()

    def save_annotations(self):
        """Burn each drawn frame into a PNG under <entity>/Review/notes.
        Returns [{"frame": n, "image": path, "rev": r}]."""
        if not self.unposted:
            return []
        if self.task and self.project_path:
            out_dir = os.path.join(review.entity_root(self.project_path, self.task), "Review", "notes")
        else:
            out_dir = os.path.join(os.path.expanduser("~"), "Pictures", "muffin_review_notes")
        os.makedirs(out_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        ttype = (self.task or {}).get("type", "review")
        name = (self.task or {}).get("name", "media").replace(" ", "_")
        saved = []
        keep_a, keep_f = self.src_a, self.frame
        rows = {(str(r), m): i for i, (r, m) in enumerate(zip(self.row_rev, self.row_media))}
        for key, strokes in sorted(self.annotations.items()):
            if key not in self.unposted:
                continue   # already attached to an earlier comment
            rev_s, media, fnum = key.split("|", 2)
            i = rows.get((str(None) if rev_s == "-" else rev_s, media))
            if i is None or not strokes:
                continue
            src, rev = self.sources[i], self.row_rev[i]
            f = src.index_of(int(fnum))
            arr, fl = self._get(src, f)
            self.viewer.posted_strokes = []
            self.viewer.img_a = to_display(arr, fl, self.exp_spin.value(), "RGB", True)
            self.viewer.strokes = strokes
            # Ends in "_note" (not digits) so find_media lists each as a still, not a sequence.
            path = os.path.join(out_dir, f"{name}_{ttype}_{stamp}_f{src.frame_number(f):04d}_note.png")
            if self.viewer.render_annotated().save(path):
                saved.append({"frame": src.frame_number(f), "image": path, "rev": rev,
                              "media": media, "strokes": _ser(strokes), "in_store": True,
                              "key": key})
        self.src_a, self.frame = keep_a, keep_f
        self.refresh()
        return saved

    # ================================================================== comments / status
    def current_rev(self):
        row = self.a_row
        return self.row_rev[row] if 0 <= row < len(self.row_rev) else None

    def post_comment(self, status=None, text=None):
        """Post the comment box (+ drawn frames) to the task history, optionally with a
        status change. Approve / Retake call this with a status."""
        if not self.task:
            return False
        if not self.can_comment():
            QMessageBox.information(self, "Muffin Review",
                                    "Only reviewers and the artist assigned to this task can write notes.")
            return False
        status = status if status is not None else self.status_combo.currentData()
        text = self.comment_edit.toPlainText().strip() if text is None else text
        fresh = reviews.load_task(self.project_path, self.task_id) or self.task
        if status in ("Done", "Retake") and fresh.get("status") != reviews.STATUS_WFA:
            QMessageBox.information(self, "Muffin Review",
                                    f"This task is '{fresh.get('status')}', not Waiting For Approval.")
            self.task = fresh
            self._render_header()
            self._update_review_controls()
            return False
        if status == "Retake" and not text and not self.unposted:
            text, ok = QInputDialog.getMultiLineText(
                self, "Retake", f"What should {fresh.get('assigned_to') or 'the artist'} change?")
            if not ok:
                return False
        anns = self.save_annotations()
        if not (text or anns or status):
            return False
        try:
            reviews.comment(self.project_path, self.task_id, SESSION.get("user") or "Unknown",
                            text=text, status=status, rev=self.current_rev(),
                            annotations=[{k: v for k, v in a.items() if k != "key"} for a in anns])
        except Exception as e:
            QMessageBox.warning(self, "Muffin Review", f"Could not save the comment:\n{e}")
            return False
        self.comment_edit.clear()
        reviews.mark_posted(self.project_path, self.task_id, self._me(), [a["key"] for a in anns])
        self.unposted = set()
        if self.draw_btn.isChecked():
            self.draw_btn.click()
        if status:
            self.status_changed.emit(self.project_path)
        if status and self.queue_projects is not None:
            self._advance_queue()
        else:
            self.reload()
        return True

    # ================================================================== lifecycle
    def closeEvent(self, e):
        self._thumb_token = None   # stop the thumbnail updater
        self.timer.stop()
        self.prefetch.stop()
        for s in self.sources:
            s.close()
        self.cache.clear()
        self.dcache.clear()
        super().closeEvent(e)


# =====================================================================================
# Entry points
# =====================================================================================

def items_from_paths(paths):
    return review.items_from_paths(paths)


_open_players = []


def _keep(w, on_status_changed):
    if on_status_changed:
        w.status_changed.connect(on_status_changed)
    _open_players.append(w)
    w.destroyed.connect(lambda *_: _open_players.remove(w) if w in _open_players else None)
    w.show()
    w.raise_()
    w.activateWindow()
    return w


def open_task_review(project_path, task_id, parent=None, on_status_changed=None):
    """Open the review window on a task's history (latest revision first)."""
    return _keep(ReviewPlayer(project_path=project_path, task_id=task_id, parent=parent), on_status_changed)


def open_queue(project_paths, parent=None, on_status_changed=None, task=None):
    """Supervisor review queue: every task Waiting For Approval in the given projects.
    `task` = (project_path, task_id) to start on."""
    p, tid = task if task else ("", None)
    return _keep(ReviewPlayer(project_path=p, task_id=tid, parent=parent, queue_projects=list(project_paths)),
                 on_status_changed)


def open_player(items, project_path="", task=None, parent=None, on_status_changed=None):
    """Loose media (no task history)."""
    return _keep(ReviewPlayer(items, project_path, None, parent), on_status_changed)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    app = QApplication.instance() or QApplication(sys.argv)
    theme.apply(app)
    w = ReviewPlayer(review.items_from_paths(argv))
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
