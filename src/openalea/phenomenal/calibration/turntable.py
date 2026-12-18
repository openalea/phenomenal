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
Layout of a single camera - tracked corners on a turntable system
==================================================================

What the images of one fixed camera tell in 3D, when chessboards turn in front of it by known
angles: the axis of rotation, where the camera and the chessboards are, which detection is which
chessboard, and which detections do not fit (a wrong rotation, or a wrong detection). It starts
from the tracks of the chessboards and an estimate of the focal length (step 1, module
`boards`), and gives a layout (step 2): a `Calibration` with no fit, the start of the bundle
adjustment, and a report on how well the images tell it. The functions take plain inputs (arrays,
dicts of rotations), except :func:`estimate_camera_layout` (or :func:`estimate_camera_layouts`
for all of them), which uses them on a `BoardTracks` and names the chessboards after its tracks.
A camera with a single image, or whose chessboards do not tell the axis, only gets its focal
length: its layout has the camera, not placed, and no chessboards.

Nothing is assumed on the position of the camera and chessboards. The chessboards are all the
same, and rigid. A camera above the turntable, even on its axis, is handled as one beside it.

The steps, which :func:`turntable_layout` does all at once, are:

1. :func:`estimate_poses` and :func:`estimate_turntable`: the poses of the chessboards on each
   image, and the axis around which they turn [1]_. :func:`rank_solutions` chooses between the
   scene and the scene with depth reversed.
2. :func:`single_camera_layout`: the `Calibration` of the camera and chessboards, before any fit
   (the bundle adjustment [2]_ is the next step).
3. :func:`identify`: each detection is the chessboard whose projection it is close to.

References
----------
.. [1] Fitzgibbon, A. W., Cross, G., Zisserman, A. (1998). Automatic 3D model construction for
   turn-table sequences. 3D Structure from Multiple Images of Large-Scale Environments,
   LNCS 1506, 155-170.
.. [2] Triggs, B., McLauchlan, P. F., Hartley, R. I., Fitzgibbon, A. W. (2000). Bundle
   adjustment - a modern synthesis. Vision Algorithms: Theory and Practice, LNCS 1883, 298-372.
