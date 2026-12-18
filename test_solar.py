"""Checks for the solar-cell sensor (solar advice, device endpoint, calibration) and the charcoal-saved report.
Run:  python test_solar.py"""
import json, os, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp()
os.environ["DJANGO_DB_PATH"] = os.path.join(tmp, "t.sqlite3")
os.environ["COST_CACHE_SECONDS"] = "0"        # these tests insert rows directly: no display cache
os.environ["DJANGO_SKIP_DOTENV"] = "1"      # never read .env: tests use their own throw-away database
os.environ["DJANGO_REQUIRE_APPROVAL"] = "0"
os.environ["DJANGO_SETTINGS_MODULE"] = "sizzle_project.settings"
import django; django.setup()
from django.core.management import call_command
call_command("migrate", verbosity=0)
from datetime import timedelta
from django.test import Client
from django.contrib.auth import get_user_model
from django.utils import timezone
from cooker import charcoal
from cooker.models import Cooker, CookSession
from cooker.simulator import SmartCooker, SOLAR_HIGH_WM2, SOLAR_LOW_WM2, SOLAR_SENSOR_MAX_AGE

n = 0
def check(cond, label):
    global n
    print(("PASS " if cond else "FAIL ") + label)
    if not cond: sys.exit(1)
    n += 1
def near(a, b, tol=0.02): return abs(a - b) <= tol

HIGH_MSG = "Solar intensity is high please cook because the power [radiation] is high to cook."

# --- 1. solar advice (pure simulator) ---------------------------------------------------------------
s = SmartCooker()
s.set_solar(900); a = s.solar_advice()
check(a["level"] == "HIGH" and a["message"] == HIGH_MSG and a["source"] == "MANUAL", "high sun: exact 'please cook' message")
s.set_solar(150); a = s.solar_advice()
check(a["level"] == "LOW" and "do not cook hard food (beans, maize, cassava)" in a["message"]
      and a["message"].rstrip(".").endswith("because power radiation is too low"), "beans + low sun: do not cook hard food")
s.change_food("rice"); a = s.solar_advice()
check(a["level"] == "LOW" and "do not cook hard food" in a["message"] and "soft food" in a["message"], "rice + low sun: still warns about hard food, rice may cook slowly")
s.change_food("maize"); s.set_solar(450); a = s.solar_advice()
check(a["level"] == "MEDIUM" and not a["good"], "moderate sun + hard food: not good")
s.change_food("potato"); a = s.solar_advice()
check(a["level"] == "MEDIUM" and a["good"], "moderate sun + soft food: fine")
check(s.set_solar(SOLAR_HIGH_WM2) and s.solar_advice()["level"] == "HIGH", "exactly the high threshold counts as high")
check(s.set_solar(SOLAR_LOW_WM2 - 0.1) and s.solar_advice()["level"] == "LOW", "just below the low threshold is low")
for bad in ("abc", -5, 99999, "nan"):
    try: s.set_solar(bad); ok = False
    except ValueError: ok = True
    check(ok, "test value %r is rejected" % (bad,))

# --- 2. source priority: manual > fresh sensor > time-of-day model ---------------------------------
s = SmartCooker(); now = time.time()
check(s.solar_reading(now) == (0.0, "NONE"), "no sensor, no test value: NO reading (no made-up sun)")
a = s.solar_advice(now)
check(a["level"] == "NONE" and a["source"] == "NONE" and a["w"] == 0 and "not connected" in a["message"] and not a["good"], "advice says there is no sensor, it does not invent sunlight")
import cooker.simulator as _sim
_sim.SOLAR_SIM_FALLBACK = True
check(s.solar_reading(now)[1] == "SIM" and s.solar_advice(now)["level"] in ("HIGH", "MEDIUM", "LOW", "LOW"), "SOLAR_SIM_FALLBACK=1 brings the demo sun back")
_sim.SOLAR_SIM_FALLBACK = False
s.feed_sensor(700, now)
check(s.solar_reading(now + 5) == (700.0, "SENSOR"), "a fresh sensor reading is used")
check(s.solar_reading(now + SOLAR_SENSOR_MAX_AGE + 1) == (0.0, "NONE"), "a stale sensor reading is ignored: back to 'no sensor'")
s.set_solar(100)
check(s.solar_reading(now + 5) == (100.0, "MANUAL"), "test value beats the sensor")
s.set_solar("auto")
check(s.solar_reading(now + 5)[1] == "SENSOR", "'auto' hands control back to the sensor")
s2 = SmartCooker.from_dict(s.to_dict())
check(s2.solar_sensor == 700.0 and s2.solar_manual is None, "sensor reading survives save / load")
check(SmartCooker.from_dict({}).solar_advice()["level"] == "NONE", "cookers saved before this upgrade still load")

