"""What one camera tells about chessboards on a turntable (module turntable)"""

import warnings

import numpy
import pytest
from test_boards import check, detections, focal_of, synthetic_tracks
from turntable_system import POINTS, SHAPE, SIZES, SQUARE, image_points, setup

from openalea.phenomenal.calibration.boards import corner_orders, track
from openalea.phenomenal.calibration.calibration import CalibrationSolver
from openalea.phenomenal.calibration.object import BoardTracks, Calibration
from openalea.phenomenal.calibration.turntable import (
    estimate_camera_layout,
    estimate_camera_layouts,
    estimate_poses,
    estimate_turntable,
    identify,
    rank_solutions,
    turntable_layout,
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
    found, rejected, assigned = identify(detections, projections, shape)
    assert rejected == [(9, 1)]
    assert assigned == {(r, i): name for r in expected if r != 12 for i, name in enumerate("ba") if (r, i) != (9, 1)}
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
    layout, identified, rejected, boards = turntable_layout(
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
    assert report["distance"] == pytest.approx(numpy.hypot(truth._pos_x, truth._pos_y), rel=0.05, abs=20)


def test_errors():
    with pytest.raises(ValueError, match="successive"):
        turntable_layout([{0: POINTS[:, :2]}], 4000, SIZES["side"], SQUARE, SHAPE)


# on a BoardTracks


def check_names(calibration, layout, camera, views):
    """The chessboards found are those of their names: their projections are close to the truth"""
    for name in layout._targets:
        for rotation in list(views[camera][name])[::10]:
            truth = calibration.get_target_projected(camera, name, rotation)
            projected = layout.get_target_projected(camera, name, rotation)
            assert min(numpy.linalg.norm(projected[order] - truth, axis=-1).mean() for order in corner_orders(SHAPE)) < 3


def test_estimate_camera_layout(tmp_path):
    hints = {"blue": {"cardinal": {"top": "right"}, "seen": {"side": 90}}, "red": {"cardinal": {"top": "left"}}}
    calibration, views, tracked = synthetic_tracks(hints)
    assert tracked.names("side") == ["blue", None]
    assert sorted(tracked.names("top")) == ["blue", "red"]
    layouts = estimate_camera_layouts(tracked)
    for camera in ("side", "top"):
        layout = layouts[camera]
        assert isinstance(layout, Calibration) and layout.is_placed(camera)
        assert sorted(layout._targets) == ["blue", "red"]  # on the side camera, red is the one left
        assert layout.layout_quality[camera]["status"] == "ok"
        check_names(calibration, layout, camera, views)
    # a layout is saved in JSON, with its target points and its quality report
    layouts["side"].dump(tmp_path / "side.json")
    loaded = Calibration.load(tmp_path / "side.json")
    assert loaded.layout_quality == layouts["side"].layout_quality
    assert sorted(loaded._targets_points) == ["blue", "red"]
    numpy.testing.assert_allclose(loaded.get_target_projected("side", "red", 90),
                                  layouts["side"].get_target_projected("side", "red", 90))


def test_estimate_camera_layout_unnamed():
    calibration, views, tracked = synthetic_tracks({}, cameras=("top",))
    with pytest.warns(UserWarning, match="not named"):
        layout = estimate_camera_layout(tracked, "top")
    assert sorted(layout._targets) == [0, 1]
    report = layout.layout_quality["top"]
    assert report["status"] == "warning" and "not named" in report["warnings"][0]


def test_estimate_camera_layout_more_chessboards():
    """Two chessboards found, one declared"""
    calibration, views, tracked = synthetic_tracks({}, cameras=("top",))
    one = BoardTracks([next(iter(tracked.boards.values()))])
    one.add_camera("top", SIZES["top"], tracked.focal_length("top"), tracked.tracks("top"), [[], []])
    with pytest.warns(UserWarning) as record:
        layout = estimate_camera_layout(one, "top")
    messages = [str(w.message) for w in record]
    assert any("2 chessboards found, 1 declared" in m for m in messages) and any("not named" in m for m in messages)
    assert layout.layout_quality["top"]["status"] == "warning"


def test_estimate_camera_layout_conflict():
    """Two tracks of one chessboard, named differently"""
    calibration, views, tracked = synthetic_tracks({}, cameras=("top",))
    first = tracked.tracks("top")[0]
    rotations = list(first)
    halves = [{r: first[r] for r in rotations[:30]}, {r: first[r] for r in rotations[30:]}]
    tracked.add_camera("top", SIZES["top"], tracked.focal_length("top"), halves + tracked.tracks("top")[1:],
                       [["blue"], ["red"], ["blue", "red"]])
    with pytest.raises(ValueError, match="one chessboard has tracks named"):
        estimate_camera_layout(tracked, "top")


def test_estimate_camera_layout_one_image():
    """One image: the focal length only"""
    calibration, views, tracked = synthetic_tracks({})
    single = BoardTracks(tracked.boards.values())
    single.add_camera("top", SIZES["top"], 4500, [{0: t[0]} for t in tracked.tracks("top") if 0 in t])
    with pytest.warns(UserWarning, match="only the focal length is known"):
        layout = estimate_camera_layout(single, "top")
    assert isinstance(layout, Calibration) and not layout.is_placed("top")
    assert layout._targets == {} and "not placed" in str(layout)
    camera = layout._cameras["top"]
    assert camera._focal_length_x == 4500 and (camera._width_image, camera._height_image) == SIZES["top"]
    assert camera._pos_x is None
    report = layout.layout_quality["top"]
    assert report["status"] == "not placed" and report["images"] == 1 and report["detections"] == 2
