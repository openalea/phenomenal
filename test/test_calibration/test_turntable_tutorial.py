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
    """The top camera, with a single image, is placed from the chessboards of the side camera, their names
    telling which is which"""
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        layout = phm_calib.estimate_camera_layout(tutorial_board_tracks())
    assert sorted(layout._targets) == ["north", "south"]  # north: the one left on the side camera
    assert layout._targets["south"]._pos_y < 0 < layout._targets["north"]._pos_y  # south: side of the camera
    side, top = (layout.layout_quality[c] for c in ("side", "top"))
    assert side["placed"] == "reference" and side["rejected"] == [[156, 0]]  # (rotation, track)
    assert side["identified"] == 89 and side["error"] < 1
    assert top["placed"] == "resection" and top["resection"]["decided_by"] == "names"
    assert top["status"] == "ok" and top["identified"] == 2 and top["error"] < 3
    assert top["inclination"] < 2
    assert abs(top["rotation_to_south"]) < 5  # bottom of its image to the side camera
    assert top["alone"]["status"] == "not placed"
    layout.dump(tmp_path / "calibration_layout.json")
    assert phm_calib.Calibration.load(tmp_path / "calibration_layout.json").layout_quality == layout.layout_quality



def test_turntable_layout_seeds():
    """The axis is fitted on all the poses it explains: the random trials hardly change the layout"""
    tracked = tutorial_board_tracks()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        errors = [phm_calib.turntable_layout(tracked, "side", seed=seed).layout_quality["side"]["error"]
                  for seed in range(5)]
    assert max(errors) < 0.7 and max(errors) - min(errors) < 0.05


def test_candidate_positions():
    """The top camera (one image) among the positions that the chessboards of the side camera explain"""
    tracked = tutorial_board_tracks()
    shape = tracked.model()[0]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        side = phm_calib.turntable_layout(tracked, "side")
    names = tracked.detection_names("top")
    assert names == {0: [tracked.names("top")[k] for k in tracked.owners("top")[0]]}
    arguments = ("top", tracked.detections("top"), tracked.image_size("top"), tracked.focal_length("top"), shape)
    named = phm_calib.candidate_positions(side, *arguments, names=names)
    free = phm_calib.candidate_positions(side, *arguments)
    # the names only keep some of the positions; both choose the same one, above the turntable
    assert 1 < len(named) < len(free)
    for positions in (named, free):
        assert [p["identified"] for p in positions] == sorted((p["identified"] for p in positions), reverse=True)
        assert positions[0]["identified"] == 2 and positions[0]["inclination"] < 2
        assert all(p["identified"] < 2 for p in positions[1:])
    # the other side, as the side camera sees the turntable: a half turn of the chessboards
    assert any(abs(p["rotation_to_south"]) > 170 and p["inclination"] < 10 for p in free)
    assert not any(abs(p["rotation_to_south"]) > 170 and p["inclination"] < 10 for p in named)
    kept, ambiguity = phm_calib.place_camera(side, *arguments, names=names)
    assert phm_calib.camera_angles(kept, "top") == {k: named[0][k] for k in ("rotation_to_south", "inclination")}
