"""Translations for Sizzle Sense: English (en), French (fr) and Kinyarwanda (rw).

The API keeps its English codes (state, message, error, ready_reason ...) untouched. This module adds the
translated *display* fields next to them (state_text, food_text, ready_reason_text, message_text,
error_text ...) and builds the string table that the dashboard JavaScript uses (``js_strings``).

Everything here is translated with Django's gettext, in the language of the current request
(LocaleMiddleware: language cookie, then the browser's language, then DEFAULT_LANGUAGE).
The very bottom of the file lists Django's own strings that Kinyarwanda is missing, so that
``makemessages`` keeps them in locale/rw.
"""
import re
from decimal import Decimal

from django.utils import formats
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop, ngettext, ngettext_lazy, pgettext

LANG_CHOICES = (("en", "EN"), ("fr", "FR"), ("rw", "KINY"))       # what the language switcher shows


def lang():
    """The active language code reduced to en / fr / rw."""
    code = (get_language() or "en").lower().split("-")[0]
    return code if code in ("en", "fr", "rw") else "en"


# ---------------------------------------------------------------------------------------------------
# numbers
# ---------------------------------------------------------------------------------------------------
_NUM = re.compile(r"^-?\d+\.(\d+)$")


def localnum(text):
    """'1.50' -> '1,50' in French / Kinyarwanda. Anything that is not a plain decimal is returned as it is."""
    m = _NUM.match(str(text))
    if not m:
        return text
    return formats.number_format(Decimal(text), decimal_pos=len(m.group(1)), use_l10n=True)


def num(value, decimals=0):
    """A number with the decimal separator of the current language (no thousands separator)."""
    return formats.number_format(Decimal(str(round(float(value), decimals))), decimal_pos=decimals, use_l10n=True)


# ---------------------------------------------------------------------------------------------------
# codes -> display text
# ---------------------------------------------------------------------------------------------------
def state_text(code):
    return {
        "IDLE": _("IDLE"), "PREHEAT": _("PREHEAT"), "BOIL": _("BOIL"), "SIMMER": _("SIMMER"), "READY": _("READY"),
    }.get(code, code)


def mode_text(code):
    return {"AUTO": _("AUTO"), "MANUAL": _("MANUAL"), "SEMI": _("SEMI")}.get(code, code)


def food_text(key):
    """Food name as shown on the buttons (capitalised)."""
    return {
        "beans": _("Beans"), "maize": _("Maize"), "cassava": _("Cassava"), "rice": _("Rice"), "potato": _("Potato"),
    }.get(key, key)


def food_word(key):
    """Food name inside a sentence (lower case in English)."""
    return {
        "beans": _("beans"), "maize": _("maize"), "cassava": _("cassava"), "rice": _("rice"), "potato": _("potato"),
    }.get(key, key)


def kind_text(pressure):
    return _("Pressure cooker") if pressure else _("Open pot")


def reason_text(reason):
    """Why a cook ended (the ``ready_reason`` / recent-cooks reason code is English)."""
    if not reason:
        return reason
    return {
        "cook complete": _("cook complete"), "energy cap reached": _("energy cap reached"),
        "shutdown requested": _("shutdown requested"), "stopped": _("stopped"), "reset": _("reset"),
    }.get(reason, reason)


def level_text(level):
    """Sunlight level."""
    return {
        "HIGH": pgettext("solar level", "HIGH"), "MEDIUM": pgettext("solar level", "MEDIUM"),
        "LOW": pgettext("solar level", "LOW"), "NONE": pgettext("solar level", "NO SENSOR"),
    }.get(level, level)


def source_text(source):
    return {
        "SENSOR": _("solar cell (live)"), "MANUAL": _("test value"), "SIM": _("simulated sun"), "NONE": _("no sensor"),
    }.get(source, source)


