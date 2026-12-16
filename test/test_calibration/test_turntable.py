"""What one camera tells about chessboards on a turntable (module turntable)"""

import os

import numpy
import pytest
from turntable_system import POINTS, SHAPE, SIZES, SQUARE, image_points, setup

from openalea.phenomenal.calibration import Chessboard
from openalea.phenomenal.calibration.turntable import (
    board_points,
    dump_detections,
    estimate_focal_length,
    load_detections,
    track,
)


def moving_boards():
    """Two chessboards that move on the images, the second one being detected from its other end"""
    shape = (3, 2)
    corners = numpy.array([(u, v) for v in (0, 10) for u in (0, 10, 20)], dtype=float)
    expected = {
        r: {"a": corners + (r, 0), "b": corners + (200 - r, 50)} for r in range(0, 30, 3)
    }
    detections = {r: [b["b"][::-1], b["a"]] for r, b in expected.items()}
    return shape, expected, detections


def test_board_points():
    numpy.testing.assert_allclose(
        board_points(SQUARE, SHAPE), Chessboard(SQUARE, SHAPE).get_corners_local_3d()
    )


def test_track():
    shape, expected, detections = moving_boards()
    detections[9] = detections[9][1:]  # b is not found on an image
    detections[15] = [c[::-1] for c in detections[15]]
    a, b = track(detections, shape)
    assert list(a) == list(expected)
    assert list(b) == [r for r in expected if r != 9]
    for r in a:
        numpy.testing.assert_array_equal(a[r], expected[r]["a"])
    for r in b:  # the order is that of its first detection
        numpy.testing.assert_array_equal(b[r], expected[r]["b"][::-1])


def test_track_full_turn():
    """A chessboard seen from 330 to 357 degrees then from 0 to 30 gives one track, a chessboard seen
    all around another one"""
    shape = (3, 2)
    corners = numpy.array([(u, v) for v in (0, 10) for u in (0, 10, 20)], dtype=float)
    rotations = range(0, 360, 3)
    detections = {r: [] for r in rotations}
    for r in rotations:
        detections[r].append(corners + (500 + r, 300))  # around the whole turn
        if r <= 30 or r >= 330:  # moves continuously through 0
            u = 2 * ((r + 180) % 360 - 180)
            board = corners + (u, 50)
            detections[r].append(board[::-1] if r == 0 else board)
    long, short = track(detections, shape)
    assert len(long) == 120
    assert list(short) == [r for r in rotations if r >= 330] + [r for r in rotations if r <= 30]
    for r, c in short.items():
        numpy.testing.assert_array_equal(c, corners + (2 * ((r + 180) % 360 - 180), 50))
    # not a full turn (the images after 339 degrees are missing): no join
    del detections[0]
    assert len(track({r: d for r, d in detections.items() if r < 340}, shape)) == 3


@pytest.mark.parametrize("id_camera", ["side", "top"])
def test_estimate_focal_length(id_camera):
    calibration = setup()
    views = image_points(calibration, noise=0.2)[id_camera]
    corners = [uv for target in views.values() for uv in target.values()]
    focal = estimate_focal_length(corners, POINTS, SIZES[id_camera])
    assert focal == pytest.approx(calibration._cameras[id_camera]._focal_length_x, rel=0.02)
    # one model of chessboard per view: the same here
    assert estimate_focal_length(corners, [POINTS] * len(corners), SIZES[id_camera]) == pytest.approx(focal)


def check(camera, targets, convention, calibration, id_camera, rtol=0.01):
    """Frames found for a camera, in its own world frame"""
    expected = calibration._cameras[id_camera].get_frame()
    x, y, z = expected.origin()
    distance = numpy.hypot(x, y)
    atol = rtol * max(distance, 2700)
    if id_camera == "top":  # within NEAR_AXIS degrees of the axis: the image defines the frame
        assert convention == "image"
        assert camera.axis(0)[1] == pytest.approx(0, abs=1e-9)  # width of the images in XZ, along X+
        assert camera.axis(0)[0] > 0
        assert camera.origin()[2] == pytest.approx(0, abs=1e-9)
        assert numpy.hypot(*camera.origin()[:2]) == pytest.approx(distance, abs=atol)
    else:
        assert convention == "position"
        numpy.testing.assert_allclose(camera.origin(), (0, -distance, 0), atol=atol)
    # what does not depend on the world frame: positions in the frame of the camera
    for target, frame in targets.items():
        truth = calibration._targets[target].get_frame()
        found = camera.local_point(frame.global_point(POINTS))
        numpy.testing.assert_allclose(found, expected.local_point(truth.global_point(POINTS)), atol=atol)


def focal_of(tracks, image_size):
    """Estimate of the focal length, from all the detections of tracks"""
    return estimate_focal_length([c for t in tracks for c in t.values()], board_points(1, SHAPE), image_size)


def detections(views, rng):
    """{rotation: [corners]}: the chessboards in any order, their corners from any end"""
    found = {}
    for points in views.values():
        for rotation, uv in points.items():
            boards = found.setdefault(rotation, [])
            boards.insert(rng.integers(2), uv[::-1] if rng.random() < 0.5 else uv)
    return found


def test_dependencies(tmp_path):
    """turntable and the modules it imports can be copied in a package without phenomenal:
    they use NumPy, SciPy and OpenCV only"""
    import ast
    import importlib
    import shutil
    import sys

    from openalea.phenomenal.calibration import turntable

    folder = os.path.dirname(turntable.__file__)
    modules, todo, imported = set(), ["turntable"], set()
    while todo:
        name = todo.pop()
        modules.add(name)
        tree = ast.parse(open(os.path.join(folder, name + ".py"), encoding="utf-8").read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 1:
                if node.module not in modules:
                    todo.append(node.module)
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0, "import from outside the subpackage"
                imported.add(node.module.split(".")[0])
    assert imported - set(sys.stdlib_module_names) <= {"cv2", "numpy", "scipy"}

    package = tmp_path / "copied_calibration"
    package.mkdir()
    (package / "__init__.py").write_text("")
    for name in modules:
        shutil.copy(os.path.join(folder, name + ".py"), package)
    sys.path.insert(0, str(tmp_path))
    try:
        module = importlib.import_module("copied_calibration.turntable")
    finally:
        sys.path.remove(str(tmp_path))
    assert module.board_points(SQUARE, SHAPE).shape == (SHAPE[0] * SHAPE[1], 3)


def test_dump_load_detections(tmp_path):
    shape, expected, found = moving_boards()
    found[1.5] = []
    dump_detections(tmp_path / "detections.json", {"side": found}, {"side": (2048, 2448)})
    detections, sizes = load_detections(tmp_path / "detections.json")
    assert sizes == {"side": (2048, 2448)}
    assert list(detections["side"]) == sorted(found)
    for rotation, boards in found.items():
        assert len(detections["side"][rotation]) == len(boards)
        for a, b in zip(detections["side"][rotation], boards):
            numpy.testing.assert_array_equal(a, b)
