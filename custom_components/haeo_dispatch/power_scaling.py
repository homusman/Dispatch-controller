"""Convert HAEO DC power to a signed AC command without changing plan decisions."""
import math

MIN_MULTIPLIER = 0.5
MAX_MULTIPLIER = 1.0
DEFAULT_MULTIPLIER = 1.0


def validate_multiplier(value):
    factor = float(value)
    if not math.isfinite(factor) or not MIN_MULTIPLIER <= factor <= MAX_MULTIPLIER:
        raise ValueError("Power efficiency must be finite and between 0.5 and 1.0")
    return factor


def convert_power(watts, efficiency):
    power = float(watts)
    if not math.isfinite(power):
        raise ValueError("Power target must be finite")
    factor = validate_multiplier(efficiency)
    return power * factor if power >= 0 else power / factor
