"""The computations of the tutorials on chessboards and on the camera poses
(doc/examples/Calibration_boardtracks.ipynb, Calibration_camera_poses.ipynb)"""

import warnings

import pytest

import openalea.phenomenal.calibration as phm_calib
import openalea.phenomenal.data as phm_data

from pathlib import Path
test_subdir = Path(__file__).parent if '__file__' in globals() else Path.cwd()
data_dir = test_subdir.parent / "data" / "plant_1"

SQUARE, SHAPE = 47, (8, 6)


def tutorial_boards():
    """The chessboards of the tutorials, as declared in Calibration_boardtracks"""
    return [
        phm_calib.Board("south", SHAPE, SQUARE, seen={"side": 42}, cardinal={"top": "bottom"}),
        phm_calib.Board("north", SHAPE, SQUARE),
    ]


def tutorial_detections():
    """Corners of the tutorials, as a detector gives them: not identified, from any end"""
    return phm_calib.load_detections(data_dir / "chessboard" / "detections.json")


def tutorial_board_tracks():
    """Tracks of the tutorials (output of Calibration_boardtracks)"""
    return phm_calib.BoardTracks.load(data_dir / "chessboard" / "board_tracks.json")


def test_detect_checkerboards():
    images = phm_data.chessboard_images(data_dir)[0]
    found = phm_calib.detect_checkerboards(images["side"][42], *SHAPE, recursive=True)
    assert len(found) == 1
    assert found[0].reshape(-1, 2).shape == (48, 2)


def test_track_boards():
    """As Calibration_boardtracks: the saved tracks are those of the detections"""
    detections, sizes = tutorial_detections()
    saved = tutorial_board_tracks()
    tracked = phm_calib.track_boards(detections, sizes, tutorial_boards())
    # the focal lengths are compared with a tolerance: their last digits change with the platform
    found, expected = tracked.to_json(), saved.to_json()
    for camera, data in expected["cameras"].items():
        assert found["cameras"][camera].pop("focal_length") == pytest.approx(data.pop("focal_length"), rel=1e-9)
    assert found == expected
    assert [len(t) for t in saved.tracks("side")] == [45, 45]
    assert saved.names("side") == [None, "south"]  # seen at 0 degrees
    assert saved.names("top") == ["north", "south"]  # top and bottom of the image
    assert saved.focal_length("side") == pytest.approx(4700, rel=0.02)
    assert saved.focal_length("top") == pytest.approx(3800, rel=0.02)  # one image, two chessboards


def test_estimate_camera_layout(tmp_path):
    tracked = tutorial_board_tracks()
    layout = phm_calib.estimate_camera_layout(tracked, "side")
    assert sorted(layout._targets) == ["north", "south"]  # north: the one left
    assert layout._targets["south"]._pos_y < 0 < layout._targets["north"]._pos_y  # south: side of the camera
    report = layout.layout_quality["side"]
    assert report["status"] == "ok"
    assert report["rejected"] == [[156, 0]]  # (rotation, track)
    assert report["identified"] == 89 and report["error"] < 1
    layout.dump(tmp_path / "side.json")
    assert phm_calib.Calibration.load(tmp_path / "side.json").layout_quality == layout.layout_quality
    with pytest.warns(UserWarning, match="only the focal length is known"):
        top = phm_calib.estimate_camera_layout(tracked, "top")  # one image: its focal length only
    assert not top.is_placed("top") and top.layout_quality["top"]["status"] == "not placed"
    assert top._cameras["top"]._focal_length_x == tracked.focal_length("top")


def test_complete_layout(tmp_path):
    """The top camera, with a single image, is placed from the chessboards of the side camera, their names
    telling which is which"""
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        layout = phm_calib.complete_layout(tutorial_board_tracks())
    assert sorted(layout._targets) == ["north", "south"]
    side, top = (layout.layout_quality[c] for c in ("side", "top"))
    assert side["placed"] == "reference" and side["rejected"] == [[156, 0]]
    assert top["placed"] == "resection" and top["resection"]["decided_by"] == "names"
    assert top["status"] == "ok" and top["identified"] == 2 and top["error"] < 3
    assert top["inclination"] < 2
    assert min(top["rotation_to_south"], 360 - top["rotation_to_south"]) < 5  # bottom of its image to the side camera
    layout.dump(tmp_path / "calibration_layout.json")
    assert phm_calib.Calibration.load(tmp_path / "calibration_layout.json").layout_quality == layout.layout_quality

