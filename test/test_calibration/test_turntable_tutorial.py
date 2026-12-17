"""The computations of the tutorial on the tracks of the chessboards
(doc/examples/Calibration_boardtracks.ipynb)"""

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