"""
# ==============================================================================
import warnings

import cv2
import numpy

from .frame import Frame
from .object import Calibration, CalibrationCamera, CalibrationFrame
from .boards import _detections_and_tracks, _matrix, _some, _spacing, board_points, corner_orders, front_corners

__all__ = [
    "estimate_camera_layout",
    "estimate_camera_layouts",
    "estimate_poses",
    "estimate_turntable",
    "identify",
    "rank_solutions",
    "single_camera_layout",
    "turntable_layout",
]

# ------------------------------------------------------------------------------
# steps, in the order turntable_layout uses them


def estimate_poses(views, points, focal_length, image_size):
    """The possible poses of a flat target on images

    The image of a small flat target is almost the same for two orientations. Both are
    returned [4]_.

    Args:
        views: a {rotation: array of (u, v)} dict of the corners of the target on images
        points: coordinates of the corners in the frame of the target (z = 0)
        focal_length: focal length of the camera (pixels)
        image_size: (width, height) of the images

    Returns:
        a {rotation: [(rotation_vector, translation_vector), ...]} dict of two poses
        (transformations from the target to the camera), the best first

    References:
        .. [4] Collins, T., Bartoli, A. (2014). Infinitesimal plane-based pose estimation.
           International Journal of Computer Vision 109, 252-286.
    """
    points = numpy.asarray(points, dtype=float)
    matrix = _matrix(focal_length, image_size)
    poses = {}
    for rotation, corners in views.items():
        _, rvecs, tvecs, _ = cv2.solvePnPGeneric(
            points,
            numpy.asarray(corners, dtype=float).reshape(-1, 1, 2),
            matrix,
            numpy.zeros((5, 1)),
            flags=cv2.SOLVEPNP_IPPE,
        )
        poses[rotation] = [(rvecs[0], tvecs[0]), (rvecs[-1], tvecs[-1])]
    return poses


def _rotation(vector):
    return cv2.Rodrigues(numpy.asarray(vector, dtype=float))[0]


def _angle(rotation):
    """Angles of rotation matrices (last two dimensions)"""
    trace = numpy.trace(rotation, axis1=-2, axis2=-1)
    return numpy.arccos(numpy.clip((trace - 1) / 2, -1, 1))


def _alphas(rotations, clockwise):
    """Angles (radians) of rotations of the turntable (degrees), counterclockwise"""
    return numpy.radians(numpy.asarray(rotations, dtype=float)) * (-1 if clockwise else 1)


def estimate_turntable(poses, clockwise=True, tolerance=0.15, trials=100, seed=0):
    """Find the axis of rotation of a turntable from the poses of targets in the frame of a fixed camera

    A fixed camera looking at a turning object is equivalent to a camera turning around a fixed
    object [2]_. In [2]_, the axis and the angles are found from points tracked on the images of
    any object. Here the angles and the shape of the targets are known: two poses of a target
    are enough to get the axis. The axis is chosen among random pairs of poses, as the one that
    explains most of the others [5]_. This discards images whose rotation is wrong and, if
    several solutions are given for a pose, the wrong ones. Targets can be anywhere on the
    turntable.

    Args:
        poses: a {target: {rotation: [(rotation_vector, translation_vector), ...], ...}, ...}
            dict of the possible poses (transformations from target to camera) of the targets,
            for each rotation (degrees) of the turntable (see estimate_poses)
        clockwise: is the turntable rotating clockwise, seen from above?
        tolerance: maximal angle (radians) between a pose and the one expected from the axis
        trials: number of random pairs of poses
        seed: seed of the random trials

    Returns:
        a list of two possible (camera, {target: target}, frame_convention) tuples of Frame, or an
        empty list if the targets do not turn around an axis. Frames are in the world frame that
        the camera defines (see Calibration): the axis of rotation is z and, for a camera beside the
        turntable, the camera is at (0, -distance, 0) ('position' convention). For a camera within
        NEAR_AXIS degrees of the axis, the width of its images is along X+ ('image' convention).

        Seen from far, a scene and the same scene with depth reversed have almost the same
        images, but seem to turn in opposite directions (as the silhouette of a spinning dancer).
        As the direction is known, the reversed scene is a scene with the axis upside down, that
        is the second solution. The right one is the one for which the projections fit best the
        images.

    References:
        .. [5] Fischler, M. A., Bolles, R. C. (1981). Random sample consensus. Communications of
           the ACM 24, 381-395.
    """
    data = []  # per target: rotation angles, rotations and translations (view, solution, ...)
    for views in poses.values():
        alphas = _alphas(list(views), clockwise)
        rotations = numpy.array([[_rotation(r) for r, _ in view] for view in views.values()])
        translations = numpy.array([[numpy.ravel(t) for _, t in view] for view in views.values()])
        data.append((alphas, rotations, translations))

    def explain(axis):
        """Number of views explained by an axis and, per target, orientation before rotation, views, solutions"""
        score, fits = 0, []
        for alphas, rotations, _ in data:
            # orientations before the rotation of the turntable: all the same if the axis is right
            back = numpy.array([_rotation(-a * axis) for a in alphas])[:, None] @ rotations
            candidates = back.reshape(-1, 3, 3)
            errors = _angle(numpy.einsum("vsji,njk->nvsik", back, candidates))
            explained = errors.min(axis=2) < tolerance
            best = numpy.argmax(explained.sum(axis=1))
            score += explained[best].sum()
            fits.append((candidates[best], explained[best], errors[best].argmin(axis=1)))
        return score, fits

    rng = numpy.random.default_rng(seed)
    weights = numpy.array([len(alphas) for alphas, _, _ in data], dtype=float)
    best_score, best_axis = -1, None
    for _ in range(trials):
        alphas, rotations, _ = data[rng.choice(len(data), p=weights / weights.sum())]
        if len(alphas) < 2:
            continue
        i, j = rng.choice(len(alphas), 2, replace=False)
        first, second = (rotations[v, rng.integers(rotations.shape[1])] for v in (i, j))
        turn = cv2.Rodrigues(second @ first.T)[0].ravel()
        angle = numpy.linalg.norm(turn)
        expected = (alphas[j] - alphas[i] + numpy.pi) % (2 * numpy.pi) - numpy.pi
        if min(angle, abs(expected)) < tolerance or abs(angle - abs(expected)) > tolerance:
            continue
        axis = turn / angle * numpy.sign(expected)
        score, _ = explain(axis)
        if score > best_score:
            best_score, best_axis = score, axis
    if best_axis is None:
        return []

    sight = numpy.concatenate([t[:, 0] for _, _, t in data]).mean(axis=0)
    sight /= numpy.linalg.norm(sight)
    reversed_axis = 2 * (best_axis @ sight) * sight - best_axis
    solutions = []
    for axis in (best_axis, reversed_axis):
        camera, targets, convention = _turntable_frames(axis, explain(axis)[1], data)
        solutions.append((camera, dict(zip(poses, targets)), convention))
    return solutions


NEAR_AXIS = 5
"""Inclination (degrees) of a camera below which it is considered on the axis (see Calibration.frame_convention)"""


def _turntable_frames(axis, fits, data):
    """Frames of the camera and targets, given the axis (in the frame of the camera) and the poses explained by it"""
    # position of a target = point of the axis + rotation . radius of the target
    rows, values = [], []
    for k, ((alphas, _, translations), (_, explained, solution)) in enumerate(zip(data, fits)):
        for v in numpy.flatnonzero(explained):
            row = numpy.zeros((3, 3 + 3 * len(data)))
            row[:, :3] = numpy.eye(3)
            row[:, 3 + 3 * k : 6 + 3 * k] = _rotation(alphas[v] * axis)
            rows.append(row)
            values.append(translations[v, solution[v]])
    x = numpy.linalg.lstsq(numpy.concatenate(rows), numpy.concatenate(values), rcond=None)[0]
    point, radii = x[:3], x[3:].reshape(-1, 3)

    # world frame: the origin is the point of the axis at the altitude of the camera
    origin = point - (point @ axis) * axis
    # inclination: angle between the axis and the opposite of the optical axis (z of the camera)
    inclination = numpy.degrees(numpy.arccos(numpy.clip(-axis[2], -1, 1)))
    if inclination < NEAR_AXIS:  # the width of the images is along X+
        convention = "image"
        x_axis = numpy.array([1.0, 0, 0]) - axis[0] * axis
        x_axis /= numpy.linalg.norm(x_axis)
        y_axis = numpy.cross(axis, x_axis)
    else:  # the camera is at (0, -distance, 0)
        convention = "position"
        y_axis = origin / numpy.linalg.norm(origin)
        x_axis = numpy.cross(y_axis, axis)
    world = Frame((x_axis, y_axis, axis), origin)  # in the frame of the camera
    camera = Frame(world.rotation_to_global(), world.local_point((0, 0, 0)))
    targets = [
        Frame(world.local_vec(orientation.T), world.local_point(point + radius))
        for (orientation, _, _), radius in zip(fits, radii)
    ]
    return camera, targets, convention


def rank_solutions(solutions, image_points, points, focal_length, image_size, clockwise=True, ratio=3):
    """Sort the solutions of estimate_turntable, the one whose projections are closest to the corners first

    The right solution explains the images by perspective, the other one by a scene with depth
    reversed, which is only right for a camera infinitely far: its projections are further from the
    corners. For a camera beside the turntable, its chessboards also face the axis, and are seen
    when they are on the far side of the axis.

    For a camera near the axis (frame convention 'image'), the two solutions are often close, but
    the choice does not matter: a fit started from either of them gives the same calibration (on 10
    top cameras of real calibrations). Only cameras beside the turntable get a warning.

    Args:
        solutions: the (camera, {target: target}, frame_convention) solutions of estimate_turntable
        image_points: {target: {rotation: corners}}, for example the views given to estimate_poses
        points: corners of a chessboard in its frame (see board_points)
        focal_length: focal length of the camera (pixels)
        image_size: (width, height) of the images
        clockwise: is the turntable rotating clockwise, seen from above?
        ratio: minimal ratio between the errors of two solutions for a clear choice

    Returns:
        a list of (error, solution), the smallest error first: error is the median distance (pixels)
        between the corners and their projections. A warning is given if the choice is not clear, or
        if the chessboards of the first solution face the axis (beside the turntable)
    """
    ranked = []
    for solution in solutions:
        camera, boards, convention = solution
        layout = single_camera_layout("camera", camera, focal_length, image_size, boards, points, clockwise,
                                      convention)
        errors = _distances(layout, "camera", {k: image_points.get(k, {}) for k in boards})
        ranked.append((float(numpy.median(errors)), solution))
    ranked.sort(key=lambda r: r[0])
    if len(ranked) > 1 and ratio * ranked[0][0] >= ranked[1][0] and ranked[0][1][2] == "position":
        warnings.warn(f"the solutions fit the images almost as well ({ranked[0][0]:.2f} and {ranked[1][0]:.2f} "
                      "pixels): the camera may be too far for its perspective to tell")
    if len(ranked) > 0 and ranked[0][1][2] == "position":
        facing = []
        for board in ranked[0][1][1].values():
            centre = board.global_point(numpy.mean(points, axis=0))
            radius = numpy.hypot(centre[0], centre[1])
            if radius > 0:
                facing.append(board.global_vec((0, 0, 1))[:2] @ centre[:2] / radius)
        if facing and numpy.mean(facing) < 0:
            warnings.warn("the chessboards of the best solution face the axis of rotation, not outwards")
    return ranked


def single_camera_layout(name, camera, focal_length, image_size, boards, points, clockwise=True,
                         frame_convention="position"):
    """The Calibration of one camera, its own reference, from frames (see estimate_turntable)

    Args:
        name: name of the camera
        camera: Frame of the camera, in the world frame
        focal_length: focal length of the camera (pixels)
        image_size: (width, height) of the images
        boards: {target: Frame} of the chessboards, before any rotation
        points: corners of a chessboard in its frame (see board_points)
        clockwise: is the turntable rotating clockwise, seen from above?
        frame_convention: how the camera defines the world frame (see Calibration)

    Returns:
        a Calibration
    """
    calibration_camera = CalibrationCamera()
    calibration_camera.set_frame(camera)
    calibration_camera._width_image, calibration_camera._height_image = image_size
    calibration_camera._focal_length_x, calibration_camera._aspect_ratio = focal_length, 1
    targets = {}
    for k, board in boards.items():
        targets[k] = CalibrationFrame()
        targets[k].set_frame(board)
    return Calibration(
        cameras={name: calibration_camera},
        targets=targets,
        target_points={k: points for k in targets},
        reference_camera=name,
        clockwise_rotation=clockwise,
        frame_convention=frame_convention,
    )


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
    """
    found, rejected, assigned = {}, [], {}
    for rotation in sorted(detections):
        choices = []
        boards = [front_corners(c, shape) for c in detections[rotation]]
        for i, board in enumerate(boards):
            spacing = _spacing(board, shape)
            for name, uv in projections.get(rotation, {}).items():
                for order in corner_orders(shape):
                    error = numpy.linalg.norm(board[order] - uv, axis=1).mean() / spacing
                    if error < tolerance:
                        choices.append((error, i, name, order))
        used_boards, used_names = set(), set()
        for _, i, name, order in sorted(choices, key=lambda c: c[0]):
            if i not in used_boards and name not in used_names:
                found.setdefault(name, {})[rotation] = boards[i][order]
                assigned[rotation, i] = name
                used_boards.add(i)
                used_names.add(name)
        rejected += [(rotation, i) for i in range(len(boards)) if i not in used_boards]
    return found, rejected, assigned


