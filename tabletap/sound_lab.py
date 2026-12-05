"""Opt-in sound classification. Microphone use is explicit; no actions execute."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import wave

import numpy as np
from scipy.signal import find_peaks

LABELS = ("gentle_knock", "tap", "clap", "finger_snap", "typing",
          "sudden_noise", "background")
# Features use physical units, with typical perceptible differences as scales.
SCALE = np.array([14., 8., 1.5, .25, .25, .12, 1.3, .22, .25])
DIM = len(SCALE)
SCHEMA = "tabletap-sound-lab-v2"


def read_pcm(path, max_seconds=2):
    with wave.open(str(path), "rb") as f:
        n, rate, ch = f.getnframes(), f.getframerate(), f.getnchannels()
        if f.getsampwidth() != 2 or not 8000 <= rate <= 96000 or ch not in (1, 2):
            raise ValueError("Use 16-bit PCM WAV at 8–96 kHz, mono or stereo")
        if not rate / 10 <= n <= max_seconds * rate:
            raise ValueError(f"WAV must be 0.1–{max_seconds} seconds")
        pcm = f.readframes(n)
        if len(pcm) != n * ch * 2:
            raise ValueError("Truncated WAV")
    x = np.frombuffer(pcm, dtype="<i2").reshape(-1, ch)
    # Preserve polarity/energy instead of cancelling opposite stereo channels.
    lane = int(np.argmax(np.mean(x.astype(float) ** 2, axis=0)))
    identity = hashlib.sha256(f"{rate}/{ch}/".encode() + pcm).hexdigest()
    return x[:, lane].astype(float) / 32768, rate, identity


def features(x, rate):
    # Detect clipping on the raw PCM, not after subtracting DC.
    rails = np.abs(x) >= .995
    x = x - np.median(x)
    peak_i = int(np.argmax(np.abs(x)))
    peak = abs(x[peak_i])
    if peak < .001 or peak_i < rate * .018 or len(x) - peak_i < rate * .080:
        return None
    left = peak_i - int(rate * .018)
    right = min(len(x), peak_i + int(rate * .180))
    segment = x[left:right]
    power = segment ** 2
    if np.sum(power) == 0:
        return None
    cdf = np.cumsum(power) / np.sum(power)
    width = (np.searchsorted(cdf, .95) - np.searchsorted(cdf, .05)) / rate
    rms = np.sqrt(np.mean(power))
    spread = np.abs(np.fft.rfft(segment)) ** 2
    freq = np.fft.rfftfreq(len(segment), 1 / rate)
    energy = max(float(np.sum(spread)), 1e-20)
    lo = float(np.sum(spread[freq < 450]) / energy)
    hi = float(np.sum(spread[freq > 2400]) / energy)
    # Reject sustained sound using duration and decay as well as spectral shape.
    tail = float(np.sum(power[int(rate * .075):]) / np.sum(power))
    # Keep the local impact shape and also model the wider activity pattern:
    # a series of keystrokes can resemble one snap if only the peak is used.
    hop = max(1, int(rate * .005))
    frames = x[:len(x) // hop * hop].reshape(-1, hop)
    envelope = np.sqrt(np.mean(frames ** 2, axis=1))
    floor = float(np.quantile(envelope, .2))
    ceiling = float(np.max(envelope))
    cutoff = max(4 * floor, .18 * ceiling, .0006)
    peaks, _ = find_peaks(envelope, height=cutoff, distance=8,
                          prominence=max(.13 * ceiling, 2 * floor))
    if np.any(rails):
        # A built-in keyboard is close to the mic. Brief flat peaks can
        # still leave usable typing rhythm; isolated or sustained clipping
        # is not enough to identify an impact.
        starts_and_ends = np.flatnonzero(np.diff(np.r_[False, rails, False]))
        longest = max(starts_and_ends[1::2] - starts_and_ends[::2])
        if len(peaks) < 3 or np.mean(rails) > .012 or longest > max(1, int(rate * .002)):
            return None
    active = float(np.mean(envelope >= cutoff))
    mid = float(np.sum(spread[(freq >= 450) & (freq <= 2400)]) / energy)
    return np.array([20 * np.log10(peak), 20 * np.log10(peak / rms),
                     np.log1p(width * 1000), lo, hi, tail,
                     np.log1p(len(peaks)), active, mid]) / SCALE


def _json(path):
    with Path(path).open("rb") as src:
        data = src.read(256 * 1024 + 1)
    if len(data) > 256 * 1024:
        raise ValueError("Sound Lab JSON exceeds 256 KiB")
    return json.loads(data)


def samples(path):
    path = Path(path)
    rows = _json(path)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 240:
        raise ValueError("Manifest must be a JSON list of 1–240 labeled recordings")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("label") not in LABELS or not isinstance(row.get("wav"), str):
            raise ValueError("Each sample needs a supported label and a WAV path")
        x, rate, digest = read_pcm(path.parent / row["wav"])
        if digest in seen:
            raise ValueError("Duplicate audio in manifest")
        seen.add(digest)
        yield row["label"], digest, features(x, rate)


def fit(path):
    groups = {k: [] for k in LABELS}
    seen = []
    for label, digest, f in samples(path):
        seen.append(digest)
        if f is None:
            if label == "background":
                continue
            raise ValueError(f"Unusable {label} clip: leave silence around a single unclipped impact")
        groups[label].append(f)
    if any(len(group) < 5 for group in groups.values()):
        raise ValueError("Need at least five usable distinct clips per label, including background sounds")
    model = {"schema": SCHEMA, "labels": {}, "training_hashes": seen}
    for label, group in groups.items():
        center = np.median(group, axis=0)
        distances = np.linalg.norm(group - center, axis=1)
        radius = float(np.clip(np.percentile(distances, 90) + .30, .48, 2.25))
        model["labels"][label] = {"center": center.tolist(), "radius": radius}
    return model


def _validate(model):
    if not isinstance(model, dict) or model.get("schema") != SCHEMA:
        raise ValueError("Unknown acoustic model format")
    labels = model.get("labels")
    if not isinstance(labels, dict) or set(labels) != set(LABELS):
        raise ValueError("Acoustic model labels do not match")
    hashes = model.get("training_hashes")
    if not isinstance(hashes, list) or not 5 * len(LABELS) <= len(hashes) <= 240 or any(
        not isinstance(h, str) or len(h) != 64 or any(c not in "0123456789abcdef" for c in h) for h in hashes
    ) or len(set(hashes)) != len(hashes):
        raise ValueError("Invalid acoustic model training fingerprints")
    for item in labels.values():
        if not isinstance(item, dict):
            raise ValueError("Invalid acoustic prototype")
        row, radius = item.get("center"), item.get("radius")
        if not isinstance(row, list) or len(row) != DIM or any(
            type(x) not in (int, float) or not -1000 <= x <= 1000 for x in row
        ) or type(radius) not in (int, float) or not .48 <= radius <= 2.25:
            raise ValueError("Invalid acoustic prototype")
    return model


def predict(model, feature):
    if feature is None:
        return {"label": "unknown", "reason": "no clean isolated event"}
    distances = sorted((float(np.linalg.norm(feature - proto["center"])), label, proto["radius"])
                       for label, proto in model["labels"].items())
    (distance, label, radius), (second, *_rest) = distances[:2]
    if distance > radius or second - distance < .32:
        return {"label": "unknown", "reason": "ambiguous or outside calibration"}
    return {"label": label, "distance": round(distance, 3), "margin": round(second - distance, 3)}


def run(args):
    if args.operation == "fit":
        model = fit(args.input)
        with Path(args.model).open("x", encoding="utf-8") as dst:
            json.dump(model, dst, allow_nan=False, separators=(",", ":"))
        return {"trained": len(model["training_hashes"]), "labels": LABELS, "actions": False}
    model = _validate(_json(args.model))
    if args.operation == "classify":
        x, rate, _ = read_pcm(args.input)
        return {**predict(model, features(x, rate)), "actions": False}
    matrix = {label: {} for label in LABELS}
    training = set(model["training_hashes"])
    count = 0
    for expected, digest, feature in samples(args.input):
        if digest in training:
            raise ValueError("Evaluation contains audio also used for training")
        actual = predict(model, feature)["label"]
        stats = matrix[expected]
        stats[actual] = stats.get(actual, 0) + 1
        count += 1
    return {"samples": count, "confusion": matrix, "actions": False}


@contextmanager
def _capture(config_path):
    from .config import load_config
    from .lock import PIDLock
    from .mic import CaptureGuard, MicCapture

    lock = PIDLock()
    if not lock.acquire():
        raise ValueError("Stop the TableTap listener before using the Sound Lab microphone")
    try:
        cfg = load_config(config_path)
        guard = CaptureGuard(cfg, config_path)
        with MicCapture(cfg.get("audio", {}), guard=guard) as mic:
            if not 8000 <= mic.sample_rate <= 96000 or mic.channels not in (1, 2):
                raise ValueError("Use an 8–96 kHz mono or stereo input")
            yield mic, guard
    finally:
        lock.release()


def _frames(mic, guard, remaining):
    chunks = []
    while remaining:
        guard.check()
        frame = mic.read_chunk()[:remaining]
        guard.check(read=True)
        if not len(frame):
            raise ValueError("Microphone returned an empty frame")
        chunks.append(np.asarray(frame, dtype="<i2"))
        remaining -= len(frame)
    return np.concatenate(chunks)


def record(path, config_path, seconds):
    """Explicit, time-bounded mic capture, with no background listener or actions."""
    import os
    import tempfile

    if not .25 <= seconds <= 2:
        raise ValueError("Recording must be between 0.25 and 2 seconds")
    target = Path(path)
    if target.suffix.lower() != ".wav" or target.exists() or target.is_symlink():
        raise ValueError("Recording requires a new .wav filename")
    if not target.parent.is_dir():
        raise ValueError("The recording folder does not exist")
    with _capture(config_path) as (mic, guard):
        rate, ch = mic.sample_rate, mic.channels
        frames = _frames(mic, guard, int(seconds * rate))
        guard.check(force=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".tabletap-sample-") as temp:
        with wave.open(temp, "wb") as sink:
            sink.setnchannels(ch)
            sink.setsampwidth(2)
            sink.setframerate(rate)
            sink.writeframes(frames.tobytes())
        temp.flush()
        os.link(temp.name, target)  # atomic and does not overwrite
    return {"recorded": str(target), "seconds": seconds, "actions": False}


def listen(path, config_path, seconds, emit):
    """Classify rolling windows for an explicitly started, bounded preview."""
    if not 1 <= seconds <= 60:
        raise ValueError("Live preview must be between 1 and 60 seconds")
    model = _validate(_json(path))
    with _capture(config_path) as (mic, guard):
        rate = mic.sample_rate
        duration = int(seconds * rate)
        hop = rate // 2
        window = np.empty((0, mic.channels), dtype="<i2")
        read = 0
        carry = np.empty_like(window)
        while read < duration:
            count = min(hop, duration - read)
            if len(carry) < count:
                # Preserve the unused tail between windows, so timing does not drift.
                need = count - len(carry)
                chunks = []
                while need > 0:
                    guard.check()
                    chunk = mic.read_chunk().reshape(-1, mic.channels)
                    guard.check(read=True)
                    if not len(chunk):
                        raise ValueError("Microphone returned an empty frame")
                    chunks.append(chunk)
                    need -= len(chunk)
                carry = np.concatenate((carry, *chunks))
            block, carry = carry[:count], carry[count:]
            window = np.concatenate((window, block))[-rate:]
            read += count
            if len(window) < rate:
                continue
            x = window.astype(float) / 32768
            lane = int(np.argmax(np.mean(x * x, axis=0)))
            result = predict(model, features(x[:, lane], rate))
            emit({**result, "seconds": round(read / rate, 3), "actions": False})
        guard.check(force=True)
