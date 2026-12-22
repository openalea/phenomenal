"""Where all the cameras are, with no fit (module layout)"""

import warnings

import numpy
import pytest
from test_boards import synthetic_tracks
from turntable_system import SHAPE, SIZES, SQUARE, image_points, setup

from openalea.phenomenal.calibration import Board, BoardTracks, track_boards
from openalea.phenomenal.calibration.boards import corner_orders
from openalea.phenomenal.calibration.identification import _identify
from openalea.phenomenal.calibration.layout import camera_angles, estimate_camera_layout


def detect(calibration, step=6, noise=0.2, seed=0):
    """Corners on the images, and the same as detections: in any order"""
    rng = numpy.random.default_rng(seed)
    expected, detections = {}, {}
    for camera, targets in image_points(calibration, step, noise, seed).items():
        views = detections[camera] = {}
        for target, points in targets.items():
            for rotation, uv in points.items():
                expected[target, camera, rotation] = uv
                boards = views.setdefault(rotation, [])
                boards.insert(rng.integers(2), uv[::-1] if rng.random() < 0.5 else uv)
    return expected, detections


# blue is right of red on the top image, and the side camera sees it at 90 degrees (clockwise)
SEEN = {"blue": {"seen": {"side": 90}}, "red": {"seen": {"side": 270}}}
CARDINAL = {"blue": {"cardinal": {"top": "right"}}, "red": {"cardinal": {"top": "left"}}}
BOTH = {name: {**SEEN[name], **CARDINAL[name]} for name in ("blue", "red")}


def tracked(detections, hints=None, sizes=SIZES):
    """BoardTracks of the chessboards blue and red, with hints {board: {hint: {camera: value}}}"""
    boards = [Board(name, SHAPE, SQUARE, **(hints or {}).get(name, {})) for name in ("blue", "red")]
    return track_boards(detections, sizes, boards)


def found(layout, board_tracks):
    """{(target, camera, rotation): corners} of the detections identified with the layout"""
    points = {}
    for camera in board_tracks.cameras:
        if layout.is_placed(camera):
            views = _identify(layout, camera, board_tracks.detections(camera), SHAPE, 0.25)[0]
            points.update({(t, camera, r): uv for t, v in views.items() for r, uv in v.items()})
    return points


def check(layout, board_tracks, expected, cameras=("side", "top")):
    """Each detection is identified as its chessboard (in an order of its corners)"""
    points = found(layout, board_tracks)
    assert points.keys() == expected.keys()
    for key in expected:
        if key[1] in cameras:
            assert any(numpy.allclose(points[key][order], expected[key]) for order in corner_orders(SHAPE))


def facing(layout, target):
    """Rotation of the turntable that brings a chessboard in front of the reference camera"""
    normal = layout._targets[target].get_frame().axis(2)
    return (-90 - numpy.degrees(numpy.arctan2(normal[1], normal[0]))) * (-1 if layout.clockwise else 1) % 360


def quiet(*args, **kwargs):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        return estimate_camera_layout(*args, **kwargs)


@pytest.mark.parametrize("clockwise", [True, False])
def test_estimate_camera_layout(clockwise):
    calibration = setup(clockwise=clockwise)
    expected, detections = detect(calibration)
    # red faces the side camera at 270 degrees if clockwise
    hints = SEEN if clockwise else {"blue": SEEN["red"], "red": SEEN["blue"]}
    board_tracks = tracked(detections, hints)
    layout = quiet(board_tracks, clockwise=clockwise)
    assert layout.reference_camera == "side"
    assert sorted(layout._targets) == ["blue", "red"]
    check(layout, board_tracks, expected)

    side, top = (layout.layout_quality[c] for c in ("side", "top"))
    assert side["placed"] == "reference" and top["placed"] == "match"
    assert side["status"] == top["status"] == "ok"
    assert side["rejected"] == top["rejected"] == []
    assert top["match"]["distance"] < 10
    assert top["match"]["ambiguity"] < 0.3
    assert top["error"] < 3
    assert side["inclination"] == pytest.approx(92, abs=1)
    assert side["distance_to_axis"] == pytest.approx(5500, rel=0.05)
    assert top["inclination"] == pytest.approx(2, abs=1)
    for name in ("side", "top"):
        truth = calibration._cameras[name].get_frame().origin()
        assert numpy.linalg.norm(layout._cameras[name].get_frame().origin() - truth) < 150
    for target in ("blue", "red"):
        truth = calibration.get_target_points(target).mean(axis=0)
        assert numpy.linalg.norm(layout.get_target_points(target).mean(axis=0) - truth) < 30


