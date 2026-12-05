import json
import subprocess
import sys
from types import SimpleNamespace
import wave

import numpy as np
import pytest

from tabletap import sound_lab as lab, voice_intent as voice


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
    assert json.loads(outcome.stdout)["trained"] == 24
    assert model_path.stat().st_size < 3000
    assert run("fit", training).returncode != 0
    heldout = run("evaluate", manifest(tmp_path, 1000, per=3))
    assert heldout.returncode == 0, heldout.stderr
    matrix = json.loads(heldout.stdout)
    assert matrix == {"samples": 12, "confusion": {k: {k: 3} for k in lab.LABELS}, "actions": False}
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


@pytest.mark.parametrize("text,intent", [
    ("I need to revise this chapter", "study"),
    ("Set a timer for five minutes", "timer"),
    ("Play music please", "media"),
    ("Write this down", "note"),
    ("don't set a timer", "unknown"),
    ("Study and set a timer", "unknown"),
    ("I bought some apples", "unknown"),
    ("Mediastudy", "unknown"),
])
def test_voice_intents_have_no_action(text, intent):
    result = voice.classify(text)
    assert result["intent"] == intent
    assert result["actions"] is False


def test_local_voice_adapter_resamples_and_drops_transcript(tmp_path, monkeypatch):
    wav = make_wav(tmp_path / "in.wav", "background", 0, rate=44100)
    model = tmp_path / "test.bin"
    model.touch()
    monkeypatch.setattr(voice.shutil, "which", lambda _: "/bin/whisper-cli")
    outputs = []
    def run(cmd, **kwargs):
        assert "-ng" in cmd and kwargs["timeout"] == 60
        with wave.open(cmd[cmd.index("-f") + 1], "rb") as f:
            assert (f.getnchannels(), f.getframerate(), f.getsampwidth()) == (1, 16000, 2)
        from pathlib import Path
        output = Path(cmd[-1] + ".txt")
        outputs.append(output)
        output.write_text("Play music please")
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(voice.subprocess, "run", run)
    assert voice.from_wav(wav, model) == {"intent": "media", "matched_cues": 1, "actions": False}
    assert not outputs[0].exists()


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
