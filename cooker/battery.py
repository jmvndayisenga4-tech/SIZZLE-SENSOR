"""Battery state-of-charge (SoC) checker (pure Python, no Django imports).

The prototype runs from a 12 V LiFePO4 battery (80 Ah, with BMS) charged by solar panels. This module
turns a battery voltage reading (a multimeter, the INA219 on the prototype, or the BMS display) into:

  * the state of charge in %, from a typical resting-voltage curve of a 4-cell (12.8 V) LiFePO4 pack,
  * the energy stored and the energy usable above the safety reserve,
  * whether that is enough for the cook that is planned right now.

After a reading the app keeps the estimate moving: every kWh the cooker uses is taken off the battery
(through the inverter efficiency). Charging by the solar panels between readings is NOT counted, so
measure again whenever you want an exact value.

Voltage is a rough SoC meter for LiFePO4 because its curve is very flat between about 13.1 V and
13.3 V (roughly +/-10 % of capacity). For the best reading let the battery rest for 30 minutes with
no load and no charger. If it is cooking or charging, also enter the current (A) and the resting
voltage is estimated with the pack's internal resistance. Calibrate ``CURVE`` against your battery's
datasheet or BMS for better accuracy.

Settings (environment variables, defaults in brackets):
    BATTERY_CAPACITY_AH     rated capacity [80]
    BATTERY_NOMINAL_V       nominal pack voltage, 12.8 = 4 LiFePO4 cells, 25.6 = 8 cells [12.8]
    BATTERY_RESERVE_PCT     charge never planned for (protects the battery) [20]
    INVERTER_EFFICIENCY     share of battery energy that reaches the heater [0.90]
    BATTERY_INTERNAL_OHM    pack internal resistance, used to correct readings under load [0.03]
"""
import os
import time

CAPACITY_AH = float(os.environ.get("BATTERY_CAPACITY_AH", "80"))
NOMINAL_V = float(os.environ.get("BATTERY_NOMINAL_V", "12.8"))
RESERVE_PCT = float(os.environ.get("BATTERY_RESERVE_PCT", "20"))
INVERTER_EFF = float(os.environ.get("INVERTER_EFFICIENCY", "0.90"))
INTERNAL_OHM = float(os.environ.get("BATTERY_INTERNAL_OHM", "0.03"))

REF_V = 12.8                      # the curve below is for a 12.8 V (4-cell) pack; other packs are scaled
SCALE = NOMINAL_V / REF_V
MAX_ABS_CURRENT_A = 300.0         # sanity limit for the optional current field

# (resting voltage of a 12.8 V pack, state of charge %) - typical LiFePO4 values, must increase together
CURVE = (
    (10.0, 0.0), (12.0, 9.0), (12.5, 14.0), (12.8, 17.0), (12.9, 20.0), (13.0, 30.0),
    (13.1, 40.0), (13.2, 70.0), (13.3, 90.0), (13.4, 99.0), (13.6, 100.0),
)
V_MIN, V_MAX = 8.0 * SCALE, 16.5 * SCALE     # accepted input range (typo protection)

STATUS_FULL, STATUS_GOOD, STATUS_LOW, STATUS_CRITICAL = "FULL", "GOOD", "LOW", "CRITICAL"
STALE_AFTER_S = 6 * 3600          # a reading older than this is flagged as old


def capacity_kwh():
    """Energy of a full battery (kWh): Ah x nominal volts."""
    return CAPACITY_AH * NOMINAL_V / 1000.0


def resting_voltage(volts, amps=0.0):
    """Voltage the battery would show at rest. ``amps`` > 0 = discharging (voltage sags), < 0 = charging."""
    return float(volts) + float(amps) * INTERNAL_OHM


def soc_from_voltage(rest_v):
    """State of charge 0-100 % for a resting voltage, interpolated on ``CURVE`` (scaled to the pack)."""
    v = float(rest_v) / SCALE
    if v <= CURVE[0][0]:
        return CURVE[0][1]
    if v >= CURVE[-1][0]:
        return CURVE[-1][1]
    for (v0, s0), (v1, s1) in zip(CURVE, CURVE[1:]):
        if v <= v1:
            return s0 + (s1 - s0) * (v - v0) / (v1 - v0)
    return CURVE[-1][1]


