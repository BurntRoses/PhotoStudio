"""Bound texture bias using registered, native-pixel temporal differences.

The variance of a difference bounds either independent frame's noise variance;
we do not divide by two or assume equal noise. Defocus/motion can increase the
estimate. Shared noise and resampling correlation remain unidentifiable here.
"""
import numpy as np

from .task_control import checkpoint


def _samples(image, mask, ys, xs):
    residual = np.zeros((len(ys), len(xs), 3), dtype=np.float32)
    observed = np.ones(residual.shape[:2], bool)
    for dy, wy in [(-1, 1), (0, -2), (1, 1)]:
        for dx, wx in [(-1, 1), (0, -2), (1, 1)]:
            region = (ys[:, None]+dy, xs[None, :]+dx)
            residual += (wy*wx)*image[region].astype(np.float32)
            if mask is not None:
                observed &= mask[region] == 255
    return residual, observed


def _periodic_noise(images, masks, estimates):
    """Separate repeating detail from white noise using disjoint stencils.

    Three/four-pixel shifts share no 3x3 filter inputs. A signed repetition
    cancels coherent signal; independent equal-variance pixel noise has gain
    6*sqrt(2). Correlated/fixed-pattern noise can still look like real texture.
    """
    h, w = images[0].shape[:2]
    records = []
    if min(h, w) < 24:
        return records
    # Native neighbours, no resizing. The extra margin accommodates all four
    # shifted stencils; <=16384 positions bound both memory and CPU work.
    ys = np.linspace(2, h-7, min(h-8, 128), dtype=int)
    xs = np.linspace(2, w-7, min(w-8, 128), dtype=int)
    for index, image in enumerate(images):
        active = estimates[index] > (2/255.)**2
        if not active.any():
            continue
        checkpoint(f'检查重复焦点纹理 {index+1}/{len(images)}')
        anchor, observed = _samples(image, masks[index], ys, xs)
        for dy, dx in [(0, 3), (0, 4), (3, 0), (4, 0)]:
            if not active.any():
                break
            checkpoint('核对原像素重复结构与噪声')
            shifted, valid = _samples(image, masks[index], ys+dy, xs+dx)
            valid &= observed
            count = int(np.count_nonzero(valid))
            if count < 1024:
                continue
            a, b = anchor[valid].astype(np.float64), shifted[valid].astype(np.float64)
            energy = np.sqrt(np.sum(a*a, axis=0)*np.sum(b*b, axis=0))
            # Do not remove a sample mean: a regular native sampling grid may
            # hit one phase of genuine periodic detail, giving constant signs.
            correlation = np.sum(a*b, axis=0)/np.maximum(energy, 1e-12)
            channels = active & (np.abs(correlation) > .95)
            if not channels.any():
                continue
            difference = a-b*np.sign(correlation)
            difference -= np.median(difference, axis=0)
            absolute = np.abs(difference)
            mad = np.median(absolute, axis=0)
            tail = np.quantile(absolute, .9, axis=0)
            # A single global white-noise floor cannot represent a few very
            # noisy rows/regions. Gaussian |residual| has p90/MAD ~= 2.44;
            # reject a strong heavy tail rather than cap to the quiet majority.
            stationary = tail <= 3*np.maximum(mad, 1.)
            sigma = mad/(6*np.sqrt(2)*.67448975*255.)
            variance = sigma*sigma
            # A temporal bound already near twice the independent pixel-noise
            # variance needs no correction. Require a larger, threefold bias.
            use = channels & stationary & (3*variance < estimates[index])
            estimates[index][use] = variance[use]
            records.append({'frame': index, 'shift_yx': [dy, dx], 'samples': count,
                            'signed_correlation_bgr': correlation.tolist(),
                            'sigma_bgr_8bit': (sigma*255).tolist(),
                            'residual_p90_to_mad_bgr': (tail/np.maximum(mad, 1.)).tolist(),
                            'capped_channels_bgr': np.flatnonzero(use).tolist()})
            active[channels] = False
    return records


def refine_noise(images, masks, spatial, reference):
    """Cap only substantial spatial overestimates; <=65536 sampled locations.

    A twofold variance margin avoids changing the existing spatial estimate
    for small sampling/quantization fluctuations. Each channel needs at least
    256 common valid stencil locations. All frame comparisons use the chosen
    geometry reference and preserve both its real support and source pixels.
    """
    h, w = images[0].shape[:2]
    result = [variance.copy() for variance in spatial]
    pairs = []
    floor = (2/255.)**2
    candidates = [i for i in range(len(images)) if i != reference
                  and np.any(np.maximum(spatial[i], spatial[reference]) > floor)]
    if min(h, w) >= 5 and candidates:
        ys = np.linspace(2, h-3, min(h-4, 256), dtype=int)
        xs = np.linspace(2, w-3, min(w-4, 256), dtype=int)
        anchor, anchor_valid = _samples(images[reference], masks[reference], ys, xs)
        for index in candidates:
            checkpoint(f'区分共同焦点纹理与噪声 {index+1}/{len(images)}')
            residual, valid = _samples(images[index], masks[index], ys, xs)
            valid &= anchor_valid
            count = int(np.count_nonzero(valid))
            record = {'frame': index, 'samples': count, 'capped_channels_bgr': []}
            if count >= 256:
                difference = residual[valid]-anchor[valid]
                difference -= np.median(difference, axis=0)
                sigma = np.median(np.abs(difference), axis=0)/(6*.67448975*255.)
                variance = sigma*sigma
                record['difference_sigma_bgr_8bit'] = (sigma*255).tolist()
                for frame, other in ((reference, index), (index, reference)):
                    # A common texture bias may be removed from both frames,
                    # but retain any positive spatial-variance excess. Giving
                    # clean/noisy sharp frames the same floor would reward the
                    # noisy one's extra derivative energy across shared detail.
                    bound = variance+np.maximum(0, spatial[frame]-spatial[other])
                    use = (spatial[frame] > floor) & (2*bound < spatial[frame])
                    result[frame][use] = np.minimum(result[frame][use], bound[use])
                    record['capped_channels_bgr'].append(
                        {'frame': frame, 'channels': np.flatnonzero(use).tolist()})
            pairs.append(record)
    periodic = _periodic_noise(images, masks, result)
    changed = [i for i in range(len(images)) if np.any(result[i] < spatial[i])]
    return result, {
        'reference_index': int(reference),
        'spatial_sigma_bgr_8bit': [(np.sqrt(value)*255).tolist() for value in spatial],
        'capped_frames': changed, 'pairs': pairs,
        'periodic': periodic,
        'method': 'native paired mixed-derivative MAD; full difference variance, no equal-noise division',
        'policy': '>=256 common observed 3x3 samples; bound=paired variance+positive spatial variance excess; spatial sigma>2DN and spatial variance>2x bound; cap per BGR channel',
        'periodic_policy': '>=1024 native disjoint-stencil pairs; abs(signed correlation)>.95, residual p90<=3x max(MAD,1DN filter unit), existing variance>3x repetition-cancelled white-noise estimate; <=128x128 sample locations',
        'limits': 'empirical display-code noise estimates; shared/fixed-pattern noise, nonstationary noise, misregistration, clipping and interpolation can bias them; not sensor calibration',
    }
