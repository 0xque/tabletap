import json
import subprocess
import sys
from types import SimpleNamespace
import wave

import numpy as np
import pytest

from tabletap import sound_lab as lab


def make_wav(path, label, seed, rate=16000):
    rng = np.random.default_rng(seed)
    n = rate
    x = rng.normal(0, .00006, n)
    t = np.arange(n - rate // 3) / rate
    amplitude = rng.uniform(.92, 1.08)
    if label == "gentle_knock":
        event = .085 * np.cos(2 * np.pi * 170 * t) * np.exp(-t / .034)
    elif label == "tap":
        event = .27 * np.cos(2 * np.pi * 950 * t) * np.exp(-t / .010)
    elif label == "clap":
        event = .49 * rng.uniform(-1, 1, len(t)) * np.exp(-t / .023)
    elif label == "finger_snap":
        event = .22 * np.cos(2 * np.pi * 3400 * t) * np.exp(-t / .0028)
    elif label == "typing":
        event = np.zeros_like(t)
        for time in (0., .08, .19, .25, .35, .44, .52):
            j = int(rate * time)
            tt = t[:len(t)-j]
            event[j:] += .105 * np.cos(2 * np.pi * 1900 * tt) * np.exp(-tt / .009)
    elif label == "sudden_noise":
        event = .20 * rng.uniform(-1, 1, len(t)) * np.exp(-t / .095)
    elif label == "background":
        event = .04 * np.cos(2 * np.pi * 380 * t) * (.85 + .15 * np.sin(t * 76)) * np.exp(-t / .24)
    else:
        event = np.zeros_like(t)
    x[rate // 3:] += event * amplitude
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, rate, n, "NONE", "not compressed"))
        f.writeframes(np.rint(x * 32768).astype("<i2").tobytes())
    return path


def manifest(tmp, start, per=6):
    rows = []
    for j, label in enumerate(lab.LABELS):
        for i in range(per):
            seed = start + j * 100 + i
            p = make_wav(tmp / f"{label}-{seed}.wav", label, seed)
            rows.append({"label": label, "wav": p.name})
    p = tmp / f"manifest-{start}.json"
    p.write_text(json.dumps(rows))
    return p


def test_end_to_end_acoustic_cli(tmp_path):
    training = manifest(tmp_path, 0)
    model_path = tmp_path / "sound-model.json"
    def run(*args):
        return subprocess.run([sys.executable, "-m", "tabletap", "sound-lab", *map(str, args),
                               "--model", str(model_path)], capture_output=True, text=True)
    outcome = run("fit", training)
    assert outcome.returncode == 0, outcome.stderr
    assert json.loads(outcome.stdout)["trained"] == 42
    assert model_path.stat().st_size < 5000
    assert run("fit", training).returncode != 0
    heldout = run("evaluate", manifest(tmp_path, 1000, per=3))
    assert heldout.returncode == 0, heldout.stderr
    matrix = json.loads(heldout.stdout)
    assert matrix == {"samples": 21, "confusion": {k: {k: 3} for k in lab.LABELS}, "actions": False}
    assert "also used for training" in run("evaluate", training).stderr
    clip = make_wav(tmp_path / "different.wav", "tap", 2300)
    assert json.loads(run("classify", clip).stdout)["label"] == "tap"


def test_reject_ambiguous_and_malformed_models(tmp_path):
    model = lab.fit(manifest(tmp_path, 0))
    model["labels"]["tap"] = model["labels"]["clap"]
    f = np.array(model["labels"]["clap"]["center"])
    assert lab.predict(model, f)["label"] == "unknown"
    assert lab.predict(model, np.full(lab.DIM, 600))["label"] == "unknown"
    assert lab.predict(model, None)["label"] == "unknown"
    model["labels"]["clap"]["radius"] = float("nan")
    with pytest.raises(ValueError, match="prototype"):
        lab._validate(model)


