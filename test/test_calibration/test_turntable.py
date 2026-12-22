"""What one camera tells about chessboards on a turntable (module turntable)"""

import warnings

import numpy
import pytest
from test_boards import check, detections, focal_of
from turntable_system import POINTS, SHAPE, SIZES, SQUARE, image_points, setup

from openalea.phenomenal.calibration import Board, BoardTracks
from openalea.phenomenal.calibration.boards import corner_orders, track
from openalea.phenomenal.calibration.calibration import CalibrationSolver
from openalea.phenomenal.calibration.object import Calibration
from openalea.phenomenal.calibration.turntable import (
    estimate_poses,
    estimate_turntable,
    _turntable_layout,
    rank_solutions,
    turntable_layout,
)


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

    # warnings if the choice is not clear, or if the chessboards face the axis, for a camera beside the
    # turntable: near the axis, the choice does not matter
    if id_camera == "side":
        with pytest.warns(UserWarning, match="almost as well"):
            rank_solutions(solutions, views, POINTS, focal, SIZES[id_camera], clockwise, ratio=1000)
        with pytest.warns(UserWarning, match="face the axis"):
            rank_solutions([ranked[1][1]], views, POINTS, focal, SIZES[id_camera], clockwise)
    else:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            rank_solutions(solutions, views, POINTS, focal, SIZES[id_camera], clockwise, ratio=1000)


def test_not_a_turntable():
    rng = numpy.random.default_rng(0)
    still = {"target": {r: [(numpy.array([0.1, 0.2, 0.3]), numpy.ones(3))] for r in range(0, 90, 10)}}
    assert estimate_turntable(still) == []
    assert estimate_turntable({"target": {0: [(rng.normal(size=3), numpy.ones(3))]}}) == []


@pytest.mark.parametrize("id_camera", ["side", "top"])
@pytest.mark.parametrize("clockwise", [True, False])
def test_turntable_layout(id_camera, clockwise):
    rng = numpy.random.default_rng(1)
    calibration = setup(clockwise=clockwise)
    views = image_points(calibration, step=6)[id_camera]
    found = detections(views, rng)
    wrong = (30, 120, 246)
    for rotation in wrong:  # the images of other rotations
        found[rotation] = found[rotation + 12]
    tracks = track(found, SHAPE)
    assert sum(len(t) for t in tracks) == sum(len(b) for b in found.values())  # every detection
    focal = focal_of(tracks, SIZES[id_camera])
    layout, identified, rejected, boards = _turntable_layout(
        tracks, focal, SIZES[id_camera], SQUARE, SHAPE, clockwise, name="cam"
    )

    # a layout of one camera, its own reference, with no fit: not a solver, the focal length given
    assert isinstance(layout, Calibration) and not isinstance(layout, CalibrationSolver)
    assert list(layout._cameras) == ["cam"] and layout.reference_camera == "cam"
    assert layout.frame_convention == ("image" if id_camera == "top" else "position")
    assert layout._cameras["cam"]._focal_length_x == focal
    assert {r for r, _ in rejected} == {r for r in wrong if found[r]}
    for r, k in rejected:  # (rotation, track)
        assert r in tracks[k]
    assert len(layout._targets) == 2
    # boards are numbered, and the order of their corners is the same on all images (one camera
    # does not tell which line of a chessboard is up: it may be the reverse of board_points)
    names, orders = {}, {}
    for board, points in identified.items():
        rotation, uv = next(iter(points.items()))
        names[board], orders[board] = next(
            (t, order)
            for t, v in views.items()
            for order in corner_orders(SHAPE)
            if rotation in v and numpy.allclose(v[rotation][order], uv)
        )
    assert sorted(names.values()) == sorted(views)
    for board, points in identified.items():
        for rotation, uv in points.items():
            numpy.testing.assert_allclose(uv, views[names[board]][rotation][orders[board]])
    # the tracks identified: most of their detections are their chessboard
    assert set(boards.values()) == set(layout._targets)
    for k, board in boards.items():
        same = [r for r, uv in tracks[k].items() if r in identified[board]
                and any(numpy.allclose(uv[order], identified[board][r]) for order in corner_orders(SHAPE))]
        assert len(same) > len(tracks[k]) / 2
    # projections: close to the truth before any fit
    for board in identified:
        for rotation in views[names[board]]:
            truth = calibration.get_target_projected(id_camera, names[board], rotation)
            projected = layout.get_target_projected("cam", board, rotation)[orders[board]]
            assert numpy.linalg.norm(projected - truth, axis=-1).mean() < 3

    report = layout.layout_quality["cam"]
    assert report["status"] == "ok" and report["warnings"] == []
    assert report["placed"] == "turntable" and report["frame_convention"] == layout.frame_convention
    assert report["identified"] == sum(len(v) for v in identified.values())
    assert report["identified"] + len(report["rejected"]) == report["detections"]
    assert report["rejected"] == [list(x) for x in rejected]
    assert report["error"] < 2 and report["margin"] < 0.8 and report["ambiguity"] < 1 / 3
    truth = calibration._cameras[id_camera]
    inclination = numpy.degrees(numpy.arccos(-truth.get_frame().axis(2)[2]))
    assert report["inclination"] == pytest.approx(inclination, abs=0.5)
    assert report["distance_to_axis"] == pytest.approx(numpy.hypot(truth._pos_x, truth._pos_y), rel=0.05, abs=20)


