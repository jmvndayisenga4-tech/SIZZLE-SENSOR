"""Checks that polling is cheap (few database round trips, no needless writes) and still always correct.
Run:  python test_speed.py"""
import json, os, sys, tempfile, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["DJANGO_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["DJANGO_SKIP_DOTENV"] = "1"          # never read .env: this test uses its own throw-away database
os.environ["DJANGO_REQUIRE_APPROVAL"] = "0"
os.environ["DJANGO_SETTINGS_MODULE"] = "sizzle_project.settings"
import django; django.setup()
from django.core.management import call_command
call_command("migrate", verbosity=0)
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from cooker.models import Cooker, CookSession
from cooker.services import SAVE_EVERY

n = 0
def check(cond, label):
    global n
    print(("PASS " if cond else "FAIL ") + label)
    if not cond: sys.exit(1)
    n += 1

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
def stamp(pk): return Cooker.objects.get(pk=pk).updated_at

alice, ua, ca = login("alice"); bob, ub, cb = login("bob")

# --- 1. a normal poll is cheap -----------------------------------------------------------------------------
state(alice, ca.pk)                                    # warm up (the session now sits in memory)
with CaptureQueriesContext(connection) as q:
    r = alice.get(f"/c/{ca.pk}/api/state")
sql = [x["sql"] for x in q.captured_queries]
check(r.status_code == 200 and r.json()["ok"], "poll answers normally")
check(len(sql) <= 2, "a poll needs at most 2 database queries (was about 9): %d" % len(sql))
check(not any(s.startswith(("BEGIN", "SAVEPOINT", "COMMIT")) for s in sql), "...with no transaction and no lock")
check(not any("django_session" in s for s in sql), "...the login session comes from memory")
check(not any(s.startswith(("UPDATE", "INSERT")) for s in sql), "...and it writes nothing")
check(bob.get(f"/c/{ca.pk}/api/state").status_code == 404, "the fast path still hides other people's cookers")

# --- 2. polls do not write until a save is due ------------------------------------------------------------------
t0 = stamp(ca.pk)
for _ in range(4): state(alice, ca.pk)
check(stamp(ca.pk) == t0, "4 polls in a row: the cooker row is not rewritten")
cmd(alice, ca.pk, "food", "rice"); cmd(alice, ca.pk, "speed", 20); cmd(alice, ca.pk, "start")
t1 = stamp(ca.pk)
time.sleep(1.2)
st = state(alice, ca.pk)
check(st["state"] in ("PREHEAT", "BOIL", "SIMMER") and st["temperature"] > 20, "a cook that is running keeps advancing between saves")
check(stamp(ca.pk) == t1, "...without writing on every poll")
Cooker.objects.filter(pk=ca.pk).update(updated_at=timezone.now() - timedelta(seconds=SAVE_EVERY + 5))
t2 = stamp(ca.pk)
state(alice, ca.pk)
check(stamp(ca.pk) > t2, "once the periodic save is due, the next poll saves")
cmd(alice, ca.pk, "stop")

# --- 3. a finished cook is billed exactly once, even if many polls arrive together -----------------------------
before = CookSession.objects.filter(cooker=ca).count()          # the cook stopped by hand in section 2
trials0 = state(alice, ca.pk)["charcoal"]["trials"]
cmd(alice, ca.pk, "start"); fast_forward(ca, 100)
clients = []
for _ in range(8):
    c = Client(); c.force_login(ua); clients.append(c)
results = []
def worker(c):
    try: results.append(c.get(f"/c/{ca.pk}/api/state").status_code)
    finally: connections.close_all()
threads = [threading.Thread(target=worker, args=(c,)) for c in clients]
[t.start() for t in threads]; [t.join() for t in threads]
check(results.count(200) == 8, "8 polls at the same moment all succeed")
check(CookSession.objects.filter(cooker=ca).count() == before + 1, "the finished cook is written to the database exactly once")
check(Cooker.objects.get(pk=ca.pk).state_data.get("booked") == before + 1, "the cooker's own counter matches the number of booked cooks")
st = state(alice, ca.pk)
sess = CookSession.objects.filter(cooker=ca, reason="cook complete").get()
check(st["state"] == "READY" and len(st["cost"]["recent"]) == before + 1 and abs(st["cost"]["this_cook"] - float(sess.cost)) < 0.01, "the dashboard shows that cook and its cost at once")
check(abs(st["cost"]["month_kwh"] - sum(s.kwh for s in CookSession.objects.filter(cooker=ca))) < 0.001, "the month total includes it at once (the display cache is not stale)")

# --- 4. later cooks keep showing up (the cache never hides a new cook) ------------------------------------------
for i in range(1, 5):
    cmd(alice, ca.pk, "start"); fast_forward(ca, 100)
    st = state(alice, ca.pk)
    check(st["charcoal"]["trials"] == trials0 + 1 + i and len(st["cost"]["recent"]) == min(before + 1 + i, 5), "extra cook %d: trial counter and recent list are current" % i)
total = sum(s.kwh for s in CookSession.objects.filter(cooker=ca))
check(abs(state(alice, ca.pk)["cost"]["month_kwh"] - total) < 0.001, "the month total is always the sum of every booked cook")
check(state(alice, ca.pk)["charcoal"]["last_report"] is not None, "the charcoal report appears after enough cooks")

# --- 5. commands are seen by the very next poll ---------------------------------------------------------------------
cmd(alice, ca.pk, "food", "potato")
check(state(alice, ca.pk)["food"] == "potato", "a button press is visible in the next poll")
check(state(bob, cb.pk)["cost"]["recent"] == [], "another account's figures are untouched")

print("\nALL %d SPEED CHECKS PASSED" % n)
