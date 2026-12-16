"""Chessboards declared and their tracks (module boards)"""

import numpy
import pytest
from turntable_system import SHAPE, SIZES, SQUARE, image_points, setup

from openalea.phenomenal.calibration.object import Board, BoardTracks
from openalea.phenomenal.calibration.boards import name_tracks, track_boards
from openalea.phenomenal.calibration.turntable import corner_orders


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

