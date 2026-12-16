"""Chessboards declared, found on the images and tracked (module boards)"""

import os

import numpy
import pytest
from turntable_system import POINTS, SHAPE, SIZES, SQUARE, image_points, setup

from openalea.phenomenal.calibration import Chessboard
from openalea.phenomenal.calibration.calibration import CalibrationSolver
from openalea.phenomenal.calibration.object import Board, BoardTracks, CalibrationCamera
from openalea.phenomenal.calibration.boards import (
    board_points,
    calibrate_camera,
    calibrate_cameras,
    corner_orders,
    dump_detections,
    estimate_focal_length,
    load_detections,
    name_tracks,
    track,
    track_boards,
)


def test_board():
    board = Board("north", SHAPE, SQUARE, seen={"side": 3}, cardinal={"top": "top", "other": ("left", 90)},
                  level={"side": 1})
    assert board.cardinal == {"top": ("top", 0), "other": ("left", 90)}
    assert board.model == (SHAPE, SQUARE)
    assert board.points.shape == (SHAPE[0] * SHAPE[1], 3)
    again = Board.from_json(board.to_json())
    assert again.to_json() == board.to_json()
    assert again.cardinal == board.cardinal and again.seen == board.seen and again.level == board.level
    for wrong in ({"cardinal": {"top": "up"}}, {"level": {"side": "high"}}):
        with pytest.raises(ValueError, match="unknown"):
            Board("b", SHAPE, SQUARE, **wrong)
    with pytest.raises(ValueError, match="number"):
        Board(1, SHAPE, SQUARE)
    with pytest.raises(ValueError, match="two chessboards"):
        BoardTracks([Board("a", SHAPE, SQUARE), Board("a", SHAPE, SQUARE)])


def detections(views, rng):
    """{rotation: [corners]}: the chessboards in any order, their corners from any end"""
    found = {}
    for points in views.values():
        for rotation, uv in points.items():
            boards = found.setdefault(rotation, [])
            boards.insert(rng.integers(2), uv[::-1] if rng.random() < 0.5 else uv)
    return found


@pytest.mark.parametrize("id_camera", ["side", "top"])
def test_track_boards(id_camera):
    """Every detection is in a track, and one chessboard is enough for the focal length"""
    rng = numpy.random.default_rng(2)
    calibration = setup()
    views = image_points(calibration, noise=0.2)[id_camera]
    found = detections(views, rng)
    boards = [Board("blue", SHAPE, SQUARE), Board("red", SHAPE, SQUARE)]
    tracked = track_boards({id_camera: found}, SIZES, boards)
    assert tracked.cameras == [id_camera]
    assert tracked.image_size(id_camera) == SIZES[id_camera]
    truth = calibration._cameras[id_camera]._focal_length_x
    assert tracked.focal_length(id_camera) == pytest.approx(truth, rel=0.02)
    tracks = tracked.tracks(id_camera)
    assert sum(len(t) for t in tracks) == sum(len(b) for b in found.values())
    again = tracked.detections(id_camera)
    assert list(again) == sorted(found)
    for rotation, boards_found in found.items():
        for corners in boards_found:  # the same corners, in the order of their track
            assert any(
                numpy.array_equal(corners[order], c) for c in again[rotation] for order in corner_orders(SHAPE)
            )
    # no hint: the chessboards look the same
    assert all(names == ["blue", "red"] for names in tracked.candidates(id_camera))
    assert set(tracked.names(id_camera)) == {None}

    target = next(iter(views))
    alone = track_boards({id_camera: {r: [uv] for r, uv in views[target].items()}}, SIZES, boards[:1])
    assert len(alone.tracks(id_camera)) == 1
    assert alone.focal_length(id_camera) == pytest.approx(truth, rel=0.03)
    assert alone.names(id_camera) == ["blue"]  # a single chessboard of this shape


def test_track_boards_shapes():
    """Chessboards of different shapes are told apart by their number of corners"""
    small = numpy.array([(u, v) for v in (0, 10) for u in (0, 10, 20)], dtype=float)
    views = image_points(setup())["top"]
    found = {r: [uv, small + (r, 0)] for r, uv in views["blue"].items()}
    tracked = track_boards({"top": found}, SIZES, [Board("big", SHAPE, SQUARE), Board("small", (3, 2), 10)])
    assert sorted(tracked.names("top")) == ["big", "small"]
    with pytest.raises(NotImplementedError):
        tracked.model()
    with pytest.raises(ValueError, match="as many corners"):
        track_boards({"top": found}, SIZES, [Board("a", (3, 2), 10), Board("b", (2, 3), 10)])
    with pytest.raises(ValueError, match="no chessboard"):
        track_boards({"top": {0: [], 3: []}}, SIZES, [Board("a", (3, 2), 10)])


