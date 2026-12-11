"""Checks for the pyranometer (solar advice + device endpoint) and the charcoal-saved report.
Run:  python test_solar.py"""
import json, os, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp()
os.environ["DJANGO_DB_PATH"] = os.path.join(tmp, "t.sqlite3")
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
check(s.solar_reading(now)[1] == "SIM", "no sensor, no test value: simulated sun")
s.feed_sensor(700, now)
check(s.solar_reading(now + 5) == (700.0, "SENSOR"), "a fresh sensor reading is used")
check(s.solar_reading(now + SOLAR_SENSOR_MAX_AGE + 1)[1] == "SIM", "a stale sensor reading is ignored (falls back to the model)")
s.set_solar(100)
check(s.solar_reading(now + 5) == (100.0, "MANUAL"), "test value beats the sensor")
s.set_solar("auto")
check(s.solar_reading(now + 5)[1] == "SENSOR", "'auto' hands control back to the sensor")
s2 = SmartCooker.from_dict(s.to_dict())
check(s2.solar_sensor == 700.0 and s2.solar_manual is None, "sensor reading survives save / load")
check(SmartCooker.from_dict({}).solar_advice()["level"] in ("HIGH", "MEDIUM", "LOW"), "cookers saved before this upgrade still load")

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
