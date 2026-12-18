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
Layout of several cameras - the cameras together, with no fit
==============================================================

The layouts of the cameras alone (step 2 for one camera, module `turntable`) are brought into the
world frame of one of them, the reference camera, with no fit: :func:`complete_layout` gives the
layout of all the cameras and chessboards together, the start of the bundle adjustment, and a
report on how well the images tell it. The steps are:

1. :func:`match_targets`: a camera placed by its own images is placed by superimposing its
   chessboards on those already known, by a rotation around the axis and a height (all the
   layouts share the axis of rotation). The chessboards superimposed are the same chessboards.
   The match kept is the closest superimposition that keeps the names of the chessboards, and
   the angles of the camera given by hand, if any.
2. :func:`place_camera`: a camera whose images do not tell the axis of rotation (a single image,
   for example) is placed from the chessboards already known: each of its detections, being one
   of them, gives a position of the camera (perspective-n-point). The position kept is the one
   that explains most detections.
3. each detection of each camera is identified with the chessboards of the layout (see
   `identification.identify`), and the chessboards are named after the names of their tracks.

The names of the chessboards, when the hints of the boards tell them (see `boards.Board`), tell
which chessboard is which between cameras. Otherwise, chessboards placed symmetrically around the
axis do not tell it: the report says it, and the approximate angles of the cameras can be given
by hand (rotation to south and inclination, see :func:`complete_layout`).

