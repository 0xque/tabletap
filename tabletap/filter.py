import numpy as np
from scipy.signal import butter, sosfilt, sosfilt_zi


def make_bandpass(low: float, high: float, fs: int, order: int = 4):
    nyq = fs / 2
    low_n = low / nyq
    high_n = high / nyq
    low_n = max(low_n, 0.001)
    high_n = min(high_n, 0.999)
    return butter(order, [low_n, high_n], btype="band", output="sos")


class StatefulBandpass:
    def __init__(self, sos, channels=1):
        self.sos = sos
        self.channels = channels
        zi_base = sosfilt_zi(sos) * 0
        
        if channels > 1:
            self.zi = [zi_base.copy() for _ in range(channels)]
        else:
            self.zi = zi_base
        
    def process(self, chunk: np.ndarray) -> np.ndarray:
        chunk_float = chunk.astype(np.float64)
        
        if chunk.ndim > 1:
            filtered = np.zeros_like(chunk_float)
            for ch in range(chunk.shape[1]):
                filtered[:, ch], self.zi[ch] = sosfilt(
                    self.sos, chunk_float[:, ch], zi=self.zi[ch]
                )
            return filtered
        else:
            filtered, self.zi = sosfilt(self.sos, chunk_float, zi=self.zi)
            return filtered


class AdaptiveThreshold:
    def __init__(
        self,
        initial_threshold_db: float = -30,
        noise_alpha: float = 0.05,
        peak_alpha: float = 0.1,
        snr_gate_db: float = 6.0,
        min_threshold_db: float = -60,
        use_calibrated_floor: bool = False,
    ):
        self.noise_floor_db = initial_threshold_db - 10
        self.peak_db = initial_threshold_db + 5
        self.threshold_db = initial_threshold_db
        self.noise_alpha = noise_alpha
        self.peak_alpha = peak_alpha
        self.snr_gate_db = snr_gate_db
        self.min_threshold_db = min_threshold_db
        self._active = False
        self.calibration_floor_db = None
        self.use_calibrated_floor = use_calibrated_floor

    def update(self, db: float, is_spike: bool):
        if is_spike:
            self.peak_db = self.peak_db + self.peak_alpha * (db - self.peak_db)
            self._active = True
        else:
            self.noise_floor_db = self.noise_floor_db + self.noise_alpha * (db - self.noise_floor_db)
            self._active = False

        gap = self.peak_db - self.noise_floor_db
        if gap >= self.snr_gate_db and self._active and not (self.use_calibrated_floor and self.calibration_floor_db is not None):
            self.threshold_db = self.noise_floor_db + gap * 0.35
        else:
            self.threshold_db = self.noise_floor_db + self.snr_gate_db

        self.threshold_db = max(
            self.threshold_db, self.min_threshold_db,
            self.calibration_floor_db if self.calibration_floor_db is not None else self.min_threshold_db,
        )

    def is_above(self, db: float) -> bool:
        return db > self.threshold_db

    def set_from_calibration(self, noise_floor_db: float, slam_peak_db: float,
                             threshold_db: float | None = None):
        self.noise_floor_db = noise_floor_db
        self.peak_db = slam_peak_db
        gap = slam_peak_db - noise_floor_db
        if gap >= self.snr_gate_db:
            self.threshold_db = noise_floor_db + gap * 0.35
        else:
            self.threshold_db = noise_floor_db + self.snr_gate_db
        # Saved calibration is a hard floor: adaptive drift must not
        # reclassify quiet keyboard sounds as desk taps.
        if threshold_db is not None:
            self.calibration_floor_db = float(threshold_db)
            if self.use_calibrated_floor:
                self.threshold_db = noise_floor_db + self.snr_gate_db
            self.threshold_db = max(self.threshold_db, self.calibration_floor_db, self.min_threshold_db)

    def get_state(self) -> dict:
        return {
            "noise_floor_db": round(self.noise_floor_db, 1),
            "peak_db": round(self.peak_db, 1),
            "threshold_db": round(self.threshold_db, 1),
        }


