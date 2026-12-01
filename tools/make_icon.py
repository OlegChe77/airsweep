"""Draws web/icon.ico (the shortcut icon) without third-party libraries: a dark square, two Wi-Fi arcs, a green dot.
Run: python\\python.exe tools\\make_icon.py"""
import math
import struct
from pathlib import Path

BG, FG, DOT = (0x18, 0x23, 0x2c), (255, 255, 255), (0x3c, 0xc2, 0x8f)


def pixel(x, y):
    """Цвет точки в координатах 0..32 (как у icon.svg) или None — прозрачно."""
    r = 7
    if (x < r and y < r and math.hypot(x - r, y - r) > r) or (x > 32 - r and y < r and math.hypot(x - 32 + r, y - r) > r) \
            or (x < r and y > 32 - r and math.hypot(x - r, y - 32 + r) > r) or (x > 32 - r and y > 32 - r and math.hypot(x - 32 + r, y - 32 + r) > r):
        return None
    if math.hypot(x - 16, y - 23) <= 2.8:
        return DOT
    d = math.hypot(x - 16, y - 23)
    ang = math.degrees(math.atan2(23 - y, x - 16))
    for radius in (14.8, 8.9):
        if abs(d - radius) <= 1.3 and 42 <= ang <= 138:
            return FG
    return BG


def render(size):
    rows = []
    ss = 4
    for py in range(size - 1, -1, -1):  # BMP хранится снизу вверх
        row = b''
        for px in range(size):
            acc = [0, 0, 0, 0]
            for sy in range(ss):
                for sx in range(ss):
                    c = pixel((px + (sx + .5) / ss) * 32 / size, (py + (sy + .5) / ss) * 32 / size)
                    if c:
                        acc[0] += c[2]; acc[1] += c[1]; acc[2] += c[0]; acc[3] += 255
            n = ss * ss
            a = acc[3] // n
            row += bytes([acc[0] // max(1, acc[3] // 255), acc[1] // max(1, acc[3] // 255), acc[2] // max(1, acc[3] // 255), a]) if a else b'\0\0\0\0'
        rows.append(row)
    pixels = b''.join(rows)
    mask = b'\0' * (((size + 31) // 32) * 4 * size)
    header = struct.pack('<IiiHHIIiiII', 40, size, size * 2, 1, 32, 0, len(pixels) + len(mask), 0, 0, 0, 0)
    return header + pixels + mask


def main():
    sizes = [16, 24, 32, 48, 64, 256]
    images = [render(s) for s in sizes]
    out = struct.pack('<HHH', 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    for s, img in zip(sizes, images):
        out += struct.pack('<BBBBHHII', s % 256, s % 256, 0, 0, 1, 32, len(img), offset)
        offset += len(img)
    path = Path(__file__).resolve().parent.parent / 'web' / 'icon.ico'
    path.write_bytes(out + b''.join(images))
    print(path)


if __name__ == '__main__':
    main()
