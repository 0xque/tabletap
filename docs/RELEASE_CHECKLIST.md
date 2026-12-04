# Release verification

## Automated gate

- Python tests on 3.12 and 3.14, TypeScript typecheck and Bun tests.
- Wheel and source distribution build, clean-wheel install, installed TUI PTY smoke.
- Fish-shell environment setup, unit tests for mappings and IPC authorization.
- Tag must match both package version declarations.

## Real desktop gate (required for stable)

Use the hardware and participants in the evaluation protocol below. Record aggregate counts in the release evidence and keep any consented replay fixtures local.

- Setup and doctor on CachyOS/Hyprland and a second supported Linux desktop.
- Calibrate while quiet, speaking, typing and clicking normally, then intentional soft and normal taps.
- Run a 60-second work-noise audit in preview, and count 20 attempts for each enabled tap pattern. Record false activations and missed taps; adjust calibration if needed.
- Run 20 suspend/resume cycles and 20 microphone transition cycles. Include unplug, reconnect and default-device changes. Check that every transition revokes actions before verification and that each new live window requires explicit arming. Exercise profile mismatch, stream error, pending workflows, panic stop and expiry.
- Verify sequential workflows using harmless actions, real mute/media state, launcher dismissal, and failed dependency reporting.
- Verify KDE/GNOME/Hyprland desktop actions where available.
- Attach the TUI to the service; exercise safe/arm/reload/stop, expiry, and panic stop. Ensure exiting an attached UI does not silently leave UI-owned live authorization active.
- Verify upgraded configuration and backup, and a fresh installation from the release wheel.

## Proposed stable gates

All results are unmeasured. Evaluate 6–10 people, at least three microphone or laptop setups, four surface categories and at least 30 hours of ordinary work. Extend exposure if the confidence bound fails. Keep entire sessions together, separate calibration from evaluation, and report held-out sessions, users and devices. Include weak, normal and strong pairs with varying rhythm and tap location, including after extended work. Include typing, mouse and trackpad use, speech, coughs, desk objects, music, notifications and mixed work. Use the [offline replay protocol](DETECTOR_REPLAY.md) for local fixtures and provide aggregate results and the exact tested revision and configuration.

| Measurement | Proposed target |
| --- | --- |
| False actions per normal-work hour | ≤0.10 |
| One-sided 95% rate upper bound | ≤0.20 per hour |
| Deliberate gesture recall | ≥95% overall and ≥90% on each validated setup |
| Wrong gesture or action | <1% |
| Second physical onset to recognition | P50 ≤100 ms and P95 ≤200 ms |
| Recognition to dispatch | P95 ≤50 ms |
| Average listener CPU and resident memory | ≤2% CPU and ≤100 MB resident |
| Suspend/resume and microphone transitions | 20/20 each |
| Setup and calibration | Median ≤90 seconds |

Record hardware, CPU normalization and actual physical onset labels. Publish tested and unsupported setups. A brief clean audit or a successful synthetic replay cannot establish any hardware gate. A stable build requires all gates to pass.
