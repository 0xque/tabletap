"""Offline regression tests for the shared production entry points."""
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time
from unittest import TestCase
from unittest.mock import MagicMock, patch
import wave

import numpy as np
import yaml

from tabletap.acoustic_profiles import device_identity, remember, select, verify_live, validation_settings
from tabletap.action import ActionRunner
from tabletap.bridge import CAPTURE_CHANGED, run_bridge
from tabletap.config import gesture_mode, init_config, load_config
from tabletap.daemon import run_service
from tabletap.ipc import ControlHub
from tabletap.mic import CaptureChanged
from tabletap.pattern import DoubleTapDetector
from tabletap.recognition import Recognition
from tabletap.replay import score

RATE = 44100
CHUNK = 1024
DEFAULT = Path(__file__).resolve().parents[1] / "tabletap" / "default_config.yaml"
DEVICES = [{"index": 0, "name": "Internal", "default": True, "channels": 1, "sample_rate": 8000}]


def write_wave(path, onsets):
    samples = np.zeros((84, CHUNK), dtype="<i2")
    t = np.arange(700) / RATE
    for onset in onsets:
        samples[onset, :700] = 26000 * np.sin(2 * np.pi * 250 * t) * np.exp(-200 * t)
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, RATE, 0, "NONE", ""))
        output.writeframes(samples.tobytes())


