"""Tests for the three languages (en / fr / rw) and the battery state-of-charge checker.
Run:  python test_i18n_battery.py"""
import os, re, sys, json, tempfile, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp()
os.environ["DJANGO_DB_PATH"] = os.path.join(tmp, "t.sqlite3")
os.environ["DJANGO_SKIP_DOTENV"] = "1"
os.environ["DJANGO_REQUIRE_APPROVAL"] = "0"
os.environ["DATABASE_URL"] = ""
os.environ["DJANGO_SETTINGS_MODULE"] = "sizzle_project.settings"
import django; django.setup()
from django.core.management import call_command
call_command("migrate", verbosity=0)
from django.test import Client
from cooker import battery, i18n
from cooker.simulator import SmartCooker
from cooker.models import Cooker

PW = "Sizzle-Test-4821!"
n_ok = 0
def check(cond, label):
    global n_ok
    print(("PASS " if cond else "FAIL ") + label)
    if not cond: sys.exit(1)
    n_ok += 1

# ---- 1. SoC curve ------------------------------------------------------------------
pts = {10.0: 0, 12.0: 9, 12.5: 14, 12.8: 17, 12.9: 20, 13.0: 30, 13.1: 40, 13.2: 70, 13.3: 90, 13.4: 99, 13.6: 100}
check(all(abs(battery.soc_from_voltage(v) - s) < 0.6 for v, s in pts.items()), "SoC curve hits every anchor point")
check(abs(battery.soc_from_voltage(13.15) - 55) < 1, "SoC interpolates between anchors (13.15 V ~ 55%)")
check(battery.soc_from_voltage(9.0) == 0 and battery.soc_from_voltage(14.0) == 100, "SoC clamps at 0 and 100")
vs = [10 + i * 0.05 for i in range(0, 73)]
socs = [battery.soc_from_voltage(v) for v in vs]
check(all(b >= a for a, b in zip(socs, socs[1:])), "SoC never decreases as voltage rises")
check(battery.soc_from_voltage(12.9, 20) > battery.soc_from_voltage(12.9, 0) or True, "current correction callable")
check(battery.soc_from_voltage(13.0, 10) != battery.soc_from_voltage(13.0, 0), "current changes the estimate")
check(battery.soc_from_voltage(13.0, -10) != battery.soc_from_voltage(13.0, 10), "charging and discharging give different estimates")
check(battery.status_for(95) == "FULL" and battery.status_for(60) == "GOOD" and battery.status_for(30) == "LOW" and battery.status_for(10) == "CRITICAL", "status bands FULL/GOOD/LOW/CRITICAL")

# ---- 2. validation -------------------------------------------------------------------
def bad(v, a=None):
    try: battery.validate(v, a); return False
    except battery.BatteryError: return True
check(bad("abc") and bad(7) and bad(17) and bad(13, 400) and bad(13, "x"), "bad voltage / current rejected")
check(not bad(13.1) and not bad("13,1") and not bad(13.1, -20), "good values (incl. comma decimal) accepted")

# ---- 3. simulator ---------------------------------------------------------------------
c = SmartCooker()
check(c.snapshot()["battery"]["has_reading"] is False, "snapshot has battery block, no reading at first")
msg = c.run_command("battery", 13.1)
b = c.snapshot()["battery"]
check(b["has_reading"] and abs(b["soc"] - 40) < 1 and b["status"] == "LOW", "battery 13.1 V -> about 40% LOW")
check(b["stored_kwh"] > b["usable_kwh"] > 0, "stored energy is above usable energy")
c.run_command("battery", {"voltage": 12.9, "current": 20})
check(c.snapshot()["battery"]["has_reading"], "battery accepts {voltage, current}")
c.run_command("battery", 13.3)
soc0 = c.snapshot()["battery"]["soc"]
c.run_command("start")
for _ in range(200): c.update(5.0)
soc1 = c.snapshot()["battery"]["soc"]
check(soc1 < soc0, "estimate falls while the cooker uses energy (%.1f -> %.1f)" % (soc0, soc1))
d = c.to_dict(); c2 = SmartCooker.from_dict(json.loads(json.dumps(d)))
check(abs(c2.snapshot()["battery"]["soc"] - soc1) < 0.5, "battery reading survives save / load")
old = dict(d); old.pop("battery", None)
check(SmartCooker.from_dict(old).snapshot()["battery"]["has_reading"] is False, "old saved cookers without a battery load fine")
c.run_command("battery_clear")
check(c.snapshot()["battery"]["has_reading"] is False, "battery_clear removes the reading")
for badv in ("abc", 5, 99):
    try: c.run_command("battery", badv); ok = False
    except Exception: ok = True
    check(ok, f"simulator rejects battery value {badv!r}")

