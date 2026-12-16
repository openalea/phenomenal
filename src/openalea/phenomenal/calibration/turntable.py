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
Chessboards on a turntable, seen by one camera
==============================================

What the images of one fixed camera tell, when chessboards turn in front of it by known angles,
on the images alone: the tracks of the chessboards, and the focal length of the camera. The
functions take plain inputs (arrays, dicts of rotations): the module `boards` uses them on its
objects (`Board`, `BoardTracks`).

Nothing is assumed on the position of the camera and chessboards. The chessboards are all the
same, and rigid.

1. :func:`track`: link the chessboards found at successive rotations.
2. :func:`estimate_focal_length`: the focal length, from the views of the flat chessboards [1]_.
   One chessboard is enough, if it is seen in several orientations.

References
----------
.. [1] Zhang, Z. (2000). A flexible new technique for camera calibration. IEEE Transactions on
   Pattern Analysis and Machine Intelligence 22, 1330-1334.
"""
# ==============================================================================
import json
import warnings

import cv2
import numpy

__all__ = [
    "board_points",
    "corner_orders",
    "detections_from_tracks",
    "dump_detections",
    "estimate_focal_length",
    "front_corners",
    "load_detections",
    "track",
]

# ------------------------------------------------------------------------------
# chessboards


def dump_detections(filename, detections, image_sizes):
    """Save the corners of the chessboards found on the images of several cameras (JSON)

    Args:
        filename: path of the file
        detections: {camera: {rotation: [corners, ...]}}, the corners of the chessboards found on
            the image of a camera after a rotation (degrees) of the turntable
        image_sizes: {camera: (width, height)}
    """
    saved = {
        camera: {
            "image_size": [int(x) for x in image_sizes[camera]],
            "detections": {
                str(rotation): [numpy.asarray(c, dtype=float).reshape(-1, 2).tolist() for c in boards]
                for rotation, boards in views.items()
            },
        }
        for camera, views in detections.items()
    }
    with open(filename, "w") as output_file:
        json.dump(saved, output_file)


def load_detections(filename):
    """Corners of chessboards saved with dump_detections

    Returns:
        ({camera: {rotation: [corners, ...]}}, {camera: (width, height)}), with the rotations in
        increasing order and corners as arrays of (u, v)
    """
    with open(filename) as input_file:
        saved = json.load(input_file)
    detections, image_sizes = {}, {}
    for camera, content in saved.items():
        image_sizes[camera] = tuple(content["image_size"])
        views = {float(r): [numpy.array(c) for c in boards] for r, boards in content["detections"].items()}
        detections[camera] = {
            int(r) if r.is_integer() else r: views[r] for r in sorted(views)
        }
    return detections, image_sizes


def _rotation_key(rotation):
    rotation = float(rotation)
    return int(rotation) if rotation.is_integer() else rotation


def _detections_and_tracks(tracks):
    """{rotation: [corners, ...]} of all the detections of tracks, and {rotation: [track, ...]}"""
    detections, owners = {}, {}
    for k, links in enumerate(tracks):
        for rotation, corners in links.items():
            detections.setdefault(rotation, []).append(corners)
            owners.setdefault(rotation, []).append(k)
    rotations = sorted(detections)
    return {r: detections[r] for r in rotations}, {r: owners[r] for r in rotations}


def detections_from_tracks(tracks):
    """The detections of tracks, image by image

    Args:
        tracks: a list of {rotation: corners} tracks

    Returns:
        {rotation: [corners, ...]}, with the rotations in increasing order and, at each rotation,
        the corners of the tracks in the order of the list
    """
    return _detections_and_tracks(tracks)[0]


def board_points(square_size, shape):
    """Corners of a chessboard in its own frame

    The origin is the centre of the chessboard, x is along its width (left to right), y along its
    height (bottom to top) and z is normal to it. Corners are line by line, from top left to
    bottom right (as `Chessboard.get_corners_local_3d`).

    Args:
        square_size: distance between two corners
        shape: number of corners along the width and the height

    Returns:
        an array (width * height, 3)
    """
    width, height = shape
    x, y = numpy.meshgrid(numpy.arange(width), numpy.arange(height)[::-1])
    points = numpy.column_stack([x.ravel(), y.ravel(), numpy.zeros(x.size)]) * square_size
    return points - (width * square_size / 2.0, height * square_size / 2.0, 0)


def corner_orders(shape):
    """The orders in which corners can be detected, if nothing is known on the position of the chessboard

    Returns:
        a list of index arrays: two for a rectangular chessboard, that can be detected from one end
        or from the other, four for a square one. The first one is the identity
    """
    width, height = shape
    index = numpy.arange(width * height).reshape(height, width)
    turns = range(4) if width == height else (0, 2)
    return [numpy.rot90(index, k).ravel() for k in turns]


def front_corners(corners, shape):
    """Detected corners, line by line and from left to right for an observer facing the chessboard

    Detectors can also list them from right to left. The line that is first is not changed.

    Returns:
        an array of (u, v)
    """
    width, height = shape
    corners = numpy.asarray(corners, dtype=float).reshape(height, width, 2)
    xu, xv = (corners[:, -1] - corners[:, 0]).mean(axis=0)
    yu, yv = (corners[-1] - corners[0]).mean(axis=0)
    if xu * yv - xv * yu < 0:
        corners = corners[:, ::-1]
    return corners.reshape(-1, 2)


def _spacing(corners, shape):
    """Mean distance between two neighbour corners on an image"""
    width, height = shape
    lines = numpy.asarray(corners, dtype=float).reshape(height, width, 2)
    return numpy.linalg.norm(numpy.diff(lines, axis=1), axis=-1).mean()


def track(detections, shape, max_step=None, max_move=0.5):
    """Link the chessboards detected by one camera at successive rotations

    Nothing is known on the position of the chessboards: several identical ones can be on the
    images.

    Args:
        detections: a {rotation: [corners, ...], ...} dict of the corners of each chessboard found
        shape: number of corners along the width and the height of the chessboards
        max_step: maximal rotation (degrees) between two successive detections of a track. By
            default, 3 times the usual step between images
        max_move: maximal mean displacement of the corners between two detections, relative to
            the size of the chessboard on the image

    Returns:
        a list of {rotation: corners} tracks, the longest first. Corners are in the same order
        along a track. If the images cover a full turn, a track goes on from the last images to
        the first ones: its rotations are then in the order of the track, for example 345 to 357
        then 0 to 117
    """
    orders = corner_orders(shape)
    tracks = []
    rotations = sorted(detections)
    if max_step is None:
        max_step = 3 * numpy.median(numpy.diff(rotations)) if len(rotations) > 1 else 0
    for rotation in rotations:
        candidates = []
        boards = [front_corners(c, shape) for c in detections[rotation]]
        for i, board in enumerate(boards):
            size = numpy.linalg.norm(numpy.ptp(board, axis=0))
            for j, links in enumerate(tracks):
                last = next(reversed(links))
                if rotation - last > max_step:
                    continue
                for order in orders:
                    move = numpy.linalg.norm(board[order] - links[last], axis=1).mean()
                    if move < max_move * size:
                        candidates.append((move, i, j, order))
        used_boards, used_tracks = set(), set()
        for _, i, j, order in sorted(candidates, key=lambda c: c[0]):
            if i not in used_boards and j not in used_tracks:
                tracks[j][rotation] = boards[i][order]
                used_boards.add(i)
                used_tracks.add(j)
        tracks += [{rotation: b} for i, b in enumerate(boards) if i not in used_boards]
    if len(rotations) > 1 and rotations[0] + 360 - rotations[-1] <= max_step:
        tracks = _join_turn(tracks, orders, max_step, max_move)
    return sorted(tracks, key=len, reverse=True)


def _join_turn(tracks, orders, max_step, max_move):
    """Join the tracks that end at the last images of a full turn to those that start at the first ones"""
    joins = []
    for i, end in enumerate(tracks):
        last = next(reversed(end))
        size = numpy.linalg.norm(numpy.ptp(end[last], axis=0))
        for j, start in enumerate(tracks):
            first = next(iter(start))
            # tracks that overlap (one around the whole turn) are not the same chessboard
            if first + 360 - last > max_step or next(reversed(start)) >= next(iter(end)):
                continue
            for order in orders:
                move = numpy.linalg.norm(start[first][order] - end[last], axis=1).mean()
                if move < max_move * size:
                    joins.append((move, i, j, order))
    ends, starts = set(), set()
    for _, i, j, order in sorted(joins, key=lambda c: c[0]):
        if i not in ends and j not in starts:
            tracks[i].update((r, c[order]) for r, c in tracks[j].items())
            ends.add(i)
            starts.add(j)
    return [t for k, t in enumerate(tracks) if k not in starts]


def _matrix(focal_length, image_size):
    """Matrix of a perfect pinhole camera, its optical axis at the centre of the image"""
    width, height = image_size
    return numpy.array(
        [[focal_length, 0, width / 2.0], [0, focal_length, height / 2.0], [0, 0, 1.0]]
    )


def _some(views, number):
    """At most `number` of the {rotation: corners} views, evenly distributed"""
    rotations = sorted(views)
    if len(rotations) > number:
        index = numpy.unique(numpy.linspace(0, len(rotations) - 1, number).astype(int))
        rotations = [rotations[i] for i in index]
    return {r: views[r] for r in rotations}


def estimate_focal_length(views, points, image_size):
    """Focal length of a camera, from several views of a flat target [1]_

    The camera is a perfect pinhole (no distortion, square pixels, optical axis at the centre of
    the image). The rotations of the views are not used.

    Args:
        views: a list of arrays of (u, v), the corners of the target on images, in the order of
            points
        points: coordinates of the corners in the frame of the target (z = 0), or a list of them,
            one per view (targets of different shapes)
        image_size: (width, height) of the images

    Returns:
        the focal length (pixels)
    """
    corners = [numpy.asarray(v, dtype=numpy.float32).reshape(-1, 1, 2) for v in views]
    if numpy.ndim(points[0]) == 1:  # one model for all the views
        points = [points] * len(corners)
    points = [numpy.asarray(p, dtype=numpy.float32) for p in points]
    flags = (
        cv2.CALIB_USE_INTRINSIC_GUESS
        | cv2.CALIB_FIX_PRINCIPAL_POINT
        | cv2.CALIB_FIX_ASPECT_RATIO
        | cv2.CALIB_ZERO_TANGENT_DIST
        | cv2.CALIB_FIX_K1
        | cv2.CALIB_FIX_K2
        | cv2.CALIB_FIX_K3
    )
    size = tuple(int(s) for s in image_size)
    start = _matrix(max(size), size)
    _, matrix, _, _, _ = cv2.calibrateCamera(
        points, corners, size, start, numpy.zeros(5), flags=flags
    )
    return float(matrix[0, 0])
