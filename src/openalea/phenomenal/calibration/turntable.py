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

What the images of one fixed camera tell in 3D, when chessboards turn in front of it by known
angles: the axis of rotation, where the camera and the chessboards are, which detection is which
chessboard, and which detections do not fit (a wrong rotation, or a wrong detection). It starts
from the tracks of the chessboards and an estimate of the focal length (step 1, module
`boards`). The functions take plain inputs (arrays, dicts of rotations), except
:func:`calibrate_camera` (or :func:`calibrate_cameras` for all of them), which uses them on a
`BoardTracks` and names the chessboards after its tracks. A camera with a single image, or whose
chessboards do not tell the axis, only gets its focal length (a `CalibrationCamera` that is not
placed).

Nothing is assumed on the position of the camera and chessboards. The chessboards are all the
same, and rigid. A camera above the turntable, even on its axis, is calibrated as one beside it.

The steps, which :func:`calibrate_turntable` does all at once, are:

1. :func:`estimate_poses` and :func:`estimate_turntable`: the poses of the chessboards on each
   image, and the axis around which they turn [1]_. :func:`rank_solutions` chooses between the
   scene and the scene with depth reversed.
2. :func:`single_camera_solver` and `CalibrationSolver.calibrate`: least squares fit of the camera
   and chessboards on the corners [2]_.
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

from .calibration import CalibrationSolver
from .frame import Frame
from .object import CalibrationCamera, CalibrationFrame
from .boards import _detections_and_tracks, _matrix, _some, _spacing, board_points, corner_orders, front_corners

__all__ = [
    "calibrate_camera",
    "calibrate_cameras",
    "calibrate_turntable",
    "estimate_poses",
    "estimate_turntable",
    "identify",
    "rank_solutions",
    "single_camera_solver",
]

# ------------------------------------------------------------------------------
# chessboards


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
        a {board: {rotation: corners}} dict, with corners in the order of the projections, and
        the list of the (rotation, index) of the detections that are far from all projections
    """
    found, rejected, _ = _identify_detections(detections, projections, shape, tolerance)
    return found, rejected


def _identify_detections(detections, projections, shape, tolerance):
    """identify, and the {(rotation, index): board} of the detections identified"""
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


# ------------------------------------------------------------------------------
# camera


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


def single_camera_solver(name, camera, focal_length, image_size, boards, points, clockwise=True,
                         frame_convention="position", image_points=None):
    """A CalibrationSolver of one camera, its own reference, from frames (see estimate_turntable)

    Args:
        name: name of the camera
        camera: Frame of the camera, in the world frame
        focal_length: focal length of the camera (pixels)
        image_size: (width, height) of the images
        boards: {target: Frame} of the chessboards, before any rotation
        points: corners of a chessboard in its frame (see board_points)
        clockwise: is the turntable rotating clockwise, seen from above?
        frame_convention: how the camera defines the world frame (see Calibration)
        image_points: {target: {rotation: corners}}, the corners of each chessboard on the images

    Returns:
        a CalibrationSolver
    """
    calibration_camera = CalibrationCamera()
    calibration_camera.set_frame(camera)
    calibration_camera._width_image, calibration_camera._height_image = image_size
    calibration_camera._focal_length_x, calibration_camera._aspect_ratio = focal_length, 1
    targets = {}
    for k, board in boards.items():
        targets[k] = CalibrationFrame()
        targets[k].set_frame(board)
    return CalibrationSolver(
        cameras={name: calibration_camera},
        targets=targets,
        target_points={k: points for k in targets},
        image_points={name: {k: (image_points or {}).get(k, {}) for k in targets}},
        reference_camera=name,
        clockwise_rotation=clockwise,
        frame_convention=frame_convention,
    )


def rank_solutions(solutions, image_points, points, focal_length, image_size, clockwise=True, ratio=3):
    """Sort the solutions of estimate_turntable, the one whose projections are closest to the corners first

    The right solution explains the images by perspective, the other one by a scene with depth
    reversed, which is only right for a camera infinitely far: its projections are further from the
    corners, even before any fit. For a camera beside the turntable, its chessboards also face the
    axis, and are seen when they are on the far side of the axis.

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
        trial = single_camera_solver("camera", camera, focal_length, image_size, boards, points, clockwise,
                                     convention, image_points)
        errors = trial.image_errors()["camera"]
        ranked.append((float(numpy.median([e for views in errors.values() for e in views.values()])), solution))
    ranked.sort(key=lambda r: r[0])
    if len(ranked) > 1 and ratio * ranked[0][0] >= ranked[1][0]:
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


def _fit(calibration, name, image_points, views, max_iterations=50, max_obliquity=None, max_error=None):
    """Fit the camera and the targets on at most `views` images of each target"""
    calibration.set_values(
        image_points={name: {k: _some(image_points.get(k, {}), views) for k in calibration._targets}}
    )
    return calibration.calibrate(
        fit_angle_factor=False, fit_aspect_ratio=False, verbose=False,
        max_iterations=max_iterations, max_obliquity=max_obliquity, max_error=max_error,
    )


