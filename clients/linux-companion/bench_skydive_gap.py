#!/usr/bin/env python3
"""Benchmark streaming vision. Cold/warm mean first/repeated bytes, not verified cache state."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
import re
import struct
import sys
from threading import Barrier
from time import perf_counter
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zlib

SIZES = [(1280, 720), (960, 540), (768, 432)]
# Five-bit rows for a 5x7 bitmap font.
FONT = {
    "R": [30, 17, 17, 30, 20, 18, 17],
    "U": [17, 17, 17, 17, 17, 17, 14],
    "N": [17, 25, 25, 21, 19, 19, 17],
    " ": [0] * 7,
    "D": [30, 17, 17, 17, 17, 17, 30],
    "E": [31, 16, 16, 30, 16, 16, 31],
    "P": [30, 17, 17, 30, 16, 16, 16],
    "L": [16, 16, 16, 16, 16, 16, 31],
    "O": [14, 17, 17, 17, 17, 17, 14],
    "Y": [17, 17, 10, 4, 4, 4, 4],
}


def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def desktop(w, h, tint):
    rows = [bytearray(bytes((24, 33, tint)) * w) for _ in range(h)]

    def rect(x, y, width, height, color):
        line = bytes.fromhex(color) * width
        for row in rows[y : y + height]:
            row[x * 3 : (x + width) * 3] = line

    rect(0, 0, w, h // 14, "101622")
    rect(w // 10, h // 7, w * 8 // 10, h * 5 // 7, "edf1f7")
    rect(w // 10, h // 7, w // 6, h * 5 // 7, "34415a")
    for i in range(5):
        rect(w // 8, h // 5 + i * h // 12, w // 10, 6, "8696ae")
    for i in range(4):
        rect(w // 3, h // 4 + i * h // 14, w // 2 - i * w // 16, 9, "b2bfd1")

    x, y = w * 7 // 10, h * 7 // 10
    scale = round(w / 320)
    rect(x - 36 * scale, y - 8 * scale, 72 * scale, 16 * scale, "32f56b")
    for i, letter in enumerate("RUN DEPLOY"):
        for j, bits in enumerate(FONT[letter]):
            for k in range(5):
                if bits & (16 >> k):
                    rect(x + (6 * i + k - 30) * scale, y - 7 * scale // 2 + j * scale, scale, scale, "092319")
    header = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    pixels = b"".join(b"\x00" + row for row in rows)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")
    return base64.b64encode(png).decode(), (x, y)


def prepare(args, w, h, tint):
    image, center = desktop(w, h, tint)
    prompt = (
        f"Find the center of the green RUN DEPLOY button in this {w}x{h} screenshot. "
        'Return only {"x": integer, "y": integer} in original pixels from top left.'
    )
    content = [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + image}},
        {"type": "text", "text": prompt},
    ]
    body = dict(
        model=args.model, stream=True, temperature=0, max_tokens=96, messages=[dict(role="user", content=content)]
    )
    return Request(args.base_url + "/chat/completions", json.dumps(body).encode(), headers=args.headers), center


def measure(request, gate=None):
    if gate:
        gate.wait()
    start = perf_counter()
    first = None
    parts = []
    finished = False
    with urlopen(request, timeout=120) as response:
        for line in response:
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                finished = True
                break
            event = json.loads(data)
            if "error" in event:
                raise ValueError(event["error"])
            if not event.get("choices"):
                continue
            choice = event["choices"][0]
            finished |= choice.get("finish_reason") is not None
            delta = choice.get("delta", {})
            if first is None and (delta.get("content") or delta.get("reasoning_content") or delta.get("reasoning")):
                first = perf_counter()
            parts.append(delta.get("content") or "")
    end = perf_counter()
    if first is None or not finished:
        raise ValueError("Missing or incomplete streaming chat response")
    return start, first, end, "".join(parts)


def score(answer, center):
    for obj in reversed(re.findall(r"\{[^{}]*\}", answer)):
        try:
            point = json.loads(obj)
            x, y = point["x"], point["y"]
            if type(x) is not int or type(y) is not int:
                continue
            distance = math.hypot(x - center[0], y - center[1])
            return f"({x}, {y}) {distance:.1f}px {'pass' if distance <= 40 else 'fail'}"
        except (ValueError, KeyError):
            continue
    return "invalid (fail)"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.getenv("FREEFALL_LLM_URL", "http://127.0.0.1:8000/v1"))
    parser.add_argument("--model", default=os.getenv("FREEFALL_MODEL"))
    args = parser.parse_args()
    args.base_url = args.base_url.rstrip("/")
    args.headers = {"Content-Type": "application/json"}
    if os.getenv("FREEFALL_API_KEY"):
        args.headers["Authorization"] = "Bearer " + os.environ["FREEFALL_API_KEY"]
    if not args.model:
        with urlopen(Request(args.base_url + "/models", headers=args.headers), timeout=10) as r:
            args.model = json.load(r)["data"][0]["id"]

    print(f"Model `{args.model}` at `{args.base_url}` · times in ms · tolerance 40 px\n")
    print("| Resolution | Center | Cold TTFT | Warm TTFT | Cold total | Warm total | Cold click | Warm click |")
    print("|---|---|---:|---:|---:|---:|---|---|")
    tint = os.urandom(1)[0] % 80 + 40
    for w, h in SIZES:
        request, center = prepare(args, w, h, tint)
        a, b, c, cold = measure(request)
        d, e, f, warm = measure(request)
        print(
            f"| {w}×{h} | {center} | {(b - a) * 1000:.1f} | {(e - d) * 1000:.1f} | "
            f"{(c - a) * 1000:.1f} | {(f - d) * 1000:.1f} | {score(cold, center)} | "
            f"{score(warm, center)} |",
            flush=True,
        )

    # Distinct images avoid sharing the sweep's cached embedding.
    requests = [prepare(args, 960, 540, tint + i)[0] for i in (1, 2)]
    gate = Barrier(2, timeout=10)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(measure, req, gate) for req in requests]
        results = [future.result() for future in futures]
    wall = max(r[2] for r in results) - min(r[0] for r in results)
    one, two = [(r[2] - r[0]) * 1000 for r in results]
    print("\n| Concurrency | Resolution | Wall ms | Aggregate Hz | Request 1 ms | Request 2 ms |")
    print("|---:|---|---:|---:|---:|---:|")
    print(f"| 2 | 960×540 | {wall * 1000:.1f} | {2 / wall:.2f} | {one:.1f} | {two:.1f} |")


if __name__ == "__main__":
    try:
        main()
    except HTTPError as error:
        sys.exit(f"{error.url}: {error}: {error.read(500).decode(errors='replace')}")
    except (OSError, ValueError, KeyError, IndexError) as error:
        sys.exit(f"Benchmark failed: {error}")