# --- 3. the API + the device endpoint ----------------------------------------------------------------
User = get_user_model()
def login(name):
    c = Client()
    c.post("/accounts/signup/", {"username": name, "password1": "Sizzle-Test-4821!", "password2": "Sizzle-Test-4821!"})
    u = User.objects.get(username=name)
    return c, u, Cooker.objects.get(owner=u)
def cmd(c, pk, command, value=None):
    return c.post(f"/c/{pk}/api/command", data=json.dumps({"command": command, "value": value}), content_type="application/json")
def state(c, pk): return c.get(f"/c/{pk}/api/state").json()
def fast_forward(ck, seconds):
    ck.refresh_from_db(); d = dict(ck.state_data); d["last_tick"] -= seconds; ck.state_data = d; ck.save()
def post_sensor(pk, body, key=None, client=None, raw=None):
    client = client or Client(enforce_csrf_checks=True)       # a device has no CSRF cookie
    headers = {"HTTP_X_DEVICE_KEY": key} if key else {}
    return client.post(f"/c/{pk}/api/sensor", data=raw if raw is not None else json.dumps(body),
                       content_type="application/json", **headers)

alice, ua, ca = login("alice"); bob, ub, cb = login("bob")
check(ca.device_key and cb.device_key and ca.device_key != cb.device_key, "every cooker gets its own secret device key")
st = state(alice, ca.pk)
check("solar" in st and "charcoal" in st and st["device"]["key"] == ca.device_key, "state carries solar, charcoal and the device key")
check(st["device"]["url"].endswith(f"/c/{ca.pk}/api/sensor"), "device URL points at this cooker")
check(cmd(alice, ca.pk, "solar", 900).status_code == 200 and state(alice, ca.pk)["solar"]["level"] == "HIGH", "solar test button command works")
check(cmd(alice, ca.pk, "solar", "auto").status_code == 200 and state(alice, ca.pk)["solar"]["source"] != "MANUAL", "solar 'auto' command works")
check(cmd(alice, ca.pk, "solar", "banana").status_code == 400, "bad solar command value -> 400")

check(post_sensor(ca.pk, {"solar": 800}).status_code == 401, "device without a key is refused")
check(post_sensor(ca.pk, {"solar": 800}, key="wrong").status_code == 401, "device with a wrong key is refused")
check(post_sensor(ca.pk, {"solar": 800}, key=cb.device_key).status_code == 401, "another cooker's key does not work here")
check(post_sensor(cb.pk, {"solar": 800}, key=ca.device_key).status_code == 401, "...in either direction")
check(post_sensor(ca.pk, {"solar": -4}, key=ca.device_key).status_code == 400, "negative reading -> 400")
check(post_sensor(ca.pk, {"solar": 99999}, key=ca.device_key).status_code == 400, "absurd reading -> 400")
check(post_sensor(ca.pk, {"solar": "hello"}, key=ca.device_key).status_code == 400, "non-numeric reading -> 400")
check(post_sensor(ca.pk, {}, key=ca.device_key).status_code == 400, "missing reading -> 400")
check(post_sensor(ca.pk, None, key=ca.device_key, raw="not json").status_code == 400, "garbage body -> 400")
check(Client().get(f"/c/{ca.pk}/api/sensor").status_code == 405, "GET is not allowed on the device endpoint")
r = post_sensor(ca.pk, {"solar": 820}, key=ca.device_key)
check(r.status_code == 200 and r.json()["level"] == "HIGH", "good reading accepted (no login, no CSRF token needed)")
st = state(alice, ca.pk)
check(st["solar"]["source"] == "SENSOR" and st["solar"]["w"] == 820 and st["solar"]["message"] == HIGH_MSG, "owner sees the live sensor value and message")
check(post_sensor(ca.pk, {"solar": 120, "key": ca.device_key}).json()["level"] == "LOW", "key may also be sent inside the JSON body")
check(state(alice, ca.pk)["solar"]["level"] == "LOW", "a new reading replaces the old one")
check(state(bob, cb.pk)["solar"]["source"] != "SENSOR", "another user's cooker is unaffected")
check(bob.get(f"/c/{ca.pk}/api/state").status_code == 404, "another user cannot read this cooker (so cannot see its key)")

# --- 4. charcoal report every 5 trials (direct rows) --------------------------------------------------
def add(owner, cooker, kwh, cost, reason="cook complete", i=0):
    CookSession.objects.create(owner=owner, cooker=cooker, cooker_name=cooker.name, food="rice", mode="AUTO",
        quantity_kg=0.5, ended_at=timezone.now() + timedelta(seconds=i), seconds=1200, kwh=kwh, cost=cost, reason=reason)

