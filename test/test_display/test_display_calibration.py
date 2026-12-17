import matplotlib
import numpy
import pytest

matplotlib.use("Agg")

import openalea.phenomenal.display as phm_display


def test_show_detections():
    images = {"side": {0: numpy.zeros((40, 50, 3)), 3: numpy.zeros((40, 50, 3))},
              "top": {0: numpy.zeros((50, 40))}}
    corners = numpy.array([[10, 10], [20, 10], [10, 20], [20, 20]], dtype=float)
    detections = {"side": {0: [corners, corners + 5], 3: []}, "top": {0: [corners.reshape(-1, 1, 2)]},
                  "other": {0: [corners]}}

    figure = phm_display.show_detections(images, detections)
    titles = [ax.get_title() for ax in figure.axes if ax.get_title()]
    assert titles == ["side, rotation 0: 2 chessboard(s)", "side, rotation 3: 0 chessboard(s)",
                      "top, rotation 0: 1 chessboard(s)"]

    figure = phm_display.show_detections(images, detections, views=[("top", 0)])
    assert len(figure.axes) == 1

    with pytest.raises(ValueError):
        phm_display.show_detections(images, {"other": {0: [corners]}})
    matplotlib.pyplot.close("all")


def board_tracks():
    from openalea.phenomenal.calibration import Board, BoardTracks

    corners = numpy.array([[10, 10], [20, 10], [10, 20], [20, 20]], dtype=float)
    tracked = BoardTracks([Board("south", (2, 2), 1), Board("north", (2, 2), 1)])
    tracks = [{r: corners + r / 10 for r in (354, 357, 0, 3)}, {r: corners + 30 for r in (90, 93)}]
    tracked.add_camera("side", (100, 80), 1000, tracks, [["south"], ["south", "north"]])
    return tracked


def test_show_identification():
    ax = phm_display.show_identification(board_tracks(), "side")  # rotation 0: track 0 only
    assert [t.get_text() for t in ax.texts] == ["south"]
    numpy.testing.assert_allclose(ax.lines[0].get_xydata(), [[15, 15]])  # the centre of the chessboard
    assert ax.get_ylim() == (80, 0)
    ax = phm_display.show_identification(board_tracks(), "side", 90, image=numpy.zeros((80, 100)))
    assert [t.get_text() for t in ax.texts] == ["?"]
    assert len(ax.images) == 1
    assert ax.get_title() == "side, rotation 90: 1 chessboard(s)"
    matplotlib.pyplot.close("all")


def test_show_tracks():
    ax = phm_display.show_tracks(board_tracks(), "side")
    rotations = ax.lines[4].get_data_3d()[2]  # the centres of track 0, after its 4 views
    numpy.testing.assert_allclose(rotations, [-6, -3, 0, 3])
    assert [t.get_text() for t in ax.get_legend().get_texts()][0] == "track 0 (south): 4 images, from 354 to 3 degrees"
    figure, axes = matplotlib.pyplot.subplots(1, 2)
    ax = phm_display.show_tracks(board_tracks(), "side", ax=axes[1])
    assert ax.name == "3d" and ax.get_subplotspec().colspan.start == 1
    assert len(figure.axes) == 2
    matplotlib.pyplot.close("all")


def test_show_detection_summary():
    corners = numpy.zeros((4, 2))
    detections = {"side": {0: [corners], 3: [corners, corners], 9: [corners], 12: []}, "top": {0: [corners] * 2}}
    ax = phm_display.show_detection_summary(detections)
    side, top = ax.lines
    numpy.testing.assert_allclose(side.get_xdata()[:5], [0, 3, 6, 9, 12])
    numpy.testing.assert_allclose(side.get_ydata()[:5], [1, 2, 0, 1, 0])  # 6: no image, 12: none found
    assert len(side.get_xdata()) == 120
    assert list(top.get_xdata()) == [0] and list(top.get_ydata()) == [2]
    assert list(ax.get_yticks()) == [0, 1, 2]
    assert [t.get_text() for t in ax.get_legend().get_texts()] == ["side: 4 images, every 3 degrees", "top: 1 image"]
    matplotlib.pyplot.close("all")


def test_show_camera_pose():
    from openalea.phenomenal.calibration import CalibrationSolver
    from openalea.phenomenal.calibration.object import CalibrationCamera, CalibrationFrame

    camera = CalibrationCamera()
    camera._width_image, camera._height_image, camera._focal_length_x, camera._aspect_ratio = 100, 80, 1000, 1
    camera._pos_x, camera._pos_y, camera._pos_z, camera._rot_x, camera._rot_y, camera._rot_z = 0, -500, 0, 0, 0, 0
    board = CalibrationFrame.from_tuple((0, 0, 0, 0, 0, 0))
    points = numpy.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]], dtype=float)
    above = CalibrationCamera.from_json(dict(vars(camera), _pos_y=0, _pos_z=2000))
    placed = CalibrationSolver(cameras={"side": camera, "top": above}, targets={"south": board}, target_points={"south": points},
                               reference_camera="side")
    ax = phm_display.show_camera_pose(placed, board_tracks())
    assert ax.get_title() == "seen from above (reference camera: side)"
    assert [t.get_text() for t in ax.get_legend().get_texts()] == ["chessboard south"]
    assert [line.get_color() for line in ax.lines[:2]] == ["k", "grey"]  # the reference camera in black
    assert ax.lines[2].get_color() == "C0"  # south: the first board declared

    unplaced = CalibrationSolver(cameras={"side": CalibrationCamera()}, reference_camera="side")
    unplaced._cameras["side"]._focal_length_x = 1000
    ax = phm_display.show_camera_pose(unplaced)
    assert ax.get_title() == "side: not placed" and "not placed" in ax.texts[0].get_text()
    ax = phm_display.show_camera_pose(unplaced, board_tracks())  # rotation 0: track 0 only
    assert ax.get_title() == "side: not placed, its frame (rotation 0: 1 chessboard(s))"
    assert [t.get_text() for t in ax.get_legend().get_texts()][0].startswith("chessboard south (track 0), at ")
    matplotlib.pyplot.close("all")
