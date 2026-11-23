"""Mostra no notebook como o rosto do Bip fica no OLED da placa: compila preview.cpp (o mesmo desenho que vai
para a placa), roda e junta as cenas numa imagem. Uso:  python preview.py [saida.png]"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
W, H, ZOOM, COLS, PAD, LABEL = 128, 64, 3, 3, 10, 16


def frames() -> list[tuple[str, list[str]]]:
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "preview"
        subprocess.run(["c++", "-std=c++17", "-O1", "-Wall", "-o", str(exe), str(HERE / "preview.cpp")], check=True)
        out = subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout.splitlines()
    return [(out[i], out[i + 1:i + 1 + H]) for i in range(0, len(out), H + 1)]


def main() -> None:
    scenes = frames()
    rows = -(-len(scenes) // COLS)
    cw, ch = W * ZOOM + PAD, H * ZOOM + LABEL + PAD
    sheet = Image.new("RGB", (COLS * cw + PAD, rows * ch + PAD), (24, 26, 32))
    draw = ImageDraw.Draw(sheet)
    for n, (name, lines) in enumerate(scenes):
        x0, y0 = PAD + (n % COLS) * cw, PAD + (n // COLS) * ch
        draw.text((x0, y0), name, fill=(200, 205, 215))
        draw.rectangle([x0, y0 + LABEL, x0 + W * ZOOM - 1, y0 + LABEL + H * ZOOM - 1], fill=(0, 0, 0))
        for y, line in enumerate(lines):
            for x, c in enumerate(line):
                if c == "#":
                    draw.rectangle([x0 + x * ZOOM, y0 + LABEL + y * ZOOM, x0 + x * ZOOM + ZOOM - 1, y0 + LABEL + y * ZOOM + ZOOM - 1],
                                   fill=(235, 245, 255))
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "rosto.png"
    sheet.save(target)
    print(target)


if __name__ == "__main__":
    main()
