"""Smart-cooker simulator (pure Python, no Django imports).

Each user cooker is one ``SmartCooker`` whose state is stored in the database
(see ``cooker.models.Cooker``). There is no background thread: whenever a cooker
is loaded, ``advance()`` replays the real time that has passed since its last
update in small steps, so the physics are identical to the old always-running
simulation and the cooker keeps "cooking" while its owner is away.
"""
import math
import os
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone

from . import battery as battery_mod

try:
    from zoneinfo import ZoneInfo
    _SUN_TZ = ZoneInfo(os.environ.get("BILLING_TIME_ZONE", "Africa/Kigali"))
except Exception:                      # tzdata missing: Rwanda is UTC+2 all year
    _SUN_TZ = timezone(timedelta(hours=2))

ENERGY_CAP_KWH = float(os.environ.get("ENERGY_CAP_KWH", "1.50"))   # hard cap per cook (kWh) - never exceeded;
                                                                    # sized for family batches (5-6 people)
TICK_SECONDS = 0.5             # simulator tick
AMBIENT_TEMP = 24.0            # room temperature (deg C)
HISTORY_LEN = 180              # ~90 s of samples at 0.5 s/tick
MAX_CATCHUP_SECONDS = 4 * 3600  # never replay more than this after a long absence

# Solar intensity in W/m2, measured by a small solar cell (PV panel) used as a light sensor.
# Advice only: it never blocks or slows a cook.
SOLAR_HIGH_WM2 = float(os.environ.get("SOLAR_HIGH_WM2", "600"))    # at/above: good time to cook
SOLAR_LOW_WM2 = float(os.environ.get("SOLAR_LOW_WM2", "300"))      # below: too weak for hard food
SOLAR_SENSOR_MAX_AGE = float(os.environ.get("SOLAR_SENSOR_MAX_AGE", "120"))   # seconds a reading stays fresh
SOLAR_MAX_WM2 = 1500.0                                              # sanity limit for readings
# With no sensor connected (and no test button pressed) the dashboard says "no sensor". Set
# SOLAR_SIM_FALLBACK=1 to show a made-up sun based on the time of day instead (demo mode).
SOLAR_SIM_FALLBACK = os.environ.get("SOLAR_SIM_FALLBACK", "0") == "1"

# Solar-cell sensor: a small PV panel across a low-value shunt resistor works almost like a short
# circuit, so the shunt voltage is proportional to the sunlight. The ESP32 posts that raw voltage in
# millivolts and the server turns it into W/m2:   W/m2 = millivolts x factor.
#   factor = 1 / (Isc_amps x shunt_ohms)   (Isc = short-circuit current on the panel label, at 1000 W/m2)
# With the shunt chosen as 0.15 V / Isc the cell gives 150 mV in full sun, so the factor is 6.67
# whatever the panel. Each cell differs by a few percent: calibrate it once from the dashboard.
SOLAR_CELL_WM2_PER_MV = float(os.environ.get("SOLAR_CELL_WM2_PER_MV", "6.67"))   # default factor
SOLAR_MAX_MV = 600.0           # the ADS1115 (gain 8) cannot measure more; anything above is a wiring fault
SOLAR_MV_NOISE = 10.0          # slightly negative readings at night are noise (treated as 0), not errors
SOLAR_CAL_MIN_MV = 5.0         # need at least this much signal to calibrate (not at night)
SOLAR_CAL_RANGE = (0.5, 60.0)  # a factor outside this means a wrong shunt / wiring: refuse it
HARD_FOODS = ("beans", "maize", "cassava")

