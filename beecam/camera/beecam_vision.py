#!/usr/bin/env python3
"""Image helpers for beecam_capture_final.py.

- Plane access to libcamera YUV420 (I420) buffers without converting the
  whole 12 MP frame, so the Pi Zero 2 W can cut detection crops and a
  downscaled live preview cheaply.
- Detection crop geometry.
- A small MJPEG web server for the live preview (boxes, confidence and stale
  tracking drawn on the frame). It binds to localhost by default and is meant
  to be viewed through an ssh tunnel:

      ssh -L 8080:localhost:8080 pi@<camera>.local   then open http://localhost:8080
"""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np

import beecam_gallery


# ---------------------------------------------------------------------------
# YUV420 helpers
# ---------------------------------------------------------------------------

@dataclass
class Yuv420Planes:
    y: np.ndarray  # (h, w) view
    u: np.ndarray  # (h/2, w/2) view
    v: np.ndarray  # (h/2, w/2) view
    width: int
    height: int


def yuv420_planes(flat: np.ndarray, width: int, height: int, stride: int) -> Yuv420Planes:
    """Split a flat libcamera YUV420 buffer into Y/U/V views (no copy).

    libcamera YUV420 is planar I420: a Y plane of `height` rows of `stride`
    bytes, then U and V planes of height/2 rows of stride/2 bytes each.
    """
    flat = flat.reshape(-1)
    stride = int(stride) if stride else int(width)
    cstride = stride // 2
    y_size = stride * height
    c_size = cstride * (height // 2)
    if flat.size < y_size + 2 * c_size:
        raise ValueError(
            f"YUV420 buffer too small: {flat.size} < {y_size + 2 * c_size} "
            f"(w={width} h={height} stride={stride})"
        )
    y = flat[:y_size].reshape(height, stride)[:, :width]
    u = flat[y_size:y_size + c_size].reshape(height // 2, cstride)[:, : width // 2]
    v = flat[y_size + c_size:y_size + 2 * c_size].reshape(height // 2, cstride)[:, : width // 2]
    return Yuv420Planes(y=y, u=u, v=v, width=width, height=height)


# The camera's YUV420 is full range (JPEG/sYCC), which is how Picamera2 writes
# full frames. OpenCV's I420 conversion assumes limited "video" range and would
# stretch contrast (darker shadows, brighter highlights), so squeeze the planes
# into video range first; the conversion then reproduces the full-range colours.
_Y_TO_VIDEO = np.clip(np.round(16.0 + np.arange(256) * 219.0 / 255.0), 0, 255).astype(np.uint8)
_C_TO_VIDEO = np.clip(np.round(128.0 + (np.arange(256) - 128.0) * 224.0 / 255.0), 0, 255).astype(np.uint8)


def i420_to_bgr(y: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Convert separate (cropped) full-range I420 planes to a BGR image."""
    h, w = y.shape
    h -= h % 4
    w -= w % 2
    y = _Y_TO_VIDEO[y[:h, :w]]
    u = _C_TO_VIDEO[u[: h // 2, : w // 2]]
    v = _C_TO_VIDEO[v[: h // 2, : w // 2]]
    packed = np.concatenate((
        np.ascontiguousarray(y).reshape(-1),
        np.ascontiguousarray(u).reshape(-1),
        np.ascontiguousarray(v).reshape(-1),
    )).reshape(h * 3 // 2, w)
    return cv2.cvtColor(packed, cv2.COLOR_YUV2BGR_I420)


def crop_bgr(planes: Yuv420Planes, x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
    """Cut a region (full-res pixel coords) out of the planes and return BGR."""
    x0 = max(0, int(x0)) & ~1
    y0 = max(0, int(y0)) & ~1
    x1 = min(planes.width, int(x1))
    y1 = min(planes.height, int(y1))
    w = (x1 - x0) & ~1
    h = (y1 - y0) & ~3
    if w <= 0 or h <= 0:
        raise ValueError("empty crop")
    y = planes.y[y0:y0 + h, x0:x0 + w]
    u = planes.u[y0 // 2:(y0 + h) // 2, x0 // 2:(x0 + w) // 2]
    v = planes.v[y0 // 2:(y0 + h) // 2, x0 // 2:(x0 + w) // 2]
    return i420_to_bgr(y, u, v)


def decimate_bgr(planes: Yuv420Planes, step: int) -> np.ndarray:
    """Fast nearest-neighbour downscale of the whole frame by an integer step."""
    step = max(1, int(step))
    if step == 1:
        return i420_to_bgr(planes.y, planes.u, planes.v)
    # Chroma planes are already half resolution; decimating them by the same
    # step keeps them half the size of the decimated luma and covering the
    # whole frame.
    y = planes.y[::step, ::step]
    u = planes.u[::step, ::step][: y.shape[0] // 2, : y.shape[1] // 2]
    v = planes.v[::step, ::step][: y.shape[0] // 2, : y.shape[1] // 2]
    return i420_to_bgr(y, u, v)


def detection_crop_rect(box, frame_w: int, frame_h: int, context: float, min_px: int):
    """Square crop around box (x, y, w, h), scaled by `context`, at least
    `min_px` wide, shifted to stay inside the frame. Returns (x0, y0, x1, y1)."""
    x, y, w, h = [float(v) for v in box]
    side = max(w, h) * max(1.0, float(context))
    side = max(side, float(min_px))
    side = min(side, float(frame_w), float(frame_h))
    cx = x + w / 2.0
    cy = y + h / 2.0
    x0 = int(round(cx - side / 2.0))
    y0 = int(round(cy - side / 2.0))
    side_i = int(round(side))
    x0 = min(max(0, x0), frame_w - side_i)
    y0 = min(max(0, y0), frame_h - side_i)
    return x0, y0, x0 + side_i, y0 + side_i


# ---------------------------------------------------------------------------
# Live preview
# ---------------------------------------------------------------------------

@dataclass
class PreviewBox:
    box: tuple          # (x, y, w, h) in full-resolution main-stream pixels
    label: str
    conf: float
    stale: bool
    track_id: int | None = None
    track_age: float | None = None


@dataclass
class PreviewFrame:
    planes: Yuv420Planes | None = None
    bgr: np.ndarray | None = None      # already-downscaled image (lores fallback)
    scale: float = 1.0                 # full-res pixels -> preview pixels
    boxes: list = field(default_factory=list)
    roi: tuple | None = None           # (x, y, w, h) full-res pixels
    captured: bool = False


def grab_decimated_planes(planes: Yuv420Planes, max_width: int) -> tuple[Yuv420Planes, float]:
    """Copy a downscaled Y/U/V set out of a (camera-owned) buffer.

    Cheap enough to run in the capture loop; the colour conversion and
    drawing happen later in the preview thread. Returns (planes, scale) where
    scale maps full-resolution pixels to preview pixels.
    """
    step = max(1, int(np.ceil(planes.width / max(1, int(max_width)))))
    # Chroma planes are already half resolution: decimate them by the same
    # step so they stay half the size of the decimated luma and cover the
    # whole frame (step // 2 would show only the top-left quarter's colour).
    y = planes.y[::step, ::step]
    h, w = y.shape
    h -= h % 4
    w -= w % 2
    y = np.ascontiguousarray(y[:h, :w])
    u = np.ascontiguousarray(planes.u[::step, ::step][: h // 2, : w // 2])
    v = np.ascontiguousarray(planes.v[::step, ::step][: h // 2, : w // 2])
    return Yuv420Planes(y=y, u=u, v=v, width=w, height=h), 1.0 / step


INDEX_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>BeeCam live: {host}</title>
<style>
 html,body{{margin:0;height:100%;background:#111;color:#eee;font:14px system-ui,sans-serif}}
 #bar{{padding:6px 10px;display:flex;gap:18px;align-items:center;flex-wrap:wrap}}
 #bar b{{font-size:16px}}
 .k{{display:inline-block;width:12px;height:12px;margin-right:4px;vertical-align:-1px;border:2px solid}}
 #wrap{{position:absolute;top:36px;left:0;right:0;bottom:0}}
 #v{{width:100%;height:100%;object-fit:contain;display:block}}
</style></head><body>
<div id="bar"><b>{host}</b>
 <a href="/gallery" target="beecam_gallery" style="color:#7cc4ff">saved crops</a>
 <span><span class="k" style="border-color:#28e028"></span>new detection (saved)</span>
 <span><span class="k" style="border-color:#ff9a00"></span>stale (suppressed, not saved)</span>
 <span><span class="k" style="border-color:#3aa0ff"></span>inference region</span>
 <span id="st"></span></div>
<div id="wrap"><img id="v" src="stream.mjpg" alt="live stream"></div>
<script>
async function poll(){{try{{const r=await fetch('status.json');const s=await r.json();
document.getElementById('st').textContent=`${{s.preview_fps.toFixed(1)}} fps · saves today ${{s.saved_today}} · ${{s.detections}} detections in view`;}}catch(e){{}}
setTimeout(poll,1000);}}
poll();
document.getElementById('v').onerror=()=>setTimeout(()=>{{document.getElementById('v').src='stream.mjpg?'+Date.now()}},1000);
</script></body></html>
"""


class LivePreview:
    """Renders submitted frames in a worker thread and serves them as MJPEG."""

    def __init__(self, bind: str, port: int, fps: float, jpeg_quality: int,
                 max_width: int, status_fn=None, save_root: str | None = None):
        self.bind = bind
        self.port = int(port)
        self.min_interval = 1.0 / max(0.2, float(fps))
        self.jpeg_quality = int(jpeg_quality)
        self.max_width = int(max_width)
        self.status_fn = status_fn
        self.save_root = save_root
        self.hostname = socket.gethostname()

        self._clients = 0
        self._clients_lock = threading.Lock()
        self._pending: PreviewFrame | None = None
        self._pending_cv = threading.Condition()
        self._jpeg: bytes | None = None
        self._jpeg_seq = 0
        self._jpeg_cv = threading.Condition()
        self._last_submit = 0.0
        self._fps_times: list[float] = []
        self._last_detections = 0
        self._stop = threading.Event()
        self._server = None

    # -- called from the capture loop --------------------------------------
    def wants_frame(self) -> bool:
        with self._clients_lock:
            if self._clients <= 0:
                return False
        # 20% slack so a preview rate equal to the camera rate keeps every frame.
        return time.monotonic() - self._last_submit >= self.min_interval * 0.8

    def submit(self, frame: PreviewFrame):
        self._last_submit = time.monotonic()
        with self._pending_cv:
            self._pending = frame
            self._pending_cv.notify()

    # -- lifecycle ---------------------------------------------------------
    def start(self):
        preview = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _send(self, code, content_type, body, cache="no-store"):
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", cache)
                self.end_headers()
                self.wfile.write(body)

            def _send_json(self, obj):
                self._send(200, "application/json", json.dumps(obj).encode())

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                if path in ("/", "/index.html"):
                    body = INDEX_HTML.format(host=preview.hostname).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/status.json":
                    body = json.dumps(preview.status()).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/gallery":
                    body = beecam_gallery.GALLERY_HTML.replace("__HOST__", preview.hostname).encode()
                    self._send(200, "text/html; charset=utf-8", body)
                elif path == "/api/days":
                    self._send_json(beecam_gallery.list_days(preview.save_root) if preview.save_root else [])
                elif path == "/api/crops":
                    query = urllib.parse.parse_qs(self.path.partition("?")[2])
                    day = (query.get("day") or [""])[0]
                    self._send_json(beecam_gallery.list_crops(preview.save_root, day) if preview.save_root else [])
                elif path.startswith("/crops/"):
                    parts = urllib.parse.unquote(path).split("/")
                    file_path = None
                    if len(parts) == 4 and preview.save_root:
                        file_path = beecam_gallery.crop_path(preview.save_root, parts[2], parts[3])
                    if file_path is None:
                        self.send_error(404)
                        return
                    with open(file_path, "rb") as f:
                        data = f.read()
                    self._send(200, "image/jpeg", data, cache="max-age=86400")
                elif path == "/stream.mjpg":
                    preview._stream(self)
                elif path == "/frame.jpg":
                    preview._single(self)
                else:
                    self.send_error(404)

        self._server = ThreadingHTTPServer((self.bind, self.port), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        threading.Thread(target=self._render_loop, daemon=True).start()

    def stop(self):
        self._stop.set()
        with self._pending_cv:
            self._pending_cv.notify_all()
        with self._jpeg_cv:
            self._jpeg_cv.notify_all()
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass

    # -- internals ---------------------------------------------------------
    def status(self) -> dict:
        now = time.monotonic()
        recent = [t for t in self._fps_times if now - t <= 3.0]
        fps = (len(recent) - 1) / (recent[-1] - recent[0]) if len(recent) >= 2 and recent[-1] > recent[0] else 0.0
        extra = {}
        if self.status_fn is not None:
            try:
                extra = self.status_fn() or {}
            except Exception:
                extra = {}
        return {
            "host": self.hostname,
            "preview_fps": fps,
            "detections": self._last_detections,
            "saved_today": extra.get("saved_today", 0),
            "state": extra.get("state", ""),
        }

    def _add_client(self, delta: int):
        with self._clients_lock:
            self._clients = max(0, self._clients + delta)

    def _wait_jpeg(self, last_seq: int, timeout: float = 5.0):
        with self._jpeg_cv:
            self._jpeg_cv.wait_for(lambda: self._jpeg_seq != last_seq or self._stop.is_set(), timeout=timeout)
            return self._jpeg, self._jpeg_seq

    def _single(self, handler):
        self._add_client(1)
        try:
            # Wait for a newly rendered frame; fall back to the last one.
            jpeg, _ = self._wait_jpeg(self._jpeg_seq, timeout=3.0)
            if jpeg is None:
                handler.send_error(503, "no frame yet")
                return
            handler.send_response(200)
            handler.send_header("Content-Type", "image/jpeg")
            handler.send_header("Content-Length", str(len(jpeg)))
            handler.end_headers()
            handler.wfile.write(jpeg)
        finally:
            self._add_client(-1)

    def _stream(self, handler):
        self._add_client(1)
        try:
            handler.send_response(200)
            handler.send_header("Age", "0")
            handler.send_header("Cache-Control", "no-cache, private")
            handler.send_header("Pragma", "no-cache")
            handler.send_header("Content-Type", "multipart/x-mixed-replace; boundary=FRAME")
            handler.end_headers()
            seq = -1
            while not self._stop.is_set():
                jpeg, new_seq = self._wait_jpeg(seq)
                if jpeg is None or new_seq == seq:
                    continue
                seq = new_seq
                handler.wfile.write(b"--FRAME\r\n")
                handler.wfile.write(b"Content-Type: image/jpeg\r\n")
                handler.wfile.write(f"Content-Length: {len(jpeg)}\r\n\r\n".encode())
                handler.wfile.write(jpeg)
                handler.wfile.write(b"\r\n")
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        finally:
            self._add_client(-1)

    def _render_loop(self):
        while not self._stop.is_set():
            with self._pending_cv:
                self._pending_cv.wait_for(lambda: self._pending is not None or self._stop.is_set(), timeout=1.0)
                frame = self._pending
                self._pending = None
            if frame is None:
                continue
            try:
                jpeg = self._render(frame)
            except Exception as e:  # never let the preview hurt capture
                print(f"Live preview render failed: {e}", flush=True)
                continue
            now = time.monotonic()
            self._fps_times = [t for t in self._fps_times if now - t <= 3.0] + [now]
            with self._jpeg_cv:
                self._jpeg = jpeg
                self._jpeg_seq += 1
                self._jpeg_cv.notify_all()

    def _render(self, frame: PreviewFrame) -> bytes:
        img = frame.bgr
        scale = frame.scale
        if img is None and frame.planes is not None:
            # Planes were already downscaled by grab_decimated_planes().
            img = i420_to_bgr(frame.planes.y, frame.planes.u, frame.planes.v)
        if img is None:
            raise ValueError("empty preview frame")

        h, w = img.shape[:2]
        thick = max(2, int(round(w / 400)))
        font_scale = max(0.5, w / 1400.0)

        # Dim everything outside the inference region and outline it.
        if frame.roi is not None:
            rx, ry, rw, rh = [int(round(v * scale)) for v in frame.roi]
            if rw < w or rh < h:
                mask = np.zeros((h, w), dtype=bool)
                mask[max(0, ry):ry + rh, max(0, rx):rx + rw] = True
                img[~mask] = (img[~mask] * 0.45).astype(np.uint8)
            cv2.rectangle(img, (rx, ry), (rx + rw - 1, ry + rh - 1), (255, 160, 58), max(1, thick - 1))

        self._last_detections = len(frame.boxes)
        # Draw stale boxes first so new ones sit on top.
        for b in sorted(frame.boxes, key=lambda b: not b.stale):
            x, y, bw, bh = [v * scale for v in b.box]
            p1 = (int(round(x)), int(round(y)))
            p2 = (int(round(x + bw)), int(round(y + bh)))
            colour = (0, 154, 255) if b.stale else (40, 224, 40)
            cv2.rectangle(img, p1, p2, colour, thick)
            text = f"{b.label} {b.conf:.2f}"
            if b.stale:
                age = f" {b.track_age:.0f}s" if b.track_age is not None else ""
                text = f"STALE #{b.track_id}{age} {b.conf:.2f}" if b.track_id is not None else f"STALE {b.conf:.2f}"
            elif b.track_id is not None:
                text += f" #{b.track_id}"
            (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, font_scale, thick)
            ty = p1[1] - 4 if p1[1] - th - base - 6 >= 0 else p2[1] + th + base + 4
            tx = min(max(0, p1[0]), max(0, w - tw - 4))
            cv2.rectangle(img, (tx, ty - th - base - 2), (tx + tw + 4, ty + base - 2), colour, -1)
            cv2.putText(img, text, (tx + 2, ty - base), cv2.FONT_HERSHEY_SIMPLEX, font_scale, (0, 0, 0), thick, cv2.LINE_AA)

        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        if frame.captured:
            stamp += "  SAVED"
        cv2.putText(img, stamp, (8, h - 10), cv2.FONT_HERSHEY_SIMPLEX, font_scale, (0, 0, 0), thick + 2, cv2.LINE_AA)
        cv2.putText(img, stamp, (8, h - 10), cv2.FONT_HERSHEY_SIMPLEX, font_scale, (255, 255, 255), max(1, thick - 1), cv2.LINE_AA)

        ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), self.jpeg_quality])
        if not ok:
            raise RuntimeError("JPEG encode failed")
        return buf.tobytes()