def solar_message(solar, food_key):
    """Plain-language sunlight advice (the English text is built in simulator.solar_advice)."""
    level = solar.get("level")
    if level == "NONE":
        return _("No sunlight reading: the solar-cell sensor is not connected or has stopped sending. "
                 "Cooking is not blocked. Connect the sensor, or press a test button to try a sun level.")
    if level == "HIGH":
        return _("Solar intensity is high please cook because the power [radiation] is high to cook.")
    if level == "LOW":
        text = _("Solar intensity is low - do not cook hard food (beans, maize, cassava) "
                 "because power radiation is too low.")
        if not solar.get("hard_food"):
            text += " " + _("%(food)s is a soft food and may still cook, but slowly.") % {"food": food_text(food_key)}
        return text
    return _("Solar intensity is moderate - soft food (rice, potato) is fine; hard food "
             "(beans, maize, cassava) will be slow, so wait for stronger sun if you can.")


def battery_status_text(status):
    return {
        "FULL": pgettext("battery status", "FULL"), "GOOD": pgettext("battery status", "GOOD"),
        "LOW": pgettext("battery status", "LOW"), "CRITICAL": pgettext("battery status", "CRITICAL"),
    }.get(status, status)


def battery_verdict_text(verdict, pct=None):
    if verdict == "enough":
        return _("The battery has enough charge for this cook.")
    if verdict == "partial":
        return _("The battery covers about %(pct)s%% of this cook. The solar panels must supply the rest.") % {
            "pct": num(pct or 0, 0)}
    if verdict == "charge":
        return _("Not enough charge: charge the battery first.")
    return ""


# ---------------------------------------------------------------------------------------------------
# tariff labels, months, "5 minutes ago"
# ---------------------------------------------------------------------------------------------------
_MONTHS = (
    gettext_noop("January"), gettext_noop("February"), gettext_noop("March"), gettext_noop("April"),
    gettext_noop("May"), gettext_noop("June"), gettext_noop("July"), gettext_noop("August"),
    gettext_noop("September"), gettext_noop("October"), gettext_noop("November"), gettext_noop("December"),
)


def month_label(when):
    """'December 2026' in the current language (``when`` is a date or datetime)."""
    return _("%(month)s %(year)s") % {"month": _(_MONTHS[when.month - 1]), "year": when.year}


def tariff_label_text(label):
    """The tariff label comes from REG_TARIFF_LABEL; only the built-in default has a translation."""
    return _("REG residential tariff (Oct 2025)") if label == "REG residential tariff (Oct 2025)" else label


def block_label_text(label):
    """'0-20 kWh' / '20-50 kWh' / 'above 50 kWh' (tariff.block_label gives the English form)."""
    m = re.match(r"^above (?P<lo>[\d.]+) kWh$", label or "")
    if m:
        return _("above %(lo)s kWh") % {"lo": localnum(m.group("lo"))}
    m = re.match(r"^(?P<lo>[\d.]+)-(?P<hi>[\d.]+) kWh$", label or "")
    if m:
        return _("%(lo)s-%(hi)s kWh") % {"lo": localnum(m.group("lo")), "hi": localnum(m.group("hi"))}
    return label


