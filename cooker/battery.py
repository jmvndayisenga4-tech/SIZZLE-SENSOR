"""Battery state-of-charge checker for the Sizzle Sense cooker (pure Python, no Django imports).

The cooker runs from a 12 V 80 Ah LiFePO4 battery that solar panels charge. The owner reads the battery's
resting voltage (a multimeter or a battery monitor) and types it in; this module turns it into an
estimated state of charge (SoC) and keeps that estimate honest while the cooker runs:

    soc_now = soc_at_reading - (kWh the cooker used since the reading / inverter efficiency) / capacity

Solar charging between two readings is NOT counted (the app has no current sensor on the panels), so the
estimate can only go down until the owner enters a new voltage.

LiFePO4 has a very flat voltage curve (12.9-13.3 V covers 20-90 %), so a voltage reading is only
accurate to about +/-10 % SoC. Treat the figure as a guide, not a fuel gauge.

Settings (environment variables):
    BATTERY_CAPACITY_AH     usable capacity in amp-hours        (default 80)
    BATTERY_NOMINAL_V       nominal pack voltage                 (default 12.8 = 4 LiFePO4 cells)
    BATTERY_RESERVE_PCT     keep this much charge untouched      (default 20)
    INVERTER_EFFICIENCY     DC -> AC efficiency of the inverter  (default 0.90)
    BATTERY_INTERNAL_OHM    pack internal resistance in ohms     (default 0.03)
"""
import math
import os
import time


def _env_float(name, default):
    try:
        value = float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)
    return value if value == value and value not in (float("inf"), float("-inf")) else float(default)


BATTERY_CAPACITY_AH = _env_float("BATTERY_CAPACITY_AH", 80)
BATTERY_NOMINAL_V = _env_float("BATTERY_NOMINAL_V", 12.8)
BATTERY_RESERVE_PCT = _env_float("BATTERY_RESERVE_PCT", 20)
INVERTER_EFFICIENCY = _env_float("INVERTER_EFFICIENCY", 0.90)
BATTERY_INTERNAL_OHM = _env_float("BATTERY_INTERNAL_OHM", 0.03)

CELL_NOMINAL_V = 3.2             # one LiFePO4 cell
REFERENCE_CELLS = 4              # the curve below is for a 4-cell (12.8 V) pack
VOLTAGE_RANGE = (8.0, 16.5)      # accepted volts for a 4-cell pack (scaled for bigger / smaller packs)
CURRENT_LIMIT_A = 300.0          # accepted amps, either direction
PARTIAL_MIN_PCT = 25.0           # the battery must cover at least this much of a cook to call it "partly"

# Resting voltage (V) of a 4-cell LiFePO4 pack -> state of charge (%). Interpolated in a straight line.
SOC_CURVE = (
    (10.0, 0.0), (12.0, 9.0), (12.5, 14.0), (12.8, 17.0), (12.9, 20.0), (13.0, 30.0),
    (13.1, 40.0), (13.2, 70.0), (13.3, 90.0), (13.4, 99.0), (13.6, 100.0),
)

FULL, GOOD, LOW, CRITICAL = "FULL", "GOOD", "LOW", "CRITICAL"
FULL_PCT, GOOD_PCT = 90.0, 50.0


class BatteryError(ValueError):
    """A reading that cannot be right (typo, wrong units, wiring fault)."""


# ---------------------------------------------------------------------------------------------------
# pack size
# ---------------------------------------------------------------------------------------------------
def cells():
    """Number of LiFePO4 cells in series (4 for a 12.8 V pack, 8 for 25.6 V ...)."""
    return max(1, int(round(BATTERY_NOMINAL_V / CELL_NOMINAL_V)))


def pack_scale():
    return cells() / float(REFERENCE_CELLS)


def capacity_kwh():
    return BATTERY_CAPACITY_AH * BATTERY_NOMINAL_V / 1000.0


def reserve_pct():
    return max(0.0, min(100.0, BATTERY_RESERVE_PCT))