def test_dump_load(tmp_path):
    corners = numpy.arange(12, dtype=float).reshape(6, 2)
    tracked = BoardTracks([Board("a", (3, 2), 10, seen={"side": 0}), Board("b", (3, 2), 10)])
    tracks = [{358.5: corners, 1.5: corners + 1}, {3: corners}]  # the order of a track is kept
    tracked.add_camera("side", (2048, 2448), 4700.5, tracks, [["a"], ["a", "b"]])
    tracked.dump(tmp_path / "tracks.json")
    loaded = BoardTracks.load(tmp_path / "tracks.json")
    assert loaded.to_json() == tracked.to_json()
    assert loaded.image_size("side") == (2048, 2448)
    assert loaded.focal_length("side") == 4700.5
    assert loaded.names("side") == ["a", None]
    assert [list(t) for t in loaded.tracks("side")] == [[358.5, 1.5], [3]]
    assert isinstance(next(iter(loaded.tracks("side")[1])), int)
    numpy.testing.assert_array_equal(loaded.tracks("side")[0][1.5], corners + 1)
    assert loaded.boards["a"].seen == {"side": 0}
    assert "track 1: 1 images, 3 to 3 degrees: one of a, b" in loaded.summary()


def tracks_2d():
    """Tracks of a camera, chessboards of 3 x 2 corners: A moves right at the top of the images,
    B moves left lower, at the same rotations, and C is alone, later, between them"""
    corners = numpy.array([(u, v) for v in (0, 10) for u in (0, 10, 20)], dtype=float)
    a = {r: corners + (100 + r, 100) for r in range(0, 30, 3)}
    b = {r: corners + (300 - r, 200) for r in range(0, 30, 3)}
    c = {r: corners + (200, 150) for r in range(60, 90, 3)}
    return [a, b, c], [(3, 2)] * 3


def boards_2d(**hints):
    """Boards x, y, z of the same shape, with hints {name: {hint: value}} for camera 'cam'"""
    return [Board(n, (3, 2), 10, **{h: {"cam": v} for h, v in hints.get(n, {}).items()}) for n in "xyz"]


def names_of(hints):
    tracks, shapes = tracks_2d()
    return name_tracks("cam", tracks, shapes, boards_2d(**hints), (400, 300))


def test_name_tracks():
    assert names_of({}) == [["x", "y", "z"]] * 3
    # seen: the only chessboard at a rotation (A and B, at other rotations, can be z too)
    assert names_of({"z": {"seen": 61}}) == [["x", "y", "z"], ["x", "y", "z"], ["z"]]
    with pytest.warns(UserWarning, match="2 chessboards like x"):  # A and B at 0
        assert names_of({"x": {"seen": 0}}) == [["x", "y", "z"]] * 3
    with pytest.warns(UserWarning, match="no image at 45"):
        names_of({"x": {"seen": 45}})
    # cardinal: positions on the image, relative to each other
    assert names_of({"x": {"cardinal": "top"}, "y": {"cardinal": "bottom"}})[:2] == [["x"], ["y"]]
    assert names_of({"x": {"cardinal": ("right", 27)}})[:2] == [["y", "z"], ["x"]]  # B is right at 27
    # a single hint, and a track seen at the same time: the other chessboards
    assert names_of({"y": {"cardinal": "bottom-right"}})[:2] == [["x", "z"], ["y"]]
    with pytest.warns(UserWarning, match="do not match"):
        names_of({"x": {"cardinal": "left"}, "y": {"cardinal": "top-left"}})
    with pytest.warns(UserWarning, match="1 chessboards like"):  # only C at 60
        names_of({"x": {"cardinal": ("top", 60)}, "y": {"cardinal": ("bottom", 60)}})
    # level: heights on the images (A, C, B from the top)
    assert names_of({"x": {"level": "top"}, "y": {"level": "bottom"}, "z": {"level": "middle"}}) == [
        ["x"], ["y"], ["z"]
    ]
    # A is not named: z can have several tracks (the name left is given in 3D, by calibrate_camera)
    assert names_of({"z": {"level": 1}, "y": {"level": 2}}) == [["x", "z"], ["y"], ["z"]]
    with pytest.raises(ValueError, match="two chessboards at the level"):
        names_of({"x": {"level": "top"}, "y": {"level": 0}})
    # hints that contradict each other
    with pytest.raises(ValueError, match="track 0 is x by its cardinal hint, and y by its level"):
        names_of({"x": {"cardinal": "top"}, "y": {"level": "top"}})
    with pytest.raises(ValueError, match="both x"):
        names_of({"x": {"cardinal": ("top", 0), "level": "bottom"}})


