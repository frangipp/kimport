"""Generate the plugin's PNG icons (no dependency): an arrow going into a tray."""

import struct
import zlib
from pathlib import Path


def png(path: Path, size: int, fg, bg=(0, 0, 0, 0)):
    s = size / 24.0
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            X, Y = x / s, y / s
            on = False
            if 10.5 <= X < 13.5 and 2 <= Y < 12:            # arrow shaft
                on = True
            if 12 <= Y < 17 and abs(X - 12) <= (17 - Y):    # arrow head
                on = True
            if 18 <= Y < 21 and 3 <= X < 21:                # tray bottom
                on = True
            if 13 <= Y < 21 and (3 <= X < 5.5 or 18.5 <= X < 21):  # tray sides
                on = True
            row += bytes(fg if on else bg)
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", raw) + chunk(b"IEND", b""))
    path.write_bytes(data)


if __name__ == "__main__":
    out = Path(__file__).resolve().parents[1] / "plugin" / "icons"
    out.mkdir(parents=True, exist_ok=True)
    for n in (24, 48):
        png(out / f"kimport-{n}.png", n, (30, 90, 160, 255))
        png(out / f"kimport-dark-{n}.png", n, (140, 190, 240, 255))
    print("icons written to", out)
