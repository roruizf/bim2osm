"""osm-final-views: an opening is painted right after its own wall, never over what hides that wall."""
import numpy as np

from bim2osm import views3d

C = views3d.OSM_COLORS


def _box(x0, x1, y0, y1, z1):
    """Faces of a box (outward rings), colour Wall / RoofCeiling."""
    p = lambda x, y, z: [x, y, z]
    faces = [
        [p(x0, y0, 0), p(x1, y0, 0), p(x1, y0, z1), p(x0, y0, z1)],  # south (-y)
        [p(x1, y1, 0), p(x0, y1, 0), p(x0, y1, z1), p(x1, y1, z1)],  # north
        [p(x0, y1, 0), p(x0, y0, 0), p(x0, y0, z1), p(x0, y1, z1)],  # west
        [p(x1, y0, 0), p(x1, y1, 0), p(x1, y1, z1), p(x1, y0, z1)],  # east
    ]
    out = [(np.array(f, float), C["Wall"], None) for f in faces]
    out.append((np.array([p(x0, y0, z1), p(x1, y0, z1), p(x1, y1, z1), p(x0, y1, z1)], float), C["RoofCeiling"], None))
    return out


def test_window_of_hidden_wall_not_painted_over_nearer_box():
    # far wall facing the camera (south, -y; azimuth 0 looks from -y) with a large window, hidden behind a taller box
    wall = np.array([[0, 20, 0], [10, 20, 0], [10, 20, 6], [0, 20, 6]], float)
    win = np.array([[1, 19.97, 1], [9, 19.97, 1], [9, 19.97, 5], [1, 19.97, 5]], float)
    polys = _box(-5, 15, 0, 10, 30)
    polys += [(wall, C["Wall"], None), (win, C["Window"], len(polys))]
    img = views3d.draw(polys, 0.0, size=(400, 400), keep_back={C["shade"]}, outline=False)
    px = np.asarray(img).reshape(-1, 3).astype(int)
    blue = (px[:, 2] > px[:, 0] + 60).sum()
    assert blue == 0, f"{blue} window pixels painted over the box that hides the wall"


def test_window_still_covers_its_own_long_wall():
    # a long wall seen obliquely: its centre is nearer than a window at its far end; the window must still show
    wall = np.array([[0, 0, 0], [60, 0, 0], [60, 0, 4], [0, 0, 4]], float)
    win = np.array([[55, -0.03, 1], [59, -0.03, 1], [59, -0.03, 3], [55, -0.03, 3]], float)
    polys = [(wall, C["Wall"], None), (win, C["Window"], 0)]
    img = views3d.draw(polys, 40.0, size=(400, 400), keep_back={C["shade"]}, outline=False)
    px = np.asarray(img).reshape(-1, 3).astype(int)
    assert (px[:, 2] > px[:, 0] + 60).sum() > 20


def _blue(img):
    px = np.asarray(img).reshape(-1, 3).astype(int)
    return int((px[:, 2] > px[:, 0] + 60).sum())


def test_window_of_a_culled_wall_is_not_drawn():
    # the wall faces away (its ring is reversed: a back face, dropped); its window, ring the other way, must go too
    wall = np.array([[0, 0, 0], [0, 0, 4], [10, 0, 4], [10, 0, 0]], float)
    win = np.array([[2, -0.03, 1], [8, -0.03, 1], [8, -0.03, 3], [2, -0.03, 3]], float)
    img = views3d.draw([(wall, C["Wall"], None), (win, C["Window"], 0), *_box(20, 22, 20, 22, 2)], 0.0,
                       size=(400, 400), keep_back={C["shade"]}, outline=False)
    assert _blue(img) == 0


def test_a_polygon_tied_with_the_wall_and_after_it_covers_its_window():
    # an occluder with exactly the wall's mean depth, listed after it: it covers the wall, so also its window
    wall = np.array([[0, 0, 0], [10, 0, 0], [10, 0, 4], [0, 0, 4]], float)
    win = np.array([[2, 0, 1], [8, 0, 1], [8, 0, 3], [2, 0, 3]], float)
    cover = np.array([[-1, 0, -1], [11, 0, -1], [11, 0, 5], [-1, 0, 5]], float)
    img = views3d.draw([(wall, C["Wall"], None), (win, C["Window"], 0), (cover, C["Wall"], None)], 0.0,
                       size=(400, 400), keep_back={C["shade"]}, outline=False)
    assert _blue(img) == 0


def test_the_depth_buffer_shows_the_nearer_triangle_whatever_the_order():
    """The IFC view (model report): a large far triangle listed last does not cover a near one (painter's order did:
    the terrain drew over the building)."""
    import numpy as np

    near = [[-1, -5, 0], [1, -5, 0], [0, -5, 2]]  # facing the camera at azimuth 0 (it looks towards +y)
    far = [[-20, 5, -10], [20, 5, -10], [0, 5, 20]]
    P = np.array([near, far], float)
    C = np.array([[200, 0, 0], [0, 0, 200]], float)
    img = np.asarray(views3d.raster(P, C, 0.0, size=(200, 200), ss=2, edges=False))
    assert (img[..., 0] > 100).sum() > 50  # the near (red) triangle is seen
    img2 = np.asarray(views3d.raster(P[::-1], C[::-1], 0.0, size=(200, 200), ss=2, edges=False))
    assert abs(int((img2[..., 0] > 100).sum()) - int((img[..., 0] > 100).sum())) < 5