def efficiency():
    e = INVERTER_EFFICIENCY
    return e if 0.1 <= e <= 1.0 else 0.9


# ---------------------------------------------------------------------------------------------------
# voltage -> SoC
# ---------------------------------------------------------------------------------------------------
def soc_from_resting_voltage(volts):
    """SoC % for a RESTING voltage of the whole pack (interpolated; clamped to 0..100)."""
    v = float(volts) / pack_scale()               # bring a bigger/smaller pack back to the 4-cell curve
    pts = SOC_CURVE
    if v <= pts[0][0]:
        return 0.0
    if v >= pts[-1][0]:
        return 100.0
    for (v0, s0), (v1, s1) in zip(pts, pts[1:]):
        if v0 <= v <= v1:
            return s0 + (s1 - s0) * (v - v0) / (v1 - v0)
    return 100.0


def resting_voltage(volts, amps=None):
    """Estimate the resting voltage from a reading taken under load.

    amps > 0 = discharging (the voltage sags, so the resting voltage is higher),
    amps < 0 = charging (the voltage is pushed up, so the resting voltage is lower).
    """
    if amps is None:
        return float(volts)
    return float(volts) + float(amps) * BATTERY_INTERNAL_OHM


def soc_from_voltage(volts, amps=None):
    return soc_from_resting_voltage(resting_voltage(volts, amps))


def validate(voltage, current=None):
    """Return ``(volts, amps or None)`` as floats or raise BatteryError with a plain message."""
    if isinstance(voltage, bool) or voltage is None or (isinstance(voltage, str) and not voltage.strip()):
        raise BatteryError("battery voltage must be a number (volts)")
    try:
        v = float(str(voltage).strip().replace(",", ".")) if isinstance(voltage, str) else float(voltage)
    except (TypeError, ValueError):
        raise BatteryError("battery voltage must be a number (volts)")
    lo, hi = VOLTAGE_RANGE[0] * pack_scale(), VOLTAGE_RANGE[1] * pack_scale()
    if not math.isfinite(v) or v < lo or v > hi:
        raise BatteryError("battery voltage must be between %g and %g V" % (lo, hi))
    a = None
    if current is not None and not (isinstance(current, str) and not current.strip()):
        if isinstance(current, bool):
            raise BatteryError("battery current must be a number (amps)")
        try:
            a = float(str(current).strip().replace(",", ".")) if isinstance(current, str) else float(current)
        except (TypeError, ValueError):
            raise BatteryError("battery current must be a number (amps)")
        if not math.isfinite(a) or abs(a) > CURRENT_LIMIT_A:
            raise BatteryError("battery current must be between -%g and %g A" % (CURRENT_LIMIT_A, CURRENT_LIMIT_A))
    return v, a


def status_for(soc, reserve=None):
    """FULL (>= 90 %), GOOD (>= 50 %), LOW (>= the reserve) or CRITICAL (below the reserve)."""
    reserve = reserve_pct() if reserve is None else float(reserve)
    if soc >= FULL_PCT:
        return FULL
    if soc >= GOOD_PCT:
        return GOOD
    if soc >= reserve:
        return LOW
    return CRITICAL


# ---------------------------------------------------------------------------------------------------
# a stored reading
# ---------------------------------------------------------------------------------------------------
def make_reading(voltage, current=None, now=None):
    """Validate a reading and return the dict that is stored with the cooker (JSON friendly)."""
    v, a = validate(voltage, current)
    rv = resting_voltage(v, a)
    return {
        "voltage": round(v, 3), "current": None if a is None else round(a, 3),
        "resting_v": round(rv, 3), "soc0": round(soc_from_resting_voltage(rv), 2),
        "at": time.time() if now is None else float(now), "used_kwh": 0.0,     # drawn from the battery since
    }