def test_names_of_one_camera():
    """Names given on the images of one camera only"""
    expected, detections = detect(setup())
    for hints in ({"blue": SEEN["blue"]}, CARDINAL, {"red": CARDINAL["red"]}):
        board_tracks = tracked(detections, hints)
        check(quiet(board_tracks), board_tracks, expected)


def test_default_names():
    """No hint: the chessboards are named in the order in which they face the reference camera"""
    _, detections = detect(setup())
    with pytest.warns(UserWarning, match="no hint tells which chessboards are blue, red"):
        layout = estimate_camera_layout(tracked(detections))
    assert [facing(layout, t) for t in ("blue", "red")] == pytest.approx([90, 270], abs=2)
    assert "no hint tells" in layout.layout_quality["side"]["warnings"][0]


def test_wrong_rotations():
    expected, detections = detect(setup())
    for camera, wrong in (("top", (30, 120, 246)), ("side", (90,))):
        views = detections[camera]
        for rotation in wrong:  # the images of other rotations
            views[rotation] = views[rotation + 12]
            for target in ("blue", "red"):
                expected.pop((target, camera, rotation), None)
    board_tracks = tracked(detections, {"blue": {"seen": {"side": 84}}, "red": SEEN["red"]})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # many detections rejected on top
        layout = estimate_camera_layout(board_tracks)
    rejected = {(c, r) for c in ("side", "top") for r, _ in layout.layout_quality[c]["rejected"]}
    assert rejected == {("top", 30), ("top", 120), ("top", 246), ("side", 90)}
    check(layout, board_tracks, expected)


def test_symmetric_chessboards():
    """Which is which depends on the side of the top camera: names, or its angle, tell it"""
    expected, detections = detect(setup(symmetric=True))
    with pytest.warns(UserWarning, match="camera top: its position is ambiguous"):
        layout = estimate_camera_layout(tracked(detections, SEEN))
    assert layout.layout_quality["top"]["status"] == "warning"
    board_tracks = tracked(detections, BOTH)
    check(quiet(board_tracks), board_tracks, expected)  # no longer ambiguous
    board_tracks = tracked(detections, SEEN)
    for angle, same in ((0, True), (180, False)):
        points = found(quiet(board_tracks, given={"top": angle}), board_tracks)
        for key in expected:
            right = any(numpy.allclose(points[key][order], expected[key]) for order in corner_orders(SHAPE))
            assert right == (same or key[1] == "side")
    with pytest.raises(ValueError, match="keeps their names"):  # the names and the angle disagree
        estimate_camera_layout(tracked(detections, BOTH), given={"top": 180})


def test_contradicting_names():
    """The names on the images of the side and top cameras disagree"""
    _, detections = detect(setup())
    wrong = {"blue": {**SEEN["blue"], **CARDINAL["red"]}, "red": {**SEEN["red"], **CARDINAL["blue"]}}
    with pytest.raises(ValueError, match="names of the chessboards of camera top disagree"):
        estimate_camera_layout(tracked(detections, wrong))
    # a camera placed from the others: one image of chessboards almost symmetric does not tell
    # that its names are wrong, it is placed on the other side
    detections["top"] = {0: detections["top"][0]}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        layout = estimate_camera_layout(tracked(detections, wrong))
    assert layout.layout_quality["top"]["placed"] == "resection"
    assert abs(layout.layout_quality["top"]["rotation_to_south"]) == pytest.approx(180, abs=5)


def test_rotated_images():
    """The side camera lies on its side"""
    calibration = setup()
    expected, detections = detect(calibration)
    width, height = SIZES["side"]
    turned = {
        r: [numpy.column_stack([b[:, 1], width - b[:, 0]]) for b in boards]
        for r, boards in detections["side"].items()
    }
    board_tracks = tracked({**detections, "side": turned}, SEEN, {**SIZES, "side": (height, width)})
    layout = quiet(board_tracks)
    assert layout.layout_quality["top"]["error"] < 3
    check(layout, board_tracks, expected, cameras=("top",))


@pytest.mark.parametrize("rotations", [(0,), (0, 60, 180)])
def test_camera_with_few_images(rotations):
    """The top camera sees the chessboards on few images: on one, it is placed from the side camera,
    the names of its chessboards telling which is which"""
    expected, detections = detect(setup())
    detections["top"] = {r: detections["top"][r] for r in rotations}
    expected = {k: v for k, v in expected.items() if k[1] == "side" or k[2] in rotations}
    for hints, given in ((BOTH, None), (SEEN, {"top": 0})):
        board_tracks = tracked(detections, hints)
        layout = quiet(board_tracks, given=given)
        top = layout.layout_quality["top"]
        if len(rotations) == 1:  # three images tell the axis: it is placed by its own images
            assert top["placed"] == "resection"
            assert top["alone"]["status"] == "not placed"
        assert top["rejected"] == []
        assert top["error"] < 3
        check(layout, board_tracks, expected)
        assert top["inclination"] == pytest.approx(2, abs=1)


