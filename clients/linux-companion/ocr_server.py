#!/usr/bin/env python3
"""Local loopback-only CUDA Japanese/English OCR service for Freefall.

Runs RapidOCR (PP-OCRv4 Japanese mobile, ONNX Runtime CUDAExecutionProvider)
with strict loopback binding, single-flight execution (HTTP 429 on busy),
body/pixel caps, and mandatory CUDA verification (no silent CPU fallback).

Launch example (GPU 1):
  CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=1 \\
  uv run --no-project --with rapidocr --with onnxruntime-gpu \\
    --with nvidia-cublas --with nvidia-cudnn-cu13 --with nvidia-cuda-runtime \\
    --with nvidia-cufft --with nvidia-curand --with pillow \\
    python clients/linux-companion/ocr_server.py
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import sys
import threading
import time

MAX_BODY_BYTES = 10 * 1024 * 1024  # 10 MiB
MAX_IMAGE_PIXELS = 16_000_000  # 16 MP (protects against decompression bombs)
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/png"}


def parse_bind_addr(raw: str) -> tuple[str, int]:
    host, sep, port_s = raw.strip().rpartition(":")
    if not sep or host not in ALLOWED_HOSTS:
        raise ValueError(f"FREEFALL_OCR_ADDR must bind loopback (127.0.0.1:<port>), got {raw!r}")
    port = int(port_s)
    if not (1 <= port <= 65535):
        raise ValueError(f"invalid port: {port}")
    return ("127.0.0.1", port)


def make_warmup_image() -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (640, 240), (24, 28, 36))
    draw = ImageDraw.Draw(img)
    draw.rectangle((40, 60, 280, 120), fill=(50, 180, 90))
    draw.text((60, 80), "Files Terminal Save", fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def build_engine():
    import onnxruntime as ort

    if hasattr(ort, "preload_dlls"):
        ort.preload_dlls(directory="")

    from rapidocr import EngineType, LangRec, ModelType, OCRVersion, RapidOCR

    det_cuda = {
        "device_id": 0,
        "cudnn_conv_algo_search": "HEURISTIC",
        "arena_extend_strategy": "kSameAsRequested",
        "gpu_mem_limit": 1024 * 1024 * 1024,  # 1 GiB
    }
    rec_cuda = {
        "device_id": 0,
        "cudnn_conv_algo_search": "HEURISTIC",
        "arena_extend_strategy": "kSameAsRequested",
        "gpu_mem_limit": 512 * 1024 * 1024,  # 512 MiB
    }
    ocr = RapidOCR(
        params={
            "Global.use_cls": False,
            "Global.text_score": 0.3,
            "Global.max_side_len": 2560,
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Rec.lang_type": LangRec.JAPAN,
            "Rec.ocr_version": OCRVersion.PPOCRV4,
            "Rec.model_type": ModelType.MOBILE,
            "EngineConfig.onnxruntime.use_cuda": True,
            "EngineConfig.onnxruntime.cuda_ep_cfg": det_cuda,
            "Rec.engine_cfg.cuda_ep_cfg": rec_cuda,
        }
    )

    # Warm up both det and rec sessions with a real text-bearing image
    warm_bytes = make_warmup_image()
    ocr(warm_bytes)

    providers = {}
    for name, obj in (("det", getattr(ocr, "text_det", None)), ("rec", getattr(ocr, "text_rec", None))):
        sess = getattr(getattr(obj, "session", None), "session", None)
        p = list(sess.get_providers()) if sess is not None else []
        providers[name] = p
        if "CUDAExecutionProvider" not in p:
            raise RuntimeError(f"CUDAExecutionProvider inactive on {name}: {p}")
    return ocr, providers


def decode_and_validate_image(raw: bytes):
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        img = Image.open(io.BytesIO(raw))
        w, h = img.size
        if w <= 0 or h <= 0 or w * h > MAX_IMAGE_PIXELS:
            raise ValueError("image dimensions out of range")
        img.verify()
        return w, h
    except Exception as exc:
        raise ValueError(f"invalid image: {exc}") from exc


def extract_boxes(res, img_w: int, img_h: int) -> list[dict]:
    boxes_out = []
    polys = getattr(res, "boxes", None)
    txts = getattr(res, "txts", None)
    scores = getattr(res, "scores", None)
    if polys is None or txts is None or scores is None:
        return boxes_out
    for poly, txt, score in zip(polys, txts, scores):
        try:
            xs = [float(pt[0]) for pt in poly]
            ys = [float(pt[1]) for pt in poly]
            x0 = max(0, min(img_w - 1, int(round(min(xs)))))
            y0 = max(0, min(img_h - 1, int(round(min(ys)))))
            x1 = max(x0 + 1, min(img_w, int(round(max(xs)))))
            y1 = max(y0 + 1, min(img_h, int(round(max(ys)))))
            sc = float(score)
            if not (0.0 <= sc <= 1.0):
                continue
            boxes_out.append(
                {
                    "text": str(txt),
                    "x": x0,
                    "y": y0,
                    "w": x1 - x0,
                    "h": y1 - y0,
                    "score": round(sc, 4),
                }
            )
        except Exception:
            continue
    return boxes_out


def make_handler(ocr, providers: dict, infer_lock: threading.Lock, allowed_port: int):
    allowed_host_headers = {f"127.0.0.1:{allowed_port}", f"localhost:{allowed_port}"}

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, fmt, *args):
            # Never log OCR text or image payloads.
            pass

        def _send_json(self, status: int, obj: dict):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _check_origin_and_host(self) -> bool:
            if self.headers.get("Origin"):
                self._send_json(403, {"error": "Origin header rejected"})
                return False
            host = (self.headers.get("Host") or "").strip().lower()
            if host and host not in allowed_host_headers:
                self._send_json(403, {"error": "Invalid Host header"})
                return False
            return True

        def do_GET(self):
            if not self._check_origin_and_host():
                return
            if self.path == "/health":
                self._send_json(200, {"ok": True, "providers": providers})
                return
            self._send_json(404, {"error": "not found"})

        def do_POST(self):
            if not self._check_origin_and_host():
                return
            if self.path != "/ocr":
                self._send_json(404, {"error": "not found"})
                return
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype not in ALLOWED_CONTENT_TYPES:
                self._send_json(415, {"error": "Content-Type must be image/jpeg or image/png"})
                return
            try:
                length = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                length = -1
            if length <= 0 or length > MAX_BODY_BYTES:
                self._send_json(413 if length > MAX_BODY_BYTES else 400, {"error": "invalid Content-Length"})
                return
            raw = self.rfile.read(length)
            if len(raw) != length:
                self._send_json(400, {"error": "truncated body"})
                return
            try:
                img_w, img_h = decode_and_validate_image(raw)
            except ValueError:
                self._send_json(400, {"error": "invalid or oversized image"})
                return
            if not infer_lock.acquire(blocking=False):
                self._send_json(429, {"error": "busy"})
                return
            try:
                t0 = time.perf_counter()
                res = ocr(raw)
                ms = round((time.perf_counter() - t0) * 1000.0, 1)
                boxes = extract_boxes(res, img_w, img_h)
            except Exception:
                self._send_json(500, {"error": "ocr inference failed"})
                return
            finally:
                infer_lock.release()
            self._send_json(200, {"boxes": boxes, "img_w": img_w, "img_h": img_h, "ms": ms})

    return Handler


def main():
    addr = os.environ.get("FREEFALL_OCR_ADDR", "127.0.0.1:8781")
    host, port = parse_bind_addr(addr)
    ocr, providers = build_engine()
    lock = threading.Lock()
    server = ThreadingHTTPServer((host, port), make_handler(ocr, providers, lock, port))
    print(f"freefall-ocr ready on http://{host}:{port} providers={providers}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"freefall-ocr fatal: {exc}", file=sys.stderr)
        sys.exit(1)