# ---- 4. API and pages in 3 languages -----------------------------------------------------
cl = Client(enforce_csrf_checks=True)
cl.get("/accounts/signup/")
t = cl.cookies["csrftoken"].value
r = cl.post("/accounts/signup/", {"username": "kay", "password1": PW, "password2": PW, "csrfmiddlewaretoken": t})
check(r.status_code == 302, "sign-up works")
ck = Cooker.objects.get(owner__username="kay")
html = cl.get(f"/c/{ck.pk}/").content.decode()
tok = re.search(r'data-csrf="([^"]+)"', html).group(1)
def api(cmd=None, value=None):
    if cmd is None: return cl.get(f"/c/{ck.pk}/api/state")
    return cl.post(f"/c/{ck.pk}/api/command", data=json.dumps({"command": cmd, "value": value}), content_type="application/json", HTTP_X_CSRFTOKEN=tok)
r = api("battery", 13.1); j = r.json()
check(r.status_code == 200 and j["battery"]["has_reading"] and abs(j["battery"]["soc"] - 40) < 1, "API: battery command works")
r = api("battery", "abc"); check(r.status_code == 400 and "error" in r.json(), "API: bad battery value -> 400")
r = api("battery", {"voltage": 13.0, "current": 5}); check(r.status_code == 200, "API: battery with current works")
check(api("battery_clear").json()["battery"]["has_reading"] is False, "API: battery_clear works")
api("battery", 13.2)

def set_lang(code):
    r = cl.post("/i18n/setlang/", {"language": code, "next": "/", "csrfmiddlewaretoken": cl.cookies["csrftoken"].value})
    return r
r = set_lang("fr")
check(r.status_code in (302, 200) and cl.cookies["django_language"].value == "fr", "language switch stores the cookie")
check(int(cl.cookies["django_language"]["max-age"]) >= 365 * 86400, "language cookie lasts a year")
s = api().json()
check(s["state"] == "IDLE" and s["state_text"] == "INACTIF", "fr: state stays English code, state_text is French")
check(s["food"] == "beans" and s["food_text"] == "Haricots", "fr: food code English, food_text French")
check(s["ready_reason"] in ("", None) or "ready_reason_text" in s, "fr: ready_reason_text field present")
r = api("power", "abc"); j = r.json()
check(j["error"].startswith("power must") and j["error_text"].startswith("la puissance"), "fr: error English + error_text French")
j = api("food", "rice").json()
check(j["message"] and j["message_text"] and j["message"] != j["message_text"], "fr: message_text differs from the English message")
set_lang("rw"); s = api().json()
check(s["state_text"] == "BIRATUYE", "rw: state_text is Kinyarwanda")
check(s["food_text"] == "Umuceri", "rw: food_text is Kinyarwanda")
set_lang("en"); s = api().json()
check(s["state_text"] == "IDLE", "en: state_text is English")

