"""JSON-lines audio bridge consumed by the OpenTUI front end.

Stdout is machine-readable events; diagnostic logs go to stderr.
The bridge intentionally keeps all audio processing and actions local.
"""
from __future__ import annotations

import json
import logging
from queue import Full, Queue
import threading
import signal
import sys
import time
from pathlib import Path

import numpy as np

import yaml

from .action import ActionRunner
from .acoustic_profiles import verify_live
from .config import init_config, load_config
from .lock import PIDLock
from .mic import CaptureChanged, CaptureGuard, MicCapture, MicDisconnected, rms_db
from .recognition import Recognition

log = logging.getLogger(__name__)
_emit_lock = threading.Lock()


def emit(kind: str, **fields) -> None:
    def scalar(value):
        if hasattr(value, "item"):
            return value.item()  # NumPy scalar to a native JSON type.
        raise TypeError(f"Unsupported bridge value: {type(value).__name__}")

    line = json.dumps({"type": kind, **fields},
                      separators=(",", ":"), default=scalar)
    # Worker threads can finish launching actions while the mic emits levels.
    # Serialize a complete JSON line per write for the terminal bridge.
    with _emit_lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()



def stream_bridge(**options):
    """Keep a slow JSONL consumer off the capture and action threads."""
    pending = Queue(maxsize=256)
    failed = threading.Event()

    def write_events():
        try:
            while (item := pending.get()) is not None:
                kind, fields = item
                emit(kind, **fields)
        except OSError:
            failed.set()

    def publish(kind, **fields):
        if failed.is_set():
            raise OSError("Bridge output is closed")
        try:
            pending.put_nowait((kind, fields))
        except Full as exc:
            raise OSError("Bridge output is stalled") from exc

    writer = threading.Thread(target=write_events, daemon=True, name="bridge-output")
    writer.start()
    try:
        return run_bridge(event_sink=publish, **options)
    except OSError:
        return 1
    finally:
        try:
            pending.put(None, timeout=.25)
            writer.join(timeout=.25)
        except Full:
            pass

CAPTURE_CHANGED = 4


def run_bridge(config_path=None, category=None, dry_run=False, live_seconds=None, *, control=None, held_lock=None, event_sink=None, duration=None) -> int:
    """Listen continuously, report live levels/gestures, and execute mapped actions.

    A lock prevents a TUI bridge from racing the old systemd daemon.
    """
    def report(kind, **fields):
        if event_sink is not None:
            event_sink(kind, **fields)
        elif control is None:
            emit(kind, **fields)
        else:
            control.publish(kind, **fields)
            if kind in ("error", "gesture", "action_result", "ready", "live_expired", "capture_changed"):
                log.info("%s: %s", kind, fields)
    try:
        if config_path is None:
            config_path = init_config()
        config_path = Path(config_path)
        cfg = load_config(config_path)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        report("error", message=f"Cannot load TableTap config: {exc}")
        return 2
    if duration is not None and (live_seconds is not None or not 0 < duration <= 600):
        report("error", message="Preview duration must be between 0 and 600 seconds")
        return 2
    if live_seconds is not None:
        if dry_run or not 0 < live_seconds <= 600:
            report("error", message="A live authorization must be between 0 and 600 seconds, and cannot be used with --dry-run")
            return 2
    dry_run = dry_run or live_seconds is None
    audio = cfg.get("audio", {})
    filter_cfg = cfg.get("filter", {})
    detection = cfg.get("detection", {})
    if category is not None and category not in cfg.get("actions", {}):
        report("error", message=f"Unknown category: {category}")
        return 2
    recognition = Recognition(cfg)
    runner = ActionRunner(
        cfg.get("actions", {}),
        category=category,
        on_result=lambda pattern, status, message: report(
            "action_result", pattern=pattern, status=status, message=message
        ),
    )
    lock = held_lock or PIDLock()
    if held_lock is None and not lock.acquire():
        report("error", message="Another TableTap listener is already running")
        runner.shutdown()
        return 3

    running = True
    if control is not None:
        control.set_runner(runner)

    def stop(_signum, _frame):
        nonlocal running
        running = False
        runner.cancel()
        if control is not None:
            control.signal_stop()

    previous_int = signal.signal(signal.SIGINT, stop)
    previous_term = signal.signal(signal.SIGTERM, stop)
    previous_hup = signal.signal(signal.SIGHUP, lambda *_: control.signal_reload()) if control is not None else None

    def handle(event):
        if event is None or not running or (control is not None and control.interrupted.is_set()):
            return
        key = event.key()
        if key == "quadruple" and not detection.get("enable_four_taps", False):
            report("rejected", reason="four-tap gesture disabled for safety")
            return
        action = runner._get_action(key)
        name = action.get("name") or action.get("value") if action else "unmapped"
        executable = isinstance(action, dict) and bool(str(action.get("value", "")).strip())
        queued = executable and not dry_run and runner.run(key, recognized_at=event.timestamp) is not None
        report("gesture", pattern=key, action=name, dispatched=queued,
               recognized_at=event.timestamp, **recognition.last_impact)

    try:
        guard = CaptureGuard(cfg, config_path)
        if load_config(config_path) != cfg:
            raise CaptureChanged("Configuration changed while opening the microphone")
        runner.authorization = guard.check
        runner.on_dispatch = lambda key, now, recognized_at: report(
            "dispatch", pattern=key, dispatched_at=now, recognized_at=recognized_at,
        )
        deadline = time.monotonic() + live_seconds if live_seconds is not None else None
        runner.deadline = deadline
        verified = False
        verification_error = None
        try:
            verify_live(cfg, identity=guard.identity, require_fresh=True)
        except ValueError as exc:
            verification_error = str(exc)
        if verification_error is not None and not dry_run:
            report("error", message=verification_error)
            return 2
        with MicCapture(audio, filter_cfg, guard=guard) as mic:
            if verification_error is None:
                verified = verify_capture(mic, recognition.limit_db(), control)
                if not verified:
                    verification_error = "Microphone did not pass the quiet check. Quiet the desk or recalibrate."
            if control is not None and control.interrupted.is_set():
                return 0
            if not running:
                return 0
            if deadline is not None and time.monotonic() >= deadline:
                report("live_expired", message="Live action authorization expired")
                return 0
            if not dry_run and not verified:
                report("error", message=verification_error)
                return 2
            report(
                "ready", category=category or "default",
                dry_run=dry_run, threshold_db=round(recognition.limit_db(), 1),
                verified=verified, message=verification_error,
                **({"config_path": str(config_path.absolute())} if control is not None else {}),
            )
            last_level_at = 0.0
            preview_end = time.monotonic() + duration if duration is not None else None
            while running and not (control is not None and control.interrupted.is_set()):
                if preview_end is not None and time.monotonic() >= preview_end:
                    break
                if deadline is not None and time.monotonic() >= deadline:
                    runner.cancel()
                    report("live_expired", message="Live action authorization expired")
                    break
                raw, filtered = mic.read_filtered()
                if control is not None and control.interrupted.is_set():
                    break
                now = time.monotonic()
                db, limit, spike, event = recognition.feed(
                    raw, filtered, now, captured_at=getattr(mic, "read_completed_at", now),
                )
                impact = recognition.impact
                if impact.confirmed_peak is not None:
                    report("impact_sample", db=round(impact.confirmed_peak, 1), accepted=True,
                           **recognition.last_impact)
                if impact.rejected_reason and impact.rejected_reason != "echo / too close":
                    report("rejected", reason=impact.rejected_reason,
                           db=round(db, 1), threshold_db=round(limit, 1))
                if impact.near_miss is not None:
                    report("near_miss", **impact.near_miss)
                handle(event)
                if now - last_level_at >= 0.1:
                    report(
                        "level", db=round(db, 1),
                        threshold_db=round(recognition.limit_db(), 1),
                        spike=spike,
                    )
                    last_level_at = now
    except CaptureChanged as exc:
        runner.cancel()
        report("capture_changed", message=f"{exc}. Live actions revoked. Verify in preview and arm again.")
        return CAPTURE_CHANGED
    except (MicDisconnected, OSError, ImportError, ValueError, RuntimeError) as exc:
        report("error", message=str(exc))
        return 1
    except Exception as exc:
        log.exception("Audio bridge crashed")
        report("error", message=str(exc))
        return 1
    finally:
        runner.cancel()
        runner.shutdown()
        if control is not None:
            control.set_runner(None)
        if held_lock is None:
            lock.release()
        signal.signal(signal.SIGINT, previous_int)
        signal.signal(signal.SIGTERM, previous_term)
        if control is None:
            report("stopped")
        else:
            signal.signal(signal.SIGHUP, previous_hup)
    return 0