# ---------------------------------------------------------------------------------------------------
# API messages and errors (English text in, display text out)
# ---------------------------------------------------------------------------------------------------
# (regular expression of the English text, msgid with %(name)s for each regex group)
_MESSAGES = [
    (r"started", gettext_noop("started")),
    (r"already cooking", gettext_noop("already cooking")),
    (r"stopped", gettext_noop("stopped")),
    (r"reset", gettext_noop("reset")),
    (r"mode=(?P<mode>\w+)", gettext_noop("mode=%(mode)s")),
    (r"food=(?P<food>\w+)", gettext_noop("food=%(food)s")),
    (r"amount=(?P<kg>[\d.]+) kg", gettext_noop("amount=%(kg)s kg")),
    (r"power=(?P<n>\d+)", gettext_noop("power=%(n)s")),
    (r"pressure=True", gettext_noop("pressure=True")),
    (r"pressure=False", gettext_noop("pressure=False")),
    (r"target=(?P<n>\d+)", gettext_noop("target=%(n)s")),
    (r"speed=(?P<n>[\d.]+)", gettext_noop("speed=%(n)s")),
    (r"solar=auto", gettext_noop("solar=auto")),
    (r"solar=(?P<w>\d+) \(test\)", gettext_noop("solar=%(w)s (test)")),
    (r"solar=(?P<w>\d+)", gettext_noop("solar=%(w)s")),
    (r"stop the cook before changing the amount", gettext_noop("stop the cook before changing the amount")),
    (r"solar factor reset to the default \((?P<f>[\d.]+) W/m2 per mV\)",
     gettext_noop("solar factor reset to the default (%(f)s W/m2 per mV)")),
    (r"calibrated: (?P<f>[\d.]+) W/m2 per mV \((?P<mv>[\d.]+) mV = (?P<w>\d+) W/m2\)",
     gettext_noop("calibrated: %(f)s W/m2 per mV (%(mv)s mV = %(w)s W/m2)")),
    (r"no live solar-cell reading - connect the sensor first, then calibrate in daylight",
     gettext_noop("no live solar-cell reading - connect the sensor first, then calibrate in daylight")),
    (r"the cell gives only (?P<mv>[\d.]+) mV - wait for stronger sun \(at least (?P<min>[\d.]+) mV\) to calibrate",
     gettext_noop("the cell gives only %(mv)s mV - wait for stronger sun (at least %(min)s mV) to calibrate")),
    (r"battery=(?P<soc>[\d.]+)% from (?P<v>[\d.]+) V", gettext_noop("battery=%(soc)s%% from %(v)s V")),
    (r"battery cleared", gettext_noop("battery cleared")),
    # errors
    (r"mode must be one of (?P<modes>.+)", gettext_noop("mode must be one of %(modes)s")),
    (r"food must be one of (?P<foods>.+)", gettext_noop("food must be one of %(foods)s")),
    (r"amount must be a number of kg", gettext_noop("amount must be a number of kg")),
    (r"enter an amount between (?P<lo>[\d.]+) and (?P<hi>[\d.]+) kg",
     gettext_noop("enter an amount between %(lo)s and %(hi)s kg")),
    (r"power must be a number 0-100", gettext_noop("power must be a number 0-100")),
    (r"target must be a number", gettext_noop("target must be a number")),
    (r"speed must be a number", gettext_noop("speed must be a number")),
    (r"solar must be a number \(W/m2\) or 'auto'", gettext_noop("solar must be a number (W/m2) or 'auto'")),
    (r"solar must be between 0 and (?P<max>[\d.]+) W/m2", gettext_noop("solar must be between 0 and %(max)s W/m2")),
    (r"solar must be a number \(W/m2\)", gettext_noop("solar must be a number (W/m2)")),
    (r'send "mv" \(millivolts from the solar cell\) or "solar" \(W/m2\)',
     gettext_noop('send "mv" (millivolts from the solar cell) or "solar" (W/m2)')),
    (r"mv must be a number \(millivolts across the shunt\)",
     gettext_noop("mv must be a number (millivolts across the shunt)")),
    (r"mv must be between 0 and (?P<max>[\d.]+) \(check the solar-cell wiring\)",
     gettext_noop("mv must be between 0 and %(max)s (check the solar-cell wiring)")),
    (r"enter the true sunlight in W/m2 \(a number\), or 'default'",
     gettext_noop("enter the true sunlight in W/m2 (a number), or 'default'")),
    (r"reference must be between 0 and (?P<max>[\d.]+) W/m2", gettext_noop("reference must be between 0 and %(max)s W/m2")),
    (r"that gives (?P<f>[\d.]+) W/m2 per mV, outside (?P<lo>[\d.]+)-(?P<hi>[\d.]+): "
     r"check the reference value, the shunt resistor and the wiring",
     gettext_noop("that gives %(f)s W/m2 per mV, outside %(lo)s-%(hi)s: "
                  "check the reference value, the shunt resistor and the wiring")),
    (r"unknown command: (?P<cmd>.+)", gettext_noop("unknown command: %(cmd)s")),
    (r"battery voltage must be a number \(volts\)", gettext_noop("battery voltage must be a number (volts)")),
    (r"battery voltage must be between (?P<lo>[\d.]+) and (?P<hi>[\d.]+) V",
     gettext_noop("battery voltage must be between %(lo)s and %(hi)s V")),
    (r"battery current must be a number \(amps\)", gettext_noop("battery current must be a number (amps)")),
    (r"battery current must be between -(?P<max>[\d.]+) and (?P<max2>[\d.]+) A",
     gettext_noop("battery current must be between -%(max)s and %(max2)s A")),
    (r"login required", gettext_noop("login required")),
    (r"server busy, retrying", gettext_noop("server busy, retrying")),
    (r"cooker not found", gettext_noop("cooker not found")),
    (r"body must be a JSON object", gettext_noop("body must be a JSON object")),
    (r"missing 'command'", gettext_noop("missing 'command'")),
    (r"missing device key", gettext_noop("missing device key")),
    (r"wrong cooker or device key", gettext_noop("wrong cooker or device key")),
    (r"internal error: (?P<e>.*)", gettext_noop("internal error: %(e)s")),
    (r"qrcode not installed", gettext_noop("qrcode not installed")),
    (r"qr failed: (?P<e>.*)", gettext_noop("qr failed: %(e)s")),
]
_COMPILED = [(re.compile(p + r"\Z"), msgid) for p, msgid in _MESSAGES]