def _identify(calibration, name, detections, shape, tolerance):
    """Identify the detections of a camera by the projections of the targets of a calibration

    Returns found, rejected and assigned (see identify)
    """
    projections = {
        r: {k: calibration.get_target_projected(name, k, r) for k in calibration._targets}
        for r, boards in detections.items()
        if len(boards) > 0
    }
    return identify(detections, projections, shape, tolerance)


# ------------------------------------------------------------------------------
# quality of a layout

FRAGILE = 0.8
"""Identification margin (worst detection / tolerance) above which a layout is said fragile"""

MAX_REJECTED = 0.1
"""Fraction of rejected detections above which a layout gets a warning"""


def _inclination(camera):
    """Angle (degrees) between the optical axis of a camera and the downward vertical"""
    optical = camera.get_frame().axis(2)
    return float(numpy.degrees(numpy.arccos(numpy.clip(-optical[2], -1, 1))))


def _quality(layout, name, ranked, found, detections, shape, tolerance, rejected, messages):
    """The quality report of the layout of one camera (see turntable_layout)"""
    camera = layout._cameras[name]
    margin = 0.0
    for k, views in found.items():
        for r, corners in views.items():
            error = numpy.linalg.norm(corners - layout.get_target_projected(name, k, r), axis=1).mean()
            margin = max(margin, error / _spacing(corners, shape) / tolerance)
    n_detections = sum(len(boards) for boards in detections.values())
    n_identified = sum(len(views) for views in found.values())
    errors = _distances(layout, name, found)
    report = {
        "status": "ok",
        "placed": "turntable",
        "images": sum(1 for boards in detections.values() if boards),
        "detections": n_detections,
        "identified": n_identified,
        "rejected": [list(x) for x in rejected],
        "error": float(numpy.median(errors)) if errors else None,
        "ambiguity": ranked[0][0] / ranked[1][0] if len(ranked) > 1 and ranked[1][0] > 0 else None,
        "margin": float(margin),
        "inclination": _inclination(camera),
        "frame_convention": layout.frame_convention,
        "distance": float(numpy.hypot(camera._pos_x, camera._pos_y)),
        "focal_length": float(camera._focal_length_x),
        "warnings": list(messages),
    }
    if margin > FRAGILE:
        report["warnings"].append(f"fragile identification: a detection is at {margin:.0%} of the tolerance from "
                                  "its projection")
    if n_detections and len(rejected) > MAX_REJECTED * n_detections:
        report["warnings"].append(f"{len(rejected)} of {n_detections} detections fit no chessboard (wrong rotation, "
                                  "or wrong detection)")
    if report["warnings"]:
        report["status"] = "warning"
    return report


