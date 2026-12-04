import time
from copy import deepcopy

import numpy as np

from .acoustic_profiles import snapshot, validation_settings, verify_live
from .config import gesture_mode, load_config
from .mic import CaptureGuard, MicCapture, rms_db
from .recognition import Recognition
from .filter import ImpactDetector, is_broadband_noise


def fit_personalized_threshold(noise_floor: float, work_peak: float, samples: list,
                               detection: dict) -> tuple[float, float, int]:
    """Fit from individual confirmed impacts, not the loudest audio chunks."""
    floor = max(noise_floor + 6.0, work_peak + 4.0)
    detector = ImpactDetector(
        min_gap_ms=detection.get("min_gap_ms", 150),
        max_width_ms=detection.get("max_impact_ms", 220),
        min_attack_db=detection.get("min_attack_db", 7.0),
    )
    peaks = []
    peak = None
    for now, db, broadband in samples:
        if broadband:
            peak = None
        elif db > floor:
            peak = db if peak is None else max(peak, db)
        if detector.feed(db, floor, now, broadband=broadband) and peak is not None:
            peaks.append(peak)
        if db <= floor:
            peak = None
    if len(peaks) < 6:
        raise ValueError(
            f"Only {len(peaks)} of at least 6 clean taps recognized during training. "
            "Use a harder surface or different microphone and retry; previous calibration preserved."
        )
    weak = float(np.percentile(peaks, 20))
    # Never go below the measured worst-case work-noise level plus margin.
    threshold = max(floor, noise_floor + (weak - noise_floor) * 0.35)
    if weak - threshold < 2.0:
        raise ValueError("Soft taps overlap normal work noise; previous calibration preserved.")
    return weak, threshold, len(peaks)


def learn_pair_timing(recognition, samples, floor):
    onsets = []
    for now, db, broadband in samples:
        if broadband:
            onsets.append(None)
        if recognition.impact.feed(db, floor, now, broadband=broadband):
            onsets.append(recognition.impact.confirmed_onset)
    gaps = []
    group = []
    for onset in [*onsets, None]:
        if onset is None or (group and onset - group[-1] > .65):
            if len(group) == 2:
                gaps.append(round((group[1] - group[0]) * 1000))
            group.clear()
        if onset is not None:
            group.append(onset)
    if len(gaps) < 3:
        raise ValueError("Make three or more clear pairs, with a pause between pairs. Try a firmer surface.")
    return max(50, min(gaps) - 70), min(800, max(gaps) + 70)


def validate_calibration(candidate, read_phase, work_seconds):
    """Check ten independently prompted pairs and normal work using frozen fit settings."""
    recognition = Recognition(candidate)
    seconds = 2.5
    if not recognition.pair_mode:
        seconds = max(seconds, recognition.pattern.rhythm_window + 1.5)
    hits = 0
    for trial in range(1, 11):
        observed = []
        # Each slot includes quiet time for the production detector to settle.
        phase = f"pair_{trial}"
        for now, raw, filtered in read_phase(phase, seconds):
            _, _, _, event = recognition.feed(raw, filtered, now)
            if event is not None:
                observed.append(event.key())
        hits += observed == ["double"]
    overlap = False
    for now, raw, filtered in read_phase("verify_work", work_seconds):
        db, limit, _, event = recognition.feed(raw, filtered, now)
        overlap |= db >= limit or event is not None
    if hits != 10 or overlap:
        raise ValueError(
            f"Validation found {hits}/10 clear pairs"
            + (" and normal work was too loud. " if overlap else ". ")
            + "Try a firmer tap surface or move the microphone away from your keyboard, then recalibrate."
        )