The sequence of steps (tracks, match between cameras, order of the corners) follows the prototype
of Renaud Fournier for the PhenoArch production pipeline (2026), which fits sine curves to the
trajectories on the images.
"""
# ==============================================================================
import itertools
import warnings
from copy import copy, deepcopy

import cv2
import numpy

from .boards import _spacing, corner_orders, front_corners
from .frame import Frame
from .identification import _chessboards_of_tracks, _distances, _identify
from .object import CalibrationCamera, CalibrationFrame
from .turntable import FRAGILE, MAX_REJECTED, _inclination, estimate_camera_layout

__all__ = ["camera_angles", "complete_layout", "match_targets", "place_camera"]

AMBIGUOUS = 0.7
"""Ambiguity (error of the solution kept / error of the next one) above which a camera is said ambiguous"""

DISAGREE = 3
"""How much worse the solution that keeps the names can be than the one that ignores them"""

SYMMETRIC = 2
"""Distance (in squares) under which another rotation of the turntable superimposes the chessboards: the
chessboards are said almost symmetric, and few images do not tell which is which"""

# ------------------------------------------------------------------------------
# angles of a camera, as given by hand


def _difference(a, b):
    """Difference between two angles (degrees)"""
    return abs((a - b + 180) % 360 - 180)


def camera_angles(layout, camera):
    """The rotation to south and the inclination of a camera (degrees)

    The rotation to south is the rotation of the turntable that brings the camera where the
    reference camera is (0 for the reference camera). For a camera above the turntable, it is taken
    from the bottom of its images. The inclination is the angle between its optical axis and the
    downward vertical: 0 above the turntable looking down, 90 for a horizontal camera.
    """
    calibration_camera = layout._cameras[camera]
    if camera == layout.reference_camera:
        south = 0.0
    else:
        _, down, sight = calibration_camera.get_frame().rotation_to_local()
        vector = down - sight
        azimuth = numpy.degrees(numpy.arctan2(vector[1], vector[0]))
        south = float((-90 - azimuth) * (-1 if layout.clockwise else 1) % 360)
    return {"rotation_to_south": south, "inclination": _inclination(calibration_camera)}


def _expected(value):
    """{'rotation_to_south': ..., 'inclination': ...} given for a camera, from a number (the rotation to
    south) or a dict"""
    if value is None:
        return {}
    if not isinstance(value, dict):
        return {"rotation_to_south": value}
    return {k: v for k, v in value.items() if k in ("rotation_to_south", "inclination")}


def _agrees(layout, camera, expected, tolerance):
    if not expected:
        return True
    angles = camera_angles(layout, camera)
    return all(_difference(angles[k], v) < tolerance for k, v in expected.items())


# ------------------------------------------------------------------------------
# a camera placed by its own images


def match_targets(reference, layout, shape):
    """Match the chessboards of a layout to those of a reference, made with other cameras

    Args:
        reference, layout: Calibrations of the same system, with the same axis of rotation (z) but
            other reference cameras, thus other world frames
        shape: number of corners along the width and the height of the chessboards

    Returns:
        a list of (distance, {target: (target of reference, order)}, frame), the best first: mean
        distance (mm) between the corners once superimposed, targets with the order of their
        corners, and CalibrationFrame of the world of layout in the one of reference (a rotation
        around z and a height)
    """
    corners = {t: layout.get_target_points(t) for t in layout._targets}
    ref_corners = {t: reference.get_target_points(t) for t in reference._targets}
    number = min(len(corners), len(ref_corners))
    matches = []
    for some in itertools.combinations(corners, number):
        for targets in itertools.permutations(ref_corners, number):
            for orders in itertools.product(corner_orders(shape), repeat=number):
                a = numpy.concatenate([corners[t][order] for t, order in zip(some, orders)])
                b = numpy.concatenate([ref_corners[t] for t in targets])
                angle = numpy.arctan2((a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum(), (a[:, :2] * b[:, :2]).sum())
                height = (b[:, 2] - a[:, 2]).mean()
                frame = CalibrationFrame.from_tuple((0, 0, height, 0, 0, angle))
                distance = numpy.linalg.norm(frame.get_frame().global_point(a) - b, axis=1).mean()
                matches.append((float(distance), dict(zip(some, zip(targets, orders))), frame))
    return sorted(matches, key=lambda m: m[0])


def _symmetry(layout, shape):
    """Distance (mm) at which another rotation of the turntable superimposes the chessboards of a layout"""
    distances = [d for d, _, frame in match_targets(layout, layout, shape)
                 if _difference(numpy.degrees(frame._rot_z), 0) > 5]
    return min(distances, default=numpy.inf)


def _new_key(targets):
    """A number that is not the name of a target (also as text, as in a file)"""
    k = 0
    while k in targets or str(k) in targets:
        k += 1
    return k


def _named(target, declared):
    return isinstance(target, str) and target in declared


def _keeps_names(match, single, reference, declared):
    """Does a match of the targets of single to those of reference keep the names of the chessboards?"""
    for target in single:
        if not _named(target, declared):
            continue
        if target in match:
            other = match[target][0]
            if other != target and (_named(other, declared) or target in reference):
                return False
        elif target in reference:
            return False
    return True


def _combine(composite, single, camera, match, frame, declared):
    """The composite layout with the camera of single, and the chessboards that only single sees

    The chessboards matched keep their place in composite, and take the name of the one of single if
    it is named and they are not.
    """

    def place(item):
        item = deepcopy(item)
        item.set_frame(frame.get_frame().global_frame(item.get_frame()))
        return item

    together = copy(composite)
    together._cameras = dict(composite._cameras)
    together._cameras[camera] = place(single._cameras[camera])
    together._targets = dict(composite._targets)
    together._targets_points = dict(composite._targets_points)
    names = {}
    for target in single._targets:
        if target in match:
            other = match[target][0]
            if _named(target, declared) and not _named(other, declared):
                names[other] = target
        else:
            name = target if _named(target, declared) and target not in together._targets else _new_key(
                together._targets)
            together._targets[name] = place(single._targets[target])
            together._targets_points[name] = single._targets_points[target]
    together.rename_targets(names)
    return together


def _match_camera(composite, single, camera, shape, declared, expected, tolerance):
    """Place a camera by its own layout: (composite with the camera, distance, ambiguity)"""
    allowed, free, pairings = [], [], set()
    for distance, match, frame in match_targets(composite, single, shape):
        pairing = frozenset((t, other) for t, (other, _) in match.items())
        if pairing in pairings:  # only the best order of the corners of each pairing
            continue
        pairings.add(pairing)
        trial = _combine(composite, single, camera, match, frame, declared)
        if not _agrees(trial, camera, expected, tolerance):
            continue
        free.append(distance)
        if _keeps_names(match, single._targets, composite._targets, declared):
            allowed.append((distance, trial))
    if len(allowed) == 0:
        raise ValueError(f"no match of the chessboards of camera {camera} keeps their names and the angles given")
    distance, trial = allowed[0]
    if DISAGREE * free[0] < distance:
        raise ValueError(f"the names of the chessboards of camera {camera} disagree with those of the other cameras: "
                         f"the chessboards superimpose better with other names ({free[0]:.0f} mm instead of "
                         f"{distance:.0f})")
    ambiguity = distance / allowed[1][0] if len(allowed) > 1 and allowed[1][0] > 0 else 0.0
    return trial, distance, float(ambiguity)


# ------------------------------------------------------------------------------
# a camera whose images do not tell the axis


def _some_rotations(detections, number):
    """At most `number` rotations with detections, evenly distributed"""
    rotations = [r for r, boards in detections.items() if len(boards) > 0]
    if len(rotations) > number:
        rotations = [rotations[i] for i in numpy.unique(numpy.linspace(0, len(rotations) - 1, number).astype(int))]
    return rotations


def _with_camera(layout, camera, rotation_vector, translation, image_size, focal_length):
    rotation = cv2.Rodrigues(rotation_vector)[0]
    placed = CalibrationCamera()
    placed.set_frame(Frame(rotation, -rotation.T @ numpy.ravel(translation)))
    placed._width_image, placed._height_image = image_size
    placed._focal_length_x, placed._aspect_ratio = focal_length, 1
    trial = copy(layout)
    trial._cameras = {**layout._cameras, camera: placed}
    return trial


def _score(layout, camera, detections, shape, tolerance):
    """(-number identified, median error (pixels), found, assigned) of the detections of a camera"""
    found, _, assigned = _identify(layout, camera, detections, shape, tolerance)
    errors = _distances(layout, camera, found)
    return -len(assigned), float(numpy.median(errors)) if errors else numpy.inf, found, assigned


def place_camera(layout, camera, detections, image_size, focal_length, shape, names=None, expected=None,
                 angle_tolerance=45, tolerance=0.25, max_images=10):
    """Place a camera from the chessboards of a layout made with other cameras, with no fit

    This is for a camera that sees the chessboards on too few images to find the axis of rotation by
    itself (see `turntable.estimate_camera_layout`): one image can be enough. Each detection, being
    one of the chessboards of the layout, in one of the orders of its corners, gives a position of
    the camera (perspective-n-point). The position kept is the one that explains most detections;
    the camera is then placed from all the corners it identifies.

    Args:
        layout: a Calibration of other cameras
        camera: name of the camera to place
        detections: {rotation: [corners, ...]}, the chessboards found on the images of the camera
        image_size: (width, height) of the images
        focal_length: estimate of the focal length (pixels), see boards.estimate_focal_length
        shape: number of corners along the width and the height of the chessboards
        names: {rotation: [name, ...]}, the name of the chessboard of each detection, or None if it is
            not known: a named detection is only tried as the chessboard of this name, if layout has one
        expected: {'rotation_to_south': angle, 'inclination': angle}, approximate angles (degrees) of
            the camera, any of the two (see camera_angles): positions further than angle_tolerance
            are not kept
        angle_tolerance: maximal difference (degrees) with the angles expected
        tolerance: maximal mean distance between a detection and the projection of its chessboard,
            relative to the distance between two corners on the image (see identification.identify)
        max_images: number of images whose detections are tried

    Returns:
        the layout with the camera, and the ambiguity of its position: its error relative to the one of
        the next best position (0: certain, 1: both are as good)
    """
    width, height = image_size
    matrix = numpy.array([[focal_length, 0, width / 2.0], [0, focal_length, height / 2.0], [0, 0, 1]])
    world = {
        (target, rotation): layout.turntable_points(layout.get_target_points(target), [rotation],
                                                    layout.angle_factor, layout.clockwise)[0]
        for target in layout._targets for rotation in detections
    }

    def pose(points, corners):
        found, rvec, tvec = cv2.solvePnP(points, corners, matrix, numpy.zeros(5), flags=cv2.SOLVEPNP_SQPNP)
        if found and numpy.ravel(tvec)[2] > 0:
            return _with_camera(layout, camera, rvec, tvec, image_size, focal_length)
        return None

    # a position for each detection, chessboard and order of its corners
    candidates = []
    for rotation in _some_rotations(detections, max_images):
        boards = detections[rotation]
        for k, corners in enumerate(boards):
            corners = front_corners(corners, shape)
            name = (names or {}).get(rotation, [None] * len(boards))[k]
            for target in layout._targets:
                if name in layout._targets and target != name:
                    continue
                for order in corner_orders(shape):
                    trial = pose(world[target, rotation], corners[order])
                    if trial is not None:
                        candidates.append((*_score(trial, camera, detections, shape, tolerance)[:2], trial))
    candidates = [c for c in candidates if c[0] < 0]
    if len(candidates) == 0:
        raise ValueError("no position of the camera fits the known chessboards")

    # the best distinct positions (many detections give the same one), placed from all the corners they identify
    candidates.sort(key=lambda c: c[:2])
    distinct = []
    for _, _, trial in candidates:
        angles = camera_angles(trial, camera)
        if all(any(_difference(angles[k], other[k]) > 5 for k in angles) for other, _ in distinct):
            distinct.append((angles, trial))
    trials = []
    for _, trial in distinct[:8]:
        found = _score(trial, camera, detections, shape, tolerance)[2]
        points = numpy.concatenate([world[t, r] for t, views in found.items() for r in views])
        corners = numpy.concatenate([uv for views in found.values() for uv in views.values()])
        trial = pose(points, corners) or trial
        if _agrees(trial, camera, expected, angle_tolerance):
            number, error = _score(trial, camera, detections, shape, tolerance)[:2]
            trials.append((number, error, camera_angles(trial, camera)["rotation_to_south"], trial))
    if len(trials) == 0:
        raise ValueError(f"no position of the camera gives the angles {expected}")
    trials.sort(key=lambda t: t[:2])
    number, error, angle, trial = trials[0]
    others = [e for n, e, a, _ in trials[1:] if n == number and _difference(a, angle) > 5]
    ambiguity = float(error / others[0]) if others and others[0] > 0 else 0.0
    return trial, ambiguity


# ------------------------------------------------------------------------------
# all the cameras


def _names_of_tracks(board_tracks, camera, assigned, declared):
    """{target: name} of the targets not named that the tracks of a camera name

    A named track whose chessboard has another name raises a ValueError.
    """
    chessboards = _chessboards_of_tracks(assigned, board_tracks.owners(camera))
    names = {}
    for k, name in enumerate(board_tracks.names(camera)):
        if name is None or k not in chessboards:
            continue
        target = chessboards[k]
        if _named(target, declared):
            if target != name:
                raise ValueError(f"camera {camera}: the chessboard of track {k}, named {name}, is found to be {target}")
        elif names.get(target, name) != name:
            raise ValueError(f"camera {camera}: one chessboard has tracks named {names[target]} and {name}")
        else:
            names[target] = name
    return names


def _report(layout, camera, alone, detections, owners, shape, tolerance, placed, **details):
    """The report on a camera in the layout of all the cameras (see complete_layout)"""
    report = {"status": "ok", "placed": placed, "images": alone["images"], "detections": alone["detections"]}
    end = {
        "focal_length": alone["focal_length"],
        **details,
        "alone": {k: alone[k] for k in ("status", "placed", "identified", "error", "ambiguity") if k in alone},
        "warnings": [],
    }
    if placed is None:
        return {**report, "status": "not placed", **end}
    found, rejected, assigned = _identify(layout, camera, detections, shape, tolerance)
    errors = _distances(layout, camera, found)
    margin = 0.0
    for target, views in found.items():
        for r, corners in views.items():
            error = numpy.linalg.norm(layout.get_target_projected(camera, target, r) - corners, axis=1).mean()
            margin = max(margin, error / _spacing(corners, shape) / tolerance)
    calibration_camera = layout._cameras[camera]
    report.update(
        identified=len(assigned),
        rejected=[[r, owners[r][i]] for r, i in rejected],
        error=float(numpy.median(errors)) if errors else None,
        margin=float(margin),
        distance=float(numpy.hypot(calibration_camera._pos_x, calibration_camera._pos_y)),
        **camera_angles(layout, camera),
        **end,
    )
    if margin > FRAGILE:
        report["warnings"].append(f"fragile identification: a detection is at {margin:.0%} of the tolerance from its "
                                  "projection")
    if report["detections"] and len(rejected) > MAX_REJECTED * report["detections"]:
        report["warnings"].append(f"{len(rejected)} of {report['detections']} detections fit no chessboard (wrong "
                                  "rotation, or wrong detection)")
    return report


def complete_layout(board_tracks, layouts=None, reference_camera=None, given=None, clockwise=True, tolerance=0.25,
                    angle_tolerance=45):
    """Where all the cameras and the chessboards are, in one world frame, with no fit

    Parameters
    ----------
    board_tracks : BoardTracks
        the chessboards declared and, for each camera, the tracks of the chessboards found on its
        images, an estimate of its focal length, and the names of the tracks that the hints of the
        boards tell (see `boards.track_boards`). The chessboards should all be of one model.
    layouts : dict, optional
        {camera: layout} of the cameras alone, as `turntable.estimate_camera_layout` gives them, if
        it was run before. It is run for the other cameras.
    reference_camera : str, optional
        camera that defines the world frame (see `Calibration`), placed by its own images. By
        default, the furthest from the axis of rotation of the cameras beside the turntable.
    given : dict, optional
        {camera: angles}, approximate angles of a camera given by hand: a {'rotation_to_south': angle,
        'inclination': angle} dict, with any of the two, or the rotation to south only (see
        `camera_angles`). They choose between the positions of a camera that the images do not tell
        apart, for example chessboards placed symmetrically and not named. Positions further than
        angle_tolerance are not kept.
    clockwise : bool
        is the turntable rotating clockwise, seen from above?
    tolerance : float
        maximal mean distance between a detection and the projection of its chessboard, relative to
        the distance between two corners on the image (see `identification.identify`)
    angle_tolerance : float
        maximal difference (degrees) with the angles given

    Returns
    -------
    Calibration
        the layout of all the cameras and chessboards, the start of the bundle adjustment. The
        chessboards have the names of the boards declared that their tracks tell. Chessboards that
        no track names get the names left, in the order in which they face the reference camera
        (with a warning if there is a choice), or a number if there are none left. A camera that
        cannot be placed is not placed (`Calibration.is_placed`).

        `layout.layout_quality[camera]` reports, for each camera, how well the images tell the
        layout, as a dict:

        - status: 'ok', 'warning' (see warnings) or 'not placed'
        - placed: 'reference', 'match' (by superimposing its chessboards on the others, see
          match_targets), 'resection' (from the chessboards of the others, see place_camera) or None
        - images, detections, focal_length: as in the layout of the camera alone
        - match: for a camera placed by match, the distance (mm) between its chessboards and the others
          once superimposed, and the ambiguity (distance of the match kept / distance of the next one:
          close to 1, chessboards placed symmetrically do not tell where the camera is)
        - resection: for a camera placed by resection, its ambiguity (error of the position kept /
          error of the next one), and what decided between the positions: 'names' (of its tracks),
          'angles' (given) or 'images'. Chessboards almost symmetric around the axis, as often, give
          positions that few images cannot tell apart: decided by its images only, it gets a warning
        - identified, rejected, error, margin: the identification of its detections with the
          chessboards of the layout, as in `turntable.estimate_camera_layout`. The error is larger
          than for the camera alone: the layouts of the cameras alone do not agree exactly before
          the bundle adjustment
        - distance, rotation_to_south, inclination: the camera (see camera_angles)
        - alone: status, placed, identified, error and ambiguity of the layout of the camera alone
        - warnings: what to look at: an ambiguous position, a position that the images of a camera
          may not tell, a fragile identification, many detections rejected, chessboards named by their
          order, or why the camera is not placed. They are also
          given as Python warnings.

    Notes
    -----
    A track named on the images of a camera, whose chessboard is found to have another name, raises a
    ValueError: the hints contradict each other.
    """
    shape, square_size = board_tracks.model()
    declared = list(board_tracks.boards)
    cameras = list(board_tracks.cameras)
    layouts = dict(layouts or {})
    for c in cameras:
        if c not in layouts:
            with warnings.catch_warnings():  # they are in its report
                warnings.simplefilter("ignore")
                layouts[c] = estimate_camera_layout(board_tracks, c, clockwise, tolerance=tolerance)
    for c, layout in layouts.items():
        if list(layout._cameras) != [c]:
            raise ValueError(f"layouts[{c!r}] should be made by estimate_camera_layout for camera {c!r}")
    alone = {c: layouts[c].layout_quality[c] for c in cameras}
    placed = [c for c in cameras if layouts[c].is_placed(c)]
    if reference_camera is None:
        if len(placed) == 0:
            raise ValueError("no camera is placed by its own images: no chessboard is seen turning around the axis")
        beside = [c for c in placed if layouts[c].frame_convention == "position"] or placed
        reference_camera = max(beside, key=lambda c: alone[c]["distance"])
    elif reference_camera not in placed:
        raise ValueError(f"camera {reference_camera}: its images do not tell the axis of rotation, it cannot be the "
                         "reference camera")
    expected = {c: _expected((given or {}).get(c)) for c in cameras}
    detections = {c: board_tracks.detections(c) for c in cameras}
    owners = {c: board_tracks.owners(c) for c in cameras}

    # the cameras placed by their own images, those that identify more detections first
    composite = deepcopy(layouts[reference_camera])
    composite.layout_quality = {}
    details = {reference_camera: ("reference", {})}
    for c in sorted((c for c in placed if c != reference_camera), key=lambda c: -alone[c]["identified"]):
        composite, distance, ambiguity = _match_camera(composite, layouts[c], c, shape, declared, expected[c],
                                                       angle_tolerance)
        details[c] = ("match", {"match": {"distance": distance, "ambiguity": ambiguity}})

    # the others, from the chessboards of these ones
    failed = {}
    for c in cameras:
        if c in details:
            continue
        track_names = board_tracks.names(c)
        names = {r: [track_names[k] for k in tracks] for r, tracks in owners[c].items()}
        arguments = dict(layout=composite, camera=c, detections=detections[c], image_size=board_tracks.image_size(c),
                         focal_length=board_tracks.focal_length(c), shape=shape, expected=expected[c],
                         angle_tolerance=angle_tolerance, tolerance=tolerance)
        try:
            trial, ambiguity = place_camera(names=names, **arguments)
        except ValueError as error:
            failed[c] = str(error)
            composite._cameras = {**composite._cameras, c: deepcopy(layouts[c]._cameras[c])}
            details[c] = (None, {})
            continue
        if any(n in composite._targets for found in names.values() for n in found):
            # the names should not make the position much worse
            free, _ = place_camera(**arguments)
            error, other = (_score(x, c, detections[c], shape, tolerance)[1] for x in (trial, free))
            if DISAGREE * other < error:
                raise ValueError(f"the names of the chessboards of camera {c} disagree with those of the other "
                                 f"cameras: the chessboards fit better with other names ({other:.1f} pixels instead "
                                 f"of {error:.1f})")
        composite = trial
        decided = "names" if any(n in composite._targets for found in names.values() for n in found) else (
            "angles" if expected[c] else "images")
        details[c] = ("resection", {"resection": {"ambiguity": ambiguity, "decided_by": decided}})

    # the chessboards named after the tracks of all the cameras
    names = {}
    for c in cameras:
        if details[c][0] is None:
            continue
        assigned = _identify(composite, c, detections[c], shape, tolerance)[2]
        for target, name in _names_of_tracks(board_tracks, c, assigned, declared).items():
            if names.get(target, name) != name:
                raise ValueError(f"camera {c}: one chessboard has tracks named {names[target]} and {name}")
            names[target] = name
    taken = [n for t, n in names.items() if n in composite._targets and n != t]
    if taken or len(set(names.values())) < len(names):
        raise ValueError(f"tracks name chessboards as other chessboards ({names})")
    composite.rename_targets(names)
    messages = []
    facing = {}
    for target in composite._targets:
        normal = composite._targets[target].get_frame().axis(2)
        azimuth = numpy.degrees(numpy.arctan2(normal[1], normal[0]))
        facing[target] = (-90 - azimuth) * (-1 if composite.clockwise else 1) % 360
    unnamed = sorted((t for t in composite._targets if not _named(t, declared)), key=facing.get)
    left = [n for n in declared if n not in composite._targets]
    if len(unnamed) > 1 and len(left) > 1:
        messages.append(f"no hint tells which chessboards are {', '.join(left)}: they are named in the order in which "
                        "they face the reference camera")
    numbers = {t: str(i + 1) for i, t in enumerate(unnamed[len(left):])}
    composite.rename_targets({**dict(zip(unnamed, left)), **numbers})

    # the report
    symmetry = _symmetry(composite, shape)
    quality = {}
    for c in cameras:
        how, extra = details[c]
        report = quality[c] = _report(composite, c, alone[c], detections[c], owners[c], shape, tolerance, how, **extra)
        if how is None:
            report["warnings"].append(f"its images do not tell the axis of rotation, and it cannot be placed from the "
                                      f"chessboards of the other cameras ({failed[c]})")
        ambiguity = extra.get(how, {}).get("ambiguity", 0.0)
        if ambiguity > AMBIGUOUS:
            report["warnings"].append(f"its position is ambiguous ({ambiguity:.2f}): the chessboards may be placed "
                                      "symmetrically. Name them with hints (see Board), or give the angles of the "
                                      "camera")
        if how == "resection" and extra[how]["decided_by"] == "images" and symmetry < SYMMETRIC * square_size:
            report["warnings"].append(f"the chessboards are almost symmetric (another rotation of the turntable "
                                      f"superimposes them within {symmetry:.0f} mm): its images may not tell which is "
                                      "which. Name them with hints (see Board), or give the angles of the camera")
        if c == reference_camera:
            report["warnings"] += messages
        if report["warnings"] and report["status"] == "ok":
            report["status"] = "warning"
    composite.layout_quality = quality
    for c, report in quality.items():
        for message in report["warnings"]:
            warnings.warn(f"camera {c}: {message}", stacklevel=2)
    return composite
