import numpy as np

from photorecipelab.surface_mesh import collapse_degenerate_triangles, mesh_quality, read_surface, write_surface


def tetrahedron():
    vertices = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype=np.float32)
    faces = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]])
    return vertices, faces


def test_closed_surface_round_trip(tmp_path):
    vertices, faces = tetrahedron()
    colors = np.arange(12, dtype=np.uint8).reshape(-1, 3)
    path = tmp_path / 'surface.ply'
    write_surface(path, vertices, colors, faces)
    points, rgb, triangles = read_surface(path)
    np.testing.assert_array_equal(vertices, points)
    np.testing.assert_array_equal(colors, rgb)
    np.testing.assert_array_equal(faces, triangles)
    assert mesh_quality(points, triangles)['watertight'] is True


def test_collapses_only_microscopic_edges_of_degenerate_triangles():
    vertices, _ = tetrahedron()
    vertices = np.concatenate((vertices, [[1e-13, 0, 0]]))
    faces = np.array([[0, 2, 4], [4, 2, 1], [0, 4, 3], [4, 1, 3], [1, 2, 3], [2, 0, 3]])
    colors = np.zeros_like(vertices, dtype=np.uint8)
    assert not mesh_quality(vertices, faces)['watertight']
    points, _, triangles = collapse_degenerate_triangles(vertices, colors, faces)
    assert len(points) == len(triangles) == 4
    assert mesh_quality(points, triangles)['watertight']


def test_cleanup_does_not_close_an_unobserved_hole():
    vertices, faces = tetrahedron()
    points, _, triangles = collapse_degenerate_triangles(vertices, np.zeros_like(vertices), faces[1:])
    quality = mesh_quality(points, triangles)
    assert not quality['watertight']
    assert quality['open_edges'] == 3