KG = 8.0 * 0.15
for i in range(4): add(ub, cb, 0.4, 35.6, i=i)
c = charcoal.summary(ub.pk)
check(c["trials"] == 4 and c["to_next"] == 1 and c["progress"] == 4 and c["last_report"] is None, "4 trials: no report yet, 1 to go")
add(ub, cb, 0.4, 35.6, "stopped", 10); add(ub, cb, 0.4, 35.6, "reset", 11)
check(charcoal.summary(ub.pk)["trials"] == 4, "stopped / reset cooks are not counted as trials")
add(ub, cb, 0.4, 35.6, i=20)
c = charcoal.summary(ub.pk); r = c["last_report"]
check(c["trials"] == 5 and r and r["number"] == 1 and (r["from"], r["to"]) == (1, 5), "5th trial produces report #1 (trials 1-5)")
check(near(r["kwh"], 2.0, 0.001) and near(r["solar_cost"], 178.0), "report: 2.00 kWh of solar energy worth 178 RWF")
check(near(r["charcoal_kg"], 2.0 / KG, 0.01) and near(r["charcoal_cost"], 2.0 / KG * 500, 0.5), "report: charcoal needed for the same heat")
check(near(r["saved"], r["charcoal_cost"] - r["solar_cost"], 0.01) and r["saved"] > 0, "saved = charcoal cost - solar value")
check(c["to_next"] == 5 and c["progress"] == 0, "counter restarts after a report")
for i in range(5): add(ub, cb, 0.5, 44.5, i=30 + i)
c = charcoal.summary(ub.pk)
check(c["trials"] == 10 and c["last_report"]["number"] == 2 and (c["last_report"]["from"], c["last_report"]["to"]) == (6, 10), "10th trial: report #2 covers trials 6-10 only")
check(near(c["last_report"]["kwh"], 2.5, 0.001), "report #2 uses its own 5 cooks (2.50 kWh)")
check(near(c["total"]["kwh"], 4.5, 0.001), "running total covers all 10 trials")
check(charcoal.summary(ua.pk)["trials"] == 0, "accounts are counted separately")

# --- 4b. solar-cell sensor: millivolts -> W/m2, calibration ---------------------------------------------
from cooker.simulator import SOLAR_CELL_WM2_PER_MV, SOLAR_MAX_MV
t0 = time.time()
s = SmartCooker()
check(near(s.cell_factor(), SOLAR_CELL_WM2_PER_MV, 1e-9), "an uncalibrated cooker uses the default factor")
s.feed_sensor(mv=100.0, now=t0)
check(near(s.solar_reading(t0 + 1)[0], 100.0 * SOLAR_CELL_WM2_PER_MV, 0.01) and s.solar_reading(t0 + 1)[1] == "SENSOR", "millivolts become W/m2 with the default factor")
s.feed_sensor(mv=-3.0, now=t0)
check(s.solar_reading(t0 + 1)[0] == 0.0, "slightly negative night-time noise reads as 0")
for bad in (-50, SOLAR_MAX_MV + 1, "abc", float("nan")):
    try: s.feed_sensor(mv=bad, now=t0); ok = False
    except ValueError: ok = True
    check(ok, "bad millivolt value %r is refused" % (bad,))
try: s.feed_sensor(); ok = False
except ValueError: ok = True
check(ok, "a reading with neither mv nor solar is refused")
s.feed_sensor(700, t0)
check(s.solar_reading(t0 + 1)[0] == 700.0, "the old {'solar': W/m2} reading still works")

s.feed_sensor(mv=120.0, now=t0)
ok, msg = s.calibrate_solar(800, now=t0 + 5)
check(ok and near(s.solar_cal, 800 / 120.0, 0.001), "calibrating to 800 W/m2 at 120 mV gives factor 6.667")
check(near(s.solar_reading(t0 + 6)[0], 800.0, 0.5), "the dashboard value follows the new factor at once")
s.feed_sensor(mv=60.0, now=t0 + 10)
check(near(s.solar_reading(t0 + 11)[0], 400.0, 0.5), "later readings use the calibrated factor")
adv = s.solar_advice(t0 + 11)
check(adv["calibrated"] is True and near(adv["mv"], 60.0, 0.01) and near(adv["factor"], 800 / 120.0, 0.001), "advice reports mv, factor and calibrated")
s2 = SmartCooker.from_dict(s.to_dict())
check(near(s2.solar_cal, s.solar_cal, 1e-9) and s2.solar_mv == 60.0, "calibration survives save / load")
check(s2.solar_advice(t0 + 11)["calibrated"] is True, "...and a reloaded cooker is still calibrated")
check(s.calibrate_solar("default", now=t0 + 12)[0] and s.solar_cal is None and near(s.cell_factor(), SOLAR_CELL_WM2_PER_MV, 1e-9), "'default' removes the calibration")

