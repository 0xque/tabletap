"""Calibration through the production detector with synthetic input."""
from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from tabletap.calibrate import calibrate


def synthetic_calibration(mode="count", margin=None, *, bad_pair=False, noisy_work=False, loud_training=False):
    clock = {"now": 0.0, "phase": "noise", "frame": 0}

    def progress(phase, elapsed, duration, db):
        if elapsed == 0:
            clock.update(phase=phase, frame=0)

    class FakeMic:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read_filtered(self):
            clock["now"] += .025
            clock["frame"] += 1
            phase, frame = clock["phase"], clock["frame"]
            if phase == "noise":
                db = -62
            elif phase == "work":
                db = (-10 if loud_training else -43) if frame % 3 == 0 else -55
            elif phase == "tap":
                db = -14 if frame % 40 in (5, 15) else -58
            elif phase == "verify_work":
                db = -14 if noisy_work else -55
            else:
                db = -14 if frame in (12, 22) and (phase != "pair_3" or not bad_pair) else -58
            samples = np.full(1024, 32768 * 10**(db / 20))
            return samples, samples

    cfg = {"detection": {"gesture_mode": mode, "broadband_guard": False}}
    with patch("tabletap.calibrate.MicCapture", FakeMic), \
         patch("tabletap.calibrate.CaptureGuard") as guard, \
         patch("tabletap.calibrate.time.monotonic", side_effect=lambda: clock["now"]), \
         redirect_stdout(StringIO()):
        guard.return_value.identity = "fixture"
        return calibrate(cfg, duration_sec=1, margin_db=margin, progress=progress)


class CalibrationTests(TestCase):
    def test_count_mode_calibrates_with_work_floor_and_margin(self):
        result = synthetic_calibration()
        adjusted = synthetic_calibration(margin=5)
        self.assertEqual(result["work_peak_db"], -43)
        self.assertGreaterEqual(result["threshold_db"], -39)
        self.assertGreater(adjusted["threshold_db"], result["threshold_db"])
        self.assertLess(adjusted["threshold_db"], result["slam_peak_db"] - 2)

    def test_double_tap_calibrates_timing_and_validates_ten_fresh_pairs(self):
        result = synthetic_calibration(mode="double")
        self.assertEqual((result["pair_min_ms"], result["pair_max_ms"]), (180, 320))
        self.assertEqual(result["device_key"], "fixture")
        self.assertEqual(len(result["validated"]), 64)

    def test_overlap_and_missed_validation_pair_fail_closed(self):
        for arguments, message in [
            ({"bad_pair": True}, "9/10 clear pairs"),
            ({"noisy_work": True}, "normal work was too loud"),
            ({"loud_training": True}, "overlap"),
        ]:
            with self.subTest(arguments=arguments), self.assertRaisesRegex(ValueError, message):
                synthetic_calibration(**arguments)