# ------------------------------------------------------------------------------
# macros


def turntable_layout(tracks, focal_length, image_size, square_size, shape, clockwise=True, name="camera",
                     min_views=3, tolerance=0.25, seed=0):
    """Where one camera and the chessboards turning in front of it are, with no fit

    The camera defines the world frame (see Calibration): the axis of rotation is z and, for a camera
    beside the turntable, the camera is at (0, -distance, 0). For a camera within NEAR_AXIS degrees of the
    axis, the frame is defined by its images (frame_convention 'image'). The focal length is the one
    given: the layout is a start for the bundle adjustment, which fits everything on the corners.

    Args:
        tracks: [{rotation: corners}, ...]: the detections of the chessboards, linked from one
            image to the next (see track). All of them are identified at the end, the tracks
            being only used to start
        focal_length: an estimate of the focal length (pixels), see estimate_focal_length
        image_size: (width, height) of the images
        square_size: distance between two corners
        shape: number of corners along the width and the height of the chessboards
        clockwise: is the turntable rotating clockwise, seen from above?
        name: name of the camera in the calibration
        min_views: minimal number of images of a chessboard
        tolerance: maximal mean distance between a detection and the projection of its
            chessboard, relative to the distance between two corners on the image. Further
            detections are rejected: wrong rotation, or wrong detection
        seed: seed of the random trials of estimate_turntable

    Returns:
        layout: a Calibration of the camera, with the chessboards numbered from 0. Its
            `layout_quality[name]` is the report on how well the images tell it (see
            estimate_camera_layout)
        found: the {chessboard: {rotation: corners}} of the detections identified, the corners in
            the order of board_points
        rejected: the list of the (rotation, track) of the detections that fit no chessboard, track
            being the index of their track in tracks
        boards: the {track: chessboard} of the tracks identified (by most of their detections)
    """
    points = board_points(square_size, shape)
    detections, owners = _detections_and_tracks(tracks)
    tracks = {k: t for k, t in enumerate(tracks) if len(t) >= min_views}
    if len(tracks) == 0:
        raise ValueError(f"no chessboard seen on {min_views} successive images")

    some = {k: _some(t, 30) for k, t in tracks.items()}
    poses = {k: estimate_poses(views, points, focal_length, image_size) for k, views in some.items()}
    with warnings.catch_warnings(record=True) as caught:  # they go to the quality report
        warnings.simplefilter("always")
        ranked = rank_solutions(estimate_turntable(poses, clockwise, seed=seed), some, points, focal_length,
                                image_size, clockwise)
    if len(ranked) == 0:
        raise ValueError("the chessboards found do not turn around an axis")
    camera, boards, convention = ranked[0][1]
    layout = single_camera_layout(name, camera, focal_length, image_size, boards, points, clockwise, convention)

    # tracks at the same place are the same chessboard
    placed = {}
    for k in layout._targets:
        corners = layout.get_target_points(k)
        distances = [
            numpy.linalg.norm(other[order] - corners, axis=1).mean()
            for other in placed.values()
            for order in corner_orders(shape)
        ]
        if min(distances, default=numpy.inf) > square_size:
            placed[k] = corners
    layout._targets = {i: layout._targets[k] for i, k in enumerate(placed)}
    layout._targets_points = {i: points for i in layout._targets}

    found, rejected, assigned = _identify(layout, name, detections, shape, tolerance)
    found = {k: views for k, views in found.items() if len(views) >= min_views}
    if len(found) == 0:
        raise ValueError("the chessboards found do not turn around an axis")
    layout._targets = {k: layout._targets[k] for k in sorted(found)}
    layout._targets_points = {k: points for k in layout._targets}
    # detections of a chessboard seen too few times are rejected too
    rejected = sorted(rejected + [key for key, target in assigned.items() if target not in found])
    assigned = {key: target for key, target in assigned.items() if target in found}
    # each track is the chessboard that most of its detections are
    votes = {}
    for (r, i), target in assigned.items():
        votes.setdefault(owners[r][i], []).append(target)
    boards = {k: max(set(v), key=v.count) for k, v in votes.items()}
    rejected = [(r, owners[r][i]) for r, i in rejected]
    layout.layout_quality = {
        name: _quality(layout, name, ranked, found, detections, shape, tolerance, rejected,
                       [str(w.message) for w in caught])
    }
    return layout, found, rejected, boards


