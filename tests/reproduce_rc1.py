"""Run with PYTHONPATH pointing at the pinned rc1 source and pass its config path."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch
import numpy as np

from tabletap.audit import observe_work
from tabletap.bridge import run_bridge
from tabletap.filter import StatefulBandpass, make_bandpass

def main():
    config = Path(sys.argv[1])
    assert sha256(config.read_bytes()).hexdigest() == "30830871d8e65a5555ecfdff37eb0af9897d60b8360de93f2e7d86ad862bf16a"
    rate, chunk = 44100, 1024
    onsets = (12, 24)
    frames = np.zeros((84, chunk), dtype=np.int16)
    for i in onsets:
        t = np.arange(700) / rate
        frames[i, :700] = (26000 * np.sin(2 * np.pi * 250 * t) * np.exp(-200 * t)).astype(np.int16)
    clock = [0.0]
    events = []
    dispatch = []
    class Replay:
        def __init__(self, *_):
            self.band = StatefulBandpass(make_bandpass(50, 800, rate))
            self.i = 0
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
        def read_filtered(self):
            raw = frames[self.i]
            self.i += 1
            clock[0] = self.i * chunk / rate
            return raw, self.band.process(raw)
    with patch("tabletap.bridge.MicCapture", Replay), patch.object(time, "monotonic", lambda: clock[0]), patch("tabletap.bridge.PIDLock") as lock, patch("tabletap.action.ActionRunner.run", side_effect=lambda key: dispatch.append(key)):
        lock.return_value.acquire.return_value = True
        code = run_bridge(config, dry_run=True, duration=1.8,
                          event_sink=lambda kind, **event: events.append((clock[0], kind, event)))
    assert code == 0 and not dispatch
    gesture_at, _, gesture = next(row for row in events if row[1] == "gesture")
    assert gesture["pattern"] == "double" and gesture["dispatched"] is False
    print(f"Second labeled synthetic onset to recognition: {(gesture_at - onsets[1] * chunk / rate) * 1000:.3f} ms")
    print(json.dumps([(at, kind) for at, kind, _ in events if kind != "level"]))
    child = "import time; print('{\"type\":\"ready\",\"dry_run\":true}'); print('{\"type\":\"level\",\"db\":-60,\"threshold_db\":-30}'); time.sleep(.4)"
    complete = observe_work(.08, command=[sys.executable, "-u", "-c", child])
    incomplete = observe_work(.08, command=[sys.executable, "-u", "-c", "pass"])
    assert complete["status"] == "pass" and incomplete["status"] == "error"
    print(json.dumps({"lifecycle": [complete, incomplete]}))


if __name__ == "__main__":
    main()
