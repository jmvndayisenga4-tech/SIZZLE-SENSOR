"""Checks for the charcoal-saved report.
Run:  python test_charcoal.py"""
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

n = 0
def check(cond, label):
    global n
    print(("PASS " if cond else "FAIL ") + label)
    if not cond: sys.exit(1)
    n += 1
def near(a, b, tol=0.02): return abs(a - b) <= tol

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

alice, ua, ca = login("alice"); bob, ub, cb = login("bob")
check("charcoal" in state(alice, ca.pk), "state carries the charcoal summary")
check("solar" not in state(alice, ca.pk) and "device" not in state(alice, ca.pk), "state no longer carries any pyranometer data")
check(cmd(alice, ca.pk, "solar", 900).status_code == 400, "the removed 'solar' command is rejected")
check(Client().post(f"/c/{ca.pk}/api/sensor").status_code == 404, "the device endpoint is gone")
check(not hasattr(ca, "device_key"), "cookers have no device key any more")
check(bob.get(f"/c/{ca.pk}/api/state").status_code == 404, "another user cannot read this cooker")

# --- 1. charcoal report every 5 trials (direct rows) --------------------------------------------------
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

# --- 2. end to end: five real cooks through the API -----------------------------------------------------
cmd(alice, ca.pk, "food", "rice"); cmd(alice, ca.pk, "speed", 20)
for i in range(5):
    cmd(alice, ca.pk, "start"); fast_forward(ca, 100)
    st = state(alice, ca.pk)
    check(st["state"] == "READY", "real cook %d finished" % (i + 1))
    check(st["charcoal"]["trials"] == i + 1, "trial counter = %d" % (i + 1))
st = state(alice, ca.pk)["charcoal"]
check(st["last_report"] and st["last_report"]["number"] == 1 and st["to_next"] == 5, "5 real cooks -> the first report appears")
check(near(st["last_report"]["kwh"], st["total"]["kwh"], 0.0001), "report energy = energy of those 5 cooks")

print("\nALL %d CHARCOAL CHECKS PASSED" % n)
