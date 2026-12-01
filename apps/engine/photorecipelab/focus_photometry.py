"""Bounded empirical brightness matching for already registered focus frames.

This fits one display-code gain, not exposure in stops or a camera response.
Native patch means reduce defocus sensitivity; inconsistent fits are rejected.
"""
import cv2
import numpy as np

from .task_control import checkpoint


class _MappedFrame:
    """Apply an exact uint8 lookup only to the plane/stripe being consumed."""
    def __init__(self, image, lookup):
        self.image, self.lookup, self.shape = image, lookup, image.shape

    def __getitem__(self, key):
        source = self.image[key]
        if source.ndim in (2, 3) and source.size:
            # Native LUT preserves the exact integer mapping, including strided
            # input. Restore singleton channels that OpenCV otherwise squeezes.
            return cv2.LUT(source, self.lookup).reshape(source.shape)
        return self.lookup[source]


def _patch_statistics(image, regions):
    # At most 64 x 32 x 32 x 3 bytes, independent of the original resolution.
    patches = np.stack([image[region] for region in regions])
    means = patches.mean(axis=(1, 2))
    valid = np.mean((patches == 0) | (patches == 255), axis=(1, 2, 3)) <= .01
    valid &= np.all((means >= 16) & (means <= 240), axis=1)
    return means, valid


def match_brightness(images, masks, reference):
    h, w = images[0].shape[:2]
    ys = np.linspace(0, max(0, h-32), min(8, h//32), dtype=int)
    xs = np.linspace(0, max(0, w-32), min(8, w//32), dtype=int)
    regions = [np.s_[y:y+32, x:x+32] for y in ys for x in xs]
    target, target_valid = _patch_statistics(images[reference], regions) if regions else (None, None)
    records = []
    mapped = []
    for index, image in enumerate(images):
        checkpoint(f'检查焦点序列亮度一致性 {index+1}/{len(images)}')
        ratios, colour_errors = [], []
        if index != reference and regions:
            valid = target_valid.copy()
            if masks[index] is not None:
                valid &= [np.all(masks[index][region] == 255) for region in regions]
            # Missing cells are never sampled, even for rejection statistics.
            selected = [region for region, use in zip(regions, valid) if use]
            if selected:
                source, source_valid = _patch_statistics(image, selected)
                a, b = source[source_valid], target[valid][source_valid]
                ratios = a.mean(axis=1)/b.mean(axis=1)
                colour_errors = np.max(np.abs(a/b/ratios[:, None]-1), axis=1)
        gain = float(np.median(ratios)) if len(ratios) else 1.
        deviations = np.abs(np.asarray(ratios)/gain-1)
        scatter = float(np.median(deviations)) if len(ratios) else None
        tail = float(np.quantile(deviations, .9)) if len(ratios) else None
        colour = float(np.median(colour_errors)) if len(ratios) else None
        apply = (len(ratios) >= 8 and .8 <= gain <= 1.25 and abs(np.log(gain)) > .02
                 and scatter <= .01 and tail <= .03 and colour <= .01)
        lookup = np.uint8(np.clip(np.arange(256, dtype=np.float64)/gain+.5, 0, 255)) if apply else None
        records.append({'estimated_source_to_reference_gain': gain,
            'usable_patches': len(ratios), 'relative_patch_mad': scatter,
            'relative_patch_p90': tail, 'median_channel_disagreement': colour,
            'applied': bool(apply), 'lookup_table': lookup.tolist() if apply else None})
        mapped.append(_MappedFrame(image, lookup) if apply else image)
    return mapped, {'reference_index': int(reference), 'frames': records,
        'applied_frames': [i for i, record in enumerate(records) if record['applied']],
        'method': 'median common-RGB gain of at most 8x8 native 32px paired patch means',
        'policy': '>=8 usable patches; gain .8-1.25; abs(log gain)>.02; relative patch MAD<=.01, p90<=.03 and median RGB disagreement<=.01; clipped/dark cells excluded',
        'mapping': 'one shared monotone uint8 table, round-half-up(input/gain); applied lazily before all focus analysis and pyramids',
        'limits': 'empirical 8-bit display-code match, not radiometric calibration; cannot separate all scene/geometry changes from illumination or recover clipped detail'}
