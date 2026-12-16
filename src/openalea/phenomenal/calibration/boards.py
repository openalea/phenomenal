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
Declaring, finding and tracking Chessboards on calibration images
=================================================================

This is the first step of a turntable calibration, allowing to extract `BoardTracks` from images.

The module implements 4 main algorithms, that use simple python objects as input:

1. :func:`detect_checkerboards`: corners detection of multiple chessboards on an image (based on OpenCV).
2. :func:`track`: link the detections found at successive rotations.
3. :func:`estimate_focal_length`: estimate the focal length, from the tracked detections [1]_.
4. :func:`name_tracks`: names the tracks using hints declared with the boards

It also provides macros that use and produce phenomenal objects (`Board` and `BoardTracks`, in the module
`object`):
 :func:`detect_boards` finds the corners from images and Board declarations
 :func:`track_boards` links them from one image to the next, estimates the focal length of each camera and tries to name
   them.

It also provides the second step, for one camera: :func:`calibrate_camera` (or :func:`calibrate_cameras` for all
of them) finds the axis of rotation, the camera and the chessboards in 3D from a `BoardTracks` (with the algorithms
of the module `turntable`), as a `CalibrationSolver` of the camera alone. A camera with a single image, or whose
chessboards do not tell the axis, only gets its focal length (a `CalibrationCamera` that is not placed).

Hints will be used to control calibration steps and automatise calibration assembly. They are declared at `Board`
 instantiation, and refer to what is seen on the calibration images of a camera:

- ``seen``: ``{camera: rotation}``, a rotation (degrees) of the turntable at which the chessboard is seen by the camera
  (and no other chessboard of the same shape);
- ``cardinal``: ``{camera: direction}``, where the chessboard is on the image taken before turntable rotates (angle 0):
  ``'top'``, ``'bottom'``,``'left'``, ``'right'``, or a corner as ``'top-left'``. ``{camera: (direction, rotation)}`` for
  the image after another rotation;
- ``level``: ``{camera: level}``, the height of the chessboard on the images of the camera, relative to the other
  chessboards: ``'top'``, ``'middle'``, ``'bottom'``, or a rank counted from the top (0: highest).

A hint is only used if it is clear: otherwise a warning tells why, and the chessboards are named
later, by the positions found in 3D (a chessboard left alone gets the name left).

References
----------
.. [1] Zhang, Z. (2000). A flexible new technique for camera calibration. IEEE Transactions on
   Pattern Analysis and Machine Intelligence 22, 1330-1334.
