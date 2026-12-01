"""Preserve measured focal detail without inventing source-boundary edges."""
from __future__ import annotations

import cv2
import numpy as np

from .task_control import checkpoint


def preserve_source_detail(images, winner, confidence, output, counts,
                           valid_masks=None, photometry=None):
    """Correct coarse-pyramid colour leakage in well-supported focus regions.

    A score margin of 1/2 means the winning response is at least twice the
    runner-up. Its original pixels replace the pyramid only away from a
    transition that neither participating source supports. Such seams retain
    the existing multiscale blend, with a four-pixel transition into native
    detail. Unmatched display-code exposure differences also retain the blend.

    Source reads, gradients and float corrections are bounded to 128-row
    stripes. The two retained additional buffers are one RGB byte mosaic and
    two byte masks; neither grows with the number of frames.
    """
    report = {'method': 'high-margin-native-source-with-measured-seam-guard-v1',
              'native_source_pixels': 0, 'unsupported_seam_pairs': 0,
              'policy': 'focus margin 128..192/255; source gain matched or within 2%; '
                        'transition residual <=4DN in either participating source; '
                        'unsupported seam blend radius 4px'}
    if np.count_nonzero(counts) < 2 or not np.any(confidence > 128):
        return output, report
    h, w = winner.shape
    eligible = np.ones(len(images), bool)
    if photometry is not None:
        eligible = np.array([record['applied'] or
                             abs(np.log(record['estimated_source_to_reference_gain'])) <= .02
                             for record in photometry['frames']])
    interest = ((confidence > 128) & eligible[winner]).astype(np.uint8)
    if not interest.any():
        return output, report
    # A seam can affect a corrected pixel only within 4px; include both ends
    # of each adjacent pair with a 5px halo before discarding all other pairs.
    interest = cv2.dilate(interest, np.ones((11, 11), np.uint8))
    mosaic = np.empty_like(output)
    for y in range(0, h, 128):
        checkpoint('保留高置信焦点来源细节')
        end = min(h, y+128)
        for index, image in enumerate(images):
            selected = (winner[y:end] == index) & (interest[y:end] > 0)
            if selected.any():
                np.copyto(mosaic[y:end], image[y:end], where=selected[..., None])
    bad = np.zeros((h, w), np.uint8)
    seams = 0
    for y in range(0, h, 128):
        checkpoint('核对焦点边界的真实来源')
        end = min(h, y+128)
        for axis in (0, 1):
            if axis == 0:
                if y >= h-1:
                    continue
                limit = min(end, h-1)
                a, b = winner[y:limit], winner[y+1:limit+1]
                ia, ib = interest[y:limit], interest[y+1:limit+1]
                dy, dx = 1, 0
            else:
                a, b = winner[y:end, :-1], winner[y:end, 1:]
                ia, ib = interest[y:end, :-1], interest[y:end, 1:]
                dy, dx = 0, 1
            yy, xx = np.nonzero((a != b) & (ia > 0) & (ib > 0))
            if not len(yy):
                continue
            yy += y
            yb, xb = yy+dy, xx+dx
            left, right = winner[yy, xx], winner[yb, xb]
            delta = mosaic[yb, xb].astype(np.int16)-mosaic[yy, xx].astype(np.int16)
            residual = np.full(len(yy), 1024, np.int16)
            for index, image in enumerate(images):
                selected = (left == index) | (right == index)
                mask = None if valid_masks is None else valid_masks[index]
                if mask is not None:
                    selected &= (mask[yy, xx] > 0) & (mask[yb, xb] > 0)
                if not selected.any():
                    continue
                measured = (image[yb[selected], xb[selected]].astype(np.int16)-
                            image[yy[selected], xx[selected]].astype(np.int16))
                difference = np.max(np.abs(delta[selected]-measured), axis=1)
                residual[selected] = np.minimum(residual[selected], difference)
            unsupported = residual > 4
            seams += int(unsupported.sum())
            bad[yy[unsupported], xx[unsupported]] = 1
            bad[yb[unsupported], xb[unsupported]] = 1
    retained = 0
    for y in range(0, h, 128):
        checkpoint('重建来源一致的焦点细节')
        end = min(h, y+128)
        lo, hi = max(0, y-5), min(h, end+5)
        distance = cv2.distanceTransform(1-bad[lo:hi], cv2.DIST_L2, 3)[y-lo:end-lo]
        alpha = np.clip((confidence[y:end].astype(np.float32)-128)/64, 0, 1)
        alpha *= np.minimum(distance/4, 1)
        alpha *= eligible[winner[y:end]]
        retained += int(np.count_nonzero(alpha >= 1))
        corrected = output[y:end].astype(np.float32)
        # Unread mosaic cells have alpha zero. Assign only measured positive
        # cells rather than letting arbitrary scratch bytes enter arithmetic.
        selected = alpha > 0
        difference = mosaic[y:end][selected].astype(np.float32)-corrected[selected]
        corrected[selected] += difference*alpha[selected, None]
        output[y:end] = np.uint8(np.clip(corrected+.5, 0, 255))
    report.update(native_source_pixels=retained, unsupported_seam_pairs=seams)
    return output, report