def clean_reading(data):
    """Rebuild a stored reading from saved data. Anything unusable (old cookers, hand-edited data) -> None."""
    if not isinstance(data, dict):
        return None
    try:
        soc0 = float(data["soc0"])
        at = float(data["at"])
        out = {
            "voltage": float(data.get("voltage", 0.0)),
            "current": None if data.get("current") is None else float(data["current"]),
            "resting_v": float(data.get("resting_v", data.get("voltage", 0.0))),
            "soc0": soc0, "at": at, "used_kwh": max(0.0, float(data.get("used_kwh", 0.0))),
        }
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(x) for x in (soc0, at, out["used_kwh"])) or not (0.0 <= soc0 <= 100.0):
        return None
    return out


def draw(reading, ac_kwh):
    """The cooker used ``ac_kwh`` of electricity: take it (plus the inverter loss) off the estimate."""
    if reading is not None and ac_kwh > 0:
        reading["used_kwh"] = float(reading.get("used_kwh", 0.0)) + ac_kwh / efficiency()


def current_soc(reading):
    """Estimated SoC % now: the reading minus what the cooker has used since. Never below 0."""
    if not reading:
        return None
    return max(0.0, float(reading["soc0"]) - float(reading.get("used_kwh", 0.0)) / capacity_kwh() * 100.0)


def plan_check(usable_kwh, need_ac_kwh, cook_ac_kwh=None):
    """Can the battery supply a cook? ``need_ac_kwh`` is what the cooker still has to use (AC side).

    Returns kWh needed FROM the battery (inverter loss included), whether it is covered, the % it covers,
    how many full cooks of ``cook_ac_kwh`` are left, and a verdict code:
    "enough", "partial" (panels must supply the rest) or "charge" (charge first).
    """
    eff = efficiency()
    need = max(0.0, float(need_ac_kwh)) / eff
    full = max(0.0, float(cook_ac_kwh if cook_ac_kwh is not None else need_ac_kwh)) / eff
    covered = usable_kwh + 1e-9 >= need
    pct = 100.0 if need <= 1e-9 else max(0.0, min(100.0, usable_kwh / need * 100.0))
    cooks = int(usable_kwh / full + 1e-9) if full > 1e-9 else None
    if covered:
        verdict = "enough"
    elif pct >= PARTIAL_MIN_PCT:
        verdict = "partial"
    else:
        verdict = "charge"
    return {"need_kwh": round(need, 4), "cook_kwh": round(full, 4), "covered": covered,
            "covers_pct": round(pct, 1), "cooks_left": cooks, "verdict": verdict}


def snapshot(reading, need_ac_kwh=0.0, cook_ac_kwh=None):
    """Everything the dashboard shows about the battery (all numbers plain floats; English codes only)."""
    cap, res = capacity_kwh(), reserve_pct()
    out = {
        "has_reading": False, "soc": None, "status": None, "stored_kwh": None, "usable_kwh": None,
        "capacity": {"ah": BATTERY_CAPACITY_AH, "nominal_v": BATTERY_NOMINAL_V, "kwh": round(cap, 3)},
        "reserve": {"pct": res, "kwh": round(cap * res / 100.0, 3)},
        "inverter_efficiency": efficiency(),
        "reading_at": None, "voltage": None, "current": None, "resting_v": None, "soc_at_reading": None,
        "used_since_kwh": None, "accuracy_pct": 10,
    }
    soc = current_soc(reading)
    if soc is None:
        out["plan"] = plan_check(0.0, need_ac_kwh, cook_ac_kwh)
        out["plan"].update({"covered": None, "covers_pct": None, "cooks_left": None, "verdict": None})
        return out
    stored = cap * soc / 100.0
    usable = max(0.0, cap * (soc - res) / 100.0)
    out.update({
        "has_reading": True, "soc": round(soc, 1), "status": status_for(soc, res),
        "stored_kwh": round(stored, 3), "usable_kwh": round(usable, 3),
        "reading_at": reading["at"], "voltage": reading.get("voltage"), "current": reading.get("current"),
        "resting_v": reading.get("resting_v"), "soc_at_reading": round(float(reading["soc0"]), 1),
        "used_since_kwh": round(float(reading.get("used_kwh", 0.0)), 4),
    })
    out["plan"] = plan_check(usable, need_ac_kwh, cook_ac_kwh)
    return out