def message_text(text):
    """Translate one English API message / error. Unknown text comes back unchanged."""
    if not isinstance(text, str):
        return text
    for rx, msgid in _COMPILED:
        m = rx.match(text)
        if not m:
            continue
        values = {}
        for k, v in m.groupdict().items():
            if k == "mode":
                v = mode_text(v.upper())
            elif k == "food":
                v = food_word(v)
            else:
                v = localnum(v)
            values[k] = v
        return _(msgid) % values if values else _(msgid)
    return text


# ---------------------------------------------------------------------------------------------------
# the display fields added to the state JSON
# ---------------------------------------------------------------------------------------------------
def add_text_fields(data):
    """Add the translated display fields to a state snapshot (the English codes stay as they are)."""
    data["state_text"] = state_text(data.get("state"))
    data["food_text"] = food_text(data.get("food"))
    data["mode_text"] = mode_text(data.get("mode"))
    data["ready_reason_text"] = reason_text(data.get("ready_reason"))
    for key, f in (data.get("foods") or {}).items():
        f["label_text"] = food_text(key)
        f["kind_text"] = kind_text(f.get("pressure"))
    solar = data.get("solar")
    if solar:
        solar["message_text"] = solar_message(solar, data.get("food"))
        solar["level_text"] = level_text(solar.get("level"))
        solar["source_text"] = source_text(solar.get("source"))
    bat = data.get("battery")
    if bat:
        bat["status_text"] = battery_status_text(bat.get("status")) if bat.get("status") else None
        plan = bat.get("plan") or {}
        plan["verdict_text"] = battery_verdict_text(plan.get("verdict"), plan.get("covers_pct"))
    cost = data.get("cost")
    if cost:
        cost["tariff_label_text"] = tariff_label_text(cost.get("tariff_label"))
        for r in cost.get("recent") or []:
            r["food_text"] = food_text(r.get("food"))
            r["reason_text"] = reason_text(r.get("reason"))
    return data


def error_json(message, **extra):
    """Body of an API error: the English ``error`` code text plus ``error_text``."""
    body = {"ok": False, "error": message, "error_text": message_text(message)}
    body.update(extra)
    return body


