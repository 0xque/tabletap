# Sound Lab

Sound Lab learns what a sound **is**, not what anyone says. It classifies
`gentle_knock`, `tap`, `clap`, `finger_snap`, `typing`, `sudden_noise`,
and `background`. A weak or ambiguous match is `unknown`. This is a
calibration preview, not a universal sound recognizer.

## Train on your own mic and desk

Collect five or more usable examples of each label. Keep the microphone and
gain consistent, but vary positions and how hard you tap. For typing, record
a short burst. For sudden noise, use different incidental sounds such as a
pen drop, chair scrape or desk bump. For background, use ordinary speech,
room noise and music. Silence on its own is not a usable training example.
Leave a little time around the sound; clipped events should be rerecorded.

```sh
mkdir -p samples
tabletap sound-record samples/tap-01.wav --seconds 1.25 --config config.yaml
tabletap sound-lab fit samples/train.json --model desk-model-v2.json
tabletap sound-lab classify samples/tap-new.wav --model desk-model-v2.json
tabletap sound-lab evaluate samples/eval.json --model desk-model-v2.json
tabletap sound-listen --seconds 20 --config config.yaml --model desk-model-v2.json
```

Manifests are JSON lists of `{"label":"tap","wav":"tap-01.wav"}` objects.
Paths are relative to the manifest. Short clips must be 16-bit PCM WAV,
8–96 kHz, mono or stereo, 0.1–2 seconds. The explicitly started
recorder creates private, local files and does not overwrite a clip.
The v2 model stores feature prototypes and hashes, not raw audio; retrain
if you already built a four-label v1 model or changed the mic, gain or desk.

The live preview emits one label per overlapping one-second window
(roughly twice a second, after the first window). A single event may
appear in two adjacent windows. Preview stops after the requested duration
or on Ctrl+C and does not save audio or fire actions. Stop the normal
TableTap listener before using the preview microphone.

## Check whether it works on your setup

The matcher uses nine features, including peak strength, spectral shape,
decay, and the pattern of repeated energy bursts. This helps distinguish a
typing burst from a single impact and a sharp snap from a broader clap.
It does not identify arbitrary unseen sounds, split overlapping sources, or
replace the existing tap gesture recognizer.

Keep evaluation audio separate from training. Test a fresh session with
similar and confusing sounds (including typing, speech, overlapping sounds,
and unexpected impacts). Look at both missed targets and background sounds
misclassified as deliberate taps in the confusion matrix. Do not connect these
labels to actions before representative mic, surface and false-action tests.
