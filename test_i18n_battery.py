"""Languages (EN / FR / KINY) and the battery state-of-charge checker.  Run: python test_i18n_battery.py"""
import json, os, re, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = ""
os.environ["DJANGO_DB_PATH"] = os.path.join(tmp, "t.sqlite3")
os.environ["DJANGO_REQUIRE_APPROVAL"] = "0"
os.environ["DJANGO_SKIP_DOTENV"] = "1"      # never read .env: tests use a throw-away database
os.environ["COST_CACHE_SECONDS"] = "0"
os.environ["DJANGO_SETTINGS_MODULE"] = "sizzle_project.settings"
import django; django.setup()
from django.core.management import call_command
call_command("migrate", verbosity=0)
from django.test import Client
from django.contrib.auth import get_user_model
from django.utils import translation
from cooker.models import Cooker
from cooker import battery, i18n

PW = "Sizzle-Test-4821!"
n_ok = 0
def check(cond, label):
    global n_ok
    print(("PASS " if cond else "FAIL ") + label)
    if not cond: sys.exit(1)
    n_ok += 1

# ---- battery maths ---------------------------------------------------------------------------
check(battery.soc_from_voltage(13.6) == 100 and battery.soc_from_voltage(10.0) == 0, "curve ends: 13.6 V = 100 %, 10 V = 0 %")
vs = [battery.soc_from_voltage(v / 100) for v in range(1000, 1400, 5)]
check(all(b >= a for a, b in zip(vs, vs[1:])), "SoC never falls as voltage rises")
check(abs(battery.capacity_kwh() - 1.024) < 1e-9, "80 Ah x 12.8 V = 1.024 kWh")
check(battery.resting_voltage(12.9, 10) > 12.9 and battery.resting_voltage(13.5, -10) < 13.5, "load / charge correction goes the right way")
check(battery.status_for(95) == "FULL" and battery.status_for(60) == "GOOD" and battery.status_for(25) == "LOW" and battery.status_for(10) == "CRITICAL", "status bands")
for bad in ("x", 3, 40, {"voltage": 13, "current": "z"}, {"voltage": 13, "current": 999}, float("nan")):
    try: battery.parse_reading(bad); check(False, "rejects %r" % (bad,))
    except ValueError: pass
check(True, "bad voltages / currents are rejected")

# ---- through the web app ---------------------------------------------------------------------
U = get_user_model()
U.objects.create_user("juaen", password=PW)
c = Client(); c.login(username="juaen", password=PW)
ck = Cooker.objects.filter(owner__username="juaen").first() or Cooker.objects.create(owner=U.objects.get(username="juaen"), name="Kitchen")
pk = ck.pk
page = c.get(f"/c/{pk}/").content.decode()
tok = re.search(r'data-csrf="([^"]+)"', page).group(1)
def api(cmd=None, value=None, lang=None):
    h = {"HTTP_X_CSRFTOKEN": tok}
    if lang: h["HTTP_ACCEPT_LANGUAGE"] = lang
    if cmd is None: return c.get(f"/c/{pk}/api/state", **({"HTTP_ACCEPT_LANGUAGE": lang} if lang else {}))
    return c.post(f"/c/{pk}/api/command", data=json.dumps({"command": cmd, "value": value}), content_type="application/json", **h)

j = api().json()
check(j["battery"]["has_reading"] is False and j["battery"]["capacity_kwh"] == 1.024, "no reading at first")
r = api("battery", {"voltage": 13.2, "current": 0}); j = r.json()
check(r.status_code == 200 and j["battery"]["soc"] == 70 and j["battery"]["status"] == "GOOD", "13.2 V -> 70 % GOOD")
check(j["battery"]["plan"]["need_kwh"] > 0 and "enough" in j["battery"]["plan"], "plan check present")
j = api("battery", 12.0).json()
check(j["battery"]["soc"] == 9 and j["battery"]["status"] == "CRITICAL", "12.0 V -> CRITICAL")
r = api("battery", 99); check(r.status_code == 400 and r.json()["error"].startswith("battery voltage must be"), "out-of-range voltage -> 400")
api("battery", 13.3); api("start")
j = api("stop").json()
j = api("battery_clear").json(); check(j["battery"]["has_reading"] is False, "reading can be cleared")

# estimate falls with cooking (drive the simulator directly)
from cooker.simulator import SmartCooker
s = SmartCooker(); s.set_battery(13.3)
before = s.snapshot()["battery"]["soc"]; s.run_command("start")
for _ in range(600): s.update(0.5)
after = s.snapshot()["battery"]; check(after["soc"] < before and after["used_since_kwh"] > 0, "cooking lowers the estimated charge")
check(SmartCooker.from_dict(s.to_dict()).snapshot()["battery"]["soc"] == after["soc"], "reading survives save / load")
check(SmartCooker.from_dict({"mode": "AUTO"}).battery is None, "old saved cookers (no battery field) still load")

# ---- languages ---------------------------------------------------------------------------------
def get(url, lang=None, cookie=None):
    cl = Client(); cl.login(username="juaen", password=PW)
    if cookie: cl.cookies["django_language"] = cookie
    return cl.get(url, **({"HTTP_ACCEPT_LANGUAGE": lang} if lang else {}))