# ---------------------------------------------------------------------------------------------------
# strings for the dashboard JavaScript
# ---------------------------------------------------------------------------------------------------
def js_strings():
    """The string table app.js uses: ``t(key, params)`` and ``plural(key, n, params)``.

    ``%(name)s`` marks a value, ``%%`` a literal percent sign (app.js turns it back into %). Plural entries
    hold two forms (n = 1 and n = 2 asked from ngettext): app.js picks the first one for n == 1 (n < 2 for French),
    exactly like the Plural-Forms rule of each language.
    """
    strings = {
        # toasts and small messages
        "toast.slow": _("The server took too long, please try again"),
        "toast.done": _("Cooking is done"),
        "toast.copied": _("Copied"),
        "toast.cal_need": _("Type the true sunlight in W/m² first"),
        "toast.amount_range": _("Enter an amount from 0.05 to 100 kg"),
        "toast.failed": _("request failed"),
        "net.live": _("live"),
        "net.offline": _("offline"),
        # cooking modes and foods
        "mode.AUTO": _("AUTO"), "mode.MANUAL": _("MANUAL"), "mode.SEMI": _("SEMI"),
        "mode.AUTO.desc": _("Sets everything for you"), "mode.MANUAL.desc": _("You set power and heat"),
        "mode.SEMI.desc": _("A bit of both"),
        "kind.pressure": _("Pressure cooker"), "kind.open": _("Open pot"),
        "food.beans": _("Beans"), "food.maize": _("Maize"), "food.cassava": _("Cassava"),
        "food.rice": _("Rice"), "food.potato": _("Potato"),
        "state.IDLE": _("IDLE"), "state.PREHEAT": _("PREHEAT"), "state.BOIL": _("BOIL"),
        "state.SIMMER": _("SIMMER"), "state.READY": _("READY"),
        "pressure.on": _("on"), "pressure.off": _("off"),
        "ready.default": _("cook complete"),
        "people": _("5–6 people"),
        # cost
        "cost.cur_live": _("%(cur)s so far this cook"), "cost.cur_last": _("%(cur)s last cook"),
        "cost.block": _("Block %(n)s (%(label)s)"),
        "cost.left": _("%(kwh)s kWh left at this rate"),
        "cost.vat_incl": _("incl. %(vat)s%% VAT"), "cost.vat_excl": _("excl. VAT"),
        "cost.none": _("No finished cooks yet."),
        "cost.cook": _("Cook"),
        "cost.per_kg": _("%(cost)s %(cur)s/kg"),
        "cost.ready": _("This cook: %(kg)s kg, %(kwh)s kWh = %(cost)s %(cur)s"),
        "cost.ready_nokg": _("This cook: %(kwh)s kWh = %(cost)s %(cur)s"),
        # plan
        "plan.over": _("%(food)s, %(kg)s kg: needs about %(need)s kWh, more than the %(cap)s kWh cap. "
                       "The cooker would stop at the cap (about %(pct)s%% cooked, up to %(cost)s %(cur)s). "
                       "Cook it in %(batches)s batches of up to %(max)s kg instead."),
        "plan.ok": _("%(food)s, %(kg)s kg: about %(need)s kWh, %(cost)s %(cur)s (%(perkg)s %(cur)s/kg), "
                     "%(min)s min, add %(water)s L water."),
        "plan.ok_nokg": _("%(food)s, %(kg)s kg: about %(need)s kWh, %(cost)s %(cur)s, "
                          "%(min)s min, add %(water)s L water."),
        # solar sensor
        "solar.cal": _("calibrated for this cell"), "solar.default": _("default factor"),
        # charcoal
        "cc.saved_cur": _("%(cur)s charcoal saved so far"),
        "cc.next": _("next report after %(more)s more"),
        "cc.report_h": _("Report #%(n)s · trials %(a)s–%(b)s"),
        "cc.report_solar": _("Solar energy used: %(kwh)s kWh (worth %(cost)s %(cur)s at the REG tariff)"),
        "cc.report_char": _("Charcoal it replaces: %(kg)s kg (%(cost)s %(cur)s)"),
        "cc.report_saved": _("Charcoal cost saved: %(saved)s %(cur)s"),
        "cc.ready": _("%(per)s-trial report ready: charcoal saved %(saved)s %(cur)s over the last %(per)s cooks."),
        # battery
        "battery.none": _("No reading yet. Measure the battery voltage and type it below."),
        "battery.last": _("Last reading: %(v)s V at %(time)s"),
        "battery.last_amps": _("Last reading: %(v)s V, %(a)s A at %(time)s"),
        "battery.need": _("Needed for this cook"), "battery.need_left": _("Still needed for this cook"),
        "battery.reserve": _("Reserve %(pct)s%%"),
        "battery.v_first": _("Type the battery voltage first (for example 13.1)"),
        "battery.v_bad": _("Enter the voltage as a number of volts"),
        "battery.a_bad": _("Enter the current as a number of amps"),
        "battery.verdict.enough": battery_verdict_text("enough"),
        "battery.verdict.partial": _("The battery covers about %(pct)s%% of this cook. The solar panels must supply the rest."),
        "battery.verdict.charge": battery_verdict_text("charge"),
        "battery.of": _("of %(cap)s kWh"),
        "battery.above_reserve": _("above the %(pct)s%% reserve"),
    }
    for code in ("FULL", "GOOD", "LOW", "CRITICAL"):
        strings["battery.status." + code] = battery_status_text(code)
    for code in ("HIGH", "MEDIUM", "LOW", "NONE"):
        strings["solar.level." + code] = level_text(code)
    for code in ("SENSOR", "MANUAL", "SIM", "NONE"):
        strings["solar.src." + code] = source_text(code)
    plurals = {
        "cc.trials": [ngettext("%(n)s trial done", "%(n)s trials done", n) for n in (1, 2)],
        "cc.first": [ngettext("Finish %(n)s cook to get the first charcoal-savings report.",
                              "Finish %(n)s cooks to get the first charcoal-savings report.", n) for n in (1, 2)],
        "battery.cooks_left": [ngettext("%(n)s full cook left", "%(n)s full cooks left", n) for n in (1, 2)],
    }
    return {"lang": lang(), "strings": strings, "plurals": plurals}


