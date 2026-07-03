from __future__ import annotations

import struct
from pathlib import Path


SIZE = 256
OUT = Path(__file__).with_name("recorder.ico")


def clamp(value: int) -> int:
    return max(0, min(255, value))


def rounded_rect(x: int, y: int, left: int, top: int, right: int, bottom: int, radius: int) -> bool:
    if left + radius <= x <= right - radius and top <= y <= bottom:
        return True
    if left <= x <= right and top + radius <= y <= bottom - radius:
        return True
    corners = [
        (left + radius, top + radius),
        (right - radius, top + radius),
        (left + radius, bottom - radius),
        (right - radius, bottom - radius),
    ]
    return any((x - cx) * (x - cx) + (y - cy) * (y - cy) <= radius * radius for cx, cy in corners)


def circle(x: int, y: int, cx: int, cy: int, radius: int) -> bool:
    return (x - cx) * (x - cx) + (y - cy) * (y - cy) <= radius * radius


def pixel(x: int, y: int) -> tuple[int, int, int, int]:
    # Background.
    r = 18 + int(30 * x / SIZE)
    g = 25 + int(38 * y / SIZE)
    b = 42 + int(38 * (x + y) / (SIZE * 2))
    a = 255

    # Main monitor.
    if rounded_rect(x, y, 38, 60, 218, 176, 20):
        r, g, b = 238, 244, 252
    if rounded_rect(x, y, 52, 74, 204, 154, 10):
        r = 36 + int(20 * y / SIZE)
        g = 50 + int(42 * x / SIZE)
        b = 73 + int(34 * y / SIZE)

    # Camera frame in the monitor.
    if rounded_rect(x, y, 84, 92, 149, 136, 10):
        r, g, b = 80, 157, 236
    if 150 <= x <= 178 and 104 <= y <= 126 and abs((y - 115) * 2) <= 22 - (x - 150):
        r, g, b = 80, 157, 236
    if circle(x, y, 110, 114, 12):
        r, g, b = 245, 250, 255
    if circle(x, y, 110, 114, 6):
        r, g, b = 25, 42, 67

    # Record indicator.
    if circle(x, y, 184, 91, 18):
        r, g, b = 236, 63, 77
    if circle(x, y, 184, 91, 8):
        r, g, b = 255, 228, 232

    # Stand.
    if 116 <= x <= 140 and 176 <= y <= 199:
        r, g, b = 218, 228, 240
    if rounded_rect(x, y, 86, 198, 170, 216, 9):
        r, g, b = 218, 228, 240

    # Mic.
    if rounded_rect(x, y, 68, 143, 93, 197, 12):
        r, g, b = 46, 196, 154
    if 78 <= x <= 83 and 197 <= y <= 215:
        r, g, b = 46, 196, 154
    if rounded_rect(x, y, 61, 211, 100, 221, 5):
        r, g, b = 46, 196, 154

    return clamp(r), clamp(g), clamp(b), a


def main() -> None:
    pixels = bytearray()
    for y in range(SIZE - 1, -1, -1):
        for x in range(SIZE):
            r, g, b, a = pixel(x, y)
            pixels.extend((b, g, r, a))

    mask_stride = ((SIZE + 31) // 32) * 4
    mask = bytes(mask_stride * SIZE)

    dib_header = struct.pack(
        "<IIIHHIIIIII",
        40,
        SIZE,
        SIZE * 2,
        1,
        32,
        0,
        len(pixels),
        0,
        0,
        0,
        0,
    )
    image = dib_header + pixels + mask

    icon_dir = struct.pack("<HHH", 0, 1, 1)
    icon_entry = struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, len(image), 6 + 16)
    OUT.write_bytes(icon_dir + icon_entry + image)
    print(OUT)


if __name__ == "__main__":
    main()
