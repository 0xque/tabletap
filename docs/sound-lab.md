# Sound Lab and voice intent

These opt-in previews never run a mapped action and do not change the live
tap detector. Classifications are prototypes, not hardware accuracy claims.
No recordings or transcripts leave your computer.

## Tell desk sounds apart

On the same desk and microphone, collect short clips for four labels:
`gentle_knock`, `tap`, `clap`, and `background`. Record at least five usable
clips per label. For backgrounds, include ordinary typing, speech, incidental
bumps or music, not just silence. Include short pauses before and after
each target sound. Keep clips at 0.1–2 seconds as 16-bit PCM WAV.

```sh
tabletap sound-record samples/tap-01.wav --seconds 1.5 --config config.yaml
tabletap sound-lab fit samples/train.json --model desk-model.json
tabletap sound-lab classify samples/tap-new.wav --model desk-model.json
tabletap sound-lab evaluate samples/eval.json --model desk-model.json
```

The JSON manifests are lists of objects, for example
`[{"label":"tap", "wav":"tap-01.wav"}]`. Paths are relative to the manifest.
Stop the TableTap listener before using the explicit recorder; files are
local, private and never overwritten. The versioned model stores calibrated
feature prototypes and audio hashes, not recordings.

The six features describe strength, crest factor, duration, low and high
frequency energy, and decay. This is not a volume threshold alone. Calibrate
again after changing the microphone, its input gain, or the desk surface.
Low confidence or a tie results in `unknown`, not the nearest forced guess.

Do not use the same recordings for training and evaluation. Collect a
separate session with distance changes, typing, speech, sound overlap and
ambient audio. Review the confusion matrix, including unknowns and
backgrounds misclassified as impacts. Only consider actual action mapping
after representative device/surface trials and a false-action audit.

## Tiny voice intent

```sh
tabletap voice-intent --text "Set a timer for five minutes"
tabletap voice-intent --wav voice.wav --model /path/to/ggml-tiny.en.bin
```

The built-in phrase model recognizes English study, timer, media and note
topics; it returns `unknown` for unsupported, mixed or negated phrases. It is
not general-purpose summarization or a calibrated probability model. The WAV
path optionally uses a separately installed
[whisper.cpp](https://github.com/ggml-org/whisper.cpp) `whisper-cli` and an
existing English model on CPU. It accepts explicit WAVs up to 15 seconds,
normalizes to 16 kHz mono, and removes its temporary transcript after use.
No model is bundled, and there is no background speech recognition.
