# Project: STASI
# Date: 2026-12-29
# Author: Vadim K.Riez

"""Pixel art for the notification area and child popup, in Windows DIB format."""
from functools import lru_cache
from math import hypot
import struct


def _header(width, height, length):
    return struct.pack("<IiiHHIIiiII", 40, width, height, 1, 32, 0, length, 0, 0, 0, 0)


def _bgr(color):
    return bytes.fromhex(color[1:])[::-1]


def _blend(back, front, coverage):
    return bytes(round(a + (b - a) * coverage) for a, b in zip(back, front))


# The popup always has a white header. The tray follows the Windows system theme.
DARK_INK = "#1c2326"
LIGHT_INK = "#ffffff"


def _segment(x, y, ax, ay, bx, by):
    """Distance to a round-ended line in the 16-unit icon grid."""
    dx, dy = bx - ax, by - ay
    t = ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)
    t = min(1, max(0, t))
    return hypot(x - ax - t * dx, y - ay - t * dy)


def _outline(x, y):
    # Monitor with three rounded corners and a gap for the clock at lower right.
    r = .59
    if x <= 5.5 or y <= 5:
        corner = hypot(max(2.3 - x, 0, x - 12.7), max(3.3 - y, 0, y - 9.7))
        if abs(corner - 1.3) <= r:
            return True
    if y >= 10 and x < 7:
        if (_segment(x, y, 3, 13.6, 6, 13.6) <= r or
                _segment(x, y, 5.5, 11, 4.9, 13.5) <= r):
            return True
    if y <= 6 and hypot(x - 14, y - 5) <= r:
        return True
    if x >= 6 and y >= 6:
        return (abs(hypot(x - 11, y - 10.7) - 4) <= r or
                _segment(x, y, 11, 8.6, 11, 10.7) <= r or
                _segment(x, y, 11, 10.7, 12.5, 11.6) <= r)
    return False


@lru_cache(maxsize=12)
def _icon_layers(size):
    """Sample once per display size. Color and theme changes reuse the two masks."""
    stride = ((size + 31) // 32) * 4
    mask = bytearray(size * stride)
    layers = []
    step = 16 / size
    samples = [[(p + (i + .5) / 4) * step for i in range(4)] for p in range(size)]
    for row, ys in enumerate(reversed(samples)):  # Windows icon DIBs are bottom-up.
        for column, xs in enumerate(samples):
            ink = dot = 0
            for y in ys:
                for x in xs:
                    if (x - 4.5)**2 + (y - 6.25)**2 <= 1.9**2:
                        dot += 1
                    elif _outline(x, y):
                        ink += 1
            total = ink + dot
            if not total:
                mask[row * stride + column // 8] |= 0x80 >> (column % 8)
            layers.append((ink, dot, round(255 * total / 16)))
    return layers, mask


def monitor_resource(color, size, outline=DARK_INK):
    """Build the monitor, clock and status dot as a native 32-bit icon resource."""
    ink, dot = _bgr(outline), _bgr(color)
    layers, mask = _icon_layers(size)
    data = bytearray(_header(size, size * 2, size * size * 4))
    for a, b, alpha in layers:
        if a and b:
            data.extend(_blend(ink, dot, b / (a + b)))
        else:
            data.extend(dot if b else ink if a else bytes(3))
        data.append(alpha)
    return data + mask


@lru_cache(maxsize=24)
def rounded_dib(width, height, radius, color, background, progress=None):
    """Top-down opaque BGRX. Blend only the corners and reuse the flat scan lines."""
    front, back = _bgr(color), _bgr(background)
    radius = min(radius, width // 2, height // 2)
    row = (front + b"\0") * width
    if progress:
        length, fill = progress
        front = _bgr(fill)
        # Keep the progress fill inside the track, including at either end.
        row = (front + b"\0") * length + row[4 * length:]
    rows = [row] * height
    for y in range(radius):
        line = bytearray(row)
        for x in range(radius):
            distance = hypot(radius - x - .5, radius - y - .5)
            coverage = max(0, min(1, radius + .5 - distance))
            if coverage == 1:
                break
            for i in (x, width - 1 - x):
                start = 4 * i
                line[start:start + 3] = _blend(back, row[start:start + 3], coverage)
        rows[y] = rows[-y - 1] = bytes(line)
    return _header(width, -height, width * height * 4), b"".join(rows)
