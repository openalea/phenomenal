import numpy
import pytest
from turntable_system import image_points, setup, top_alone

from openalea.phenomenal.calibration import Calibration, CalibrationSolver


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


def projections(calibration, rotations=(0, 42, 200)):
    return {
        (c, t, r): calibration.get_target_projected(c, t, r)
        for c in calibration._cameras
        for t in calibration._targets
        for r in rotations
    }


def test_set_frame_convention():
    """The frame turns around the axis, the projections do not change"""
    calibration = top_alone(offset=90)
    before = projections(calibration)
    calibration.set_frame_convention("position")
    camera = calibration._cameras["top"]
    assert (camera._pos_x, camera._pos_y) == pytest.approx((0, -90), abs=1e-6)
    after = projections(calibration)
    for key in before:
        numpy.testing.assert_allclose(after[key], before[key], atol=1e-6)
    calibration.set_frame_convention("image")
    assert calibration._cameras["top"]._rot_z == pytest.approx(0, abs=1e-9)
    assert calibration._cameras["top"]._pos_x == pytest.approx(90, abs=1e-6)
    with pytest.raises(ValueError, match="on the axis"):
        top_alone(offset=0).set_frame_convention("position")


def test_frame_convention_dump(tmp_path):
    calibration = top_alone()
    calibration.dump(tmp_path / "calibration.json")
    assert Calibration.load(tmp_path / "calibration.json").frame_convention == "image"
    setup().dump(tmp_path / "side.json")
    assert "frame_convention" not in open(tmp_path / "side.json").read()
    assert Calibration.load(tmp_path / "side.json").frame_convention == "position"


@pytest.mark.parametrize("offset", [0, 90])
def test_top_camera_alone(offset):
    """A camera above the turntable, possibly on its axis, is the reference (image convention)"""
    calibration = top_alone(offset)
    points = image_points(calibration)
    start = CalibrationSolver(
        cameras=calibration._cameras,
        targets=calibration._targets,
        target_points=calibration._targets_points,
        image_points=points,
        reference_camera="top",
        frame_convention="image",
    )
    camera = start._cameras["top"]
    camera._focal_length_x *= 1.1
    camera._rot_x += 0.03
    camera._pos_x += 30
    for target in start._targets.values():
        target._pos_x += 50
        target._rot_z += 0.3
    error = start.calibrate(verbose=False, fit_angle_factor=False)
    assert error == pytest.approx(0.2 * numpy.sqrt(numpy.pi / 2), rel=0.05)
    assert start._cameras["top"]._rot_z == 0
    check(start, calibration, 0.1)


def test_reference_out_of_convention():
    calibration = setup()
    start = solver(calibration, image_points(calibration, step=30))
    start._cameras["side"]._pos_x = 10
    with pytest.raises(ValueError, match="set_frame_convention"):
        start.calibrate(verbose=False)


def test_obliquities():
    """The simulated images are those where the targets are seen less obliquely than arccos(0.45)"""
    calibration = setup()
    points = image_points(calibration, step=6)
    start = solver(calibration, points)
    start.set_values(cameras=calibration._cameras, targets=calibration._targets)
    angles = [a for targets in start.obliquities().values() for views in targets.values() for a in views.values()]
    assert len(angles) == sum(len(v) for targets in points.values() for v in targets.values())
    assert max(angles) < numpy.degrees(numpy.arccos(0.45))
    # the targets are tilted by 47 degrees: the side camera never sees them facing it
    assert 35 < min(angles) < 45


def test_max_obliquity():
    calibration = setup()
    points = image_points(calibration, step=6)
    fitted = solver(calibration, points)
    error = fitted.calibrate(verbose=False, max_obliquity=55)
    angles = fitted.obliquities()
    expected = sorted((c, t, r) for c, targets in angles.items() for t, views in targets.items()
                      for r, a in views.items() if a > 55)
    assert len(expected) >= 5
    assert fitted.oblique == expected
    used = sum(len(v) for targets in points.values() for v in targets.values()) - len(expected)
    assert fitted.calibration_statistics["total_points"] == used * 48
    assert error == pytest.approx(0.2 * numpy.sqrt(numpy.pi / 2), rel=0.05)
    check(fitted, calibration)
    # without the limit, all images are used again
    fitted.calibrate(verbose=False)
    assert fitted.oblique == []


def test_max_error():
    """Images whose corners are shifted (a poor detection) are not used"""
    calibration = setup()
    points = image_points(calibration, step=6)
    shifted = [(c, t, next(iter(views))) for c, t in (("side", "blue"), ("top", "red"))
               for views in [points[c][t]]]
    for c, t, r in shifted:
        points[c][t][r] = points[c][t][r] + (3, 0)
    fitted = solver(calibration, points)
    fitted.calibrate(verbose=False, max_error=1)
    assert fitted.imprecise == sorted(shifted)
    errors = fitted.image_errors()
    assert all(errors[c][t][r] > 2.5 for c, t, r in shifted)
    assert max(e for c, targets in errors.items() for t, views in targets.items()
               for r, e in views.items() if (c, t, r) not in shifted) < 1
    check(fitted, calibration)
    fitted.calibrate(verbose=False)
    assert fitted.imprecise == []


def test_dump_load(tmp_path):
    """A solver is saved with the points it is fitted on"""
    calibration = setup()
    points = image_points(calibration, step=6)
    first = next(iter(points["side"]["blue"]))
    points["side"]["blue"][first] = points["side"]["blue"][first] + (3, 0)
    fitted = solver(calibration, points)
    error = fitted.calibrate(verbose=False, max_error=1)
    assert fitted.imprecise == [("side", "blue", first)]
    fitted.dump(tmp_path / "solver.json")
    again = CalibrationSolver.load(tmp_path / "solver.json")
    # target keys become strings in JSON
    assert again.imprecise == [(c, str(t), r) for c, t, r in fitted.imprecise]
    assert again._nb_image_points == fitted._nb_image_points
    assert again.calibration_error()[1] == pytest.approx(error)
    for camera, targets in fitted._image_points.items():
        for target, views in targets.items():
            for r, uv in views.items():
                numpy.testing.assert_allclose(again._image_points[camera][str(target)][r], uv)
    # a Calibration reads it too
    assert Calibration.load(tmp_path / "solver.json")._cameras.keys() == fitted._cameras.keys()
