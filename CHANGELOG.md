# Changelog

## Unreleased

- New configurations start with unbound double-tap recognition. Existing configurations keep their count mappings and timing unless you opt in.
- Fresh calibration trials and a microphone quiet check gate explicit, time-limited arming. Capture changes revoke authorization and cancel pending workflow steps.
- Offline replay compares frame sizes with a no-op sink. Hardware accuracy and release targets are pending.

## 1.0.0rc1

- Personalized soft-tap calibration, near-miss inspector, per-device desk profiles, feedback and rollback.
- Searchable action presets, native state-aware toggles, sequential workflows.
- Searchable desktop gesture launcher and named profiles with menu-only mappings.
- Local media, audio, brightness and desktop actions.
- Unified background listener and private Unix socket; attachable terminal dashboard.
- Atomic config edits and backup.
- Release automation and hardware acceptance checklist.

This is a Linux release candidate. Hardware detection performance and desktop actions require real-device validation.