def test_duplicate_and_truncated_audio(tmp_path):
    p = manifest(tmp_path, 0)
    rows = json.loads(p.read_text())
    p.write_text(json.dumps(rows + [rows[0]]))
    with pytest.raises(ValueError, match="Duplicate audio"):
        list(lab.samples(p))
    wav = tmp_path / rows[0]["wav"]
    wav.write_bytes(wav.read_bytes()[:-12])
    with pytest.raises(ValueError, match="Truncated"):
        lab.read_pcm(wav)


def test_capture_is_explicit_bounded_and_non_overwriting(tmp_path, monkeypatch):
    from tabletap import config, lock, mic
    monkeypatch.setattr(config, "load_config", lambda _: {"audio": {}})
    monkeypatch.setattr(mic, "CaptureGuard", lambda *a: SimpleNamespace(check=lambda **_: None))
    calls = []
    class Lock:
        def acquire(self):
            calls.append("locked")
            return True
        def release(self):
            calls.append("released")
    class Capture:
        sample_rate, channels = 8000, 1
        def __init__(self, *args, **opts):
            calls.append("opened")
        def __enter__(self):
            return self
        def __exit__(self, *_):
            calls.append("closed")
        def read_chunk(self):
            return np.zeros(1024, dtype="int16")
    monkeypatch.setattr(lock, "PIDLock", Lock)
    monkeypatch.setattr(mic, "MicCapture", Capture)
    p = tmp_path / "sample.wav"
    assert lab.record(p, None, .25)["actions"] is False
    assert calls == ["locked", "opened", "closed", "released"]
    x, rate, _ = lab.read_pcm(p)
    assert len(x) == 2000 and rate == 8000
    assert p.stat().st_mode & 0o077 == 0
    with pytest.raises(ValueError, match="new .wav"):
        lab.record(p, None, .25)
    with pytest.raises(ValueError, match="Recording must"):
        lab.record(tmp_path / "over.wav", None, float("inf"))
    assert calls == ["locked", "opened", "closed", "released"]


def test_live_preview_uses_overlap_without_saving_audio(tmp_path, monkeypatch):
    from contextlib import contextmanager
    training = manifest(tmp_path, 0)
    model = tmp_path / "model.json"
    model.write_text(json.dumps(lab.fit(training)))
    before = set(tmp_path.iterdir())
    rate = 16000
    n = int(2.25 * rate)
    pcm = np.zeros(n + 1024, dtype="<i2")
    q = int(1.10 * rate)
    t = np.arange(rate // 3) / rate
    pcm[q:q+len(t)] = np.rint(.27 * np.cos(2 * np.pi * 950 * t) * np.exp(-t / .010) * 32768)
    class Capture:
        sample_rate, channels, offset = rate, 1, 0
        def read_chunk(self):
            i = self.offset
            self.offset += 1024
            return pcm[i:self.offset]
    @contextmanager
    def capture(_):
        yield Capture(), SimpleNamespace(check=lambda **_: None)
    monkeypatch.setattr(lab, "_capture", capture)
    events = []
    lab.listen(model, None, 2.25, events.append)
    assert [e["seconds"] for e in events] == [1.0, 1.5, 2.0, 2.25]
    assert events[0]["label"] == "unknown"
    assert events[1]["label"] == "tap"
    assert all(e["actions"] is False for e in events)
    assert set(tmp_path.iterdir()) == before


def test_brief_clipping_preserves_repeated_typing_but_not_a_clipped_single_impact():
    rate = 16000
    t = np.arange(rate // 10) / rate
    keys = np.zeros(rate)
    for onset in (.25, .37, .53, .68):
        start = int(onset * rate)
        pulse = 1.8 * np.cos(2 * np.pi * 1900 * t) * np.exp(-t / .007)
        keys[start:start+len(t)] = np.clip(pulse, -1., 32767/32768)
    assert np.any(np.abs(keys) >= .995)
    assert lab.features(keys, rate) is not None
    keys[int(.37*rate):] = 0
    assert lab.features(keys, rate) is None
    keys[int(.40*rate):int(.50*rate)] = 32767/32768
    assert lab.features(keys, rate) is None