def test_camera_angles():
    """The approximate angles of a camera placed from the others are checked"""
    _, detections = detect(setup())
    detections["top"] = {r: detections["top"][r] for r in list(detections["top"])[:1]}
    board_tracks = tracked(detections, SEEN)
    layout = quiet(board_tracks, given={"top": {"rotation_to_south": 0, "inclination": 0}})
    angles = camera_angles(layout, "top")
    assert angles["inclination"] == pytest.approx(2, abs=1)
    assert angles["rotation_to_south"] == pytest.approx(0, abs=5)
    # no position looks up: the camera is not placed, the report tells why
    with pytest.warns(UserWarning, match="camera top: no chessboard seen on 3 successive images, and it cannot be"):
        layout = estimate_camera_layout(board_tracks, given={"top": {"inclination": 180}})
    assert not layout.is_placed("top")
    assert layout.layout_quality["top"]["status"] == "not placed"


def test_reference_with_few_images():
    _, detections = detect(setup())
    first = min(detections["side"])
    detections["side"] = {first: detections["side"][first]}
    with pytest.raises(ValueError, match="camera side"):
        estimate_camera_layout(tracked(detections), reference_camera="side")


def test_dump_load(tmp_path):
    from openalea.phenomenal.calibration import Calibration

    expected, detections = detect(setup())
    board_tracks = tracked(detections, SEEN)
    layout = quiet(board_tracks)
    layout.dump(tmp_path / "layout.json")
    again = Calibration.load(tmp_path / "layout.json")
    assert again.layout_quality == layout.layout_quality
    check(again, board_tracks, expected)


def test_single_camera_unnamed():
    """One camera, no hint: the chessboards are named in the order in which they face it"""
    _, _, tracked = synthetic_tracks({}, cameras=("top",))
    with pytest.warns(UserWarning, match="no hint tells which chessboards are blue, red"):
        layout = estimate_camera_layout(tracked)
    assert sorted(layout._targets) == ["blue", "red"]
    report = layout.layout_quality["top"]
    assert report["placed"] == "reference" and report["status"] == "warning"
    assert -180 < report["rotation_to_south"] <= 180


def test_more_chessboards():
    """Two chessboards found, one declared: the other one gets a number"""
    _, _, tracked = synthetic_tracks({}, cameras=("top",))
    one = BoardTracks([next(iter(tracked.boards.values()))])
    one.add_camera("top", SIZES["top"], tracked.focal_length("top"), tracked.tracks("top"), [[], []])
    with pytest.warns(UserWarning, match="2 chessboards found, 1 declared"):
        layout = estimate_camera_layout(one)
    assert sorted(layout._targets) == ["1", "blue"]
    assert layout.layout_quality["top"]["status"] == "warning"


def test_conflicting_tracks():
    """Two tracks of one chessboard, named differently"""
    _, _, tracked = synthetic_tracks({}, cameras=("top",))
    first = tracked.tracks("top")[0]
    rotations = list(first)
    halves = [{r: first[r] for r in rotations[:30]}, {r: first[r] for r in rotations[30:]}]
    tracked.add_camera("top", SIZES["top"], tracked.focal_length("top"), halves + tracked.tracks("top")[1:],
                       [["blue"], ["red"], ["blue", "red"]])
    with pytest.raises(ValueError, match="one chessboard has tracks named"):
        estimate_camera_layout(tracked)


def test_one_image():
    """A single camera, with one image: its focal length only"""
    _, _, tracked = synthetic_tracks({})
    single = BoardTracks(tracked.boards.values())
    single.add_camera("top", SIZES["top"], 4500, [{0: t[0]} for t in tracked.tracks("top") if 0 in t])
    with pytest.warns(UserWarning, match="only its focal length is known"):
        layout = estimate_camera_layout(single)
    assert not layout.is_placed("top") and layout._targets == {} and "not placed" in str(layout)
    camera = layout._cameras["top"]
    assert camera._focal_length_x == 4500 and (camera._width_image, camera._height_image) == SIZES["top"]
    report = layout.layout_quality["top"]
    assert report["status"] == "not placed" and report["images"] == 1 and report["detections"] == 2
