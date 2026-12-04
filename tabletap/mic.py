import numpy as np
import time
import logging
from pathlib import Path
from threading import Lock

try:
    import pyaudio
except ImportError:
    pyaudio = None

from .filter import make_bandpass, StatefulBandpass

log = logging.getLogger("tabletap")


class MicDisconnected(Exception):
    pass


class CaptureChanged(MicDisconnected):
    pass


def _suspend_offset():
    if hasattr(time, "CLOCK_BOOTTIME"):
        return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()
    return 0.0


def _sound_devices():
    # PortAudio can cache enumeration while its current stream is open.
    return tuple(sorted((entry.name, entry.stat().st_ino)
                        for entry in Path("/sys/class/sound").glob("pcmC*c")))


class CaptureGuard:
    """Track one capture generation. Any observed change permanently revokes it."""

    def __init__(self, cfg, config_path=None):
        self.cfg = cfg
        self.path = Path(config_path) if config_path is not None else None
        self.lock = Lock()
        self.failure = None
        self.suspend_offset = _suspend_offset()
        self.identity, self.index, self.devices, self.config = self._snapshot()
        self.next_probe = time.monotonic()
        self.last_read = None

    def _snapshot(self):
        from .acoustic_profiles import device_identity, input_device
        devices = list_input_devices()
        device = input_device(self.cfg, devices)
        stat = self.path.stat() if self.path is not None else None
        config = (stat.st_ino, stat.st_mtime_ns, stat.st_size) if stat else None
        return device_identity(self.cfg, devices), device["index"], _sound_devices(), config

    def revoke(self, reason):
        with self.lock:
            self.failure = self.failure or reason

    def _check_pause(self, now):
        if (_suspend_offset() - self.suspend_offset > .025
                or (self.last_read is not None and now - self.last_read > 1)):
            self.failure = "Audio paused or the computer resumed"

    def check(self, *, force=False, read=False):
        with self.lock:
            now = time.monotonic()
            if self.failure is None:
                self._check_pause(now)
            if self.failure is None and (force or now >= self.next_probe):
                self.next_probe = now + .25
                try:
                    if self._snapshot() != (self.identity, self.index, self.devices, self.config):
                        self.failure = "Microphone, audio devices or configuration changed"
                except (OSError, RuntimeError, ValueError):
                    self.failure = "Could not verify the selected microphone"
                now = time.monotonic()
                if self.failure is None:
                    self._check_pause(now)
            if self.failure is not None:
                raise CaptureChanged(self.failure)
            if read:
                self.last_read = now


class MicCapture:
    def __init__(self, cfg: dict, filter_cfg: dict = None, *, guard=None):
        if pyaudio is None:
            raise ImportError("pyaudio required: pip install pyaudio")
        self.cfg = cfg
        self.filter_cfg = filter_cfg
        self.sample_rate = cfg.get("sample_rate", 44100)
        self.channels = cfg.get("channels", 1)
        self.chunk = cfg.get("chunk_size", 1024)
        self.guard = guard
        self.device_index = guard.index if guard is not None else cfg.get("device_index")

        self.pa = pyaudio.PyAudio()
        self.stream = None
        self._filter = None
        self.sos = None
        try:
            self.stream = self._open_stream()
            if self.guard is not None:
                self.guard.check(force=True, read=True)
            if filter_cfg and filter_cfg.get("enabled", True):
                low = filter_cfg.get("low", 20)
                high = filter_cfg.get("high", 200)
                sos = make_bandpass(low, high, self.sample_rate)
                self._filter = StatefulBandpass(sos, channels=self.channels)
                self.sos = sos
        except Exception:
            # PortAudio must be terminated even if opening the input device or
            # configuring the filter fails partway through initialization.
            self.close()
            raise

    def _open_stream(self):
        return self.pa.open(
            format=pyaudio.paInt16,
            channels=self.channels,
            rate=self.sample_rate,
            input=True,
            input_device_index=self.device_index,
            frames_per_buffer=self.chunk,
        )

    def _reconnect(self, max_retries=3):
        log.warning("Microphone disconnected, attempting to reconnect...")
        
        for attempt in range(max_retries):
            try:
                if self.stream:
                    try:
                        self.stream.close()
                    except Exception:
                        pass
                
                wait_time = 2 ** attempt
                log.info(f"Reconnect attempt {attempt + 1}/{max_retries}, waiting {wait_time}s...")
                time.sleep(wait_time)
                
                self.stream = self._open_stream()
                log.info("Microphone reconnected successfully!")
                return
            except Exception as e:
                log.error(f"Reconnect attempt {attempt + 1} failed: {e}")
        
        raise MicDisconnected("Failed to reconnect microphone after all retries")

    def read_chunk(self) -> np.ndarray:
        max_reconnect_attempts = 3
        
        for attempt in range(max_reconnect_attempts):
            try:
                raw = self.stream.read(self.chunk, exception_on_overflow=self.guard is not None)
                if self.guard is not None and len(raw) != self.chunk * self.channels * 2:
                    raise OSError("Incomplete microphone frame")
                data = np.frombuffer(raw, dtype=np.int16)
                if self.channels > 1:
                    data = data.reshape(-1, self.channels)
                return data
            except (OSError, IOError) as e:
                if self.guard is not None:
                    self.guard.revoke("Microphone stream interrupted")
                    self.guard.check()
                log.error(f"Audio read error: {e}")
                if attempt < max_reconnect_attempts - 1:
                    self._reconnect()
                else:
                    raise MicDisconnected("Failed to read from microphone after reconnection attempts")

    def read_filtered(self) -> tuple[np.ndarray, np.ndarray]:
        if self.guard is not None:
            self.guard.check()
        raw = self.read_chunk()
        self.read_completed_at = time.monotonic()
        if self.guard is not None:
            self.guard.check(read=True)
        if self._filter is not None:
            filtered = self._filter.process(raw)
            return raw, filtered
        return raw, raw.astype(np.float64)

    def close(self):
        stream, self.stream = self.stream, None
        if stream is not None:
            try:
                stream.stop_stream()
            except (OSError, IOError):
                pass
            finally:
                stream.close()
        if self.pa is not None:
            pa, self.pa = self.pa, None
            pa.terminate()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.guard is not None:
            self.guard.revoke("Microphone stream closed")
        self.close()


def rms_db(chunk: np.ndarray) -> float:
    rms = np.sqrt(np.mean(chunk.astype(np.float64) ** 2))
    rms = max(rms, 1e-10)
    return 20 * np.log10(rms / 32768.0)


def is_spike(chunk: np.ndarray, threshold_db: float) -> bool:
    return rms_db(chunk) > threshold_db



def list_input_devices() -> list[dict]:
    """List PortAudio microphones by their actual device indices.

    Results are read-only; opening a live audio stream is not required.
    """
    if pyaudio is None:
        raise RuntimeError("PyAudio is not installed")
    pa = pyaudio.PyAudio()
    try:
        try:
            default_index = int(pa.get_default_input_device_info()["index"])
        except (OSError, IOError, KeyError):
            default_index = None
        devices = []
        for index in range(pa.get_device_count()):
            info = pa.get_device_info_by_index(index)
            if int(info.get("maxInputChannels", 0)) <= 0:
                continue
            devices.append({
                "index": index,
                "name": str(info.get("name") or "Unknown microphone"),
                "default": index == default_index,
                "channels": int(info["maxInputChannels"]),
                "sample_rate": int(info.get("defaultSampleRate", 44100)),
            })
        return devices
    finally:
        pa.terminate()
