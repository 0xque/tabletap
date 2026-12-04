import os
import logging
import tempfile
import shutil
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger("tabletap")

DEFAULT_PATHS = [
    Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "tabletap" / "config.yaml",
    Path(__file__).parent / "default_config.yaml",
    Path(__file__).parent.parent / "config.yaml",
]


def validate_config(cfg: dict) -> list[str]:
    warnings = []
    
    if "audio" in cfg:
        sr = cfg["audio"].get("sample_rate", 44100)
        if sr < 8000 or sr > 96000:
            warnings.append(f"sample_rate {sr} outside valid range 8000-96000")
        
        chunk_size = cfg["audio"].get("chunk_size", 1024)
        if chunk_size < 128 or chunk_size > 8192:
            warnings.append(f"chunk_size {chunk_size} outside typical range 128-8192")
    
    if "filter" in cfg:
        low = cfg["filter"].get("low", 20)
        high = cfg["filter"].get("high", 200)
        if low >= high:
            warnings.append(f"filter low {low} >= high {high}")
        if low < 10:
            warnings.append(f"filter low {low} Hz may be too low (typical minimum: 10 Hz)")
        if high > 20000:
            warnings.append(f"filter high {high} Hz exceeds human hearing range")
        
        noise_alpha = cfg["filter"].get("noise_alpha", 0.05)
        if noise_alpha < 0 or noise_alpha > 1:
            warnings.append(f"noise_alpha {noise_alpha} outside valid range 0-1")
        
        peak_alpha = cfg["filter"].get("peak_alpha", 0.1)
        if peak_alpha < 0 or peak_alpha > 1:
            warnings.append(f"peak_alpha {peak_alpha} outside valid range 0-1")
    
    if "detection" in cfg:
        min_gap = cfg["detection"].get("min_gap_ms", 150)
        if min_gap < 50 or min_gap > 1000:
            warnings.append(f"min_gap_ms {min_gap} outside valid range 50-1000")
        
        rhythm_window = cfg["detection"].get("rhythm_window_ms", 800)
        if rhythm_window < 200 or rhythm_window > 3000:
            warnings.append(f"rhythm_window_ms {rhythm_window} outside typical range 200-3000")
        
    
    return warnings


def gesture_mode(cfg: dict) -> str:
    mode = cfg.get("detection", {}).get("gesture_mode", "count")
    if mode not in ("count", "double"):
        raise ValueError("detection.gesture_mode must be count or double")
    return mode


def pair_bounds(detection: dict) -> tuple[int, int]:
    low = detection.get("pair_min_ms", 150)
    high = detection.get("pair_max_ms", 450)
    if type(low) is not int or type(high) is not int or not 50 <= low < high <= 800:
        raise ValueError("Double-tap timing must be between 50 and 800 ms, in increasing order")
    return low, high


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    if path:
        p = Path(path)
    else:
        p = None
        for candidate in DEFAULT_PATHS:
            if candidate.exists():
                p = candidate
                break
    if p is None or not p.exists():
        raise FileNotFoundError(
            f"No config found. Tried: {DEFAULT_PATHS}\n"
            "Run `tabletap init` to create one."
        )
    with open(p) as f:
        cfg = yaml.safe_load(f)
    
    if not isinstance(cfg, dict):
        raise ValueError("Configuration YAML must contain a mapping, not a list or empty file")
    for section in ("audio", "filter", "detection", "actions", "calibration"):
        if section in cfg and not isinstance(cfg[section], dict):
            raise ValueError(f"Configuration section {section!r} must be a mapping")
    gesture_mode(cfg)
    pair_bounds(cfg.get("detection", {}))
    warnings = validate_config(cfg)
    for warning in warnings:
        log.warning(f"Config validation: {warning}")
    
    return cfg


def init_config(dest: str | Path | None = None) -> Path:
    dest = Path(dest or DEFAULT_PATHS[0])
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        return dest
    import shutil
    src = Path(__file__).parent / "default_config.yaml"
    shutil.copy2(src, dest)
    dest.chmod(0o600)  # action commands belong to the current user
    return dest


def edit_config(path, mutate, fallback=None) -> Path:
    from ruamel.yaml import YAML

    path = Path(path) if path is not None else DEFAULT_PATHS[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    editor = YAML()
    editor.preserve_quotes = True
    before = path.stat() if path.exists() else None
    if before is not None:
        with path.open("r", encoding="utf-8") as source:
            document = editor.load(source)
    else:
        document = dict(fallback or {})
    if not isinstance(document, dict):
        raise ValueError("Configuration YAML must contain a mapping")
    mutate(document)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".config-", suffix=".tmp",
                                         encoding="utf-8", delete=False) as output:
            temporary_path = Path(output.name)
            editor.dump(document, output)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary_path, 0o600)
        if before is not None:
            now = path.stat()
            if (now.st_ino, now.st_mtime_ns, now.st_size) != (before.st_ino, before.st_mtime_ns, before.st_size):
                raise ValueError("Configuration changed during edit; retry")
            shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
        elif path.exists():
            raise ValueError("Configuration appeared during edit; retry")
        os.replace(temporary_path, path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return path


def invalidate_calibration(path) -> None:
    def invalidate(document):
        cal = document.get("calibration", {})
        cal.pop("validated", None)
        entry = cal.get("profiles", {}).get(cal.get("active_name"), {}).get(cal.get("device_key"))
        if entry is not None:
            entry.pop("validated", None)
    edit_config(path, invalidate)


def save_calibration(cfg: dict, calibration: dict, path: Path | None = None, identity=None, *, reset_offset=True) -> Path:
    """Persist calibration without discarding other settings and comments."""
    from .acoustic_profiles import FIELDS, device_identity, remember, validation_settings
    values = {key: float(calibration[key]) for key in FIELDS if key in calibration}
    values.update({key: calibration[key] for key in ("pair_min_ms", "pair_max_ms") if key in calibration})

    def update(document):
        if identity is not None and device_identity(document) != identity:
            raise ValueError("Microphone/settings changed during calibration; retry")
        document.setdefault("detection", {}).update(values)
        if identity is not None:
            if reset_offset:
                document.setdefault("filter", {})["sensitivity_offset_db"] = 0
            validated = calibration.get("validated")
            if validated is not None and validated != validation_settings(document):
                raise ValueError("Detection settings changed during calibration; retry")
            document.setdefault("calibration", {})["validated"] = validated
            remember(document, identity)
    path = edit_config(path, update, fallback=cfg)
    cfg.setdefault("detection", {}).update(values)
    return path
