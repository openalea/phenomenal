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
Chessboards declared, and found on the images of cameras
========================================================

The functions that do the steps of a turntable calibration with its objects (`Board` and
`BoardTracks`, in the module `object`; the algorithms, with plain inputs, are in the module
`turntable`):

1. from the images to a `BoardTracks`, without any 3D: :func:`detect_boards` finds the
   corners of the chessboards declared (`Board`) on the images, and :func:`track_boards`
   links them from one image to the next, estimates the focal length of each camera and names
   the tracks with the hints given with the boards (:func:`name_tracks`);
2. the calibration of the cameras, which starts from a `BoardTracks`.

Chessboards that look the same (same shape) cannot be told apart on the images: hints, given
when the chessboards are declared, tell which is which. They all refer to what is seen on the
images of a camera:

- ``seen``: ``{camera: rotation}``, a rotation (degrees) at which the camera sees the chessboard
  (and no other chessboard of the same shape);
- ``cardinal``: ``{camera: direction}``, where the chessboard is on the image taken after no
  rotation, relative to the other chessboards of the same shape: ``'top'``, ``'bottom'``,
  ``'left'``, ``'right'``, or a corner as ``'top-left'``. ``{camera: (direction, rotation)}`` for
  the image after another rotation;
- ``level``: ``{camera: level}``, the height of the chessboard on the images of the camera
  (they hardly change as the turntable turns), relative to the other chessboards of the same
  shape: ``'top'``, ``'middle'``, ``'bottom'``, or a rank counted from the top (0: highest).

A hint is only used if it is clear: otherwise a warning tells why, and the chessboards are named
later, by the positions found in 3D (a chessboard left alone gets the name left).
"""
# ==============================================================================
import itertools
import warnings

import cv2
import numpy

from .object import DIRECTIONS, BoardTracks
from .turntable import _some, board_points, estimate_focal_length, track

__all__ = [
    "detect_boards",
    "name_tracks",
    "track_boards",
]

# ------------------------------------------------------------------------------
# 1. images to tracks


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
    from .chessboard import detect_checkerboards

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
        [{rotation: corners}, ...] (see `turntable.track`)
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

    For each camera, the detections are linked from one image to the next (`turntable.track`),
    the focal length is estimated from the tracks (`turntable.estimate_focal_length`: a single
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
        `turntable.track`)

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
# 2. one camera