# on a BoardTracks


def _not_placed(board_tracks, camera, reason):
    """The layout of a camera that is not placed: its image size and its focal length only"""
    unplaced = CalibrationCamera()
    unplaced._width_image, unplaced._height_image = board_tracks.image_size(camera)
    unplaced._focal_length_x, unplaced._aspect_ratio = board_tracks.focal_length(camera), 1
    layout = Calibration(cameras={camera: unplaced}, reference_camera=camera)
    detections = _detections_and_tracks(board_tracks.tracks(camera))[0]
    layout.layout_quality = {camera: {
        "status": "not placed",
        "placed": None,
        "images": len(detections),
        "detections": sum(len(boards) for boards in detections.values()),
        "focal_length": float(board_tracks.focal_length(camera)),
        "warnings": [f"{reason}: only the focal length is known. The camera can be placed with the other cameras, "
                     "or given by hand"],
    }}
    return layout


def estimate_camera_layout(board_tracks, camera, clockwise=True, min_views=3, tolerance=0.25, seed=0):
    """Where one camera and the chessboards turning in front of it are, from its own images, with no fit

    See `turntable_layout` for the steps and the parameters. The chessboards found get the names of
    the boards declared, from the names of their tracks: a chessboard none of whose tracks is named
    gets the name left, if there is only one. Others keep a number.

    Parameters
    ----------
    board_tracks : BoardTracks
    camera : str
        name of the camera

    Returns
    -------
    Calibration
        the layout of the camera alone, its own reference (see `Calibration`): the start of the
        bundle adjustment. If the images do not tell the axis of rotation (a single image, for
        example), the camera is not placed (`layout.is_placed(camera)` is False): it has the focal
        length of board_tracks only, and no chessboards.

        `layout.layout_quality[camera]` reports how well the images tell the layout, as a dict:

        - status: 'ok', 'warning' (see warnings) or 'not placed'
        - placed: 'turntable' (from the rotation of the chessboards), or None
        - images, detections: number of images with chessboards, and of chessboards found
        - identified: number of detections identified as a chessboard
        - rejected: the [rotation, track] of the detections that fit no chessboard (a wrong rotation,
          or a wrong detection)
        - error: median distance (pixels) between the corners identified and their projections
        - ambiguity: error of the solution kept / error of the depth-reversed one (see rank_solutions):
          close to 1 for a camera too far for its perspective to tell. Harmless for a camera near
          the axis
        - margin: distance of the worst detection identified to its projection, relative to the
          tolerance: close to 1, the identification is fragile
        - inclination: angle (degrees) between the optical axis and the downward vertical (0 above
          the turntable, looking down; 90 for a horizontal camera)
        - frame_convention: see Calibration
        - distance: distance (mm) from the camera to the axis of rotation
        - focal_length: the focal length of board_tracks (pixels), not fitted
        - warnings: what to look at: an ambiguous solution, chessboards facing the axis, a fragile
          identification, many detections rejected, more chessboards than declared, chessboards not
          named, or why the camera is not placed. They are also given as Python warnings.
    """
    shape, square_size = board_tracks.model()
    tracks = board_tracks.tracks(camera)
    if all(len(t) < min_views for t in tracks):  # a single image, for example
        layout = _not_placed(board_tracks, camera, f"no chessboard seen on {min_views} successive images")
    else:
        try:
            layout, _, _, chessboards = turntable_layout(
                tracks, board_tracks.focal_length(camera), board_tracks.image_size(camera), square_size, shape,
                clockwise, name=camera, min_views=min_views, tolerance=tolerance, seed=seed,
            )
        except ValueError as error:
            layout = _not_placed(board_tracks, camera, str(error))
        else:
            _name_chessboards(layout, board_tracks, camera, chessboards)
    report = layout.layout_quality[camera]
    for message in report["warnings"]:
        warnings.warn(f"camera {camera}: {message}", stacklevel=2)
    return layout