class GestureTests(TestCase):
    def test_init_new_user_and_keep_existing_mappings_and_mode(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            cfg = load_config(init_config(path))
            self.assertEqual(gesture_mode(cfg), "double")
            self.assertEqual(cfg["actions"], {})
            original = "actions:\n  single: {type: key, value: 'ctrl+a'}\n  double: {type: key, value: 'ctrl+b'}\n"
            path.write_text(original)
            self.assertEqual(gesture_mode(load_config(init_config(path))), "count")
            self.assertEqual(path.read_text(), original)
            path.write_text(original + "detection: {gesture_mode: double}\n")
            self.assertEqual(gesture_mode(load_config(path)), "double")
            self.assertEqual(load_config(path)["actions"]["single"]["value"], "ctrl+a")
            path.write_text(original + "detection: {gesture_mode: invalid}\n")
            with self.assertRaisesRegex(ValueError, "gesture_mode"):
                load_config(path)

    def test_pair_needs_two_in_band_and_burst_has_one_event(self):
        pattern = DoubleTapDetector(100, 420)
        self.assertIsNone(pattern.feed(0))
        self.assertIsNone(pattern.feed(.07))
        self.assertIsNone(pattern.feed(.8))
        event = pattern.feed(1.02, onset=1.0)
        self.assertEqual((event.key(), event.timestamp), ("double", 1.02))
        self.assertIsNone(pattern.feed(1.2))
        self.assertIsNone(pattern.feed(1.5))
        self.assertIsNone(pattern.feed(2.0))
        pattern.reset()
        self.assertIsNone(pattern.feed(2.2))
        self.assertEqual(pattern.feed(2.4).key(), "double")

    def test_broadband_interruption_resets_pending_pair(self):
        detector = Recognition({"detection": {"gesture_mode": "double"}})
        quiet, tap = np.ones(CHUNK), np.full(CHUNK, 8000)
        t = np.arange(CHUNK) / RATE
        broadband = 10000 * (np.sin(2 * np.pi * 250 * t) + np.sin(2 * np.pi * 1800 * t))
        for at, raw, filtered in [(0, quiet, quiet), (.1, tap, tap), (.13, quiet, quiet),
                                  (.2, broadband, tap), (.62, quiet, quiet),
                                  (.65, tap, tap), (.68, quiet, quiet)]:
            self.assertIsNone(detector.feed(raw, filtered, at)[-1])
        self.assertEqual(detector.pattern.first, .65)

    def test_replay_scores_wrong_actions_missed_trials_and_extras(self):
        labels = [
            {"first_onset_seconds": 0.1, "last_onset_seconds": 0.3, "pattern": "double", "action": "play"},
            {"first_onset_seconds": 1.0, "last_onset_seconds": 1.2, "pattern": "double"},
            {"first_onset_seconds": 2.0, "last_onset_seconds": 2.2, "pattern": "double"},
        ]
        events = [
            {"recognized_seconds": 0.4, "pattern": "double", "action": "next"},
            {"recognized_seconds": 1.1, "pattern": "double", "action": "play"},
            {"recognized_seconds": 2.3, "pattern": "double", "action": "play"},
        ]
        missed, wrong, extra, confusion, latency = score(events, labels, 4)
        self.assertEqual((missed, wrong, extra), (1, 1, 1))
        self.assertEqual(confusion[("double", "missed")], 1)
        self.assertAlmostEqual(latency[0], 100)

    def test_replay_cli_compares_both_frames_and_reports_known_events(self):
        with TemporaryDirectory() as directory:
            directory = Path(directory)
            config = directory / "cfg.yaml"
            cfg = load_config(DEFAULT)
            # The no-op sink must ignore the action's executable value.
            cfg["actions"]["double"] = {"name": "play", "type": "exec", "value": "/no-command"}
            config.write_text(yaml.safe_dump(cfg))
            write_wave(directory / "pair.wav", (12, 24))
            write_wave(directory / "quiet.wav", ())
            manifest = directory / "manifest.json"
            manifest.write_text(json.dumps({
                "data_source": "synthetic",
                "sessions": [
                    {"id": "pair", "wav": "pair.wav", "kind": "positive",
                     "labels": [{"pattern": "double", "action": "play", "last_onset_seconds": 24 * CHUNK / RATE}]},
                    {"id": "quiet", "wav": "quiet.wav", "kind": "normal_work"},
                ],
            }))
            for chunk in (1024, 512):
                result = subprocess.run(
                    [sys.executable, "-m", "tabletap", "replay", "--config", str(config),
                     "--manifest", str(manifest), "--chunk-size", str(chunk), "--revision", "synthetic-test"],
                    capture_output=True, text=True, check=True,
                )
                report = json.loads(result.stdout)
                self.assertEqual(report["action_sink"], "no-op")
                self.assertEqual(report["samples_per_frame"], chunk)
                self.assertEqual(report["correct_gesture_and_action_recall"], 1)
                self.assertEqual(report["false_mapped_actions"], 0)
                self.assertEqual(report["config_sha256"], sha256(config.read_bytes()).hexdigest())
                self.assertAlmostEqual(report["normal_work_hours"], 84 * CHUNK / RATE / 3600)
                self.assertGreater(report["false_mapped_actions_upper_95_per_hour"], 0)
                self.assertGreater(report["onset_to_recognition"]["p95_ms"], 0)
                print(f"synthetic replay {chunk}: {report['onset_to_recognition']}")


class AuthorizationTests(TestCase):
    def test_capture_changes_end_live_generation_before_more_actions(self):
        for trigger in ("resume", "default device", "hotplug", "read error", "gap", "config edit"):
            with self.subTest(trigger=trigger), TemporaryDirectory() as directory, ExitStack() as stack:
                path = Path(directory) / "config.yaml"
                cfg = {
                    "audio": {"sample_rate": 8000, "chunk_size": 200},
                    "filter": {"enabled": False},
                    "detection": {"gesture_mode": "double", "threshold_db": -35,
                                  "noise_floor_db": -65, "work_peak_db": -45, "slam_peak_db": -12},
                    "actions": {"double": {"type": "exec", "value": "must-never-run"}},
                }
                identity = device_identity(cfg, DEVICES)
                cfg["calibration"] = {"device_key": identity, "validated": validation_settings(cfg)}
                path.write_text(yaml.safe_dump(cfg))
                clock = [0.0]
                offset = [0.0]
                devices = list(DEVICES)
                topology = [("pcmC0D0c", 1)]
                frames = 0
                driver = MagicMock()
                stream = driver.open.return_value

                def read(*args, **kwargs):
                    nonlocal frames
                    frames += 1
                    clock[0] += .025
                    if frames == 51:
                        if trigger == "resume":
                            offset[0] += 2
                        elif trigger == "default device":
                            devices[:] = [{**devices[0], "index": 1, "name": "USB"}]
                        elif trigger == "hotplug":
                            topology[0] = ("pcmC0D0c", 2)
                        elif trigger == "read error":
                            raise OSError("stream disconnected")
                        elif trigger == "gap":
                            clock[0] += 2
                        else:
                            path.write_text(path.read_text() + "# external edit\n")
                    self.assertLess(frames, 70, "capture failed to revoke")
                    return np.ones(200, dtype=np.int16).tobytes()

                stack.enter_context(patch("tabletap.mic.list_input_devices", side_effect=lambda: devices))
                stack.enter_context(patch("tabletap.mic._sound_devices", side_effect=lambda: tuple(topology)))
                stack.enter_context(patch("tabletap.mic._suspend_offset", side_effect=lambda: offset[0]))
                stack.enter_context(patch("tabletap.mic.pyaudio.PyAudio", return_value=driver))
                stack.enter_context(patch("tabletap.bridge.time.monotonic", side_effect=lambda: clock[0]))
                lock = stack.enter_context(patch("tabletap.bridge.PIDLock"))
                lock.return_value.acquire.return_value = True
                sink = stack.enter_context(patch.object(ActionRunner, "_launch", side_effect=AssertionError("physical action")))
                stream.read.side_effect = read
                events = []
                status = run_bridge(path, live_seconds=60, event_sink=lambda kind, **fields: events.append((kind, fields)))
                self.assertEqual(status, CAPTURE_CHANGED)
                ready = next(fields for kind, fields in events if kind == "ready")
                self.assertTrue(ready["verified"])
                self.assertFalse(ready["dry_run"])
                self.assertEqual(events[-2][0], "capture_changed")
                self.assertFalse(any(kind == "dispatch" for kind, _ in events))
                sink.assert_not_called()
                stream.close.assert_called_once()
                driver.open.assert_called_once()
                self.assertEqual(driver.open.call_args.kwargs["input_device_index"], 0)

    def test_unverified_and_changed_profiles_cannot_arm(self):
        cfg = {"calibration": {"device_key": "old"}}
        with self.assertRaisesRegex(ValueError, "changed"):
            verify_live(cfg, identity="new", require_fresh=True)
        with self.assertRaisesRegex(ValueError, "needs calibration"):
            verify_live(cfg, identity="old", require_fresh=True)
        hub = ControlHub("/fake")
        hub.publish("ready", dry_run=True, verified=False)
        self.assertIn("error", hub.request({"command": "arm", "seconds": 5}))
        hub.publish("ready", dry_run=True, verified=True)
        hub.publish("capture_changed", message="USB removed")
        self.assertIn("error", hub.request({"command": "arm", "seconds": 5}))

    def test_saved_proof_follows_desk_timing_and_invalidates_after_edits(self):
        cfg = {
            "detection": {"gesture_mode": "double", "noise_floor_db": -65.0, "work_peak_db": -60.0,
                          "slam_peak_db": -14.0, "threshold_db": -42.0,
                          "pair_min_ms": 125, "pair_max_ms": 300},
            "calibration": {"device_key": "original"},
        }
        cfg["calibration"]["validated"] = validation_settings(cfg)
        remember(cfg, "original")
        self.assertFalse(select(cfg, "other-mic", "default"))
        self.assertTrue(select(cfg, "original", "default"))
        self.assertEqual(cfg["detection"]["pair_min_ms"], 125)
        verify_live(cfg, identity="original", require_fresh=True)
        cfg["filter"]["sensitivity_offset_db"] = -1
        with self.assertRaisesRegex(ValueError, "needs calibration"):
            verify_live(cfg, identity="original", require_fresh=True)

    def test_dispatch_timestamps_the_noop_executor_after_authorization(self):
        runner = ActionRunner({"double": {"type": "exec", "value": "example"}})
        order = []
        runner.authorization = lambda *, force: order.append(("checked", force))
        runner.on_dispatch = lambda key, at, onset: order.append((key, at, onset))
        started = time.monotonic()
        try:
            with patch.object(runner, "_launch", side_effect=lambda command: order.append(command)):
                runner.run("double", recognized_at=started).result(timeout=2)
        finally:
            runner.shutdown()
        self.assertEqual(order[:2], [("checked", False), ("checked", True)])
        self.assertEqual(order[2][0], "double")
        self.assertGreaterEqual(order[2][1], started)
        self.assertEqual(order[2][2], started)
        self.assertEqual(order[3], "example")

    def test_daemon_reopens_preview_and_discards_pending_arm_after_change(self):
        with TemporaryDirectory() as directory:
            hub = ControlHub(Path(directory) / "engine.sock")
            calls = []
            def bridge(_config, _category, dry_run, seconds, *, control, held_lock):
                calls.append((dry_run, seconds))
                hub.publish("ready", dry_run=dry_run, verified=True)
                if len(calls) == 1:
                    hub.request({"command": "arm", "seconds": 5})
                    return CAPTURE_CHANGED
                hub.request({"command": "stop"})
                return 0
            with patch("tabletap.daemon.run_bridge", side_effect=bridge), \
                 patch("tabletap.daemon.PIDLock"), \
                 patch.object(ControlHub, "__enter__", return_value=hub):
                self.assertEqual(run_service(hub_factory=lambda: hub), 0)
            self.assertEqual(calls, [(True, None), (True, None)])

    def test_waiting_workflow_rechecks_capture_panic_and_expiry(self):
        for reason in ("capture", "panic", "expiry"):
            with self.subTest(reason=reason):
                entered = Event()
                changed = Event()
                value = json.dumps([{"type": "wait", "value": 800}, {"type": "exec", "value": "should-not-run"}])
                runner = ActionRunner({"double": {"type": "workflow", "value": value}})
                perform_step = runner._run_step
                def enter(step):
                    entered.set()
                    return perform_step(step)
                def authorization(*, force):
                    if changed.is_set():
                        raise CaptureChanged("resume")
                runner.authorization = authorization
                try:
                    with patch.object(runner, "_run_step", side_effect=enter), patch.object(runner, "_launch") as sink:
                        future = runner.run("double")
                        self.assertTrue(entered.wait(2))
                        if reason == "capture":
                            changed.set()
                        elif reason == "panic":
                            runner.cancel()
                        else:
                            runner.deadline = time.monotonic() - 1
                        with self.assertRaises(RuntimeError):
                            future.result(timeout=2)
                        sink.assert_not_called()
                finally:
                    runner.shutdown()