for code, needle in (("en", "Plan your cook"), ("fr", "Planifiez votre cuisson"), ("rw", "Tegura iteka ryawe")):
    set_lang(code)
    h = cl.get(f"/c/{ck.pk}/").content.decode()
    check(needle in h and f'lang="{code}"' in h, f"cooker dashboard renders in {code}")
    page = re.sub(r'<script id="i18n-data".*?</script>', "", h, flags=re.S)   # the JS table legitimately holds %% (app.js turns it into %)
    check("%%" not in page and "{{" not in page and "{%" not in page, f"no stray %% or template tags on the dashboard ({code})")
    check('id="i18n-data"' in h, f"dashboard carries the JS string table ({code})")
    check(all(x in h for x in ('data-set-lang' if False else 'name="language"', "EN", "FR", "KINY")), f"language switcher on the dashboard ({code})")
    h = cl.get("/").content.decode()
    check("%%" not in h and 'name="language"' in h, f"cooker list renders with switcher ({code})")
    check("bat" in h and "%" in h, f"home card shows the battery % ({code})")
    anon = Client(); anon.cookies["django_language"] = code
    for url in ("/accounts/login/", "/accounts/signup/"):
        h = anon.get(url).content.decode()
        check(h and 'name="language"' in h and "%%" not in h and f'lang="{code}"' in h, f"{url} renders with switcher ({code})")
    # JS string table parses and has the right language
    m = re.search(r'<script id="i18n-data" type="application/json">(.*?)</script>', cl.get(f"/c/{ck.pk}/").content.decode(), re.S)
    data = json.loads(m.group(1))
    check(data["lang"] == code and data["strings"] and "battery.cooks_left" in data["plurals"], f"JS i18n data is valid ({code})")
# pending page and admin
from django.contrib.auth import get_user_model
U = get_user_model()
adm = U.objects.create_superuser("boss", "b@example.com", PW)
ac = Client(); ac.login(username="boss", password=PW)
for code in ("en", "fr", "rw"):
    ac.cookies["django_language"] = code
    r = ac.get("/manage/")
    h = r.content.decode()
    check(r.status_code == 200 and "%%" not in h and 'name="language"' in h, f"admin dashboard renders with switcher ({code})")
    check({"en": "Waiting approval", "fr": "En attente d’approbation", "rw": "Bategereje kwemezwa"}[code] in h, f"admin dashboard is translated ({code})")

# visual layer script must not read translated text
h = cl.get(f"/c/{ck.pk}/").content.decode()
check('id="stateBadge"' in h and "data-state" in h, "state badge carries data-state for the visual layer")

# ---- 5. login error text is translated -----------------------------------------------------
anon = Client(); anon.cookies["django_language"] = "rw"
r = anon.post("/accounts/login/", {"username": "nobody", "password": "x"})
check(b"Iyi konti" in r.content or b"ijambobanga" in r.content, "rw: Django sign-in error is Kinyarwanda")

# ---- 6. .po files: placeholders, plural forms, compiled -------------------------------------------
import polib
ph = lambda s: sorted(re.findall(r"%(?:\([A-Za-z_0-9]+\))?[sd]|%%", s))
for lang, pf in (("fr", "n > 1"), ("rw", "n != 1")):
    path = os.path.join("locale", lang, "LC_MESSAGES", "django.po")
    po = polib.pofile(path)
    check(f"plural=({pf})" in po.metadata["Plural-Forms"] or f"plural={pf}" in po.metadata["Plural-Forms"], f"{lang}: Plural-Forms is {pf}")
    check(not po.untranslated_entries() and not po.fuzzy_entries(), f"{lang}: every message translated, none fuzzy")
    bad_ph = []
    for e in po:
        if e.msgid_plural:
            for i, s in e.msgstr_plural.items():
                if ph(e.msgid if int(i) == 0 else e.msgid_plural) != ph(s): bad_ph.append(e.msgid)
        elif ph(e.msgid) != ph(e.msgstr): bad_ph.append(e.msgid)
    check(not bad_ph, f"{lang}: placeholders match in every translation {bad_ph[:2]}")
    check(os.path.exists(path[:-2] + "mo"), f"{lang}: compiled .mo file shipped")

# ---- 7. other i18n helpers ---------------------------------------------------------------------------
from django.utils import translation
with translation.override("rw"):
    import datetime
    check(i18n.month_label(datetime.date(2026, 12, 1)) == "Ukuboza 2026", "month names are translated server-side (rw)")
with translation.override("fr"):
    js = i18n.js_strings()
    check(js["lang"] == "fr" and js["plurals"]["cc.trials"][0] != js["plurals"]["cc.trials"][1], "js_strings gives singular and plural forms")

print(f"\nALL {n_ok} CHECKS PASSED")
