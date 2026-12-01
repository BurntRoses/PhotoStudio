"""Pack the 1080p Wikimedia Joy-Con turntable footage into frame sheets."""

import argparse
import subprocess
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe
from PIL import Image


WIDTH, HEIGHT = 540, 360
COLS, ROWS, SHEETS = 4, 4, 10
FRAMES = COLS * ROWS * SHEETS
REVOLUTION_SECONDS = 36


def build(source, output):
    pixels = subprocess.check_output([
        get_ffmpeg_exe(), '-loglevel', 'error', '-threads', '3', '-i', str(source),
        '-vf', f'fps={FRAMES}/{REVOLUTION_SECONDS},scale={WIDTH}:{HEIGHT}:flags=lanczos',
        '-frames:v', str(FRAMES), '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-an', '-',
    ])
    image_size = WIDTH * HEIGHT * 3
    if len(pixels) != image_size * FRAMES:
        raise ValueError('Expected the complete turntable rotation')
    output.mkdir(parents=True, exist_ok=True)
    for sheet in range(SHEETS):
        atlas = Image.new('RGB', (WIDTH * COLS, HEIGHT * ROWS))
        for cell in range(COLS * ROWS):
            offset = (sheet * COLS * ROWS + cell) * image_size
            image = Image.frombytes('RGB', (WIDTH, HEIGHT), pixels[offset:offset + image_size])
            atlas.paste(image, (cell % COLS * WIDTH, cell // COLS * HEIGHT))
            if offset == 0:
                image.save(output / 'turntable-poster.webp', quality=86)
        atlas.save(output / f'turntable-{sheet}.webp', quality=82, method=6)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    options = parser.parse_args()
    build(options.source, options.output)
