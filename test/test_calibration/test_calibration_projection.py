# -*- python -*-
#
#       Copyright INRIA - CIRAD - INRA
#
#       Distributed under the Cecill-C License.
#       See accompanying file LICENSE.txt or copy at
#           http://www.cecill.info/licences/Licence_CeCILL-C_V1-en.html
#
#       OpenAlea WebSite : http://openalea.gforge.inria.fr
#
# ==============================================================================


import cv2
import numpy

import openalea.phenomenal.data as phm_data
from openalea.phenomenal.calibration import Calibration
from openalea.phenomenal.calibration.object import OldCalibrationCamera

from pathlib import Path
test_subdir = Path(__file__).parent if '__file__' in globals() else Path(".").resolve()
data_dir = test_subdir.parent / "data" / "plant_1"
# ==============================================================================


def test_array_pixel_coordinates():
    side_calibration = phm_data.load_calibration(data_dir).cameras["side"]

    pt3d = (-322.20389648, 162.67521638, -4866.89129462)
    pt_2d = side_calibration.pixel_coordinates(
        pt3d,
        side_calibration._cam_width_image,
        side_calibration._cam_height_image,
        side_calibration._cam_focal_length_x,
        side_calibration._cam_focal_length_y,
    )

    assert pt_2d == (1337.425449561858, 1070.86217103428)

    pts_3d = numpy.array(
        [
            [-322.20389648, 162.67521638, -4866.89129462],
            [-322.20389648, 162.67521638, -4866.89129462],
            [-322.20389648, 162.67521638, -4866.89129462],
            [-322.20389648, 162.67521638, -4866.89129462],
        ]
    )

    pts_2d = side_calibration.pixel_coordinates(
        pts_3d,
        side_calibration._cam_width_image,
        side_calibration._cam_height_image,
        side_calibration._cam_focal_length_x,
        side_calibration._cam_focal_length_y,
    )

    for pt_2d in pts_2d:
        assert tuple(pt_2d) == (1337.425449561858, 1070.86217103428)

    pts_3d = numpy.array([[-322.20389648, 162.67521638, -4866.89129462]])

    pts_2d = side_calibration.pixel_coordinates(
        pts_3d,
        side_calibration._cam_width_image,
        side_calibration._cam_height_image,
        side_calibration._cam_focal_length_x,
        side_calibration._cam_focal_length_y,
    )

    for pt_2d in pts_2d:
        assert tuple(pt_2d) == (1337.425449561858, 1070.86217103428)


def test_array_camera_frame_local_point():

    side_calibration = phm_data.load_calibration(data_dir).cameras["side"]
    camera_frame = side_calibration.get_camera_frame()

    pt_3d = (-322.20389648, 162.67521638, -4866.89129462)
    result = camera_frame.local_point(pt_3d)
    result = numpy.round(result.astype(float), 5)

    assert tuple(result) == (95.38307, -4909.59993, -5763.88954)

    pts_3d = [
        [-322.20389648, 162.67521638, -4866.89129462],
        [-322.20389648, 162.67521638, -4866.89129462],
        [-322.20389648, 162.67521638, -4866.89129462],
        [-322.20389648, 162.67521638, -4866.89129462],
    ]

    result = camera_frame.local_point(pts_3d)
    result = numpy.round(result.astype(float), 5)

    for pt_3d in result:
        assert tuple(pt_3d) == (95.38307, -4909.59993, -5763.88954)

    pts_3d = [[-322.20389648, 162.67521638, -4866.89129462]]

    result = camera_frame.local_point(pts_3d)
    result = numpy.round(result.astype(float), 5)

    for pt_3d in result:
        assert tuple(pt_3d) == (95.38307, -4909.59993, -5763.88954)


def test_projection():
    angle = 0

    side_calibration = phm_data.load_calibration(data_dir).cameras["side"]
    projection = side_calibration.get_projection(angle)

    pts_3d = numpy.array(
        [[-472, -472, 200], [-472, -472, 200], [-472, -472, 200], [-472, -472, 200]]
    )

    result = projection(pts_3d)

    for pt_2d in result:
        assert tuple(pt_2d) == (1337.425449561377, 1070.8621710384346)


def test_old_calibration_camera_turntable_rotation():
    class IdentityFrame:
        @staticmethod
        def local_point(pts):
            return pts

    camera = OldCalibrationCamera()
    camera._angle_factor = 1
    camera.get_camera_frame = IdentityFrame
    camera.pixel_coordinates = lambda pts, *args, **kwargs: pts

    result = camera.get_projection(90)(numpy.array([[1.0, 2.0, 3.0]]))

    assert numpy.allclose(result, [[-2.0, -1.0, 3.0]])


def test_frame_lines_can_be_drawn():
    calibration = Calibration.load(test_subdir.parent / "data" / "tracking" / "calibration.json")
    image = numpy.zeros((2448, 2448, 3), dtype=numpy.uint8)

    for origin, end, color, width in calibration.frame_lines("side", 0):
        assert len(origin) == len(end) == 2
        cv2.line(image, origin, end, color, width)

    assert image.any()


if __name__ == "__main__":
    for func_name in dir():
        if func_name.startswith("test_"):
            print("{func_name}".format(func_name=func_name))
            eval(func_name)()


def test_single_point_projection():
    """A single 3D point projects to (u, v), an array of points to one row each"""
    from openalea.phenomenal.calibration.object import CalibrationCamera
    camera = CalibrationCamera()
    camera._width_image, camera._height_image = 2056, 2454
    camera._focal_length_x, camera._aspect_ratio = 4000., 1.
    pts = numpy.array([[10., 20., 1000.], [0., 0., 500.]])
    many = camera.pixel_coordinates(pts, 2056, 2454, 4000., 1.)
    assert many.shape == (2, 2)
    one = camera.pixel_coordinates(pts[0], 2056, 2454, 4000., 1.)
    assert one.shape == (2,)
    numpy.testing.assert_allclose(one, many[0])
    assert camera.pixel_coordinates(pts[0], 2056, 2454, 4000., 1., depth=True).shape == (3,)
    u, v = one  # unpacks, as before 1.10