def verify_capture(mic, limit, control):
    """Check one second of fresh frames against the calibrated quiet margin."""
    remaining = mic.sample_rate
    has_signal = False
    while remaining > 0:
        if control is not None and control.interrupted.is_set():
            return False
        raw, filtered = mic.read_filtered()
        if not len(raw) or not np.isfinite(filtered).all() or rms_db(filtered) >= limit:
            return False
        has_signal |= bool(np.any(raw))
        remaining -= len(raw)
    return has_signal

def run_calibration(config_path=None) -> int:
    """Calibrate through machine-readable progress events for the TUI."""
    from contextlib import redirect_stdout
    from .calibrate import calibrate
    from .config import invalidate_calibration, save_calibration

    output = sys.stdout
    try:
        if config_path is None:
            config_path = init_config()
        cfg = load_config(config_path)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(json.dumps({"type": "error", "message": f"Cannot load TableTap config: {exc}"}), file=output, flush=True)
        return 2
    lock = PIDLock()
    if not lock.acquire():
        print(json.dumps({"type": "error", "message": "Another TableTap listener is running. Stop it before calibration."}),
              file=output, flush=True)
        return 3
    last_progress_at = 0.0

    def progress(phase, elapsed, duration, db):
        nonlocal last_progress_at
        now = time.monotonic()
        if elapsed and now - last_progress_at < 0.12:
            return
        last_progress_at = now
        record = {
            "type": "calibration_progress", "phase": phase,
            "elapsed": round(elapsed, 2), "duration": duration,
        }
        if db is not None:
            record["db"] = round(db, 1)
        print(json.dumps(record), file=output, flush=True)

    try:
        # calibrate() includes human-readable prompts for the old CLI. Keep
        # them on stderr so stdout remains a JSONL-only protocol for OpenTUI.
        if cfg.get("calibration", {}).get("validated"):
            invalidate_calibration(config_path)
            cfg = load_config(config_path)
        with redirect_stdout(sys.stderr):
            result = calibrate(cfg, progress=progress, config_path=config_path)
        save_calibration(cfg, result, config_path, identity=result["device_key"])
        print(json.dumps({"type": "calibration_done", **result}),
              file=output, flush=True)
        return 0
    except (MicDisconnected, OSError, ImportError, ValueError) as exc:
        print(json.dumps({"type": "error", "message": str(exc)}),
              file=output, flush=True)
        return 1
    finally:
        lock.release()