def _identify(calibration, name, detections, shape, tolerance):
    """Identify the detections of a camera by the projections of the targets of a calibration

    Returns found, rejected (see identify) and the {(rotation, index): target} of the detections
    identified
    """
    projections = {
        r: {k: calibration.get_target_projected(name, k, r) for k in calibration._targets}
        for r, boards in detections.items()
        if len(boards) > 0
    }
    return _identify_detections(detections, projections, shape, tolerance)


def calibrate_turntable(tracks, focal_length, image_size, square_size, shape, clockwise=True,
                        name="camera", min_views=3, tolerance=0.25, max_error=1, max_obliquity=None,
                        seed=0):
    """Calibrate one camera from images of chessboards turning in front of it

    The camera defines the world frame (see Calibration): the axis of rotation is z and, for a camera
    beside the turntable, the camera is at (0, -distance, 0). For a camera within NEAR_AXIS degrees of the
    axis, the frame is defined by its images (frame_convention 'image').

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
        max_error: maximal mean distance (pixels) between the corners of a chessboard identified on
            an image and their projections, for the image to be used in the final fit (see
            CalibrationSolver.calibrate). Images further away are listed in `imprecise`. None to use
            all the images identified
        max_obliquity: if given, maximal angle (degrees) between a chessboard and the direction of the
            camera for its image to be used in the final fit. Experimental, see the warning in
            CalibrationSolver.calibrate
        seed: seed of the random trials of estimate_turntable

    Returns:
        a CalibrationSolver of the camera, with the chessboards numbered from 0 and the corners
        identified on all the images (its image points, in the order of board_points), the
        list of the (rotation, track) of the detections rejected, track being the index of their
        track in tracks, and the {track: chessboard} of the tracks identified (by most of their
        detections)
    """
    points = board_points(square_size, shape)
    detections, owners = _detections_and_tracks(tracks)
    tracks = {k: t for k, t in enumerate(tracks) if len(t) >= min_views}
    if len(tracks) == 0:
        raise ValueError(f"no chessboard seen on {min_views} successive images")
    focal = focal_length

    some = {k: _some(t, 30) for k, t in tracks.items()}
    poses = {k: estimate_poses(views, points, focal, image_size) for k, views in some.items()}
    ranked = rank_solutions(estimate_turntable(poses, clockwise, seed=seed), some, points, focal, image_size,
                            clockwise)
    if len(ranked) == 0:
        raise ValueError("the chessboards found do not turn around an axis")
    if len(ranked) > 1 and 3 * ranked[0][0] < ranked[1][0]:  # clear choice: no need to fit the other one
        ranked = ranked[:1]
    best, best_error = None, numpy.inf
    for _, (camera, boards, convention) in ranked:
        trial = single_camera_solver(name, camera, focal, image_size, boards, points, clockwise, convention)
        error = _fit(trial, name, tracks, views=15)
        if error < best_error:
            best, best_error = trial, error

    # tracks at the same place are the same chessboard
    placed = {}
    for k in best._targets:
        corners = best.get_target_points(k)
        distances = [
            numpy.linalg.norm(other[order] - corners, axis=1).mean()
            for other in placed.values()
            for order in corner_orders(shape)
        ]
        if min(distances, default=numpy.inf) > square_size:
            placed[k] = corners
    best._targets = {i: best._targets[k] for i, k in enumerate(placed)}
    best._targets_points = {i: points for i in best._targets}

    for _ in range(2):
        found, _, _ = _identify(best, name, detections, shape, tolerance)
        found = {k: views for k, views in found.items() if len(views) >= min_views}
        if len(found) == 0:
            raise ValueError("the chessboards found do not turn around an axis")
        best._targets = {k: best._targets[k] for k in sorted(found)}
        best._targets_points = {k: points for k in found}
        _fit(best, name, found, views=40)
    found, rejected, assigned = _identify(best, name, detections, shape, tolerance)
    _fit(best, name, found, views=len(detections), max_iterations=None, max_obliquity=max_obliquity,
         max_error=max_error)
    # each track is the chessboard that most of its detections are
    votes = {}
    for (r, i), target in assigned.items():
        votes.setdefault(owners[r][i], []).append(target)
    boards = {k: max(set(v), key=v.count) for k, v in votes.items()}
    return best, [(r, owners[r][i]) for r, i in rejected], boards


# ------------------------------------------------------------------------------
# on a BoardTracks


def _focal_only(board_tracks, camera):
    """A CalibrationCamera with the image size and the focal length of a camera, not placed"""
    placed = CalibrationCamera()
    placed._width_image, placed._height_image = board_tracks.image_size(camera)
    placed._focal_length_x, placed._aspect_ratio = board_tracks.focal_length(camera), 1
    return placed


def calibrate_camera(board_tracks, camera, clockwise=True, min_views=3, tolerance=0.25, max_error=1,
                     max_obliquity=None, seed=0):
    """Calibrate one camera from the tracks of the chessboards turning in front of it

    See `calibrate_turntable` for the steps and the parameters. The chessboards found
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