def test_name_tracks_levels():
    """A chessboard in two tracks, at the same height: both are named"""
    tracks, shapes = tracks_2d()
    tracks[2] = {r + 300: c for r, c in tracks[0].items()}  # A again later
    names = name_tracks("cam", tracks, shapes, boards_2d(x={"level": "top"}, y={"level": "bottom"}), (400, 300))
    assert names == [["x"], ["y"], ["x"]]
    tracks[2] = {r: c + (0, 100) for r, c in tracks[2].items()}  # at the height of B
    with pytest.warns(UserWarning, match="2 heights"):
        name_tracks("cam", tracks, shapes, boards_2d(x={"level": 0}, y={"level": 1}, z={"level": 2}), (400, 300))


def synthetic_tracks(hints, cameras=("side", "top"), noise=0.2):
    """BoardTracks of the simulated system, with hints {board: {hint: {camera: value}}}"""
    rng = numpy.random.default_rng(1)
    calibration = setup()
    views = image_points(calibration, noise=noise)
    found = {c: detections(views[c], rng) for c in cameras}
    boards = [Board(n, SHAPE, SQUARE, **hints.get(n, {})) for n in ("blue", "red")]
    return calibration, views, track_boards(found, SIZES, boards)


def check_names(calibration, solver, camera, views):
    """The chessboards found are those of their names"""
    for name, found in solver._image_points[camera].items():
        rotation, uv = next(iter(found.items()))
        assert any(numpy.allclose(views[camera][name][rotation][order], uv) for order in corner_orders(SHAPE))
        truth = calibration.get_target_projected(camera, name, rotation)
        projected = solver.get_target_projected(camera, name, rotation)
        assert min(numpy.linalg.norm(projected[order] - truth, axis=-1).mean() for order in corner_orders(SHAPE)) < 1


# algorithms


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


@pytest.mark.parametrize("module_name", ["boards", "turntable"])
def test_dependencies(tmp_path, module_name):
    """boards (step 1), or turntable (step 2), and the modules they import can be copied in a
    package without phenomenal: they use NumPy, SciPy and OpenCV only"""
    import ast
    import importlib
    import shutil
    import sys

    from openalea.phenomenal.calibration import boards

    folder = os.path.dirname(boards.__file__)
    modules, todo, imported = set(), [module_name], set()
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
        module = importlib.import_module(f"copied_calibration.{module_name}")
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


# step 2


def test_calibrate_camera():
    hints = {"blue": {"cardinal": {"top": "right"}, "seen": {"side": 90}}, "red": {"cardinal": {"top": "left"}}}
    calibration, views, tracked = synthetic_tracks(hints)
    assert tracked.names("side") == ["blue", None]
    assert sorted(tracked.names("top")) == ["blue", "red"]
    calibrations, rejected = calibrate_cameras(tracked)
    assert rejected == []
    for camera in ("side", "top"):
        solver = calibrations[camera]
        assert isinstance(solver, CalibrationSolver)
        assert sorted(solver._targets) == ["blue", "red"]  # on the side camera, red is the one left
        assert sorted(solver.calibration_statistics[camera]["target_images"]) == ["blue", "red"]
        check_names(calibration, solver, camera, views)


def test_calibrate_camera_unnamed():
    calibration, views, tracked = synthetic_tracks({}, cameras=("top",))
    with pytest.warns(UserWarning, match="not named"):
        solver, _ = calibrate_camera(tracked, "top")
    assert sorted(solver._targets) == [0, 1]


def test_calibrate_camera_conflict():
    """Two tracks of one chessboard, named differently"""
    calibration, views, tracked = synthetic_tracks({}, cameras=("top",))
    first = tracked.tracks("top")[0]
    rotations = list(first)
    halves = [{r: first[r] for r in rotations[:30]}, {r: first[r] for r in rotations[30:]}]
    tracked.add_camera("top", SIZES["top"], tracked.focal_length("top"), halves + tracked.tracks("top")[1:],
                       [["blue"], ["red"], ["blue", "red"]])
    with pytest.raises(ValueError, match="one chessboard has tracks named"):
        calibrate_camera(tracked, "top")


def test_calibrate_camera_one_image():
    """One image: the focal length only"""
    calibration, views, tracked = synthetic_tracks({})
    single = BoardTracks(tracked.boards.values())
    single.add_camera("top", SIZES["top"], 4500, [{0: t[0]} for t in tracked.tracks("top") if 0 in t])
    camera, rejected = calibrate_camera(single, "top")
    assert isinstance(camera, CalibrationCamera) and rejected == []
    assert camera._focal_length_x == 4500 and (camera._width_image, camera._height_image) == SIZES["top"]
    assert camera._pos_x is None
