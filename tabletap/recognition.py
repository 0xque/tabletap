"""The acoustic and gesture pipeline shared by listening, validation and replay."""
from .config import gesture_mode, pair_bounds
from .filter import AdaptiveThreshold, ImpactDetector, effective_threshold, is_broadband_noise
from .mic import rms_db
from .pattern import DoubleTapDetector, PatternDetector


class Recognition:
    def __init__(self, cfg):
        detection = cfg.get("detection", {})
        filt = cfg.get("filter", {})
        self.detection = detection
        self.rate = cfg.get("audio", {}).get("sample_rate", 44100)
        self.managed = bool(cfg.get("calibration", {}).get("device_key"))
        self.offset = float(filt.get("sensitivity_offset_db", 0))
        self.threshold = AdaptiveThreshold(
            initial_threshold_db=detection.get("threshold_db", -30),
            noise_alpha=filt.get("noise_alpha", 0.05),
            peak_alpha=filt.get("peak_alpha", 0.1),
            snr_gate_db=filt.get("snr_gate_db", 6.0),
            use_calibrated_floor=self.managed,
        )
        noise, peak = detection.get("noise_floor_db"), detection.get("slam_peak_db")
        if noise is not None and peak is not None:
            self.threshold.set_from_calibration(noise, peak, detection.get("threshold_db"))
        gap = detection.get("min_gap_ms", 150)
        self.pair_mode = gesture_mode(cfg) == "double"
        if self.pair_mode:
            self.pattern = DoubleTapDetector(*pair_bounds(detection))
            # ImpactDetector's confirmation gap operates on decay times.
            # Pair timing below uses onset-to-onset intervals.
            gap = min(gap, pair_bounds(detection)[0] - 25)
        else:
            self.pattern = PatternDetector(gap, detection.get("rhythm_window_ms", 800))
        self.impact = ImpactDetector(
            min_gap_ms=gap,
            max_width_ms=detection.get("max_impact_ms", 220),
            min_attack_db=detection.get("min_attack_db", 7.0),
        )
        self.last_impact = None

    def limit_db(self):
        return effective_threshold(self.threshold.threshold_db, self.offset, self.detection, self.managed)

    def feed(self, raw, filtered, now, *, captured_at=None):
        if captured_at is None:
            captured_at = now
        db = float(rms_db(filtered))
        limit = self.limit_db()
        broadband = bool(
            self.detection.get("broadband_guard", True)
            and db > limit - 12.0
            and rms_db(raw) > self.threshold.noise_floor_db + 14.0
            and is_broadband_noise(raw, self.rate)
        )
        confirmed = self.impact.feed(db, limit, captured_at, broadband=broadband)
        reason = self.impact.rejected_reason
        if broadband or (self.pair_mode and reason and reason != "echo / too close"):
            self.pattern.reset()
        event = None
        if confirmed:
            self.last_impact = {
                "onset_estimate": self.impact.confirmed_onset - len(raw) / self.rate,
                "accepted_at": now,
            }
            if self.pair_mode:
                event = self.pattern.feed(now, self.impact.confirmed_onset)
            else:
                self.pattern.feed(now)
        spike = db > limit
        self.threshold.update(db, spike)
        if not self.pair_mode:
            event = self.pattern.check_window_timeout(now)
        return db, limit, spike, event
