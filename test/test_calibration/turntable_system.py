"""A simulated imaging system, for the tests: two cameras, two chessboards on a turntable"""

import numpy

from openalea.phenomenal.calibration import Chessboard
from openalea.phenomenal.calibration.object import (
    Calibration,
    CalibrationCamera,
    CalibrationFrame,
)

SHAPE, SQUARE = (8, 6), 40
SIZES = {"side": (2048, 2448), "top": (2448, 2048)}
POINTS = numpy.array(Chessboard(SQUARE, SHAPE).get_corners_local_3d())


def frame(cls, position, degrees):
    f = cls()
    f._pos_x, f._pos_y, f._pos_z = position
    f._rot_x, f._rot_y, f._rot_z = numpy.radians(degrees)
    return f


def setup(symmetric=False, clockwise=True):
    """A camera beside the turntable and one above, as in the PhenoArch cabins"""
    side = frame(CalibrationCamera, (0, -5500, 0), (-88, 0, 0))
    top = frame(CalibrationCamera, (90, 0, 2700), (180, 2, 0))
    for (name, size), camera, focal in zip(SIZES.items(), (side, top), (5900, 4600)):
        camera._width_image, camera._height_image = size
        camera._focal_length_x, camera._aspect_ratio = focal, 1
    red = ((-130, 0, -280), (47, 0, -90)) if symmetric else ((-120, -8, -275), (49, 0, -90))
    return Calibration(
        cameras={"side": side, "top": top},
        targets={
            "blue": frame(CalibrationFrame, (130, 0, -280), (47, 0, 90)),
            "red": frame(CalibrationFrame, *red),
        },
        target_points={"blue": POINTS, "red": POINTS},
        reference_camera="side",
        clockwise_rotation=clockwise,
    )


def image_points(calibration, step=6, noise=0.2, seed=0):
    """{camera: {target: {rotation: corners}}}, for the chessboards that a camera can see"""
    rng = numpy.random.default_rng(seed)
    points = {}
    for camera in calibration._cameras:
        eye = calibration._cameras[camera].get_frame().origin()
        points[camera] = {}
        for target, position in calibration._targets.items():
            fr = position.get_frame()
            views = points[camera][target] = {}
            for rotation in range(0, 360, step):
                table = calibration.get_turntable_frame(rotation)
                centre = table.global_point(fr.global_point(POINTS)).mean(axis=0)
                normal = table.global_vec(fr.global_vec((0, 0, 1)))
                if normal @ (eye - centre) / numpy.linalg.norm(eye - centre) > 0.45:
                    uv = calibration.get_target_projected(camera, target, rotation)
                    views[rotation] = uv + rng.normal(0, noise, uv.shape)
    return points


def top_alone(offset=0):
    """The top camera alone, at offset (mm) from the axis, that is the reference of its world frame (image
    convention): its altitude is z = 0"""
    calibration = setup()
    top = calibration._cameras["top"]
    top._pos_x, top._pos_y = offset, 0
    height = top._pos_z
    top._pos_z = 0
    for target in calibration._targets.values():
        target._pos_z -= height
    return Calibration(
        cameras={"top": top},
        targets=calibration._targets,
        target_points=calibration._targets_points,
        reference_camera="top",
        frame_convention="image",
    )