def board_tracks(tracks, size, focal, names=None):
    """BoardTracks of the chessboards blue and red, seen by the camera cam"""
    tracked = BoardTracks([Board(name, SHAPE, SQUARE) for name in ("blue", "red")])
    tracked.add_camera("cam", size, focal, tracks, names)
    return tracked


@pytest.mark.parametrize("id_camera", ["side", "top"])
def test_turntable_layout_of_board_tracks(id_camera):
    """The macro: the same layout, from a BoardTracks, its chessboards named after their tracks"""
    calibration = setup()
    found = detections(image_points(calibration, step=6)[id_camera], numpy.random.default_rng(1))
    tracks = track(found, SHAPE)
    focal = focal_of(tracks, SIZES[id_camera])
    plain, _, rejected, boards = _turntable_layout(tracks, focal, SIZES[id_camera], SQUARE, SHAPE, name="cam")

    # no track named: the chessboards keep their numbers
    layout = turntable_layout(board_tracks(tracks, SIZES[id_camera], focal), "cam")
    assert list(layout._targets) == list(plain._targets)
    assert layout.layout_quality == plain.layout_quality
    assert layout._cameras["cam"]._focal_length_x == focal
    for k in layout._targets:
        numpy.testing.assert_allclose(layout.get_target_points(k), plain.get_target_points(k))

    # one track named: its chessboard gets the name, the other one the name left
    k, target = next(iter(boards.items()))
    names = [["blue", "red"]] * len(tracks)
    names[k] = ["blue"]
    layout = turntable_layout(board_tracks(tracks, SIZES[id_camera], focal, names), "cam")
    other = next(t for t in plain._targets if t != target)
    assert set(layout._targets) == {"blue", "red"}
    numpy.testing.assert_allclose(layout.get_target_points("blue"), plain.get_target_points(target))
    numpy.testing.assert_allclose(layout.get_target_points("red"), plain.get_target_points(other))

    # tracks of one chessboard named differently
    for j, b in boards.items():
        if j != k and b == target:
            names[j] = ["red"]
            with pytest.raises(ValueError, match="tracks named"):
                turntable_layout(board_tracks(tracks, SIZES[id_camera], focal, names), "cam")
            break


def test_errors():
    with pytest.raises(ValueError, match="successive"):
        turntable_layout(board_tracks([{0: POINTS[:, :2]}], SIZES["side"], 4000), "cam")
