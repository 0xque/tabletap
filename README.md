# tabletap

**Make your desk a programmable shortcut pad — from the terminal.**

TableTap now has a keyboard-first terminal interface built with **OpenTUI**,
the framework used by OpenCode's terminal application. The microphone engine
continues to run locally in Python; no desktop GUI, cloud account, or AI model
is needed. The [Rune](https://github.com/anomalyco/rune) project is a different
GPU-native graphical UI framework and is intentionally not used here.

## Run the terminal app

Requires Linux, Python 3.10+, a microphone, and Bun (1.3.14+; use the latest
stable release). Run these **shell-independent** commands (work in Fish, Bash,
Zsh, and other shells):

```console
git clone https://github.com/0xQuerencia/tabletap
cd tabletap
python -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/tabletap setup
.venv/bin/tabletap doctor
.venv/bin/tabletap tui --demo
```

Once the demo works, launch the real microphone UI with
`.venv/bin/tabletap`. This avoids globally managed Python installations
and any older `~/.local/bin/tabletap` launcher.

If you prefer activating the virtual environment first, the activation
script is **shell-specific**:

```fish
# Fish (CachyOS users with fish as their login shell)
source .venv/bin/activate.fish
```

```bash
# Bash / Zsh
source .venv/bin/activate
```

After successful activation, `python -m pip install .` and `tabletap`
will use the virtual environment. If `tabletap` still points to an old
global launcher, use `.venv/bin/tabletap` directly. Do not use
`sudo pip` or `--break-system-packages`.

Setup copies an editable YAML configuration to
`~/.config/tabletap/config.yaml` (or `$XDG_CONFIG_HOME/tabletap/config.yaml`).
You can also explicitly launch `tabletap tui`. See the [Arch/CachyOS/Hyprland installation guide](docs/INSTALL_ARCH.md) for audio permissions, Wayland shortcuts and verification.

Run `tabletap doctor` to check your microphone, Bun installation and keyboard tooling.

**Preview the interface without a microphone or executing actions:**

```bash
tabletap tui --demo
```

### First-time setup

1. Run `.venv/bin/tabletap`. Press **m** on Home to choose a microphone.
2. Press **c**. Stay quiet, then type, speak and click normally, then tap in pairs with a pause between pairs. Follow the prompts for ten fresh pairs and another short interval of normal work. Calibration saves only after that check succeeds.
3. Press **a** on Home to choose an action. New configurations start with double tap and an empty action mapping. Media Play/Pause is an optional Action Builder preset.
4. Press **Space** to start safe preview. Test your double tap and work normally for a while. Preview shows which action would run.
5. When the microphone is verified, press **v**, then **y** within four seconds, to arm for up to ten minutes. Press **x** or **Esc** to stop.

If calibration reports overlap, try a firmer tap surface or move the microphone away from the keyboard. To retry a quiet microphone check, stop preview and start it again.

### Keyboard controls

| Key | Effect |
| --- | --- |
| `1`–`5`, `Tab`, `←`/`→` | Switch Home, Actions, Calibrate, Settings, Activity |
| `Space` | Start/stop the listener (preview-only by default) |
| `p` | Cycle configured action profiles |
| `v`, then `y` | Request then confirm live actions; expires after 10 minutes |
| `x`, `Esc` | Panic-stop microphone listener and disarm action execution |
| `c` | Calibrate (quiet → normal work → desk taps); Esc cancels |
| `j`/`k`, `Enter` | Select/edit a mapped action on Actions |
| `t` | Cycle action type: exec, key, script |
| `m` | Cycle microphone inputs on Settings |
| `d` in Settings | Switch between double tap and legacy counts. Recalibrate after switching. |
| `f` in Settings | Enable or disable four taps in legacy count mode. |
| `+`/`-` | Tune sensitivity on Settings |
| `/` | Command palette, e.g. `/start`, `/stop`, `/arm`, `/confirm`, `/safe`, `/panic`, `/profile media` |
| `?`, `q` | Help, quit |

Action edits are persisted atomically without discarding YAML comments; the previous file is saved as `config.yaml.bak`. An active listener restarts after edits. The JSON-lines bridge is internal and can be invoked
with `tabletap bridge --dry-run`. It reports live levels and gesture/action
events, and executes user-configured commands only when dry-run is off.

**Security note:** actions run locally as your OS user. Review custom commands
and scripts before enabling listening. Tap gestures are not authentication.

**Current limitations:** Distinguishing real desk taps from nearby typing needs
real microphone and terminal testing. If working noise is as loud as tapping,
calibration will refuse to save new settings rather than silently turn normal
keyboard clicks into actions. Recognition varies with microphone,
table surface, and room conditions.

---

Turn your desk into a button pad using the laptop's built-in microphone. Tap the table, trigger actions.

## How it works

tabletap listens to your mic, filters out noise with a bandpass filter (50-800Hz), and detects percussive impacts using adaptive thresholds. Double-tap mode recognizes a pair as soon as it accepts the second impact. Legacy count mode recognizes one to four taps. Events are mapped to keyboard shortcuts, app launches, or custom scripts.

No extra hardware needed. Just your laptop mic and a hard desk surface.

## Background mode (optional)

The main OpenTUI application runs interactively and does **not** start a
background daemon automatically. If you want TableTap to listen after a
graphical login, install a user-scoped service generated with the exact
Python interpreter from your virtual environment:

```bash
.venv/bin/tabletap service install
systemctl --user daemon-reload
# On Hyprland: import your session variables before starting:
systemctl --user import-environment DISPLAY WAYLAND_DISPLAY XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS
systemctl --user enable --now tabletap.service
```

The service starts in **safe preview**. Open the TUI to authorize actions or use
`tabletap control arm --seconds 600` after preview reports a verified microphone.
Existing units that use `tabletap start` also start in preview.
To retire it, run `systemctl --user disable --now tabletap.service`, then
`.venv/bin/tabletap service uninstall` and
`systemctl --user daemon-reload`. The obsolete checked-in
`tabletap.service` template with hardcoded executable and display settings
has been replaced by this portable installer.

## Quick start

```console
.venv/bin/tabletap init          # create config at ~/.config/tabletap/config.yaml
.venv/bin/tabletap calibrate     # calibrate noise floor and tap threshold
.venv/bin/tabletap start         # start listening (headless)
```

The interactive TUI starts in a safe stopped state or attaches to the existing service. Press `c` for guided calibration. The headless listener starts in preview and requires explicit time-limited authorization.

## Commands

| Command | Description |
|---------|-------------|
| `tabletap start` | Start safe headless preview |
| `tabletap start --preview` | Start safe headless preview |
| `tabletap control status` | Inspect background service state |
| `tabletap start --category productivity` | Start with a specific action category |
| `tabletap calibrate` | Recalibrate noise floor and slam threshold |
| `tabletap calibrate --no-save` | Run calibration without saving |
| `tabletap calibrate --verify-only` | Check the saved threshold and timing against ten fresh pairs and normal work |
| `tabletap monitor` | Watch mic levels and spikes in real-time |
| `tabletap test -d 15` | Dry-run mode: detect taps for 15s, no actions executed |
| `tabletap status` | Show current config |
| `tabletap devices` | List input microphones and their device indices |
| `tabletap devices --json` | Machine-readable microphone discovery |
| `tabletap audit -d 60` | Observe false positives while typing; strictly no actions and no recorded audio |
| `tabletap audit -d 60 --json` | Local, machine-readable audit summary |
| `tabletap service install` | Generate an optional headless systemd user unit using the active Python interpreter |
| `tabletap doctor` | Validate installation, microphone and shortcut tools |
| `tabletap replay --config CONFIG --manifest MANIFEST` | Compare detection on local WAVs using a no-op action sink |

## Tap patterns and migration

Existing configurations without `detection.gesture_mode` keep legacy count recognition and every saved mapping. In Settings, press **d** to opt into double tap, or set `detection.gesture_mode: double` yourself. Check the existing double-tap action before testing in preview. The mode change leaves each action in its original slot. To return to counts, select `count` and recalibrate. The legacy window remains 800 ms by default and four-tap recognition requires opting in.

Double-tap mode uses the measured pair timing for the selected desk and microphone. Before calibration, preview uses an interval of 150–450 ms. Once a pair is recognized, wait for quiet before starting another pair.

## Configuration

Config lives at `~/.config/tabletap/config.yaml`:

```yaml
audio:
  device_index: null
  sample_rate: 44100
  channels: 1
  chunk_size: 1024

filter:
  enabled: true
  low: 50
  high: 800
  adaptive: true
  noise_alpha: 0.05
  peak_alpha: 0.1
  snr_gate_db: 6.0

detection:
  gesture_mode: double
  min_gap_ms: 150
  rhythm_window_ms: 800
  enable_four_taps: false
  min_attack_db: 7.0
  max_impact_ms: 220

actions: {}

feedback:
  notifications: true
  notification_urgency: low
```

### Action types

| Type | Description | Example |
|------|-------------|---------|
| `key` | Press keyboard shortcut | `alt+tab`, `ctrl+shift+t`, `super+left` |
| `exec` | Run a command | `spotify`, `xdg-open https://...` |
| `script` | Run a bash script | `~/.local/bin/my-script.sh` |

### Built-in action library

In the Action Builder choose type **builtin**, then cycle the presets. Media controls use playerctl (MPRIS), audio controls use pactl, brightness uses brightnessctl and Hyprland controls require a Hyprland session. Missing tools produce a clear action failure; nothing is installed automatically. Toggle actions delegate to the actual system/player state, not a counter. Example YAML:

```yaml
actions:
  double:
    name: Toggle microphone
    type: builtin
    value: audio.mic_toggle
```

### Action categories

Switch between preset action groups with `--category`:

```yaml
actions:
  productivity:
    1:
      name: "Email"
      type: exec
      value: "xdg-open https://mail.google.com"
    2:
      name: "Calendar"
      type: exec
      value: "xdg-open https://calendar.google.com"
    3:
      name: "Terminal"
      type: exec
      value: "alacritty"

  media:
    1:
      name: "Play/Pause"
      type: key
      value: "XF86AudioPlay"
    2:
      name: "Next Track"
      type: key
      value: "XF86AudioNext"
```

Single tap = action 1, double tap = action 2, triple tap = action 3, four taps = action 4.

## Systemd service

Use the optional **`tabletap service install`** command documented above. Do not copy an obsolete hardcoded service file; installation uses the active Python virtual environment and does not start the service automatically.


## Features

- Bandpass filter (50-800Hz) isolates desk impacts from speech and ambient noise
- Adaptive threshold with a calibration minimum learned from normal typing/mouse noise
- Sharp-onset/short-decay impact validation (filters slow/sustained sounds)
- More-than-four-hit bursts discarded instead of misclassified as four taps
- Async action execution via thread pool (never blocks detection)
- Mic reconnection with exponential backoff on disconnect
- PID lock prevents multiple daemon instances
- Wayland support (wtype/ydotool) and X11 support (xdotool)
- Desktop notifications via notify-send
- Config validation with warnings on invalid values
- SIGHUP reload config without restarting
- Optional user-scoped systemd unit generated for the active virtual environment (disabled until explicitly enabled)
- Automated tests with mocked and synthesized audio plus OpenTUI pseudo-terminal smoke tests

## Requirements

- Python 3.10+
- Linux (tested on Arch with PipeWire)
- Built-in laptop microphone
- Hard desk surface (soft mats absorb vibrations)

## Development

```console
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m pytest tests/ -v
```

## License

MIT


## Reducing accidental taps (v0.4)

The detector now accepts an impact only after a **sharp onset followed by a
quick decay**. Slow or sustained sounds are rejected. More than four acoustic
hits in a typing burst are discarded, not incorrectly treated as four taps.
**Four-tap actions are disabled by default**, including for existing configs:
press `4` → `f` only if you intentionally want to enable them.

Calibration uses your ordinary typing, clicking and speaking to set a work-noise floor. The saved profile also needs ten fresh pairs and a separate interval of normal work to qualify for live actions. After changing the threshold or sensitivity, use `tabletap calibrate --verify-only` to check the saved settings without refitting.

The saved minimum threshold remains in effect as ambient noise changes.
If your keyboard is as loud as the desk taps, calibration will say it
cannot confidently separate them. Try moving the microphone or tapping
a harder surface; acoustic software cannot guarantee zero false positives
when the source sounds are physically indistinguishable.

**Your existing configuration is preserved**; new calibration fields are
added without deleting comments, and the previous file is saved to
`~/.config/tabletap/config.yaml.bak`.

## Observe normal-work noise

Before arming any shortcuts, you can test false positives **without ever
executing an action**:

```console
.venv/bin/tabletap audit --duration 60
```

**Type and click normally** for the whole interval; do not deliberately tap
the desk. TableTap runs the same acoustic bridge as the TUI but forces
`--dry-run`, counts unintended single/double/triple/four patterns, lists
rejected noise, and reports the microphone's maximum level and threshold
headroom. It records **no audio and no keys**, does not save a report by default,
and requires no network or Bun runtime. As with ordinary listening, TableTap
may create its initial configuration and a temporary single-listener lock. An already-running listener must be stopped
first; the existing PID lock prevents racing listeners.

A passing 60-second audit is useful evidence but not proof of zero false
positives. If it reports gestures, recalibrate (`c` in the TUI; type normally
during the middle phase), adjust the threshold, or move the mic and repeat
the audit before enabling real shortcuts.

Local, machine-readable results for your own debugging:

```console
.venv/bin/tabletap audit -d 60 --json
```

Exit codes: `0` = no detected false patterns, `1` = one or more unintended
patterns, `2` = cannot complete the audit (microphone or config error).

## Live-action safety guard (interactive TUI)

The TUI always starts in **safe preview**. Press `Space` to start the
microphone (dry-run), then `V` to request live actions. **Press `Y`
within 4 seconds** to confirm; merely holding or repeating `V` cannot
authorize commands. If you miss the window, it returns to preview.

Live authorization lasts **a maximum of 10 minutes** and then
automatically terminates the action-capable listener and starts safe preview
again. Pressing `V` while live disarms immediately. Press **`X` or
`Esc`** for a *panic stop* that immediately kills the TUI's listening
bridge; it cannot undo a command that was already launched. Switching
profiles, editing the config, stopping the listener, or beginning calibration
also disarms live mode. Authorization is **never saved** between launches.

From the command palette: `/arm` then `/confirm`, `/safe` to
switch to preview, and `/panic` to stop microphone listening.

A suspend/resume, capture interruption, observed microphone change, or configuration edit revokes the current authorization. The listener checks the capture identity and a short quiet interval before it can be armed again. If it cannot verify the profile, it stays in preview or reports that the microphone is unavailable. Starting a service, reopening a stream, and passing verification leave actions disarmed.

The 10-minute limit is enforced twice: by the TUI countdown **and**
independently inside the Python action-capable audio bridge. A frozen terminal
UI therefore cannot silently keep the bridge armed beyond its authorization.

## Speech/noise suppression (experimental)

The built-in low-frequency impact detector now also checks the **unfiltered**
microphone spectrum. High-frequency-rich bursts (often speech or ambient
noise) are vetoed, and the pending tap rhythm is cancelled for 400 ms.
No AI model, external library, online processing, audio recording, or new
background service is introduced.

Recalibrate (`c`) and **speak, type, and click normally in phase 2**,
then make intentional desk knocks in phase 3. Run `tabletap audit -d 60`
while *speaking* without intentional taps to check false positives.
The conservative broadband guard is on by default, including existing
configs. If it incorrectly rejects your actual desk impacts, set
`detection.broadband_guard: false` in the YAML and test in preview.

A single laptop microphone cannot perfectly identify the source of a
sound, especially when speech and desk taps overlap spectrally. This
heuristic should be tested with real recordings from your machine before
claiming speech is reliably eliminated.

### TUI themes and command palette

The top bar contains only listening status; navigation lives in the tabs.
Press **Shift+T** from anywhere (or **h** in Settings) to cycle between
`midnight` (default), `graphite`, `nord`, and `daylight` themes.
The selected theme is saved locally in `~/.config/tabletap/tui.json`
alongside the selected action profile. Older profile preferences still work.
Themes affect only TUI appearance, not thresholds or gesture detection.

Press **Ctrl+K** (or **/**) to open a searchable command palette; type part of
a command or its description and choose with arrow keys and Enter. Commands
include `/actions`, `/settings`, `/activity`, `/theme nord`,
`/theme next`, and existing safe actions such as `/start`,
`/safe`, `/panic`. Press **?** for a shortcut reference.

### Interactive Action Builder (v0.7)

Select an action on the **Actions** page (**2**, then **J/K**) and press
**Enter** or **B** to open the built-in Action Builder. Choose a type
(`exec`, `key`, or `script`), cycle example presets, edit the name and
command, and inspect the **preview** without executing it. The examples
are not an app installer: commands such as `foot` or `xdg-open` must
already exist on your machine.

In the builder, **J/K** or **Tab/Shift+Tab** selects a field,
**Left/Right** cycles a type or example, and **Enter** opens editing for
Name/Command (or cycles a choice). **S** or **Ctrl+S** saves every field
in **one atomic YAML update** with a `config.yaml.bak` backup; **Esc**
cancels. Saving or opening the builder disarms live actions. In demo mode
the builder is read-only and cannot save changes. The palette command
`/builder` opens the builder for the selected action.

### Sequential workflows

Choose **workflow** in the Action Builder, select Steps and press Enter. Add with A, delete with D, select with J/K, reorder with Ctrl+arrow, change type with left/right, choose a preset with P and edit the selected step with Enter. S applies the draft, then S in Action Builder saves atomically. Each step is an existing key, exec, script or builtin action, or a wait in milliseconds. The entire sequence is validated before the first step runs. A failed step stops the rest; a second concurrent workflow is refused. Stopping/disarming the listener or expiration cancels further steps, including waits. Commands already spawned are not undone; exec/script steps launch rather than wait for child exit. Other gestures may still execute independently. Maximum 20 steps, 10 seconds per wait, and 30 seconds total wait.

```yaml
actions:
  triple:
    name: Coding session
    type: workflow
    value: '[{"type":"exec","value":"code"},{"type":"wait","value":500},{"type":"exec","value":"foot"}]'
```

### Gesture launcher

Install one optional desktop menu utility: `fuzzel`, `wofi` or `rofi` on Wayland, or `rofi` / `dmenu` on X11. In the Action Builder select **launcher**, then select an existing named profile from its presets. A live authorized tap opens a searchable menu of the profile's numbered actions (up to 20). Use the keyboard or your menu utility's normal selection controls. Closing the menu does nothing; stopping/disarming the listener or authorization expiry cancels the menu. A menu can launch a workflow, but cannot recursively launch another menu. Safe preview never opens it. Menu appearance follows your installed launcher rather than adding another GUI framework.

### Missed-tap diagnostics

In safe preview, watch Activity for **Possible soft tap** events: a sharp onset within 6 dB below the current threshold. These are candidates, not confirmed taps, and never execute actions. Rejected-noise entries also show the measured level and threshold. If deliberate taps repeatedly appear here, recalibrate and include your normal softer taps; run the work-noise audit before arming. No raw audio is stored and the detection decisions are unchanged.

### Personalized soft-tap calibration (opt-in)

In Settings press **g** to select Personalized, then **c** to calibrate again. During the work phase type, speak and click as you normally do; during the tap phase make at least six separated soft and normal desk knocks. This mode fits a weak-tap reference from distinct sharp, short impacts and uses the maximum observed work-noise level plus a 4 dB margin as a hard floor. It refuses to save if fewer than six clean impacts are recognized or their energy overlaps work noise. Switching the setting alone does not alter saved thresholds until you recalibrate. Use safe preview and a new work-noise audit before arming. No raw audio is retained, and synthetic tests are not a hardware accuracy guarantee.

### Desk profiles and feedback

Use `/acoustic use desk-name` in the TUI (or `tabletap acoustic use desk-name` in a stopped session), then calibrate. Each named desk stores separate settings for each microphone identity and capture/filter configuration. Switching microphones in Settings loads the matching profile or requires new calibration before live actions. A matching saved profile must pass the quiet check again. Calibrate if the profile does not match. Identical devices and routing changes hidden by the audio backend still need real-device validation.

In safe preview, open Activity and label the latest confirmed impact or possible missed tap with **T** (intentional tap) or **N** (noise). This saves only its level and label, stops listening, and does not change detection. Repeat to collect at least three missed taps or three false detections. Use `/acoustic propose` to inspect a bounded threshold adjustment and `/acoustic apply` to save it; the previous threshold is recoverable via `/acoustic rollback`. Run `tabletap calibrate --verify-only`, then test in preview. Ambiguous labels are rejected rather than lowering the work-noise floor. No raw audio is saved. This is threshold feedback, not a source-separating speech model.

### Desktop actions

Built-ins cover media, audio, brightness, notifications, session locking and desktop shortcuts. `tabletap actions` lists supported IDs and local tool availability. Use generic key, exec or script mappings for other applications.

### Shared background listener and local control

`tabletap start` runs the same recognition engine as the TUI and exposes a private Unix socket. Use `tabletap control status`, `watch`, `safe`, `arm --seconds 600`, `reload --category media` or `stop`. Reload disarms. Authorization expires into preview. The control socket accepts a fixed set of control commands and disconnects slow subscribers.


The TUI automatically attaches to a running background service, shows its actual preview/live state, and uses IPC to disarm, authorize, change profiles, and reload config. It does not start a second microphone stream. Opening or quitting the TUI does not implicitly enable actions; if it armed the attached service, quitting requests safe mode. Space, X or /stop stop the attached listener, not just its dashboard. Calibration and acoustic profile changes require exclusive microphone access and stop the service first; restart it when ready. Services using a custom config path can be monitored but not edited using the default-config TUI.

## Action library and profile management

Open Actions with **2** and press **B** or Enter. In the builder press **L**
or select the preset field and press Enter to search the action library.
Select an example with Enter, customize it, and press **S** to save. Nothing
runs in the editor. Use `/profile new study` to create an empty profile,
`/profile clone study-copy` to duplicate the active profile, or
`/profile delete study-copy` to remove a named profile. Slots 1–4 correspond
to tap counts; **A** adds a menu-only slot 5–20, **D** clears a mapping. A
launcher can reference a named profile; referenced profiles cannot be deleted.
Use `tabletap actions` for local availability checks.

Profiles are ordinary YAML mappings. Share reviewed configuration snippets rather than installing executable mappings from untrusted sources.

## Release candidate

Version 1.0.0rc1 is a release candidate, not a claim of measured recognition
accuracy. See [release verification](docs/RELEASE_CHECKLIST.md) before a stable
release. Tagged releases build wheel and source artifacts, run Python and
terminal checks, and publish a prerelease for RC tags. Linux remains the
supported platform; desktop actions require their local tools.

### Upgrading older configurations

Existing YAML is not rewritten automatically. Old hold mappings and hold settings are ignored; remap those actions to tap counts if needed. Removed application-specific built-in IDs and non-sequential workflow steps fail validation instead of executing; replace them with generic commands, shortcuts or scripts.


## Detector replay and release validation

Developer replay uses explicit local WAV fixtures and sends mapped events to a no-op sink. Real-hardware recall, false actions per hour, latency, listener resource use, setup time, and lifecycle targets are unmeasured. See the [offline replay protocol](docs/DETECTOR_REPLAY.md) and [release verification checklist](docs/RELEASE_CHECKLIST.md).

### Sound Lab preview

[Sound Lab](docs/sound-lab.md) can learn to distinguish gentle knocks, taps,
claps, finger snaps, typing, sudden noise and background audio on your desk.
Use an explicit local recording or the short live preview; no actions execute.
