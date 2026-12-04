"""Offline detector comparison with explicit local PCM inputs and a no-op sink."""
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
import resource
import time
import wave

import numpy as np
from scipy.stats import chi2

from .action import ActionRunner
from .config import gesture_mode, load_config
from .filter import StatefulBandpass, make_bandpass
from .recognition import Recognition


def percentiles(values):
    if not values:
        return None
    return dict(zip(("p50_ms", "p95_ms"), np.percentile(values, (50, 95)).tolist()))


def score(events, labels, duration):
    """Match one event per deliberate trial. Measure negatives in separate sessions."""
    confusion = Counter()
    latency = []
    misses = wrong = extras = 0
    event_index = 0
    for index, label in enumerate(labels):
        onset = label["last_onset_seconds"]
        end = min(onset + 1.5, labels[index + 1].get("first_onset_seconds", labels[index + 1]["last_onset_seconds"])
                  if index + 1 < len(labels) else math.nextafter(duration, math.inf))
        while event_index < len(events) and events[event_index]["recognized_seconds"] < onset:
            extras += 1
            event_index += 1
        if event_index == len(events) or events[event_index]["recognized_seconds"] >= end:
            misses += 1
            confusion[(label["pattern"], "missed")] += 1
            continue
        event = events[event_index]
        event_index += 1
        confusion[(label["pattern"], event["pattern"])] += 1
        if event["pattern"] != label["pattern"] or ("action" in label and event["action"] != label["action"]):
            wrong += 1
        else:
            latency.append((event["recognized_seconds"] - onset) * 1000)
    extras += len(events) - event_index
    return misses, wrong, extras, confusion, latency


def replay_session(cfg, session, path, chunk):
    detector = Recognition(cfg)
    audio, filt = cfg.get("audio", {}), cfg.get("filter", {})
    category = session.get("category")
    actions = cfg.get("actions", {})
    if category is not None and category not in actions:
        raise ValueError("Unknown replay action category")
    runner = ActionRunner(actions, category=category)
    events, dispatch_delays = [], []
    try:
        with wave.open(str(path), "rb") as source:
            rate, channels = source.getframerate(), source.getnchannels()
            if source.getsampwidth() != 2 or rate != detector.rate or channels != audio.get("channels", 1):
                raise ValueError("Replay WAV must be 16-bit PCM at the configured rate and channel count")
            band = StatefulBandpass(make_bandpass(filt.get("low", 20), filt.get("high", 200), rate),
                                     channels) if filt and filt.get("enabled", True) else None
            duration = source.getnframes() / rate
            frames = 0
            pcm_hash = sha256()
            while data := source.readframes(chunk):
                pcm_hash.update(data)
                raw = np.frombuffer(data, dtype="<i2").reshape(-1, channels)
                if channels == 1:
                    raw = raw[:, 0]
                frames += len(raw)
                filtered = band.process(raw) if band is not None else raw
                _, _, _, event = detector.feed(raw, filtered, frames / rate)
                if event is None or (event.key() == "quadruple" and not detector.detection.get("enable_four_taps")):
                    continue
                recognized = time.monotonic()
                action = runner._get_action(event.key())
                mapped = bool(action and str(action.get("value", "")).strip())
                if mapped:
                    # Timestamp the no-op sink. No ActionRunner job is submitted.
                    dispatch_delays.append((time.monotonic() - recognized) * 1000)
                events.append({
                    "pattern": event.key(), "recognized_seconds": event.timestamp,
                    "action": (action.get("name") or event.key()) if mapped else None,
                    **detector.last_impact,
                })
    finally:
        runner.shutdown()
    if not duration or frames / rate != duration:
        raise ValueError("Replay WAV is empty or truncated")
    labels = session.get("labels", [])
    if not isinstance(labels, list) or any(not isinstance(label, dict) for label in labels):
        raise ValueError("Replay labels must be a list of mappings")
    previous = -1.0
    for label in labels:
        onset = label["last_onset_seconds"]
        if type(onset) not in (float, int) or not previous < onset < duration or onset < 0:
            raise ValueError("Replay labels must be ordered and within the WAV duration")
        first = label.get("first_onset_seconds", onset)
        if type(first) not in (float, int) or not previous < first <= onset or first < 0:
            raise ValueError("Trial onsets must be ordered and must not overlap")
        if label["pattern"] not in ("single", "double", "triple", "quadruple"):
            raise ValueError("Unknown labeled gesture")
        previous = onset
    if session["kind"] not in ("positive", "normal_work") or bool(labels) != (session["kind"] == "positive"):
        raise ValueError("Positive sessions need labels; normal-work sessions must have none")
    misses, wrong, extras, confusion, latency = score(events, labels, duration)
    mapped_count = sum(event["action"] is not None for event in events)
    return {
        "id": session["id"], "kind": session["kind"], "pcm_sha256": pcm_hash.hexdigest(),
        **{key: session[key] for key in ("user", "device", "surface", "split") if key in session},
        "duration_seconds": duration, "trials": len(labels), "missed": misses, "wrong": wrong,
        "extra_gestures": extras, "recognized": len(events), "mapped": mapped_count,
        "confusion": {f"{expected}->{actual}": count for (expected, actual), count in confusion.items()},
        "onset_to_recognition": percentiles(latency),
        "recognition_to_noop": percentiles(dispatch_delays),
    }, latency, dispatch_delays


