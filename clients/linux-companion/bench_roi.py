"""Compare 50 synthetic 5120x2160 targets with and without local refinement."""

import base64
import json
import os
import re
import struct
import zlib
from urllib.request import Request

from bench_skydive_gap import chunk, measure


def locate(x, y, w, h, scale):
    rows = []
    for j in range(h):
        row = bytearray(b"\x20\x25\x30" * w)
        if abs(j * scale - y) <= 10:
            lo, hi = max(0, (x - 10) // scale), min(w, (x + 10) // scale + 1)
            if hi > lo:
                row[3 * lo : 3 * hi] = b"\x28\xff\x48" * (hi - lo)
        rows.append(b"\x00" + row)
    header = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"".join(rows)))
        + chunk(b"IEND", b"")
    )
    image = "data:image/png;base64," + base64.b64encode(png).decode()
    content = [
        {"type": "image_url", "image_url": {"url": image}},
        {"type": "text", "text": f"Locate the green square in {w}x{h}. Reply only click X Y in pixels."},
    ]
    payload = dict(
        model=os.environ["FREEFALL_MODEL"],
        stream=True,
        temperature=0,
        max_tokens=32,
        chat_template_kwargs={"enable_thinking": False},
        messages=[dict(role="user", content=content)],
    )
    headers = {"Content-Type": "application/json"}
    if key := os.getenv("FREEFALL_API_KEY"):
        headers["Authorization"] = "Bearer " + key
    request = Request(
        os.environ["FREEFALL_LLM_URL"].rstrip("/") + "/chat/completions", json.dumps(payload).encode(), headers
    )
    start, _, end, answer = measure(request)
    match = re.fullmatch(r"click (\d+) (\d+)", answer.strip())
    point = tuple(map(int, match.groups())) if match else None
    if point and (point[0] >= w or point[1] >= h):
        point = None
    return point, (end - start) * 1000


def main():
    coarse, refined = [], []
    for i in range(50):
        x, y = 220 + (i * 937) % 4680, 220 + (i * 331) % 1720
        p, ms = locate(x, y, 1706, 720, 3)
        first = (p[0] * 3, p[1] * 3) if p else (-1, -1)
        final, extra = first, 0
        if p:
            left, top = max(0, first[0] - 192), max(0, first[1] - 192)
            q, extra = locate(x - left, y - top, min(5120, first[0] + 192) - left, min(2160, first[1] + 192) - top, 1)
            if q:
                final = left + q[0], top + q[1]
        for results, (a, b), elapsed in [(coarse, first, ms), (refined, final, ms + extra)]:
            results.append((abs(x - a) <= 10 and abs(y - b) <= 10, elapsed))
    for name, results in [("whole", coarse), ("refined", refined)]:
        print(name, sum(ok for ok, _ in results), "/50, request p95 ms", round(sorted(t for _, t in results)[47], 2))


if __name__ == "__main__":
    main()
