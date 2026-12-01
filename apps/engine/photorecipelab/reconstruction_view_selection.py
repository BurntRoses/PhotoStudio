"""Pick a bounded set of usable stereo views from the recovered camera geometry."""
from __future__ import annotations

import numpy as np

from .task_control import checkpoint


def _packed_tracks(tracks, count):
    """Use cheap bit intersections for dense overlap without a huge sparse mask."""
    if (count + 7) // 8 * len(tracks) > 16 * 1024 ** 2 or sum(map(len, tracks)) * 16 < count * len(tracks):
        return None
    mask = np.zeros(count, dtype=np.uint8)
    packed = []
    for track in tracks:
        mask.fill(0)
        mask[list(track)] = 1
        packed.append(int.from_bytes(np.packbits(mask, bitorder='little').tobytes(), 'little'))
    return packed


def _stereo_candidates(model, identifiers, centers):
    """Keep each reference's strongest partner, computing symmetric evidence once."""
    rank = {identifier: index for index, identifier in enumerate(identifiers)}
    tracks = [set() for _ in identifiers]
    positions = []
    for point in model['points'].values():
        if point['error'] > 2.:
            continue
        cameras = {rank[image] for image, _ in point['track']}
        if len(cameras) < 3:
            continue
        for camera in cameras:
            tracks[camera].add(len(positions))
        positions.append(point['xyz'])
    xyz = np.asarray(positions, dtype=np.float64)
    if len(xyz) < 24:
        return [], len(xyz)
    # Canonical sample order depends on geometry rather than COLMAP's point IDs.
    order = np.lexsort(xyz.T[::-1])
    ranks = np.empty_like(order); ranks[order] = np.arange(len(order))
    ranks = ranks.tolist()
    xyz = xyz[order]
    for index, track in enumerate(tracks):
        tracks[index] = {ranks[item] for item in track}
    track_sizes = [len(track) for track in tracks]
    packed = _packed_tracks(tracks, len(xyz))
    if packed is not None:
        tracks = ()
    best = [None] * len(track_sizes)
    for first, first_size in enumerate(track_sizes):
        checkpoint()
        if first_size < 24:
            continue
        for second in range(first + 1, len(track_sizes)):
            second_size = track_sizes[second]
            if second_size < 24:
                continue
            if packed is None:
                shared = tracks[first] & tracks[second]
                count = len(shared)
            else:
                membership = packed[first] & packed[second]
                count = membership.bit_count()
            if count < 24:
                continue
            overlap = count / min(first_size, second_size)
            # Parallax can only reduce the overlap score. Skip a pair that
            # cannot replace either of its already measured partners.
            if all(best[i] is not None and best[i][0][0] > overlap for i in (first, second)):
                continue
            if packed is None:
                shared_indices = np.asarray(sorted(shared), dtype=np.intp)
            else:
                bits = membership.to_bytes((membership.bit_length() + 7) // 8, 'little')
                shared_indices = np.flatnonzero(np.unpackbits(np.frombuffer(bits, dtype=np.uint8), bitorder='little'))
            subset = shared_indices if count <= 256 else shared_indices[np.linspace(0, count - 1, 256, dtype=int)]
            samples = xyz[subset]
            ray1, ray2 = samples - centers[first], samples - centers[second]
            norms = np.linalg.norm(ray1, axis=1) * np.linalg.norm(ray2, axis=1)
            valid = norms > 1e-12
            if not valid.any():
                continue
            cosine = np.sum(ray1[valid] * ray2[valid], axis=1) / norms[valid]
            angle = float(np.median(np.degrees(np.arccos(np.clip(cosine, -1., 1.)))))
            if not 2. <= angle <= 25.:
                continue
            parallax = 1. / (1. + abs(angle - 8.) / 8.)
            for reference, partner in [(first, second), (second, first)]:
                # Ranks are stable image names, never registration-order IDs.
                key = overlap * parallax, count, -partner
                if best[reference] is None or key > best[reference][0]:
                    best[reference] = (key, reference, partner, shared_indices, angle, samples, parallax)
    return [item for item in best if item is not None], len(xyz)


def select_pairs(model, limit=12):
    """Spread dense depth maps across observed tracks and separated camera positions.

    A new track improves coverage; a repeated track still has value for an
    independent depth check, but progressively less. Spatial separation keeps
    nearby frames from spending the budget on the same side of the subject.
    """
    images = model['images']
    if limit <= 0 or len(images) < 3:
        return []
    identifiers = sorted(images, key=lambda identifier: (images[identifier]['name'], identifier))
    centers = np.asarray([images[i]['center'] for i in identifiers], dtype=np.float64)
    candidates, track_count = _stereo_candidates(model, identifiers, centers)
    if not candidates:
        return []
    distances = np.linalg.norm(centers[:, None] - centers[None, :], axis=2)
    separation = np.median(distances[distances > 0]) / 3.
    nearest = np.full(len(identifiers), np.inf)
    seen = np.zeros(track_count, dtype=np.int32)
    pairs = []
    while candidates and len(pairs) < limit:
        weights = 1. / np.square(1. + seen)

        def gain(candidate):
            _, reference, _, shared, _, _, parallax = candidate
            spread = min(1., nearest[reference] / separation)
            return weights[shared].sum() * (.5 + .5 * spread) * (.5 + .5 * parallax), -reference

        winner = max(range(len(candidates)), key=lambda index: gain(candidates[index]))
        _, reference, partner, shared, angle, samples, _ = candidates.pop(winner)
        seen[shared] += 1
        np.minimum(nearest, distances[reference], out=nearest)
        pairs.append({'reference': identifiers[reference], 'partner': identifiers[partner],
                      'shared_sparse_points': len(shared), 'median_ray_angle_deg': angle, 'sparse_xyz': samples})
    return pairs