def replay(config_path, manifest_path, chunk_size=None, revision=None):
    config_digest = sha256(Path(config_path).read_bytes()).hexdigest()
    cfg = load_config(config_path)
    manifest_path = Path(manifest_path)
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    sessions = manifest.get("sessions") if isinstance(manifest, dict) else None
    if not isinstance(sessions, list) or not sessions or any(
        not isinstance(session, dict) or not isinstance(session.get("id"), str) or not session["id"]
        for session in sessions
    ) or len({session["id"] for session in sessions}) != len(sessions):
        raise ValueError("Provide at least one replay session with unique IDs")
    chunk = chunk_size if chunk_size is not None else cfg.get("audio", {}).get("chunk_size", 1024)
    if type(chunk) is not int or not 128 <= chunk <= 8192:
        raise ValueError("Replay frame size must be between 128 and 8192 samples")
    start = time.process_time()
    rows, latencies, dispatches = [], [], []
    for session in sessions:
        row, latency, dispatch = replay_session(cfg, session, manifest_path.parent / session["wav"], chunk)
        rows.append(row)
        latencies.extend(latency)
        dispatches.extend(dispatch)
    exposure = math.fsum(row["duration_seconds"] for row in rows if row["kind"] == "normal_work") / 3600
    false_actions = sum(row["mapped"] for row in rows if row["kind"] == "normal_work")
    trials = sum(row["trials"] for row in rows)
    misses = sum(row["missed"] for row in rows)
    wrong = sum(row["wrong"] for row in rows)
    if config_digest != sha256(Path(config_path).read_bytes()).hexdigest():
        raise ValueError("Configuration changed during replay")
    return {
        "revision": revision, "config_sha256": config_digest,
        "manifest_sha256": sha256(manifest_bytes).hexdigest(),
        "gesture_mode": gesture_mode(cfg), "samples_per_frame": chunk,
        "data_source": manifest.get("data_source", "unspecified"), "action_sink": "no-op",
        "sessions": rows,
        "normal_work_hours": exposure, "false_mapped_actions": false_actions,
        "false_mapped_actions_per_hour": false_actions / exposure if exposure else None,
        "false_mapped_actions_upper_95_per_hour": float(chi2.ppf(.95, 2 * (false_actions + 1)) / (2 * exposure)) if exposure else None,
        "trials": trials, "missed": misses, "wrong": wrong,
        "correct_gesture_and_action_recall": (trials - misses - wrong) / trials if trials else None,
        "onset_to_recognition": percentiles(latencies),
        "recognition_to_noop": percentiles(dispatches),
        "replay_cpu_seconds": time.process_time() - start,
        "process_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }
