"""Which detection is which chessboard (module identification)"""

import numpy

from openalea.phenomenal.calibration.identification import identify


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
    found, rejected, assigned, distances = identify(detections, projections, shape)
    assert rejected == [(9, 1)]
    assert assigned == {(r, i): name for r in expected if r != 12 for i, name in enumerate("ba") if (r, i) != (9, 1)}
    assert list(found["a"]) == [r for r in expected if r not in (9, 12)]
    assert list(found["b"]) == [r for r in expected if r != 12]
    for target, views in found.items():
        for r, corners in views.items():
            numpy.testing.assert_array_equal(corners, expected[r][target])


    # distances of all the detections, to their chessboard (the closest one if rejected): the
    # projections are 1 pixel away along u and v, the rejected one 7, and corners 10 pixels apart
    assert distances.keys() == {(r, i) for r, boards in detections.items() for i in range(len(boards))}
    for key, (board, pixels, squares) in distances.items():
        if key == (9, 1):
            assert board == "a" and numpy.allclose([pixels, squares * 10], numpy.hypot(7, 7))
        else:
            assert board == assigned[key] and numpy.allclose([pixels, squares * 10], numpy.hypot(1, 1))

    # no projection on an image: nothing to compare with
    found, rejected, assigned, distances = identify({0: detections[0]}, {}, shape)
    assert rejected == [(0, 0), (0, 1)] and distances == {(0, 0): (None, None, None), (0, 1): (None, None, None)}