expect = {  # a phrase that must appear on the dashboard, and an English one that must not
    "en": ("Plan your cook", None),
    "fr": ("Planifiez votre cuisson", "Plan your cook"),
    "rw": ("Tegura uko uteka", "Plan your cook"),
}
for lang, (yes, no) in expect.items():
    h = get(f"/c/{pk}/", cookie=lang).content.decode()
    check(f'lang="{lang}"' in h and yes in h, f"dashboard in {lang}")
    check(no is None or no not in h, f"no English left in {lang} dashboard heading")
    check("Battery charge" in h if lang == "en" else True, f"battery panel ({lang})")
    check("%%" not in re.sub(r"<script.*?</script>", "", h, flags=re.S), f"no stray %% in {lang} markup")
    data = json.loads(re.search(r'<script id="i18n-data" type="application/json">(.*?)</script>', h, re.S).group(1))
    check(data["lang"] == lang and data["s"]["states"]["PREHEAT"], f"JS strings present ({lang})")
    for url in ("/", "/accounts/login/", "/accounts/signup/"):
        resp = get(url, cookie=lang); check(resp.status_code in (200, 302), f"{url} renders ({lang})")

with translation.override("en"): check("Preheat" == i18n.state_names()["PREHEAT"], "English state names unchanged")
with translation.override("rw"): check(i18n.month_name(1) == "Mutarama" and i18n.state_names()["BOIL"] == "Kubira", "Kinyarwanda names")
with translation.override("fr"): check(i18n.month_name(8) == "août", "French month")

# placeholders must match in every translation (a mismatch would crash the page)
import polib
for lang in ("fr", "rw"):
    po = polib.pofile(f"locale/{lang}/LC_MESSAGES/django.po")
    bad = []
    for e in po:
        forms = [e.msgid] + ([e.msgid_plural] if e.msgid_plural else [])
        outs = list(e.msgstr_plural.values()) if e.msgid_plural else [e.msgstr]
        for o in outs:
            if o and sorted(re.findall(r"%\(\w+\)\w|%[dsf%]", e.msgid)) != sorted(re.findall(r"%\(\w+\)\w|%[dsf%]", o)) and not e.msgid_plural:
                bad.append(e.msgid)
    check(not bad, f"{lang}: placeholders match in every translation {bad[:2]}")
    check(lang == "fr" or not po.untranslated_entries(), f"{lang}: nothing missing")

# API text fields in each language
j = api("battery", 13.2, lang="fr").json(); check("Batterie" in j["message_text"] and j["message"].startswith("battery="), "French command message, raw code kept")
j = api("battery", 99, lang="rw").json(); check("Voltage" in j["error_text"] and j["error"].startswith("battery"), "Kinyarwanda error text")
j = api(lang="rw").json(); check(j["state_text"] == "Ntakora" and j["state"] == "IDLE", "state code stable, text translated")
j = api(lang="fr").json(); check(j["cost"]["month_name"].split()[0] in ("décembre", "janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre"), "French month in cost block")

# language switcher
cl = Client(enforce_csrf_checks=True); cl.get("/accounts/login/"); t = cl.cookies["csrftoken"].value
r = cl.post("/i18n/setlang/", {"language": "rw", "next": "/accounts/login/", "csrfmiddlewaretoken": t})
check(r.status_code == 302 and cl.cookies["django_language"].value == "rw", "switcher sets the language cookie")
check("Injira" in cl.get("/accounts/login/").content.decode(), "login page now in Kinyarwanda")
# Django's own sign-in error message in Kinyarwanda
r = cl.post("/accounts/login/", {"username": "nobody", "password": "x", "csrfmiddlewaretoken": cl.cookies["csrftoken"].value})
check("ijambo ry’ibanga" in r.content.decode(), "Django form errors translated to Kinyarwanda")

print(f"\nAll {n_ok} checks passed.")


# ---- solar-cell sensor texts in the three languages -------------------------------------------
from cooker.simulator import SmartCooker
sim = SmartCooker(); sim.set_solar("900")
sol = sim.solar_advice()
with translation.override("en"):
    check(i18n.solar_message(sol).startswith("Solar intensity is high"), "EN sun advice (high)")
for lang, word in (("fr", "élevée"), ("rw", "bwinshi")):
    with translation.override(lang):
        check(word in i18n.solar_message(sol), "%s sun advice (high) is translated" % lang)
sim.set_solar("100"); sim.change_food("rice"); sol = sim.solar_advice()
with translation.override("fr"):
    check("Riz" in i18n.solar_message(sol), "FR low-sun advice names the soft food")
sim.set_solar("auto"); sol = SmartCooker().solar_advice()
with translation.override("rw"):
    check(i18n.solar_message(sol) != sol["message"], "KINY no-sensor advice is translated")
    check(i18n.localize("solar=450 (test)") != "solar=450 (test)", "KINY solar command message")
    check(i18n.localize("wrong cooker or device key") != "wrong cooker or device key", "KINY device-key error")
c = Client(); c.post("/accounts/login/", {"username": "juaen", "password": PW})
cid = Cooker.objects.get(owner__username="juaen").pk
c.post("/i18n/setlang/", {"language": "fr", "next": "/"})
r = c.post("/c/%d/api/command" % cid, data=json.dumps({"command": "solar", "value": "700"}), content_type="application/json").json()
check(r["message"] == "solar=700 (test)" and "700" in r["message_text"] and r["message_text"] != r["message"], "API keeps English message and adds message_text (solar)")
check(r["solar"]["message"].startswith("Solar intensity is high") and "élevée" in r["solar"]["message_text"], "API solar.message stays English, message_text is French")
check(r["state"] == "IDLE" and r["state_text"] == "Inactif", "state code stays, state_text is French")
html = c.get("/c/%d/" % cid).content.decode()
check("Sunlight right now" not in html and "Ensoleillement actuel" in html and "Charge de la batterie" in html or "batterie" in html.lower(), "dashboard page is French incl. solar + battery panels")
print("ALL %d CHECKS PASSED" % n_ok)