def parse_reading(value):
    """Accept ``13.2`` or ``{"voltage": 13.2, "current": 4.5}``. Returns ``(volts, amps)`` or raises ValueError."""
    amps = 0.0
    if isinstance(value, dict):
        raw_v, raw_a = value.get("voltage"), value.get("current", 0)
    else:
        raw_v, raw_a = value, 0
    try:
        volts = float(raw_v)
    except (TypeError, ValueError):
        raise ValueError("battery voltage must be a number")
    try:
        amps = float(raw_a if raw_a not in (None, "") else 0)
    except (TypeError, ValueError):
        raise ValueError("battery current must be a number")
    if not (volts == volts) or not (V_MIN <= volts <= V_MAX):
        raise ValueError("battery voltage must be between %.1f and %.1f V" % (V_MIN, V_MAX))
    if not (amps == amps) or abs(amps) > MAX_ABS_CURRENT_A:
        raise ValueError("battery current must be between -%d and %d A" % (MAX_ABS_CURRENT_A, MAX_ABS_CURRENT_A))
    return round(volts, 2), round(amps, 1)


def make_reading(volts, amps=0.0, now=None):
    """The record stored on the cooker after a reading."""
    soc = soc_from_voltage(resting_voltage(volts, amps))
    return {"v": round(float(volts), 2), "a": round(float(amps), 1), "soc": round(soc, 1),
            "at": time.time() if now is None else now, "drawn_kwh": 0.0}


def status_for(soc):
    if soc >= 90:
        return STATUS_FULL
    if soc >= 50:
        return STATUS_GOOD
    if soc >= RESERVE_PCT:
        return STATUS_LOW
    return STATUS_CRITICAL


def _battery_side(kwh):
    """Energy the battery must give so that ``kwh`` reaches the heater."""
    return float(kwh) / INVERTER_EFF if INVERTER_EFF > 0 else float(kwh)


def summary(reading, plan_kwh, energy_used_kwh=0.0, cooking=False, now=None):
    """Everything the dashboard shows about the battery.

    ``reading``  the stored record (``make_reading``) or None,
    ``plan_kwh`` electricity a full cook of the chosen batch will use (already limited by the energy cap),
    ``energy_used_kwh`` electricity the running cook has used so far, ``cooking`` True while it runs.
    """
    now = time.time() if now is None else now
    cap = capacity_kwh()
    out = {
        "has_reading": bool(reading), "capacity_ah": CAPACITY_AH, "nominal_v": NOMINAL_V,
        "capacity_kwh": round(cap, 3), "reserve_pct": RESERVE_PCT, "inverter_eff": INVERTER_EFF,
        "v_min": round(V_MIN, 1), "v_max": round(V_MAX, 1),
    }
    if not reading:
        return out

    used_batt = _battery_side(reading.get("drawn_kwh", 0.0))        # cooker energy taken since the reading
    soc = max(0.0, reading["soc"] - used_batt / cap * 100.0)
    stored = cap * soc / 100.0
    usable = max(0.0, cap * (soc - RESERVE_PCT) / 100.0)
    need_full = _battery_side(plan_kwh)
    need_now = _battery_side(max(0.0, plan_kwh - energy_used_kwh)) if cooking else need_full
    age = max(0.0, now - reading["at"])
    out.update({
        "voltage": reading["v"], "current": reading["a"], "reading_at": reading["at"],
        "reading_soc": reading["soc"], "age_s": round(age), "old": age > STALE_AFTER_S,
        "soc": round(soc, 1), "status": status_for(soc),
        "stored_kwh": round(stored, 3), "usable_kwh": round(usable, 3),
        "used_since_kwh": round(used_batt, 3),
        "rest_v": round(resting_voltage(reading["v"], reading["a"]), 2),
        "plan": {
            "cooking": bool(cooking),
            "need_kwh": round(need_now, 3), "need_full_kwh": round(need_full, 3),
            "covers_pct": round(min(100.0, usable / need_now * 100.0), 0) if need_now > 1e-9 else 100.0,
            "enough": usable + 1e-9 >= need_now,
            "full_cooks_left": int(usable // need_full) if need_full > 1e-9 else 0,
        },
    })
    return out
