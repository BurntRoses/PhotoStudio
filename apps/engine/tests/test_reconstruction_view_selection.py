import numpy as np

from photorecipelab.reconstruction_view_selection import select_pairs


def _two_subjects():
    images, points = {}, {}
    # A denser set of overlapping views at one end of the shot list should
    # leave one of two available depth maps for the second visible surface.
    for group, (offset, count) in enumerate([(0., 360), (2.4, 85)]):
        cameras = range(1 + group * 3, 4 + group * 3)
        for index, image in enumerate(cameras):
            images[image] = {'name': f'{image:02d}.png', 'center': np.array([offset + index * .28, 0., 0.])}
        for index in range(count):
            points[len(points) + 1] = {'xyz': np.array([offset + (index % 29) / 90,
                                                        (index // 29) / 60, 3.9 + (index % 23) / 90]),
                                        'track': [(image, index) for image in cameras], 'error': .3}
    return {'images': images, 'points': points}


def test_pair_budget_spans_independent_observed_surfaces():
    model = _two_subjects()
    pairs = select_pairs(model, limit=2)
    assert {pair['shared_sparse_points'] for pair in pairs} == {360, 85}
    assert len({pair['reference'] for pair in pairs}) == 2
    assert all((pair['reference'] <= 3) == (pair['partner'] <= 3) for pair in pairs)
    assert all(2. <= pair['median_ray_angle_deg'] <= 25. for pair in pairs)


def test_registration_and_point_ids_do_not_change_pairs_or_ray_samples():
    model = _two_subjects()
    reindex = {index: 400 - index * 11 for index in model['images']}
    reassigned = {
        'images': {reindex[index]: image for index, image in reversed(model['images'].items())},
        'points': {index * 100 + 500: {**point, 'track': [(reindex[i], p) for i, p in reversed(point['track'])]}
                   for index, point in reversed(model['points'].items())},
    }
    original, new = select_pairs(model), select_pairs(reassigned)
    assert len(original) == len(new) == 6
    for before, after in zip(original, new):
        assert (reindex[before['reference']], reindex[before['partner']]) == (after['reference'], after['partner'])
        assert before['shared_sparse_points'] == after['shared_sparse_points']
        assert before['median_ray_angle_deg'] == after['median_ray_angle_deg']
        np.testing.assert_array_equal(before['sparse_xyz'], after['sparse_xyz'])


def test_repeated_observations_and_high_error_tracks_are_not_independent_support():
    model = _two_subjects()
    model['images'] = {i: model['images'][i] for i in (1, 2, 3)}
    model['points'] = {i: {**point, 'track': [(1, i), (1, i + 600), (3, i)]} if i % 2
                       else {**point, 'error': 3.}
                       for i, point in model['points'].items() if i <= 360}
    assert select_pairs(model) == []
