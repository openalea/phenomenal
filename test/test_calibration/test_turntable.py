"""What one camera tells about chessboards on a turntable (module turntable)"""

import warnings

import numpy
import pytest
from test_boards import check, detections, focal_of
from turntable_system import POINTS, SHAPE, SIZES, SQUARE, image_points, setup

from openalea.phenomenal.calibration.boards import corner_orders, track
from openalea.phenomenal.calibration.turntable import (
    calibrate_turntable,
    estimate_poses,
    estimate_turntable,
    identify,
    rank_solutions,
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


def test_identify():
    shape, expected, detections = moving_boards()
    detections[9] = [detections[9][0], detections[9][1] + 8]  # too far
    detections[12] = []
    projections = {r: {t: c + 1 for t, c in boards.items()} for r, boards in expected.items()}
    found, rejected = identify(detections, projections, shape)
    assert rejected == [(9, 1)]
    assert list(found["a"]) == [r for r in expected if r not in (9, 12)]
    assert list(found["b"]) == [r for r in expected if r != 12]
    for target, views in found.items():
        for r, corners in views.items():
            numpy.testing.assert_array_equal(corners, expected[r][target])


@pytest.mark.parametrize("id_camera", ["side", "top"])
@pytest.mark.parametrize("clockwise", [True, False])
def test_estimate_turntable(id_camera, clockwise):
    """From the two possible poses of two targets, on images of which some have a wrong rotation"""
    calibration = setup(clockwise=clockwise)
    views = image_points(calibration, noise=0.05)[id_camera]
    for points in views.values():
        rotations = list(points)
        points[rotations[0]] = points[rotations[5]]
        points[rotations[8]] = points[rotations[2]]
    focal = calibration._cameras[id_camera]._focal_length_x
    poses = {
        target: estimate_poses(points, POINTS, focal, SIZES[id_camera])
        for target, points in views.items()
    }
    assert all(len(p) == 2 for target in poses.values() for p in target.values())

    solutions = estimate_turntable(poses, clockwise)
    assert len(solutions) == 2

    # the projections tell which solution is the right one, even before any fit
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        ranked = rank_solutions(solutions, views, POINTS, focal, SIZES[id_camera], clockwise)
    assert 3 * ranked[0][0] < ranked[1][0]
    check(*ranked[0][1], calibration, id_camera)

    # warnings if the choice is not clear, or if the chessboards face the axis
    with pytest.warns(UserWarning, match="almost as well"):
        rank_solutions(solutions, views, POINTS, focal, SIZES[id_camera], clockwise, ratio=1000)
    if id_camera == "side":
        with pytest.warns(UserWarning, match="face the axis"):
            rank_solutions([ranked[1][1]], views, POINTS, focal, SIZES[id_camera], clockwise)


def test_not_a_turntable():
    rng = numpy.random.default_rng(0)
    still = {"target": {r: [(numpy.array([0.1, 0.2, 0.3]), numpy.ones(3))] for r in range(0, 90, 10)}}
    assert estimate_turntable(still) == []
    assert estimate_turntable({"target": {0: [(rng.normal(size=3), numpy.ones(3))]}}) == []


@pytest.mark.parametrize("id_camera", ["side", "top"])
@pytest.mark.parametrize("clockwise", [True, False])
def test_calibrate_turntable(id_camera, clockwise):
    rng = numpy.random.default_rng(1)
    calibration = setup(clockwise=clockwise)
    views = image_points(calibration, step=6)[id_camera]
    found = detections(views, rng)
    wrong = (30, 120, 246)
    for rotation in wrong:  # the images of other rotations
        found[rotation] = found[rotation + 12]
    tracks = track(found, SHAPE)
    assert sum(len(t) for t in tracks) == sum(len(b) for b in found.values())  # every detection
    solver, rejected, boards = calibrate_turntable(
        tracks, focal_of(tracks, SIZES[id_camera]), SIZES[id_camera], SQUARE, SHAPE, clockwise, name="cam"
    )

    # a calibration of one camera, its own reference
    assert list(solver._cameras) == ["cam"] and solver.reference_camera == "cam"
    assert solver.frame_convention == ("image" if id_camera == "top" else "position")
    camera = solver._cameras["cam"]
    truth = calibration._cameras[id_camera]._focal_length_x
    assert camera._focal_length_x == pytest.approx(truth, rel=0.01)
    assert {r for r, _ in rejected} == {r for r in wrong if found[r]}
    for r, k in rejected:  # (rotation, track)
        assert r in tracks[k]
    assert solver.calibration_statistics["mean_error"] < 0.4
    assert len(solver._targets) == 2
    # boards are numbered, and the order of their corners is the same on all images (one camera
    # does not tell which line of a chessboard is up: it may be the reverse of board_points)
    image_points_found = solver._image_points["cam"]
    names, orders = {}, {}
    for board, points in image_points_found.items():
        rotation, uv = next(iter(points.items()))
        names[board], orders[board] = next(
            (t, order)
            for t, v in views.items()
            for order in corner_orders(SHAPE)
            if rotation in v and numpy.allclose(v[rotation][order], uv)
        )
    assert sorted(names.values()) == sorted(views)
    for board, points in image_points_found.items():
        for rotation, uv in points.items():
            numpy.testing.assert_allclose(uv, views[names[board]][rotation][orders[board]])
    # projections: the camera found is the same, the boards may be turned
    # the tracks identified: most of their detections are their chessboard
    assert set(boards.values()) == set(solver._targets)
    for k, board in boards.items():
        same = [r for r, uv in tracks[k].items() if r in image_points_found[board]
                and any(numpy.allclose(uv[order], image_points_found[board][r]) for order in corner_orders(SHAPE))]
        assert len(same) > len(tracks[k]) / 2
    for board in image_points_found:
        for rotation in views[names[board]]:
            truth = calibration.get_target_projected(id_camera, names[board], rotation)
            projected = solver.get_target_projected("cam", board, rotation)[orders[board]]
            assert numpy.linalg.norm(projected - truth, axis=-1).mean() < 0.5


def test_calibrate_turntable_max_obliquity():
    rng = numpy.random.default_rng(0)
    tracks = track(detections(image_points(setup())["side"], rng), SHAPE)
    solver, _, _ = calibrate_turntable(tracks, focal_of(tracks, SIZES["side"]), SIZES["side"], SQUARE, SHAPE,
                                       max_obliquity=55)
    angles = solver.obliquities()["camera"]
    oblique = {(t, r) for t, views in angles.items() for r, a in views.items() if a > 55}
    assert len(oblique) > 0
    assert {(t, r) for _, t, r in solver.oblique} == oblique


def test_errors():
    with pytest.raises(ValueError, match="successive"):
        calibrate_turntable([{0: POINTS[:, :2]}], 4000, SIZES["side"], SQUARE, SHAPE)