"""
# ==============================================================================
import itertools
import json
import warnings

import cv2
import numpy

from .object import DIRECTIONS, BoardTracks, CalibrationCamera

__all__ = [
    "board_points",
    "calibrate_camera",
    "calibrate_cameras",
    "corner_orders",
    "detect_boards",
    "detect_checkerboards",
    "detections_from_tracks",
    "dump_detections",
    "estimate_focal_length",
    "front_corners",
    "load_detections",
    "name_tracks",
    "track",
    "track_boards",
]


# ------------------------------------------------------------------------------
# algorithms: detection


def _contour(corners, corners_w, corners_h):
    pts = corners[:,0,:].reshape((corners_h, corners_w, 2)).astype(int)
    return numpy.array((pts[0, 0, :], pts[0, -1, :], pts[-1, -1, :], pts[-1, 0, :]))


def detect_checkerboards(image, corners_w, corners_h, recursive=False, max_items=2):
    """Find chessboard corners , with recursive search for multiple chessboard on a single image

    Args:
        image: numpy array of pixel intensities (rgb_color or grayscale)
        corners_w: the number of corners (intersections of cheesboard squares) along chessboard width
        corners_h: the number of corners (intersections of cheesboard squares) along chessboard height
        recursive: should we recursively apply the search ?

    Returns:
        a list of pixel coordinates of corners for each chessboard found
    """
    if len(image.shape) == 3:
        image = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)

    shape = (corners_w, corners_h)

    corners = []
    found = True

    while found:
        try:
            found, _corners = cv2.findChessboardCorners(
                image,
                shape,
                flags=cv2.CALIB_CB_ADAPTIVE_THRESH +
                      cv2.CALIB_CB_NORMALIZE_IMAGE)

            if found:
                # (n, 2) with OpenCV 5, (n, 1, 2) before
                _corners = _corners.reshape(-1, 1, 2)
                cv2.cornerSubPix(
                    image, _corners, (11, 11), (-1, -1),
                    criteria=(cv2.TERM_CRITERIA_EPS +
                              cv2.TERM_CRITERIA_MAX_ITER, 30, 0.001))
                corners.append(_corners)
                print(f'{corners_w}x{corners_h} checkerboard found (x{len(corners)})')

                if recursive:
                    mask = numpy.zeros_like(image)
                    contour = _contour(_corners, corners_w=corners_w, corners_h=corners_h)
                    cv2.fillPoly(mask, pts=[contour], color=255)
                    image = cv2.bitwise_and(image, image, mask=cv2.bitwise_not(mask))

        except cv2.error:
            found = False

        if not recursive:
            break

        if len(corners) == max_items:
            break

    return corners


# ------------------------------------------------------------------------------
# algorithms: corners, tracks and focal length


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
    """Focal length of a camera, from several views of a flat target (Zhang's method: see the module)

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


# ------------------------------------------------------------------------------
# functions on the objects


def detect_boards(images, boards):
    """Find the corners of the chessboards declared on the images of cameras (OpenCV)

    Parameters
    ----------
    images : dict
        {camera: {rotation: image}}, the images (arrays, or paths of files) taken after rotations
        (degrees) of the turntable
    boards : list of Board

    Returns
    -------
    detections, image_sizes
        {camera: {rotation: [corners, ...]}} the corners (u, v) of the chessboards found, in no
        order and from any end, and {camera: (width, height)}
    """
    shapes = {}
    for board in boards:
        shapes[board.shape] = shapes.get(board.shape, 0) + 1
    detections, image_sizes = {}, {}
    for camera, views in images.items():
        detections[camera] = {}
        for rotation, image in views.items():
            if isinstance(image, str) or hasattr(image, "__fspath__"):
                image = cv2.imread(str(image), cv2.IMREAD_GRAYSCALE)
            image_sizes[camera] = (image.shape[1], image.shape[0])
            found = []
            for shape, number in shapes.items():
                corners = detect_checkerboards(image, *shape, recursive=number > 1, max_items=number)
                found += [c.reshape(-1, 2) for c in corners]
            detections[camera][rotation] = found
    return detections, image_sizes


def _nearest(rotations, rotation):
    """The rotation of rotations closest to rotation (degrees, modulo 360), and its distance"""
    distances = [abs((r - rotation + 180) % 360 - 180) for r in rotations]
    k = int(numpy.argmin(distances))
    return rotations[k], distances[k]


def _angle(a, b):
    """Angle (degrees) between two vectors of the image"""
    norm = numpy.linalg.norm(a) * numpy.linalg.norm(b)
    if norm == 0:
        return 180.0
    return float(numpy.degrees(numpy.arccos(numpy.clip(numpy.dot(a, b) / norm, -1, 1))))


def name_tracks(camera, tracks, shapes, boards, image_size, min_views=3, max_step=None):
    """Which declared chessboards each track of a camera can be, from their shape and the hints

    Parameters
    ----------
    camera : str
        name of the camera, as in the hints of the boards
    tracks : list of dict
        [{rotation: corners}, ...] (see :func:`track`)
    shapes : list of (int, int)
        shape of the chessboards of each track
    boards : list of Board
    image_size : (int, int)
        width and height of the images
    min_views : int
        tracks shorter than this are not used by the level hints (unless the camera has fewer
        images)
    max_step : float, optional
        maximal distance (degrees) between the rotation of a hint and that of an image. By
        default, 1.5 times the usual step between images

    Returns
    -------
    list of list of str
        for each track, the names of the chessboards it can be: one if it is known. A warning
        tells the hints that are not clear enough to be used. A contradiction between hints
        raises a ValueError.
    """
    boards = list(boards)
    shapes = [tuple(s) for s in shapes]
    candidates = [[b.name for b in boards if b.shape == s] for s in shapes]
    rotations = sorted({r for t in tracks for r in t})
    if max_step is None:
        max_step = 1.5 * numpy.median(numpy.diff(rotations)) if len(rotations) > 1 else 0
    named = {}  # track: (name, hint)

    def assign(k, name, hint):
        if named.get(k, (name,))[0] != name:
            raise ValueError(f"camera {camera}: track {k} is {named[k][0]} by its {named[k][1]} hint, and {name} "
                             f"by its {hint} hint")
        named[k] = (name, hint)

    def image_at(rotation, what):
        """Rotation of the image closest to a rotation, or None (with a warning) if too far"""
        if len(rotations) == 0:
            return None
        nearest, distance = _nearest(rotations, rotation)
        if distance > max_step:
            warnings.warn(f"camera {camera}: no image at {rotation:g} degrees for the {what}", stacklevel=3)
            return None
        return nearest

    # seen: the only chessboard of its shape on an image
    for board in boards:
        if camera not in board.seen:
            continue
        rotation = image_at(board.seen[camera], f"seen hint of {board.name}")
        if rotation is None:
            continue
        there = [k for k, t in enumerate(tracks) if rotation in t and board.name in candidates[k]]
        if len(there) == 1:
            assign(there[0], board.name, "seen")
        else:
            warnings.warn(f"camera {camera}: {len(there)} chessboards like {board.name} at {rotation:g} degrees: "
                          "its seen hint is not used", stacklevel=2)

    # cardinal: relative positions on one image
    groups = {}
    for board in boards:
        if camera in board.cardinal:
            direction, rotation = board.cardinal[camera]
            groups.setdefault((board.shape, rotation), []).append((board, direction))
    for (shape, rotation), hinted in groups.items():
        names = ", ".join(b.name for b, _ in hinted)
        rotation = image_at(rotation, f"cardinal hints of {names}")
        if rotation is None:
            continue
        present = [k for k, t in enumerate(tracks) if rotation in t and shapes[k] == shape]
        if len(present) < len(hinted):
            warnings.warn(f"camera {camera}: {len(present)} chessboards like {names} at {rotation:g} degrees: "
                          "their cardinal hints are not used", stacklevel=2)
            continue
        centres = {k: tracks[k][rotation].mean(axis=0) for k in present}
        if len(present) > 1:
            reference = numpy.mean(list(centres.values()), axis=0)
        else:
            reference = numpy.array(image_size, dtype=float) / 2
        choices = []
        for chosen in itertools.permutations(present, len(hinted)):
            angles = [_angle(centres[k] - reference, DIRECTIONS[d]) for k, (_, d) in zip(chosen, hinted)]
            choices.append((sum(angles), max(angles), chosen))
        choices.sort(key=lambda c: c[0])
        total, worst, chosen = choices[0]
        if worst > 90 or (len(choices) > 1 and choices[1][0] - total < 30):
            warnings.warn(f"camera {camera}: the positions of {names} on the image at {rotation:g} degrees do not "
                          "match their cardinal hints clearly: they are not used", stacklevel=2)
            continue
        for k, (board, _) in zip(chosen, hinted):
            assign(k, board.name, "cardinal")

    # level: heights on the images
    groups = {}
    for board in boards:
        if camera in board.level:
            groups.setdefault(board.shape, []).append(board)
    shortest = min(min_views, len(rotations))
    for shape, hinted in groups.items():
        names = ", ".join(b.name for b in hinted)
        long = [k for k, t in enumerate(tracks) if shapes[k] == shape and len(t) >= shortest]
        heights = {k: numpy.mean([c[:, 1].mean() for c in tracks[k].values()]) for k in long}
        sizes = [numpy.ptp(c[:, 1]) for k in long for c in tracks[k].values()]
        levels = []
        for k in sorted(long, key=heights.get):
            if levels and heights[k] - heights[levels[-1][-1]] <= 0.25 * numpy.median(sizes):
                levels[-1].append(k)
            else:
                levels.append([k])
        if len(levels) < len(hinted):
            warnings.warn(f"camera {camera}: the chessboards like {names} are at {len(levels)} heights on the "
                          "images: their level hints are not used", stacklevel=2)
            continue
        ranks = {}
        for board in hinted:
            value = board.level[camera]
            if value == "middle" and len(levels) % 2 == 0:
                rank = None
            else:
                rank = {"top": 0, "middle": len(levels) // 2, "bottom": len(levels) - 1}.get(value, value)
            if rank is None or not 0 <= rank < len(levels):
                warnings.warn(f"camera {camera}: no level {value} among {len(levels)}: the level hint of "
                              f"{board.name} is not used", stacklevel=2)
                continue
            if rank in ranks.values():
                raise ValueError(f"camera {camera}: two chessboards at the level {value}")
            ranks[board.name] = rank
        for name, rank in ranks.items():
            level = levels[rank]
            if any(tracks[i].keys() & tracks[j].keys() for i, j in itertools.combinations(level, 2)):
                warnings.warn(f"camera {camera}: several chessboards at the level of {name}: its level hint is not "
                              "used", stacklevel=2)
                continue
            for k in level:
                assign(k, name, "level")

    for k, (name, hint) in named.items():
        if name not in candidates[k]:
            raise ValueError(f"camera {camera}: track {k} cannot be {name} (its {hint} hint): shape")
        candidates[k] = [name]
    # tracks seen at the same time as a named one are other chessboards
    changed = True
    while changed:
        changed = False
        for k, names in enumerate(candidates):
            if len(names) != 1:
                continue
            for j, others in enumerate(candidates):
                if j != k and shapes[j] == shapes[k] and tracks[j].keys() & tracks[k].keys() and names[0] in others:
                    if len(others) == 1:
                        raise ValueError(f"camera {camera}: tracks {k} and {j}, seen at the same time, are both "
                                         f"{names[0]}")
                    others.remove(names[0])
                    changed = True
    return candidates


def track_boards(detections, image_sizes, boards, min_views=3, max_step=None):
    """From the corners found on the images to the tracks of the chessboards, with no 3D

    For each camera, the detections are linked from one image to the next (:func:`track`),
    the focal length is estimated from the tracks (:func:`estimate_focal_length`: a single
    chessboard, turning, is enough), and the tracks are named with the hints of the boards
    (:func:`name_tracks`).

    Parameters
    ----------
    detections : dict
        {camera: {rotation: [corners, ...]}}, the corners (u, v) of the chessboards found on the
        image of a camera after a rotation (degrees) of the turntable, in any order and from any
        end (see detect_boards)
    image_sizes : dict
        {camera: (width, height)}
    boards : list of Board
        the chessboards declared
    min_views : int
        the focal length is estimated on the tracks of at least min_views images, if there are
        any (a single image with several chessboards is enough otherwise)
    max_step : float, optional
        maximal rotation (degrees) between two successive detections of a track (see
        :func:`track`)

    Returns
    -------
    BoardTracks
    """
    boards = list(boards)
    tracked = BoardTracks(boards)
    shapes = {}
    for board in boards:
        number = board.shape[0] * board.shape[1]
        if shapes.get(number, board.shape) != board.shape:
            raise ValueError(f"chessboards of shapes {shapes[number]} and {board.shape} have as many corners")
        shapes[number] = board.shape
    for camera, views in detections.items():
        tracks, track_shapes = [], []
        for number, shape in shapes.items():
            some = {r: [c for c in found if numpy.size(c) == 2 * number] for r, found in views.items()}
            found = track(some, shape, max_step)
            tracks += found
            track_shapes += [shape] * len(found)
        if len(tracks) == 0:
            raise ValueError(f"camera {camera}: no chessboard found")
        order = sorted(range(len(tracks)), key=lambda k: -len(tracks[k]))
        tracks, track_shapes = [tracks[k] for k in order], [track_shapes[k] for k in order]
        used = [k for k, t in enumerate(tracks) if len(t) >= min_views] or range(len(tracks))
        corners, points = [], []
        for k in used:
            for c in _some(tracks[k], 50).values():
                corners.append(c)
                points.append(board_points(1, track_shapes[k]))  # the size of the squares does not matter
        focal_length = estimate_focal_length(corners, points, image_sizes[camera])
        candidates = name_tracks(camera, tracks, track_shapes, boards, image_sizes[camera], min_views, max_step)
        tracked.add_camera(camera, image_sizes[camera], focal_length, tracks, candidates)
    return tracked


# ------------------------------------------------------------------------------
# step 2: one camera


def _focal_only(board_tracks, camera):
    """A CalibrationCamera with the image size and the focal length of a camera, not placed"""
    placed = CalibrationCamera()
    placed._width_image, placed._height_image = board_tracks.image_size(camera)
    placed._focal_length_x, placed._aspect_ratio = board_tracks.focal_length(camera), 1
    return placed


def calibrate_camera(board_tracks, camera, clockwise=True, min_views=3, tolerance=0.25, max_error=1,
                     max_obliquity=None, seed=0):
    """Calibrate one camera from the tracks of the chessboards turning in front of it

    See `turntable.calibrate_turntable` for the steps and the parameters. The chessboards found
    get the names of the boards declared, from the names of their tracks: a chessboard none of
    whose tracks is named gets the name left, if there is only one. Others keep a number.

    Parameters
    ----------
    board_tracks : BoardTracks
    camera : str
        name of the camera

    Returns
    -------
    calibration, rejected
        a `CalibrationSolver` of the camera alone, that defines the world frame (see
        `Calibration`), and the list of the (rotation, track) of the detections that fit no
        chessboard. If the images do not tell the axis of rotation (a single image, for example),
        the calibration is a `CalibrationCamera` with the focal length of board_tracks only, not
        placed, and nothing is rejected.
    """
    shape, square_size = board_tracks.model()
    tracks = board_tracks.tracks(camera)
    if all(len(t) < min_views for t in tracks):  # a single image, for example
        return _focal_only(board_tracks, camera), []
    try:
        from .turntable import calibrate_turntable

        solver, rejected, chessboards = calibrate_turntable(
            tracks, board_tracks.focal_length(camera), board_tracks.image_size(camera), square_size, shape,
            clockwise, name=camera, min_views=min_views, tolerance=tolerance, max_error=max_error,
            max_obliquity=max_obliquity, seed=seed,
        )
    except ValueError as error:
        warnings.warn(f"camera {camera}: {error}: only its focal length is known", stacklevel=2)
        return _focal_only(board_tracks, camera), []

    names = {}
    for k, name in enumerate(board_tracks.names(camera)):
        if name is None or k not in chessboards:
            continue
        target = chessboards[k]
        if names.get(target, name) != name:
            raise ValueError(f"camera {camera}: one chessboard has tracks named {names[target]} and {name}")
        names[target] = name
    for name in set(names.values()):
        if list(names.values()).count(name) > 1:
            raise ValueError(f"camera {camera}: two chessboards have tracks named {name}")
    unnamed = [t for t in solver._targets if t not in names]
    left = [b for b in board_tracks.boards if b not in names.values()]
    if len(unnamed) == 1 and len(left) == 1:
        names[unnamed[0]] = left[0]
    elif unnamed and left:
        warnings.warn(f"camera {camera}: chessboards {unnamed} are not named (no hint tells which of "
                      f"{', '.join(left)} they are)", stacklevel=2)
    solver.rename_targets(names)
    return solver, rejected


def calibrate_cameras(board_tracks, **kwargs):
    """calibrate_camera for all the cameras

    Parameters
    ----------
    board_tracks : BoardTracks
    kwargs : parameters of calibrate_camera

    Returns
    -------
    calibrations, rejected
        {camera: calibration} (see calibrate_camera) and the list of the (camera, rotation, track)
        of the detections that fit no chessboard
    """
    calibrations, rejected = {}, []
    for camera in board_tracks.cameras:
        calibrations[camera], wrong = calibrate_camera(board_tracks, camera, **kwargs)
        rejected += [(camera, r, k) for r, k in wrong]
    return calibrations, rejected
