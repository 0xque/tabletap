"""Small local intent model for explicitly provided transcripts or WAV clips."""
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
import wave

import numpy as np
from scipy.signal import resample_poly

from .sound_lab import read_pcm

# A compact sparse phrase model. Its score is evidence, not a probability.
INTENTS = {
    "study": ("study", "revise", "chapter", "lecture", "homework", "practice questions"),
    "timer": ("timer", "countdown", "pomodoro", "remind me in", "set an alarm"),
    "media": ("play music", "pause music", "pause playback", "skip track", "next song", "volume up", "volume down"),
    "note": ("take a note", "make a note", "write this down", "save a note", "note to self", "add a reminder"),
}
NEGATION = re.compile(r"\b(?:not|never|no|don't|dont|stop|cancel)\b")


def classify(text):
    if len(text) > 4000:
        raise ValueError("Transcript is too long")
    text = " ".join(re.findall(r"[a-z]+(?:'[a-z]+)?", text.lower().replace("’", "'")))
    if NEGATION.search(text):
        return {"intent": "unknown", "reason": "negation or cancellation", "actions": False}
    scores = {key: sum(1 for cue in cues if f" {cue} " in f" {text} ")
              for key, cues in INTENTS.items()}
    matches = [key for key, n in scores.items() if n]
    if len(matches) != 1:
        return {"intent": "unknown", "reason": "ambiguous or unsupported wording", "actions": False}
    return {"intent": matches[0], "matched_cues": scores[matches[0]], "actions": False}


def from_wav(wav, model):
    wav, model = Path(wav).resolve(), Path(model).resolve()
    x, rate, _ = read_pcm(wav, max_seconds=15)
    if float(np.sqrt(np.mean(x * x))) < .001:
        return {"intent": "unknown", "reason": "silent audio", "actions": False}
    exe = shutil.which("whisper-cli")
    if not exe or not model.is_file():
        raise ValueError("Provide an existing local whisper.cpp model and install whisper-cli")
    with tempfile.TemporaryDirectory(prefix="tabletap-voice-") as tmp:
        out = Path(tmp) / "transcript"
        audio = Path(tmp) / "input.wav"
        gcd = math.gcd(rate, 16000)
        mono = resample_poly(x, 16000 // gcd, rate // gcd)
        pcm = np.clip(np.rint(mono * 32768), -32768, 32767).astype("<i2")
        with wave.open(str(audio), "wb") as f:
            f.setparams((1, 2, 16000, len(pcm), "NONE", "not compressed"))
            f.writeframes(pcm.tobytes())
        try:
            p = subprocess.run([exe, "-m", str(model), "-f", str(audio), "-l", "en", "-t", "2",
                                "-ng", "-otxt", "-of", str(out)], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=False)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Local transcription timed out") from exc
        if p.returncode != 0 or not out.with_suffix(".txt").is_file():
            raise ValueError("Local transcription failed")
        with out.with_suffix(".txt").open(encoding="utf-8") as f:
            return classify(f.read(4001))
