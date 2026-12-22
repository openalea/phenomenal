# -*- python -*-
#
#       Copyright INRIA - CIRAD - INRA
#
#       Distributed under the Cecill-C License.
#       See accompanying file LICENSE.txt or copy at
#           http://www.cecill.info/licences/Licence_CeCILL-C_V1-en.html
#
# ==============================================================================
"""
Identification - which detection is which chessboard
=====================================================

A detection is a chessboard whose projection, by a layout or a calibration, is close to it: on
each image, detections and chessboards are paired, the closest first, and the corners of a
detection put in the order of the chessboard. A detection close to no projection is rejected (a
wrong rotation, or a wrong detection). The layout of one camera (module `turntable`) uses it to
merge its tracks and report on them; placing a camera with the others and the bundle adjustment
will use it the same way.
"""
# ==============================================================================
import numpy

from .boards import _spacing, corner_orders, front_corners

__all__ = ["identify"]

# ------------------------------------------------------------------------------


def _distances(calibration, name, image_points):
    """Mean distances (pixels) between the corners of each image and their projections, for all the images"""
    return [
        numpy.linalg.norm(calibration.get_target_projected(name, k, r) - numpy.reshape(uv, (-1, 2)), axis=1).mean()
        for k, views in image_points.items() for r, uv in views.items()
    ]


def identify(detections, projections, shape, tolerance=0.25):
    """Find which chessboard is which, and the order of their corners, from their expected positions

    Args:
        detections: a {rotation: [corners, ...], ...} dict of the corners of each chessboard found
            by one camera
        projections: a {rotation: {board: corners, ...}, ...} dict of the expected corners, in
            the order of `board_points`
        shape: number of corners along the width and the height of the chessboards
        tolerance: maximal mean distance between detected and expected corners, relative to the
            distance between two corners on the image

    Returns:
        found: a {board: {rotation: corners}} dict, with corners in the order of the projections
        rejected: the list of the (rotation, index) of the detections that are far from all
            projections
        assigned: a {(rotation, index): board} dict, which detection is which chessboard (to
            follow a detection back to its track)
        distances: a {(rotation, index): (board, pixels, squares)} dict, the mean distance
            between the corners of each detection and the projection of its chessboard, in pixels
            and relative to the distance between two corners on the image (the one compared to
            tolerance). For a rejected detection, the chessboard is the closest one (None if no
            chessboard is projected on its image)
    """
    found, rejected, assigned, distances = {}, [], {}, {}
    for rotation in sorted(detections):
        choices = []
        boards = [front_corners(c, shape) for c in detections[rotation]]
        for i, board in enumerate(boards):
            spacing = _spacing(board, shape)
            for name, uv in projections.get(rotation, {}).items():
                for order in corner_orders(shape):
                    pixels = numpy.linalg.norm(board[order] - uv, axis=1).mean()
                    choices.append((pixels / spacing, pixels, i, name, order))
        choices.sort(key=lambda c: c[0])
        used_boards, used_names = set(), set()
        for error, pixels, i, name, order in choices:
            if error < tolerance and i not in used_boards and name not in used_names:
                found.setdefault(name, {})[rotation] = boards[i][order]
                assigned[rotation, i] = name
                distances[rotation, i] = (name, float(pixels), float(error))
                used_boards.add(i)
                used_names.add(name)
        for i in range(len(boards)):
            if i not in used_boards:
                rejected.append((rotation, i))
                closest = next((c for c in choices if c[2] == i), None)  # choices are sorted
                distances[rotation, i] = (None, None, None) if closest is None else (
                    closest[3], float(closest[1]), float(closest[0]))
    return found, rejected, assigned, distances


def _identify(calibration, name, detections, shape, tolerance):
    """Identify the detections of a camera by the projections of the targets of a calibration

    Returns found, rejected and assigned (see identify), not the distances
    """
    projections = {
        r: {k: calibration.get_target_projected(name, k, r) for k in calibration._targets}
        for r, boards in detections.items()
        if len(boards) > 0
    }
    return identify(detections, projections, shape, tolerance)[:3]


def _chessboards_of_tracks(assigned, owners):
    """{track: chessboard}: each track is the chessboard that most of its detections are

    Args:
        assigned: {(rotation, index): chessboard} of the detections identified (see identify)
        owners: {rotation: [track, ...]}, the track of each detection
    """
    votes = {}
    for (r, i), target in assigned.items():
        votes.setdefault(owners[r][i], []).append(target)
    return {k: max(set(v), key=v.count) for k, v in votes.items()}