class ImpactDetector:
    """Require a sharp rise followed by a rapid decay before accepting a tap.

    Slow changes and sounds that stay loud (voices, scraping, music) cannot
    produce a confirmed impact. False positives should fail closed.
    """

    def __init__(self, min_gap_ms: int = 150, max_width_ms: int = 220,
                 min_attack_db: float = 7.0):
        self.min_gap = min_gap_ms / 1000.0
        self.max_width = max_width_ms / 1000.0
        self.min_attack_db = float(min_attack_db)
        self._previous_db = None
        self._pending_since = None
        self._pending_peak = None
        self.confirmed_peak = None
        self.confirmed_onset = None
        self._last_accepted_at = float("-inf")
        self._armed = True
        self.rejected_reason = None
        self.near_miss = None
        self._last_near_miss = float("-inf")
        self._noise_block_until = float("-inf")

    def feed(self, db: float, threshold_db: float, now: float,
             broadband: bool = False) -> bool:
        self.rejected_reason = None
        self.near_miss = None
        self.confirmed_peak = None
        self.confirmed_onset = None
        rise = 0.0 if self._previous_db is None else db - self._previous_db
        self._previous_db = db
        if broadband:
            if now >= self._noise_block_until:
                self.rejected_reason = "broadband noise / possible speech"
            self._noise_block_until = now + 0.4
            self._pending_since = None
            self._armed = False
            return False
        if now < self._noise_block_until:
            return False
        active = db > threshold_db
        if self._pending_since is not None:
            if active:
                self._pending_peak = max(self._pending_peak, db)
                if now - self._pending_since > self.max_width:
                    self.rejected_reason = "sustained noise"
                    self._pending_since = None
                return False
            started = self._pending_since
            duration = now - started
            self._pending_since = None
            self._armed = True
            if duration > self.max_width:
                self.rejected_reason = "sound too long"
                return False
            if now - self._last_accepted_at < self.min_gap:
                self.rejected_reason = "echo / too close"
                return False
            self._last_accepted_at = now
            self.confirmed_peak = self._pending_peak
            self.confirmed_onset = started
            return True

        if not active:
            if (self._armed and rise >= self.min_attack_db
                    and 0 <= threshold_db - db <= 6
                    and now - self._last_near_miss >= self.min_gap):
                self.near_miss = {
                    "db": round(db, 1),
                    "threshold_db": round(threshold_db, 1),
                    "attack_db": round(rise, 1),
                }
                self._last_near_miss = now
            self._armed = True
        elif self._armed:
            self._armed = False
            if rise >= self.min_attack_db:
                self._pending_since = now
                self._pending_peak = db
            else:
                self.rejected_reason = "slow onset"
        return False



def is_broadband_noise(raw: np.ndarray, sample_rate: int) -> bool:
    """Reject high-frequency-rich acoustic bursts, unlike low desk thumps.

    shortcut: This is a conservative spectral veto, not a trained speech
    classifier; verify on real recordings if soft speech remains troublesome.
    """
    samples = np.asarray(raw, dtype=np.float64)
    if samples.ndim == 2:
        samples = samples.mean(axis=1)
    if samples.size < 128:
        return False
    power = np.abs(np.fft.rfft(samples * np.hanning(samples.size))) ** 2
    frequencies = np.fft.rfftfreq(samples.size, 1 / sample_rate)
    low = power[(frequencies >= 80) & (frequencies <= 800)].sum()
    high = power[(frequencies >= 1200) & (frequencies <= 4500)].sum()
    return bool(low > 0 and high > low * 0.08)


def effective_threshold(threshold_db: float, offset: float, detection: dict, managed: bool) -> float:
    """Manual sensitivity cannot bypass the measured work-noise margin on a managed profile."""
    limit = threshold_db + offset
    if managed:
        limit = max(limit, detection.get("work_peak_db", -120) + 4, detection.get("noise_floor_db", -120) + 6)
    return limit
