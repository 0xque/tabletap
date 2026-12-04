# Compare detectors offline

Replay takes explicit local inputs and does not open a microphone or run configured commands. Supply uncompressed 16-bit PCM WAVs at the configuration's sample rate and channel count. Keep WAVs outside version control. For physical trials, obtain consent, including for incidental speech, and minimize access and retention. Production listening stores no raw audio.

Use one manifest per evaluation split. Keep sessions intact and label each with anonymous user, device, surface and split IDs. Record the actual microphone, tap surface and playback volume in the local trial notes. Use `normal_work` sessions with no deliberate taps to estimate false action rates.

```json
{
  "data_source": "synthetic",
  "sessions": [
    {
      "id": "pairs-01",
      "kind": "positive",
      "wav": "pairs-01.wav",
      "user": "person-01",
      "device": "mic-01",
      "surface": "wood",
      "split": "held-out",
      "labels": [
        {
          "first_onset_seconds": 0.35,
          "last_onset_seconds": 0.62,
          "pattern": "double",
          "action": "Play/Pause"
        }
      ]
    },
    {
      "id": "work-01",
      "kind": "normal_work",
      "wav": "work-01.wav",
      "split": "held-out"
    }
  ]
}
```

For each trial, `last_onset_seconds` is the last physical tap onset. Label `first_onset_seconds` so extra detections in the next trial cannot count for the preceding one. If you include `action`, use the configured action name, or the gesture name for an unnamed action. Replay matches the first recognition within 1.5 seconds after the labeled final onset and before the next trial. A wrong match and a miss count against recall. Extra recognitions are reported separately. For an action-level comparison, use the same explicit bindings and optional `category` for all candidates. Unmapped gestures appear in the report and do not count as mapped false actions.

```sh
python -m tabletap replay --config CONFIG.yaml --manifest HELD_OUT.json --chunk-size 1024 --revision "$(git rev-parse HEAD)"
python -m tabletap replay --config CONFIG.yaml --manifest HELD_OUT.json --chunk-size 512 --revision "$(git rev-parse HEAD)"
```

Use the same labeled WAVs and configuration for both invocations. Run each candidate in its own process for comparable CPU time and peak RSS. The report includes per-session counts and confusion, aggregate recall, false mapped actions per normal-work hour, the exact one-sided 95% Poisson upper bound, and recognition latency against the supplied labels. Replay processing time and the no-op dispatch timing omit the live audio driver, worker scheduling and desktop action, so measure those separately on hardware. Bridge event timestamps use a monotonic clock. Its onset timestamp estimates the start of the first detected frame, while replay latency uses the onset you label in the WAV.

The production read size remains 1,024 samples. Compare the 512-sample candidate on held-out sessions before changing it. Event-only shape features, personalized novelty rejection, and a classical classifier require labeled training sessions and held-out comparisons. Evaluate a candidate only after fixing the split by session, user or device, and retain the current detector unless recall holds and false actions fall.

## Reproduce the pinned release candidate

With the Python development dependencies installed, extract the exact baseline into a fresh local directory and run the synthetic production-bridge check against it.

```sh
mkdir -p .venv
baseline_dir=$(mktemp -d "$PWD/.venv/rc1.XXXXXX")
git archive b6b38d5a79b8f400f3f0ee57dab96930f0f1350d | tar -x -C "$baseline_dir"
PYTHONPATH="$baseline_dir" python tests/reproduce_rc1.py "$baseline_dir/tabletap/default_config.yaml"
```

The baseline script exercises the original filtered PCM bridge and audit subprocess with no-op actions. The expected SHA-256 of the bundled baseline config is `30830871d8e65a5555ecfdff37eb0af9897d60b8360de93f2e7d86ad862bf16a`. One synthetic pair checks timing and routing. It does not estimate physical recall, false actions, or latency.