# Per food: label/icon, base cook time (min) and temperature for the reference batch ``ref_kg``,
# pressure cooking, ``cp`` = specific heat of the raw food (kJ/kg.K) and ``water`` = litres of
# water added per kg of food. ``kg_options`` = the amounts offered as one-tap choices (about 5-6 people),
# ``default_kg`` = the amount selected when the food is chosen. ``ref_kg`` only anchors the time model.
FOODS = {
    "beans":   {"label": "Beans",   "icon": "\U0001FAD8", "time": 45, "temp": 115, "pressure": True,
                "ref_kg": 0.50, "cp": 1.8, "water": 2.5,
                "kg_options": (0.5, 1, 1.5, 2), "default_kg": 1.0},
    "maize":   {"label": "Maize",   "icon": "\U0001F33D", "time": 30, "temp": 110, "pressure": True,
                "ref_kg": 0.50, "cp": 1.8, "water": 2.0,
                "kg_options": (1, 2, 3), "default_kg": 2.0},
    "cassava": {"label": "Cassava", "icon": "\U0001F360", "time": 35, "temp": 112, "pressure": True,
                "ref_kg": 1.00, "cp": 3.3, "water": 0.8,
                "kg_options": (2, 3, 4), "default_kg": 3.0},
    "rice":    {"label": "Rice",    "icon": "\U0001F35A", "time": 20, "temp": 100, "pressure": False,
                "ref_kg": 0.50, "cp": 1.8, "water": 1.5,
                "kg_options": (1, 2, 3), "default_kg": 2.0},
    "potato":  {"label": "Potato",  "icon": "\U0001F954", "time": 25, "temp": 105, "pressure": False,
                "ref_kg": 1.00, "cp": 3.4, "water": 0.6,
                "kg_options": (2, 3, 4), "default_kg": 3.0},
}

# ---- how much energy and time a batch needs (so cost can be shown BEFORE cooking) -------------
MIN_KG = 0.05                  # smallest amount accepted (kg)
MAX_INPUT_KG = 100.0           # sanity limit for typed amounts (typo protection, not a cooking limit)
KG_STEP = 0.01                 # amounts are kept to 10 g
MAXKG_SEARCH_STEP = 0.05       # resolution used to find the largest single batch under the cap
POT_KJ_PER_K = 1.1             # aluminium pot + lid (about 1.2 kg)
WATER_KJ_PER_KG_K = 4.186
EFF_PRESSURE, EFF_OPEN = 0.85, 0.75           # share of electricity that reaches the pot contents
HOLD_W_PRESSURE, HOLD_W_OPEN = 150.0, 250.0  # heat lost to the room while it simmers


def cook_seconds_for(key, kg):
    """Cooking time for ``kg`` of ``key``: the reference time at the reference batch, a bit longer for more."""
    f = FOODS[key]
    factor = 0.85 + 0.15 * (float(kg) / f["ref_kg"])
    return int(round(f["time"] * 60 * max(0.7, min(1.6, factor))))


def energy_estimate_kwh(key, kg):
    """Electricity for one full cook: heat food + water + pot to the target, plus simmer losses."""
    f = FOODS[key]
    kg = float(kg)
    heat_cap = kg * f["cp"] + kg * f["water"] * WATER_KJ_PER_KG_K + POT_KJ_PER_K       # kJ per K
    eff = EFF_PRESSURE if f["pressure"] else EFF_OPEN
    hold_w = HOLD_W_PRESSURE if f["pressure"] else HOLD_W_OPEN
    heating = heat_cap * (f["temp"] - AMBIENT_TEMP) / 3600.0 / eff
    holding = hold_w / 1000.0 * cook_seconds_for(key, kg) / 3600.0
    return heating + holding


def _max_kg(key):
    """Largest batch that a single cook can finish inside the 0.50 kWh cap (a hint, not a limit)."""
    kg = best = 0.10
    while kg <= 20.0:
        if energy_estimate_kwh(key, kg) <= ENERGY_CAP_KWH:
            best = kg
        kg = round(kg + MAXKG_SEARCH_STEP, 2)
    return round(best, 2)


for _k, _f in FOODS.items():
    _f["hard"] = _k in HARD_FOODS     # needs lots of heat: advised against when the sun is weak
    _f["min_kg"] = MIN_KG
    _f["max_kg"] = _max_kg(_k)      # biggest batch one cook can finish inside the 0.50 kWh cap


def clamp_kg(key, kg):
    """Keep an amount to 10 g and inside the sanity range (any amount in between is allowed)."""
    return max(MIN_KG, min(MAX_INPUT_KG, round(float(kg), 2)))


def _g(x, digits):
    """Number as text with at most ``digits`` decimals and no trailing zeros (63.0 -> '63')."""
    return ("%.*f" % (digits, x)).rstrip("0").rstrip(".") if digits else "%d" % round(x)