# ---------------------------------------------------------------------------------------------------
# Django's own strings that Kinyarwanda does not have (sign-in errors, password rules, "5 minutes ago",
# month names). Nothing here runs: the calls only mark the texts so that ``makemessages`` keeps them in
# locale/rw (and locale/fr), and our catalog then answers where Django's own has no translation.
# ---------------------------------------------------------------------------------------------------
gettext_noop("Please enter a correct %(username)s and password. Note that both fields may be case-sensitive.")
gettext_noop("This account is inactive.")
gettext_noop("username")
gettext_noop("password")
gettext_noop("Password")
gettext_noop("Password confirmation")
gettext_noop("Enter the same password as before, for verification.")
gettext_noop("The two password fields didn’t match.")
gettext_noop("A user with that username already exists.")
gettext_noop("Required. 150 characters or fewer. Letters, digits and @/./+/-/_ only.")
gettext_noop("Enter a valid username. This value may contain only unaccented lowercase a-z and uppercase A-Z "
             "letters, numbers, and @/./+/-/_ characters.")
gettext_noop("Enter a valid username. This value may contain only letters, numbers, and @/./+/-/_ characters.")
gettext_noop("This field is required.")
gettext_noop("Enter a valid email address.")
gettext_noop("Your password can’t be too similar to your other personal information.")
gettext_noop("The password is too similar to the %(verbose_name)s.")
gettext_noop("Your password can’t be a commonly used password.")
gettext_noop("This password is too common.")
gettext_noop("Your password can’t be entirely numeric.")
gettext_noop("This password is entirely numeric.")
ngettext_lazy("Your password must contain at least %(min_length)d character.",
              "Your password must contain at least %(min_length)d characters.", "min_length")
ngettext_lazy("This password is too short. It must contain at least %(min_length)d character.",
              "This password is too short. It must contain at least %(min_length)d characters.", "min_length")
ngettext_lazy("This password is too short. It must contain at least %d character.",
              "This password is too short. It must contain at least %d characters.", "min_length")
# "5 minutes ago": the units that the timesince filter joins together
ngettext_lazy("%(num)d year", "%(num)d years", "num")
ngettext_lazy("%(num)d month", "%(num)d months", "num")
ngettext_lazy("%(num)d week", "%(num)d weeks", "num")
ngettext_lazy("%(num)d day", "%(num)d days", "num")
ngettext_lazy("%(num)d hour", "%(num)d hours", "num")
ngettext_lazy("%(num)d minute", "%(num)d minutes", "num")
gettext_noop(", ")
# short month names (the date filter's "M")
for _m in (gettext_noop("jan"), gettext_noop("feb"), gettext_noop("mar"), gettext_noop("apr"), gettext_noop("may"),
           gettext_noop("jun"), gettext_noop("jul"), gettext_noop("aug"), gettext_noop("sep"), gettext_noop("oct"),
           gettext_noop("nov"), gettext_noop("dec")):
    pass
