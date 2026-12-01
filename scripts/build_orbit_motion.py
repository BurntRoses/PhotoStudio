"""Build the small motion field used to interpolate the Intro's 360° photos."""

import gzip
from pathlib import Path

import cv2
import numpy as np


def main():
    assets = Path(__file__).resolve().parents[1] / 'apps/studio-web/intro/assets/intro-refined'
    frames = [
        cv2.resize(cv2.imread(str(assets / f'orbit-{index:02}.webp'), cv2.IMREAD_GRAYSCALE),
                   (360, 418), interpolation=cv2.INTER_AREA)
        for index in range(36)
    ]
    estimator = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    blocks = []
    for first, second in zip(frames, frames[1:] + frames[:1]):
        motion = np.concatenate((estimator.calc(first, second, None),
                                 estimator.calc(second, first, None)), axis=2)
        grid = cv2.resize(motion, (48, 56), interpolation=cv2.INTER_AREA)
        grid *= np.asarray([1024 / first.shape[1], 1024 / first.shape[0]] * 2)
        blocks.append(np.clip(np.rint(grid) + 128, 0, 255).astype(np.uint8).tobytes())
    (assets / 'orbit-motion.gz').write_bytes(gzip.compress(b''.join(blocks), mtime=0))


if __name__ == '__main__':
    main()
