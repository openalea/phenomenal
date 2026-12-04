import pytest
from turntable_system import setup

from openalea.phenomenal.calibration import CalibrationSetup


@pytest.mark.parametrize("clockwise", [True, False])
def test_estimate_layout(clockwise):
    """Inverse of setup_calibration"""
    layout = {
        "south_camera": "side",
        "cameras": {
            "side": {"inclination": 88, "distance": 5500, "rotation_to_south": 0},
            "top": {"inclination": 2, "distance": 2700, "rotation_to_south": 90},
            "45left": {"inclination": 45, "distance": 3500, "rotation_to_south": 300},
        },
        "targets": {
            "blue": {"inclination": 47, "rotation_to_south": 87},
            "red": {"inclination": 50, "rotation_to_south": 267},
        },
    }
    cameras, targets = layout["cameras"], layout["targets"]
    system = CalibrationSetup(
        cameras={c: (d["distance"], d["inclination"]) for c, d in cameras.items()},
        targets={t: (0, d["inclination"]) for t, d in targets.items()},
        image_resolutions={c: 1 for c in cameras},
        image_sizes={c: (2048, 2448) for c in cameras},
        facings={
            t: {c: d["rotation_to_south"] - e["rotation_to_south"] for c, e in cameras.items()}
            for t, d in targets.items()
        },
        clockwise_rotation=clockwise,
    )
    cams, targs, reference, _ = system.setup_calibration("side", "blue")
    calibration = setup(clockwise=clockwise)
    calibration._cameras, calibration._targets = cams, targs
    found = CalibrationSetup.estimate_layout(calibration)
    assert found["south_camera"] == reference
    for kind in ("cameras", "targets"):
        assert found[kind].keys() == layout[kind].keys()
        for name, expected in layout[kind].items():
            assert found[kind][name] == pytest.approx(expected, abs=1e-6)