def calibrate(cfg: dict, duration_sec: int = None, margin_db: float = None, progress=None, config_path=None, *, verify_only=False) -> dict:
    audio = cfg.get("audio", {})
    filt = cfg.get("filter", {})
    calibration = cfg.get("calibration", {})
    personalized = calibration.get("personalized") is True
    detection = cfg.get("detection", {})
    double = gesture_mode(cfg) == "double"
    duration = duration_sec if duration_sec is not None else calibration.get("duration_sec", 5)
    if type(duration) not in (int, float) or not np.isfinite(duration) or duration <= 0:
        raise ValueError("Calibration duration must be greater than zero seconds")

    prompts = {
        "noise": "Stay quiet.",
        "work": "Type, speak and click at your normal volume.",
        "tap": ("Tap in pairs and pause between pairs." if double else
                "Make at least six separate soft and normal taps." if personalized else
                "Tap your desk as you normally would."),
        "verify_work": "Type, speak and click again. Avoid deliberate taps.",
    }
    guard = CaptureGuard(cfg, config_path)
    if config_path is not None and load_config(config_path) != cfg:
        raise ValueError("Configuration changed before calibration; retry")
    with MicCapture(audio, filt, guard=guard) as mic:
        def read_phase(phase, seconds):
            print(prompts.get(phase) or f"Pair {phase.removeprefix('pair_')}/10: tap twice, then pause.", flush=True)
            if progress is not None:
                progress(phase, 0, seconds, None)
            start = time.monotonic()
            while time.monotonic() - start < seconds:
                raw, filtered = mic.read_filtered()
                now = time.monotonic()
                if progress is not None:
                    progress(phase, min(now - start, seconds), seconds, rms_db(filtered))
                yield now, raw, filtered

        if verify_only:
            verify_live(cfg, identity=guard.identity)
            if calibration.get("device_key") != guard.identity:
                raise ValueError("Calibrate this microphone before verifying a saved threshold")
            levels = snapshot(cfg)
            validate_calibration(cfg, read_phase, duration)
            guard.check(force=True)
            return {**levels, "device_key": guard.identity, "validated": validation_settings(cfg)}

        quiet = [rms_db(filtered) for _, _, filtered in read_phase("noise", duration)]
        work = [rms_db(filtered) for _, _, filtered in read_phase("work", duration)]
        if not quiet or not work:
            raise ValueError("No audio samples received during calibration")
        noise_floor = float(np.percentile(quiet, 50))
        work_peak = float(max(work) if personalized else np.percentile(work, 99.5))
        floor = max(noise_floor + 6, work_peak + 4)
        samples = []
        for now, raw, filtered in read_phase("tap", max(7, duration) if double else duration):
            db = float(rms_db(filtered))
            broadband = bool(
                detection.get("broadband_guard", True) and db > floor - 12
                and rms_db(raw) > noise_floor + 14
                and is_broadband_noise(raw, audio.get("sample_rate", 44100))
            )
            samples.append((now, db, broadband))
        if not samples:
            raise ValueError("No audio samples received during tap calibration")
        slam_peak = float(np.percentile([db for _, db, _ in samples], 98))
        if personalized or double:
            trained_peak, trained_limit, _ = fit_personalized_threshold(noise_floor, work_peak, samples, detection)
            slam_peak = trained_peak
        gap = slam_peak - noise_floor
        threshold = (trained_limit if personalized else
                     max(noise_floor + max(6, gap * .40), work_peak + 4))
        if margin_db is not None:
            threshold = max(floor, threshold + margin_db)
        if gap < 8 or threshold >= slam_peak - 2:
            raise ValueError("Taps overlap normal work noise. Try a different surface or microphone, then recalibrate.")

        result = {
            "noise_floor_db": round(noise_floor, 1),
            "work_peak_db": round(work_peak, 1),
            "slam_peak_db": round(slam_peak, 1),
            "threshold_db": round(threshold, 1),
        }
        candidate = deepcopy(cfg)
        candidate.setdefault("detection", {}).update(result)
        candidate.setdefault("calibration", {})["device_key"] = guard.identity
        candidate.setdefault("filter", {})["sensitivity_offset_db"] = 0
        if double:
            low, high = learn_pair_timing(Recognition(candidate), samples, threshold)
            result.update(pair_min_ms=low, pair_max_ms=high)
            candidate["detection"].update(result)
        validate_calibration(candidate, read_phase, duration)
        guard.check(force=True)
        return {**result, "device_key": guard.identity, "validated": validation_settings(candidate)}


def auto_calibrate(cfg: dict) -> dict:
    print("[tabletap] Auto-calibrating (first run)...")
    return calibrate(cfg, duration_sec=5)