def _name_chessboards(layout, board_tracks, camera, chessboards):
    """Name the chessboards of a layout after the names of their tracks (see estimate_camera_layout)"""
    report = layout.layout_quality[camera]
    if len(layout._targets) > len(board_tracks.boards):
        report["warnings"].append(f"{len(layout._targets)} chessboards found, {len(board_tracks.boards)} declared: "
                                  "one of them may be split (wrong rotations?)")
        report["status"] = "warning"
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
    unnamed = [t for t in layout._targets if t not in names]
    left = [b for b in board_tracks.boards if b not in names.values()]
    if len(unnamed) == 1 and len(left) == 1:
        names[unnamed[0]] = left[0]
    elif unnamed and left:
        report["warnings"].append(f"chessboards {unnamed} are not named (no hint tells which of {', '.join(left)} "
                                  "they are)")
        report["status"] = "warning"
    layout.rename_targets(names)


def estimate_camera_layouts(board_tracks, **kwargs):
    """estimate_camera_layout for all the cameras, each from its own images

    Parameters
    ----------
    board_tracks : BoardTracks
    kwargs : parameters of estimate_camera_layout

    Returns
    -------
    dict
        {camera: layout} (see estimate_camera_layout)
    """
    return {camera: estimate_camera_layout(board_tracks, camera, **kwargs) for camera in board_tracks.cameras}