s = SmartCooker()
ok, msg = s.calibrate_solar(800, now=t0)
check(ok is False and "no live" in msg, "cannot calibrate without a live reading")
s.feed_sensor(mv=2.0, now=t0)
ok, msg = s.calibrate_solar(800, now=t0 + 1)
check(ok is False and "stronger sun" in msg and s.solar_cal is None, "cannot calibrate in the dark (under 5 mV)")
s.feed_sensor(mv=100.0, now=t0)
ok, msg = s.calibrate_solar(800, now=t0 + SOLAR_SENSOR_MAX_AGE + 5)
check(ok is False and "no live" in msg, "cannot calibrate from a stale reading")
for bad in ("banana", 0, -5, 99999):
    try: s.calibrate_solar(bad, now=t0 + 1); ok = False
    except ValueError: ok = True
    check(ok, "bad calibration reference %r is refused" % (bad,))
s.feed_sensor(mv=5.0, now=t0 + 1)                      # 5 mV is enough signal to calibrate...
try: s.calibrate_solar(1400, now=t0 + 2); ok = False   # ...but 1400 W/m2 / 5 mV = 280 W/m2 per mV is absurd
except ValueError: ok = True
check(ok and s.solar_cal is None, "a crazy factor (wrong resistor / wiring) is refused and not stored")

# API: the device posts millivolts, the owner calibrates through the command API
eve, ue, ce = login("eve")
r = post_sensor(ce.pk, {"mv": 100.0}, key=ce.device_key)
check(r.status_code == 200 and near(r.json()["solar"], 100 * SOLAR_CELL_WM2_PER_MV, 1) and r.json()["mv"] == 100.0, "device posts millivolts -> server converts to W/m2")
st = state(eve, ce.pk)["solar"]
check(st["source"] == "SENSOR" and st["mv"] == 100.0 and st["calibrated"] is False, "owner sees the millivolts and 'not calibrated'")
check(post_sensor(ce.pk, {"mv": 99999}, key=ce.device_key).status_code == 400, "absurd millivolts -> 400")
check(post_sensor(ce.pk, {"mv": "x"}, key=ce.device_key).status_code == 400, "non-numeric millivolts -> 400")
check(post_sensor(ce.pk, {"mv": 100.0}).status_code == 401, "millivolts without a device key -> 401")
r = cmd(eve, ce.pk, "solar_cal", 650)
check(r.status_code == 200 and near(r.json()["solar"]["w"], 650, 1) and r.json()["solar"]["calibrated"], "calibrate command: 100 mV = 650 W/m2 -> factor 6.5")
check(post_sensor(ce.pk, {"mv": 50.0}, key=ce.device_key).json()["solar"] == 325.0, "after calibration the device's next reading uses the new factor")
check(cmd(eve, ce.pk, "solar_cal", "banana").status_code == 400, "bad calibration value -> 400")
check(cmd(eve, ce.pk, "solar_cal", "default").status_code == 200 and not state(eve, ce.pk)["solar"]["calibrated"], "'default' command resets the calibration")
cmd(eve, ce.pk, "solar", "auto")
ce.refresh_from_db(); d = dict(ce.state_data); d["solar_sensor_at"] -= SOLAR_SENSOR_MAX_AGE + 30; ce.state_data = d; ce.save()   # the reading is now stale
check(cmd(eve, ce.pk, "solar_cal", 800).status_code == 409, "calibrating without a live sensor -> 409 with an explanation")
frank, uf, cf = login("frank")
check(cmd(frank, cf.pk, "solar_cal", 800).status_code == 409 and state(frank, cf.pk)["solar"]["calibrated"] is False, "one user's calibration never touches another cooker")
check(frank.post(f"/c/{ce.pk}/api/command", data=json.dumps({"command": "solar_cal", "value": "default"}), content_type="application/json").status_code == 404, "no one can calibrate another user's cooker")

# --- 5. end to end: five real cooks through the API -----------------------------------------------------
cmd(alice, ca.pk, "food", "rice"); cmd(alice, ca.pk, "speed", 20)
for i in range(5):
    cmd(alice, ca.pk, "start"); fast_forward(ca, 100)
    st = state(alice, ca.pk)
    check(st["state"] == "READY", "real cook %d finished" % (i + 1))
    check(st["charcoal"]["trials"] == i + 1, "trial counter = %d" % (i + 1))
st = state(alice, ca.pk)["charcoal"]
check(st["last_report"] and st["last_report"]["number"] == 1 and st["to_next"] == 5, "5 real cooks -> the first report appears")
check(near(st["last_report"]["kwh"], st["total"]["kwh"], 0.0001), "report energy = energy of those 5 cooks")

print("\nALL %d SOLAR / CHARCOAL CHECKS PASSED" % n)