MODES = ("AUTO", "MANUAL", "SEMI")
COOKING_STATES = ("PREHEAT", "BOIL", "SIMMER")


class SmartCooker:
    """Thread-safe smart-cooker simulator."""

    def __init__(self):
        self.lock = threading.RLock()

        self.state = "IDLE"            # IDLE | PREHEAT | BOIL | SIMMER | READY
        self.mode = "AUTO"
        self.current_food = "beans"
        self.quantity_kg = FOODS[self.current_food]["default_kg"]     # how much food is in the pot

        self.power = 0
        self.pressure = FOODS[self.current_food]["pressure"]
        self.target_temp = float(FOODS[self.current_food]["temp"])
        self.sim_speed = 1.0

        self.temperature = AMBIENT_TEMP
        self.energy = 0.0
        self.elapsed = 0.0
        self.cooking_seconds = 0
        self.remaining = 0.0
        self.energy_budget = 0.0       # kWh a full cook of this batch needs (see energy_estimate_kwh)
        self._plan()

        self.should_shutdown = False
        self.started_at = None
        self.ready_at = None
        self.ready_reason = None
        self.cook_open = False         # True from start() until that cook ends (billing)
        self.finished_cooks = []       # ended cooks waiting to be written to the database
        self.booked = 0                # how many cooks of this cooker were written to the database so far
        self.solar_manual = None       # W/m2 typed with the test buttons (None = not used)
        self.solar_sensor = None       # last W/m2 from the real solar-cell sensor
        self.solar_sensor_at = None    # when it was posted (epoch seconds)
        self.solar_mv = None           # last raw millivolts posted by the solar-cell sensor
        self.solar_cal = None          # this cooker's calibration factor (W/m2 per mV); None = default
        self.battery = None            # last battery voltage reading (see cooker/battery.py); None = no reading
        self.history = deque(maxlen=HISTORY_LEN)
        self._last_tick = time.time()

        self._record()

    # -- helpers -----------------------------------------------------------
    def _plan(self):
        """Time and energy for the chosen food and amount (call whenever either changes while idle)."""
        self.cooking_seconds = cook_seconds_for(self.current_food, self.quantity_kg)
        self.remaining = float(self.cooking_seconds)
        self.energy_budget = round(energy_estimate_kwh(self.current_food, self.quantity_kg), 4)

    def _record(self):
        self.history.append(
            {
                "t": round(time.time(), 3),
                "temp": round(self.temperature, 2),
                "energy": round(self.energy, 4),
                "power": round(self.power, 1),
            }
        )

    def _end_cook(self, reason):
        """Close the running cook and queue it for billing (services.Handle.settle writes it)."""
        if not self.cook_open:
            return
        self.cook_open = False
        if self.energy > 1e-6:
            self.finished_cooks.append({
                "food": self.current_food, "mode": self.mode, "started_at": self.started_at,
                "ended_at": time.time(), "kwh": round(self.energy, 4), "kg": self.quantity_kg,
                "seconds": round(self.elapsed, 1), "reason": reason,
            })
            del self.finished_cooks[:-50]

    def _finish(self, reason):
        if self.state == "READY":
            return
        self.state = "READY"
        self.power = 0
        self.ready_at = time.time()
        self.ready_reason = reason
        self._end_cook(reason)

    def _reset_locked(self):
        self._end_cook("reset")
        self.state = "IDLE"
        self.power = 0
        self.energy = 0.0
        self.elapsed = 0.0
        self._plan()
        self.should_shutdown = False
        self.started_at = None
        self.ready_at = None
        self.ready_reason = None
        self.history.clear()
        self._record()

    # -- physics -----------------------------------------------------------
    def update(self, dt=None):
        with self.lock:
            now = time.time()
            if dt is None:
                dt = now - self._last_tick
            dt = max(0.0, min(float(dt), 2.0))
            self._last_tick = now

            if self.state in COOKING_STATES:
                food = FOODS[self.current_food]
                sim_dt = dt * self.sim_speed
                if self.remaining > 0:
                    sim_dt = min(sim_dt, self.remaining)     # do not run past the end of the cook

                cooking_seconds = float(self.cooking_seconds) or 1.0
                base_rate = 70.0 / cooking_seconds
                pressure_boost = 1.35 if self.pressure else 1.0
                heating_rate = (self.power / 100.0) * base_rate * pressure_boost * self.sim_speed

                if self.temperature < self.target_temp:
                    self.temperature = min(self.target_temp, self.temperature + heating_rate * dt)
                else:
                    self.temperature = max(self.target_temp - 1.5, self.temperature - 0.05 * sim_dt)

                # A full cook at 100 % power uses this batch's energy budget. If the batch needs more than
                # the cap, the energy-cap safety stop below ends the cook early (food not fully cooked).
                budget = self.energy_budget or ENERGY_CAP_KWH
                increment = (self.power / 100.0) * (budget / cooking_seconds) * sim_dt
                before = self.energy
                self.energy = min(self.energy + increment, ENERGY_CAP_KWH)
                if self.battery is not None:       # the battery estimate falls as the cooker draws power
                    battery_mod.draw(self.battery, self.energy - before)

                self.elapsed += sim_dt
                self.remaining = max(0.0, cooking_seconds - self.elapsed)

                if self.state == "PREHEAT" and self.temperature >= 60.0:
                    self.state = "BOIL"
                elif self.state == "BOIL" and self.temperature >= self.target_temp - 0.5:
                    self.state = "SIMMER"

                if self.remaining <= 0.0:
                    self.energy = min(self.energy, ENERGY_CAP_KWH)
                    self._finish("cook complete")
                elif self.energy >= ENERGY_CAP_KWH - 1e-9:
                    self.energy = ENERGY_CAP_KWH
                    self._finish("energy cap reached")
                elif self.should_shutdown:
                    self._finish("shutdown requested")

            elif self.state == "IDLE":
                if self.temperature > AMBIENT_TEMP:
                    self.temperature = max(AMBIENT_TEMP, self.temperature - 0.35 * dt)
                self.power = 0

            elif self.state == "READY":
                if self.temperature > AMBIENT_TEMP:
                    self.temperature = max(AMBIENT_TEMP, self.temperature - 0.25 * dt)
                self.power = 0

            self._record()

    # -- persistence + catch-up -------------------------------------------
    _FIELDS = (
        "state", "mode", "current_food", "power", "pressure", "target_temp", "sim_speed",
        "temperature", "energy", "elapsed", "cooking_seconds", "remaining",
        "should_shutdown", "started_at", "ready_at", "ready_reason",
        "cook_open", "finished_cooks", "quantity_kg", "energy_budget",
        "solar_manual", "solar_sensor", "solar_sensor_at", "solar_mv", "solar_cal", "booked", "battery",
    )

    def to_dict(self):
        with self.lock:
            data = {k: getattr(self, k) for k in self._FIELDS}
            data["last_tick"] = self._last_tick
            data["history"] = list(self.history)
            return data

    @classmethod
    def from_dict(cls, data):
        """Rebuild a cooker from ``to_dict`` output. Missing/invalid keys fall back to defaults."""
        c = cls()
        if not isinstance(data, dict) or not data:
            return c
        for k in cls._FIELDS:
            if k in data:
                setattr(c, k, data[k])
        if c.current_food not in FOODS:
            c.current_food = "beans"
        if "quantity_kg" not in data:                       # saved before amounts existed
            c.quantity_kg = FOODS[c.current_food]["default_kg"]
        try:
            c.quantity_kg = clamp_kg(c.current_food, c.quantity_kg)
        except (TypeError, ValueError):
            c.quantity_kg = FOODS[c.current_food]["default_kg"]
        if not data.get("energy_budget"):                  # saved before amounts existed
            c.energy_budget = round(energy_estimate_kwh(c.current_food, c.quantity_kg), 4)
        c.battery = battery_mod.clean_reading(data.get("battery"))      # old saved cookers have none
        if c.mode not in MODES:
            c.mode = "AUTO"
        if c.state not in ("IDLE", "READY") + COOKING_STATES:
            c.state = "IDLE"
        c._last_tick = float(data.get("last_tick") or time.time())
        c.history = deque(data.get("history") or [], maxlen=HISTORY_LEN)
        if not c.history:
            c._record()
        return c

    def advance(self, now=None):
        """Replay the real time since the last update. Returns True if the state changed."""
        with self.lock:
            now = time.time() if now is None else now
            gap = now - self._last_tick
            if gap < 0.25:
                return False
            gap = min(gap, MAX_CATCHUP_SECONDS)
            if self.state in ("IDLE", "READY") and self.temperature <= AMBIENT_TEMP + 1e-9:
                self._last_tick = now      # nothing to simulate
                return False
            steps = 0
            while gap > 1e-9 and steps < 30000:
                step = TICK_SECONDS if self.state in COOKING_STATES else 2.0
                dt = min(step, gap)
                self.update(dt)
                gap -= dt
                steps += 1
                if self.state in ("IDLE", "READY") and self.temperature <= AMBIENT_TEMP + 1e-9:
                    break
            self._last_tick = now
            return True

    # -- solar-cell sensor ---------------------------------------------------
    @staticmethod
    def _sun_model(now):
        """No sensor yet: clear-sky estimate from the time of day (about 1000 W/m2 at noon)."""
        t = datetime.fromtimestamp(now, tz=_SUN_TZ)
        hour = t.hour + t.minute / 60.0
        if hour <= 6.0 or hour >= 18.0:
            return 0.0
        return 1000.0 * math.sin(math.pi * (hour - 6.0) / 12.0)

    def solar_reading(self, now=None):
        """(W/m2, source). Source: MANUAL = test buttons, SENSOR = real solar-cell sensor, SIM = time-of-day
        model (only when SOLAR_SIM_FALLBACK=1), NONE = nothing connected (0 W/m2, shown as 'no sensor')."""
        now = time.time() if now is None else now
        with self.lock:
            if self.solar_manual is not None:
                return float(self.solar_manual), "MANUAL"
            if self.solar_sensor is not None and self.solar_sensor_at and now - self.solar_sensor_at <= SOLAR_SENSOR_MAX_AGE:
                return float(self.solar_sensor), "SENSOR"
            if SOLAR_SIM_FALLBACK:
                return self._sun_model(now), "SIM"
            return 0.0, "NONE"

    def solar_advice(self, now=None):
        """Reading + the plain-language message for the food that is selected."""
        w, source = self.solar_reading(now)
        with self.lock:
            food = FOODS[self.current_food]
            if source == "NONE":
                level = "NONE"
                msg = ("No sunlight reading: the solar-cell sensor is not connected or has stopped sending. "
                       "Cooking is not blocked. Connect the sensor, or press a test button to try a sun level.")
            elif w >= SOLAR_HIGH_WM2:
                level = "HIGH"
                msg = "Solar intensity is high please cook because the power [radiation] is high to cook."
            elif w < SOLAR_LOW_WM2:
                level = "LOW"
                msg = ("Solar intensity is low - do not cook hard food (beans, maize, cassava) "
                       "because power radiation is too low.")
                if not food["hard"]:
                    msg += " %s is a soft food and may still cook, but slowly." % food["label"]
            else:
                level = "MEDIUM"
                msg = ("Solar intensity is moderate - soft food (rice, potato) is fine; hard food "
                       "(beans, maize, cassava) will be slow, so wait for stronger sun if you can.")
            fresh = (self.solar_sensor_at is not None and
                     (time.time() if now is None else now) - self.solar_sensor_at <= SOLAR_SENSOR_MAX_AGE)
            return {"w": int(round(w)), "source": source, "level": level, "message": msg,
                    "mv": (round(self.solar_mv, 2) if self.solar_mv is not None and fresh else None),
                    "factor": round(self.cell_factor(), 4), "calibrated": self.solar_cal is not None,
                    "high": SOLAR_HIGH_WM2, "low": SOLAR_LOW_WM2, "max": SOLAR_MAX_WM2,
                    "hard_food": bool(food["hard"]),
                    "good": level == "HIGH" or (level == "MEDIUM" and not food["hard"])}

    def cell_factor(self):
        """W/m2 per millivolt for this cooker's solar cell (its own calibration, else the default)."""
        f = self.solar_cal
        if isinstance(f, (int, float)) and f == f and SOLAR_CAL_RANGE[0] <= f <= SOLAR_CAL_RANGE[1]:
            return float(f)
        return SOLAR_CELL_WM2_PER_MV

    def feed_sensor(self, watts=None, now=None, mv=None):
        """Store a reading from the real solar-cell sensor (called by the device endpoint).

        The device normally sends ``mv`` (raw millivolts across the shunt resistor) and the server
        converts it with this cooker's calibration factor. ``watts`` (W/m2, already converted by the
        device) is still accepted, so older sketches keep working.
        """
        mv_val = None
        if mv is not None:
            try:
                mv_val = float(mv)
            except (TypeError, ValueError):
                raise ValueError("mv must be a number (millivolts across the shunt)")
            if not (mv_val == mv_val) or mv_val < -SOLAR_MV_NOISE or mv_val > SOLAR_MAX_MV:
                raise ValueError("mv must be between 0 and %g (check the solar-cell wiring)" % SOLAR_MAX_MV)
            mv_val = max(0.0, mv_val)
        with self.lock:
            if watts is not None:
                try:
                    w = float(watts)
                except (TypeError, ValueError):
                    raise ValueError("solar must be a number (W/m2)")
            elif mv_val is not None:
                w = mv_val * self.cell_factor()
            else:
                raise ValueError("send \"mv\" (millivolts from the solar cell) or \"solar\" (W/m2)")
            if not (w == w) or w < 0 or w > SOLAR_MAX_WM2:
                raise ValueError("solar must be between 0 and %g W/m2" % SOLAR_MAX_WM2)
            self.solar_sensor = w
            self.solar_sensor_at = time.time() if now is None else now
            self.solar_mv = mv_val
            return True, "solar=%d" % int(round(w))

    def calibrate_solar(self, value, now=None):
        """Calibrate the solar cell. A number = the true W/m2 right now (from a reference: a borrowed
        pyranometer, a weather service...); 'default' goes back to the standard factor."""
        text = str(value).strip().lower()
        now = time.time() if now is None else now
        with self.lock:
            if text in ("default", "reset", "auto", "", "none", "null"):
                self.solar_cal = None
                self._restate_sensor()
                return True, "solar factor reset to the default (%g W/m2 per mV)" % SOLAR_CELL_WM2_PER_MV
            try:
                ref = float(text)
            except ValueError:
                raise ValueError("enter the true sunlight in W/m2 (a number), or 'default'")
            if not (ref == ref) or ref <= 0 or ref > SOLAR_MAX_WM2:
                raise ValueError("reference must be between 0 and %g W/m2" % SOLAR_MAX_WM2)
            fresh = self.solar_sensor_at is not None and now - self.solar_sensor_at <= SOLAR_SENSOR_MAX_AGE
            if self.solar_mv is None or not fresh:
                return False, "no live solar-cell reading - connect the sensor first, then calibrate in daylight"
            if self.solar_mv < SOLAR_CAL_MIN_MV:
                return False, "the cell gives only %.1f mV - wait for stronger sun (at least %g mV) to calibrate" % (
                    self.solar_mv, SOLAR_CAL_MIN_MV)
            factor = ref / self.solar_mv
            if not (SOLAR_CAL_RANGE[0] <= factor <= SOLAR_CAL_RANGE[1]):
                raise ValueError("that gives %.2f W/m2 per mV, outside %g-%g: check the reference value, "
                                 "the shunt resistor and the wiring" % (factor, SOLAR_CAL_RANGE[0], SOLAR_CAL_RANGE[1]))
            self.solar_cal = round(factor, 4)
            self._restate_sensor()
            return True, "calibrated: %.3f W/m2 per mV (%.1f mV = %d W/m2)" % (self.solar_cal, self.solar_mv, int(round(ref)))

    def _restate_sensor(self):
        """After a calibration change, re-convert the last raw reading so the dashboard updates at once."""
        if self.solar_mv is not None and self.solar_sensor is not None:
            self.solar_sensor = min(SOLAR_MAX_WM2, self.solar_mv * self.cell_factor())

    def set_solar(self, value):
        """A number = test value in W/m2; 'auto' = use the real sensor (or the time-of-day model)."""
        text = str(value).strip().lower()
        with self.lock:
            if text in ("auto", "", "none", "null"):
                self.solar_manual = None
                return True, "solar=auto"
            try:
                w = float(text)
            except ValueError:
                raise ValueError("solar must be a number (W/m2) or 'auto'")
            if not (w == w) or w < 0 or w > SOLAR_MAX_WM2:
                raise ValueError("solar must be between 0 and %g W/m2" % SOLAR_MAX_WM2)
            self.solar_manual = w
            return True, "solar=%d (test)" % int(round(w))

    # -- battery state of charge ---------------------------------------------
    def set_battery(self, value, now=None):
        """Store a battery reading. ``value`` = volts (a number) or {"voltage": V, "current": A}."""
        current = None
        if isinstance(value, dict):
            voltage, current = value.get("voltage", value.get("v")), value.get("current", value.get("a"))
        else:
            voltage = value
        reading = battery_mod.make_reading(voltage, current, now=now)      # raises ValueError if it cannot be right
        with self.lock:
            self.battery = reading
            return True, "battery=%s%% from %s V" % (_g(battery_mod.current_soc(reading), 1), _g(reading["voltage"], 2))

    def clear_battery(self):
        with self.lock:
            self.battery = None
            return True, "battery cleared"

    def battery_snapshot(self):
        """Battery block of the state JSON, with the plan check for the cook that is planned or running."""
        with self.lock:
            full = min(float(self.energy_budget), ENERGY_CAP_KWH)           # what a whole cook of this batch uses
            need = max(0.0, full - self.energy) if self.state in COOKING_STATES else full
            return battery_mod.snapshot(self.battery, need, full)

    # -- commands ----------------------------------------------------------
    def start(self):
        with self.lock:
            if self.state in COOKING_STATES:
                return False, "already cooking"

            self.should_shutdown = False
            self.energy = 0.0
            self.elapsed = 0.0
            self._plan()
            self.ready_at = None
            self.ready_reason = None
            self.started_at = time.time()

            if self.mode == "AUTO":
                self.power = 100
                self.pressure = FOODS[self.current_food]["pressure"]
                self.target_temp = float(FOODS[self.current_food]["temp"])
            elif self.power <= 0:
                self.power = 60

            self.state = "PREHEAT"
            self.cook_open = True
            return True, "started"

    def stop(self):
        with self.lock:
            if self.state in COOKING_STATES:
                self._end_cook("stopped")
            self.state = "IDLE"
            self.power = 0
            self.should_shutdown = False
            self.started_at = None
            return True, "stopped"

    def reset_to_idle(self):
        with self.lock:
            self._reset_locked()
            return True, "reset"

    def set_mode(self, mode):
        mode = str(mode).upper().strip()
        if mode not in MODES:
            raise ValueError("mode must be one of %s" % ", ".join(MODES))

        with self.lock:
            self.mode = mode
            self.should_shutdown = False

            if mode == "AUTO":
                food = FOODS[self.current_food]
                self.target_temp = float(food["temp"])
                self.pressure = food["pressure"]
                if self.state in ("IDLE", "READY"):
                    self.power = 0
                    self.energy = 0.0
                    self.elapsed = 0.0
                    self._plan()
                    self.ready_at = None
                    self.ready_reason = None
                    self.state = "IDLE"
                else:
                    self.power = 100
            return True, "mode=" + mode

    def change_food(self, food):
        key = str(food).lower().strip()
        if key not in FOODS:
            raise ValueError("food must be one of %s" % ", ".join(FOODS))

        with self.lock:
            self.current_food = key
            self.quantity_kg = FOODS[key]["default_kg"]     # each food starts at its family batch
            self.target_temp = float(FOODS[key]["temp"])
            self.pressure = FOODS[key]["pressure"]
            self._reset_locked()
            return True, "food=" + key

    def set_quantity(self, kg):
        try:
            kg = float(kg)
        except (TypeError, ValueError):
            raise ValueError("amount must be a number of kg")
        if not (kg == kg) or kg in (float("inf"), float("-inf")) or kg < MIN_KG - 1e-9 or kg > MAX_INPUT_KG:
            raise ValueError("enter an amount between %g and %g kg" % (MIN_KG, MAX_INPUT_KG))
        with self.lock:
            if self.state in COOKING_STATES:
                return False, "stop the cook before changing the amount"
            self.quantity_kg = clamp_kg(self.current_food, kg)
            self._reset_locked()
            return True, "amount=%.2f kg" % self.quantity_kg

    def set_power(self, power):
        try:
            power = float(power)
        except (TypeError, ValueError):
            raise ValueError("power must be a number 0-100")
        power = max(0.0, min(100.0, power))
        with self.lock:
            self.power = power
            return True, "power=%d" % int(power)

    def set_pressure(self, on):
        with self.lock:
            self.pressure = bool(on)
            return True, "pressure=%s" % self.pressure

    def set_target_temp(self, temp):
        try:
            temp = float(temp)
        except (TypeError, ValueError):
            raise ValueError("target must be a number")
        temp = max(40.0, min(130.0, temp))
        with self.lock:
            self.target_temp = temp
            return True, "target=%d" % int(temp)

    def set_sim_speed(self, speed):
        try:
            speed = float(speed)
        except (TypeError, ValueError):
            raise ValueError("speed must be a number")
        speed = max(0.25, min(20.0, speed))
        with self.lock:
            self.sim_speed = speed
            return True, "speed=%s" % speed

    def run_command(self, command, value=None):
        """Dispatch a UI command. Raises ValueError on bad input / unknown command."""
        table = {
            "start": lambda: self.start(),
            "stop": lambda: self.stop(),
            "reset": lambda: self.reset_to_idle(),
            "mode": lambda: self.set_mode(value),
            "food": lambda: self.change_food(value),
            "quantity": lambda: self.set_quantity(value),
            "power": lambda: self.set_power(value),
            "pressure": lambda: self.set_pressure(value),
            "target": lambda: self.set_target_temp(value),
            "speed": lambda: self.set_sim_speed(value),
            "solar": lambda: self.set_solar(value),
            "solar_cal": lambda: self.calibrate_solar(value),
            "battery": lambda: self.set_battery(value),
            "battery_clear": lambda: self.clear_battery(),
        }
        if command not in table:
            raise ValueError("unknown command: %s" % command)
        return table[command]()

    # -- snapshot ----------------------------------------------------------
    def snapshot(self):
        with self.lock:
            food = FOODS[self.current_food]
            total = float(self.cooking_seconds) or 1.0
            progress = max(0.0, min(1.0, 1.0 - (self.remaining / total)))
            return {
                "state": self.state,
                "mode": self.mode,
                "food": self.current_food,
                "food_label": food["label"],
                "food_icon": food["icon"],
                "foods": {
                    k: {"label": v["label"], "icon": v["icon"], "time": v["time"],
                        "temp": v["temp"], "pressure": v["pressure"], "ref_kg": v["ref_kg"],
                        "min_kg": MIN_KG, "max_kg": v["max_kg"], "water": v["water"],
                        "kg_options": list(v["kg_options"]), "default_kg": v["default_kg"]}
                    for k, v in FOODS.items()
                },
                "modes": list(MODES),
                "power": round(self.power, 1),
                "pressure": self.pressure,
                "temperature": round(self.temperature, 2),
                "target_temp": round(self.target_temp, 1),
                "energy": round(self.energy, 4),
                "energy_cap": ENERGY_CAP_KWH,
                "quantity_kg": self.quantity_kg,
                "kg_step": KG_STEP,
                "water_litres": round(self.quantity_kg * food["water"], 2),
                "energy_budget": round(self.energy_budget, 4),
                "over_cap": self.energy_budget > ENERGY_CAP_KWH + 1e-9,
                "cap_fraction": round(min(1.0, ENERGY_CAP_KWH / self.energy_budget), 3) if self.energy_budget else 1.0,
                "batches_needed": max(1, int(-(-self.quantity_kg // food["max_kg"]))) if food["max_kg"] else 1,
                "plan_minutes": round(self.cooking_seconds / 60.0, 1),
                "energy_pct": round(min(100.0, self.energy / ENERGY_CAP_KWH * 100.0), 1),
                "elapsed": round(self.elapsed, 1),
                "remaining": round(self.remaining, 1),
                "cooking_seconds": self.cooking_seconds,
                "progress": round(progress, 4),
                "sim_speed": self.sim_speed,
                "ready": self.state == "READY",
                "ready_reason": self.ready_reason,
                "ready_at": self.ready_at,
                "solar": self.solar_advice(),
                "battery": self.battery_snapshot(),
                "history": list(self.history),
                "server_time": round(time.time(), 3),
            }
