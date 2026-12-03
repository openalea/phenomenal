import numpy
import pytest
from turntable_system import setup, image_points

from openalea.phenomenal.calibration import CalibrationSolver


def solver(calibration, points):
    """The solver, starting far from the calibration"""
    start = CalibrationSolver(
        cameras=calibration._cameras,
        targets=calibration._targets,
        target_points=calibration._targets_points,
        image_points=points,
        reference_camera="side",
    )
    for camera in start._cameras.values():
        camera._focal_length_x *= 1.2
        camera._rot_x += 0.05
        camera._pos_z += 100 if camera._pos_z > 0 else 0
    start._cameras["side"]._pos_y -= 500
    for target in start._targets.values():
        target._pos_x += 50
        target._rot_z += 0.3
    return start


def check(fitted, calibration, tolerance=0.1):
    """Same projections of the targets, within tolerance (pixels)"""
    for camera in calibration._cameras:
        for target in calibration._targets:
            numpy.testing.assert_allclose(
                fitted.get_target_projected(camera, target, 42),
                calibration.get_target_projected(camera, target, 42),
                atol=tolerance,
            )


def test_calibrate():
    calibration = setup()
    fitted = solver(calibration, image_points(calibration))
    assert fitted.calibration_error(all_pars=True)[1] > 50
    error = fitted.calibrate(verbose=False)
    # mean norm of a 2D noise of standard deviation 0.2
    assert error == pytest.approx(0.2 * numpy.sqrt(numpy.pi / 2), rel=0.03)
    assert fitted.calibration_statistics["mean_error"] == pytest.approx(error)
    assert fitted.angle_factor == pytest.approx(1, abs=1e-3)
    check(fitted, calibration)


def test_calibrate_start():
    """The result does not depend on the start, even for points far from the targets"""
    calibration = setup()
    points = image_points(calibration)
    high = numpy.array([(x, y, 1500) for x in (-500, 500) for y in (-500, 500)])
    projected = []
    for factor in (0.95, 1.05):  # hardly changes the images of the targets
        start = solver(calibration, points)
        start._cameras["side"]._focal_length_x *= factor
        start._cameras["side"]._pos_y *= factor
        start.calibrate(verbose=False)
        projected.append([start.get_projection(c, 0)(high) for c in ("side", "top")])
    numpy.testing.assert_allclose(*projected, atol=0.01)


def test_calibrate_wrong_rotation():
    """Few images with a wrong rotation (errors of hundreds of pixels) hardly move the solution"""
    calibration = setup()
    points = image_points(calibration)
    for camera, target in (("side", "blue"), ("top", "red")):
        views = points[camera][target]
        first, last = list(views)[0], list(views)[-1]
        views[first] = views[last]
    fitted = solver(calibration, points)
    fitted.calibrate(verbose=False)
    check(fitted, calibration, 0.3)


def test_fit_errors():
    """Same errors as with the projections"""
    calibration = setup()
    points = image_points(calibration, step=30)
    fitted = solver(calibration, points)
    errors = fitted.fit_errors(fitted.get_parameters())
    expected = {
        f"{camera}_{target}_{rotation}": numpy.linalg.norm(
            fitted.get_target_projected(camera, target, rotation) - uv, axis=1
        ).sum()
        for camera, targets in points.items()
        for target, views in targets.items()
        for rotation, uv in views.items()
    }
    assert errors == pytest.approx(expected)


def test_max_iterations():
    calibration = setup()
    points = image_points(calibration)
    few, all_ = solver(calibration, points), solver(calibration, points)
    assert few.calibrate(verbose=False, max_iterations=2) > all_.calibrate(verbose=False)
