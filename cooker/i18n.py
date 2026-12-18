"""Words shown to people that are created in Python / JavaScript (not in a template).

Languages: English (en), French (fr), Kinyarwanda (rw). The API keeps its stable English codes
(``state: "PREHEAT"``, ``message: "started"`` ...) so nothing that already calls it breaks; this module
turns them into the active language for display:

  * ``command_message`` / ``error_text`` / ``reason_text``  ->  the ``*_text`` fields of the JSON API,
  * ``js_strings``  ->  every string the dashboard script needs, sent once as JSON in the page.

Every user-visible string is wrapped in ``gettext`` with a literal, so ``manage.py makemessages``
finds it. Translations live in ``locale/<lang>/LC_MESSAGES/django.po``.
"""
import re

from django.utils import translation
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from django.utils.translation import ngettext_lazy

FOOD_KEYS = ("beans", "maize", "cassava", "rice", "potato")
MODE_KEYS = ("AUTO", "MANUAL", "SEMI")
STATE_KEYS = ("IDLE", "PREHEAT", "BOIL", "SIMMER", "READY")


def food_names():
    return {
        "beans": _("Beans"), "maize": _("Maize"), "cassava": _("Cassava"),
        "rice": _("Rice"), "potato": _("Potato"),
    }


def mode_names():
    return {"AUTO": _("Auto"), "MANUAL": _("Manual"), "SEMI": _("Semi")}


def mode_hints():
    return {
        "AUTO": _("Sets everything for you"),
        "MANUAL": _("You set power and heat"),
        "SEMI": _("A bit of both"),
    }


def state_names():
    return {
        "IDLE": _("Idle"), "PREHEAT": _("Preheat"), "BOIL": _("Boil"),
        "SIMMER": _("Simmer"), "READY": _("Ready"),
    }


def battery_status_names():
    return {
        "FULL": _("Full"), "GOOD": _("Good"), "LOW": _("Low"), "CRITICAL": _("Critical"),
    }


def food_name(key):
    return food_names().get(key, key)


def month_name(month):
    """Month 1-12 in the active language."""
    return [
        _("January"), _("February"), _("March"), _("April"), _("May"), _("June"), _("July"),
        _("August"), _("September"), _("October"), _("November"), _("December"),
    ][month - 1]


def month_year(dt):
    return "%s %d" % (month_name(dt.month), dt.year)


# ---------------------------------------------------------------------------------------------
# messages created by the simulator (English, stable) -> the active language
# ---------------------------------------------------------------------------------------------
def reason_text(reason):
    """Why a cook ended (``SmartCooker.ready_reason`` / ``CookSession.reason``)."""
    table = {
        "cook complete": _("Cook complete"),
        "energy cap reached": _("Energy cap reached"),
        "stopped": _("Stopped"),
        "reset": _("Reset"),
        "shutdown requested": _("Shutdown requested"),
    }
    return table.get(reason, reason or "")


def solar_message(sol):
    """The sunlight advice (``SmartCooker.solar_advice()['message']``) in the active language."""
    level = sol.get("level")
    if level == "NONE":
        return _("No sunlight reading: the solar-cell sensor is not connected or has stopped sending. "
                 "Cooking is not blocked. Connect the sensor, or press a test button to try a sun level.")
    if level == "HIGH":
        return _("Solar intensity is high please cook because the power [radiation] is high to cook.")
    if level == "LOW":
        text = _("Solar intensity is low - do not cook hard food (beans, maize, cassava) "
                 "because power radiation is too low.")
        if not sol.get("hard_food"):
            text += " " + _("%(food)s is a soft food and may still cook, but slowly.") % {
                "food": food_name(sol.get("food", ""))}
        return text
    return _("Solar intensity is moderate - soft food (rice, potato) is fine; hard food "
             "(beans, maize, cassava) will be slow, so wait for stronger sun if you can.")


def _mode(code):
    return mode_names().get(code.upper(), code)


def _patterns():
    return [
        (r"^started$", lambda m: _("Cooking started")),
        (r"^stopped$", lambda m: _("Cooking stopped")),
        (r"^reset$", lambda m: _("Cooker reset")),
        (r"^already cooking$", lambda m: _("Already cooking")),
        (r"^stop the cook before changing the amount$", lambda m: _("Stop the cook before changing the amount")),
        (r"^mode=(\w+)$", lambda m: _("Mode: %(mode)s") % {"mode": _mode(m.group(1))}),
        (r"^food=(\w+)$", lambda m: _("Food: %(food)s") % {"food": food_name(m.group(1))}),
        (r"^amount=([\d.]+) kg$", lambda m: _("Amount: %(kg)s kg") % {"kg": m.group(1)}),
        (r"^power=(\d+)$", lambda m: _("Heater power: %(n)s%%") % {"n": m.group(1)}),
        (r"^pressure=True$", lambda m: _("Pressure cooking on")),
        (r"^pressure=False$", lambda m: _("Pressure cooking off")),
        (r"^target=(\d+)$", lambda m: _("Target temperature: %(n)s°C") % {"n": m.group(1)}),
        (r"^speed=([\d.]+)$", lambda m: _("Simulation speed: %(n)sx") % {"n": m.group(1)}),
        (r"^battery=([\d.]+)V soc=(\d+)%$",
         lambda m: _("Battery %(v)s V: about %(soc)s%% charged") % {"v": m.group(1), "soc": m.group(2)}),
        (r"^battery reading cleared$", lambda m: _("Battery reading cleared")),
        # errors
        (r"^mode must be one of .*$", lambda m: _("Choose Auto, Manual or Semi")),
        (r"^food must be one of .*$", lambda m: _("Choose one of the foods shown")),
        (r"^amount must be a number of kg$", lambda m: _("The amount must be a number of kg")),
        (r"^enter an amount between ([\d.]+) and ([\d.]+) kg$",
         lambda m: _("Enter an amount from %(lo)s to %(hi)s kg") % {"lo": m.group(1), "hi": m.group(2)}),
        (r"^power must be a number 0-100$", lambda m: _("Power must be a number from 0 to 100")),
        (r"^target must be a number$", lambda m: _("The target temperature must be a number")),
        (r"^speed must be a number$", lambda m: _("Speed must be a number")),
        (r"^unknown command: (.*)$", lambda m: _("Unknown command: %(cmd)s") % {"cmd": m.group(1)}),
        (r"^battery voltage must be a number$", lambda m: _("Battery voltage must be a number")),
        (r"^battery voltage must be between ([\d.]+) and ([\d.]+) V$",
         lambda m: _("Battery voltage must be between %(lo)s and %(hi)s V") % {"lo": m.group(1), "hi": m.group(2)}),
        (r"^battery current must be a number$", lambda m: _("Battery current must be a number")),
        (r"^battery current must be between -(\d+) and (\d+) A$",
         lambda m: _("Battery current must be between -%(n)s and %(n)s A") % {"n": m.group(1)}),
        # solar-cell sensor
        (r"^solar=auto$", lambda m: _("Sunlight: automatic (real sensor)")),
        (r"^solar=(\d+) \(test\)$", lambda m: _("Sunlight test value: %(n)s W/m²") % {"n": m.group(1)}),
        (r"^solar=(\d+)$", lambda m: _("Sunlight: %(n)s W/m²") % {"n": m.group(1)}),
        (r"^solar must be a number \(W/m2\) or 'auto'$", lambda m: _("Sunlight must be a number (W/m²) or 'auto'")),
        (r"^solar must be a number \(W/m2\)$", lambda m: _("Sunlight must be a number (W/m²)")),
        (r"^solar must be between 0 and ([\d.]+) W/m2$",
         lambda m: _("Sunlight must be between 0 and %(hi)s W/m²") % {"hi": m.group(1)}),
        (r"^mv must be a number \(millivolts across the shunt\)$",
         lambda m: _("The reading must be a number (millivolts across the shunt)")),
        (r"^mv must be between 0 and ([\d.]+) \(check the solar-cell wiring\)$",
         lambda m: _("The reading must be between 0 and %(hi)s mV (check the solar-cell wiring)") % {"hi": m.group(1)}),
        (r'^send "mv" .*$', lambda m: _("Send \"mv\" (millivolts from the solar cell) or \"solar\" (W/m²)")),
        (r"^solar factor reset to the default \(([\d.]+) W/m2 per mV\)$",
         lambda m: _("Solar factor reset to the default (%(f)s W/m² per mV)") % {"f": m.group(1)}),
        (r"^enter the true sunlight in W/m2 \(a number\), or 'default'$",
         lambda m: _("Enter the true sunlight in W/m² (a number), or 'default'")),
        (r"^reference must be between 0 and ([\d.]+) W/m2$",
         lambda m: _("The reference must be between 0 and %(hi)s W/m²") % {"hi": m.group(1)}),
        (r"^no live solar-cell reading - connect the sensor first, then calibrate in daylight$",
         lambda m: _("No live solar-cell reading - connect the sensor first, then calibrate in daylight")),
        (r"^the cell gives only ([\d.]+) mV - wait for stronger sun \(at least ([\d.]+) mV\) to calibrate$",
         lambda m: _("The cell gives only %(mv)s mV - wait for stronger sun (at least %(min)s mV) to calibrate")
         % {"mv": m.group(1), "min": m.group(2)}),
        (r"^that gives ([\d.]+) W/m2 per mV, outside ([\d.]+)-([\d.]+): check the reference value, "
         r"the shunt resistor and the wiring$",
         lambda m: _("That gives %(f)s W/m² per mV, outside %(lo)s-%(hi)s: check the reference value, "
                     "the shunt resistor and the wiring") % {"f": m.group(1), "lo": m.group(2), "hi": m.group(3)}),
        (r"^calibrated: ([\d.]+) W/m2 per mV \(([\d.]+) mV = (\d+) W/m2\)$",
         lambda m: _("Calibrated: %(f)s W/m² per mV (%(mv)s mV = %(w)s W/m²)")
         % {"f": m.group(1), "mv": m.group(2), "w": m.group(3)}),
        (r"^body must be a JSON object$", lambda m: _("The request body must be a JSON object")),
        (r"^missing 'command'$", lambda m: _("Missing command")),
        (r"^missing device key$", lambda m: _("Missing device key")),
        (r"^wrong cooker or device key$", lambda m: _("Wrong cooker or device key")),
        (r"^login required$", lambda m: _("Please sign in again")),
        (r"^cooker not found$", lambda m: _("Cooker not found")),
        (r"^server busy, retrying$", lambda m: _("Server busy, trying again")),
    ]


def localize(msg):
    """Translate one simulator / API message; unknown messages come back unchanged."""
    msg = "" if msg is None else str(msg)
    for pattern, fn in _patterns():
        m = re.match(pattern, msg)
        if m:
            return fn(m)
    return msg


command_message = localize
error_text = localize


# ---------------------------------------------------------------------------------------------
# strings for the dashboard JavaScript (sent as JSON; %(name)s placeholders are filled in by t())
# ---------------------------------------------------------------------------------------------
def js_strings():
    s = {
        # connection / generic
        "live": _("live"), "offline": _("offline"), "request_failed": _("Request failed"),
        "on": _("on"), "off": _("off"), "cook": _("Cook"), "people": _("5–6 people"),
        "pressure_cooker": _("Pressure cooker"), "open_pot": _("Open pot"),
        "amount_range": _("Enter an amount from 0.05 to 100 kg"),
        # plan line
        "plan_ok": _("%(food)s, %(kg)s kg: about %(kwh)s kWh, %(cost)s %(cur)s%(perkg)s, %(min)s min, add %(water)s L water."),
        "plan_perkg": _(" (%(v)s %(cur)s/kg)"),
        "plan_over": _("%(food)s, %(kg)s kg: needs about %(need)s kWh, more than the %(cap)s kWh cap. The cooker would stop at the cap (about %(pct)s%% cooked, up to %(cost)s %(cur)s). Cook it in %(batches)s batches of up to %(max)s kg instead."),
        # cost
        "cost_live": _("%(cur)s so far this cook"), "cost_last": _("%(cur)s last cook"),
        "cost_block": _("Block %(n)s (%(label)s)"), "cost_left": _("%(kwh)s kWh left at this rate"),
        "vat_incl": _("incl. %(pct)s%% VAT"), "vat_excl": _("excl. VAT"),
        "no_cooks": _("No finished cooks yet."),
        "ready_cost_kg": _("This cook: %(kg)s kg, %(kwh)s kWh = %(cost)s %(cur)s"),
        "ready_cost": _("This cook: %(kwh)s kWh = %(cost)s %(cur)s"),
        "ready_default": _("Cook complete"),
        # charcoal
        "cc_saved_cur": _("%(cur)s charcoal saved so far"),
        "cc_trials_one": _("%(n)s trial done · next report after %(next)s more"),
        "cc_trials_other": _("%(n)s trials done · next report after %(next)s more"),
        "cc_first": _("Finish %(n)s cooks to get the first charcoal-savings report."),
        "cc_title": _("🏆 Report #%(n)s · trials %(from)s–%(to)s"),
        "cc_solar": _("Solar energy used: %(kwh)s kWh (worth %(cost)s %(cur)s at the REG tariff)"),
        "cc_char": _("Charcoal it replaces: %(kg)s kg (%(cost)s %(cur)s)"),
        "cc_saved": _("Charcoal cost saved: %(cost)s %(cur)s"),
        "cc_ready": _("🏆 %(n)s-trial report ready: charcoal saved %(cost)s %(cur)s over the last %(n)s cooks."),
        # battery
        "batt_none": _("No reading yet. Measure the battery voltage and enter it to see how charged the battery is."),
        "batt_enter": _("Enter the battery voltage"),
        "batt_range": _("Enter a voltage from %(lo)s to %(hi)s V"),
        "batt_of": _("of %(cap)s kWh"),
        "batt_reading": _("Measured %(v)s V at %(time)s (about %(soc)s%% at that moment)."),
        "batt_current": _(" Current %(a)s A."),
        "batt_used": _("Cooking since then used %(kwh)s kWh from the battery."),
        "batt_old": _("This reading is old. Solar charging since then is not counted, so measure again."),
        "batt_enough": _("The battery can supply this whole cook (needs %(need)s kWh from the battery, %(usable)s kWh usable). About %(n)s full cooks like this are left."),
        "batt_enough_now": _("The battery can finish this cook (%(need)s kWh still needed, %(usable)s kWh usable)."),
        "batt_part": _("The battery covers about %(pct)s%% of this cook (needs %(need)s kWh, %(usable)s kWh usable). Cook while the sun is strong, or charge the battery first."),
        "batt_part_now": _("The battery covers about %(pct)s%% of what this cook still needs (%(need)s kWh). The panels must supply the rest."),
        "batt_empty": _("No usable charge is left above the %(reserve)s%% reserve. Charge the battery before cooking."),
        "batt_critical": _("Below the %(reserve)s%% reserve: stop heavy loads and charge the battery to protect it."),
        "batt_low": _("Low charge: keep the battery for short cooks or wait for the sun."),
        "batt_reserve": _("%(reserve)s%% reserve"),
        "batt_usable": _("Usable above the %(reserve)s%% reserve"),
        "batt_need": _("Needed for this cook"),
        "batt_need_now": _("Still needed to finish this cook"),
        "cap_hint": _("%(pct)s%% of the energy cap"),
        # solar-cell sensor
        "solar_levels": {"HIGH": _("HIGH"), "MEDIUM": _("MEDIUM"), "LOW": _("LOW"), "NONE": _("NO SENSOR")},
        "solar_src": {"SENSOR": _("solar cell (live)"), "MANUAL": _("test value"),
                      "SIM": _("simulated sun"), "NONE": _("no sensor")},
        "cell_cal": _("calibrated for this cell"), "cell_default": _("default factor"),
        "cal_type": _("Type the true sunlight in W/m² first"),
        "copied": _("Copied"), "too_slow": _("The server took too long, please try again"),
        "cook_done": _("Cooking is done"), "none_yet": _("none"),
    }
    s["foods"] = food_names()
    s["modes"] = mode_names()
    s["mode_hints"] = mode_hints()
    s["states"] = state_names()
    s["batt_status"] = battery_status_names()
    return {"lang": translation.get_language() or "en", "s": s}


# ---------------------------------------------------------------------------------------------
# Strings that Django itself shows (sign-in / sign-up forms, password rules) but for which Django
# has no Kinyarwanda catalogue. Listing them here lets `makemessages` keep their translations in
# our locale files; English and French keep using Django's own translations.
# ---------------------------------------------------------------------------------------------
gettext_noop("REG residential tariff (Oct 2025)")      # default of REG_TARIFF_LABEL (settings.py)
gettext_noop("Username")
gettext_noop("Password")
gettext_noop("Password confirmation")
gettext_noop("Enter the same password as before, for verification.")
gettext_noop("The two password fields didn’t match.")
gettext_noop("A user with that username already exists.")
gettext_noop("Required. 150 characters or fewer. Letters, digits and @/./+/-/_ only.")
gettext_noop("Please enter a correct %(username)s and password. Note that both fields may be case-sensitive.")
gettext_noop("This account is inactive.")
gettext_noop("This field is required.")
gettext_noop("Your password can’t be too similar to your other personal information.")
gettext_noop("Your password can’t be a commonly used password.")
gettext_noop("Your password can’t be entirely numeric.")
gettext_noop("This password is too common.")
gettext_noop("This password is entirely numeric.")
gettext_noop("The password is too similar to the %(verbose_name)s.")
ngettext_lazy("Your password must contain at least %(min_length)d character.",
              "Your password must contain at least %(min_length)d characters.", 1)
ngettext_lazy("This password is too short. It must contain at least %d character.",
              "This password is too short. It must contain at least %d characters.", 1)
gettext_noop("Enter a valid username. This value may contain only letters, numbers, and @/./+/-/_ characters.")
# "5 minutes ago" style times (Django's timesince filter)
ngettext_lazy("%(num)d year", "%(num)d years", 1)
ngettext_lazy("%(num)d month", "%(num)d months", 1)
ngettext_lazy("%(num)d week", "%(num)d weeks", 1)
ngettext_lazy("%(num)d day", "%(num)d days", 1)
ngettext_lazy("%(num)d hour", "%(num)d hours", 1)
ngettext_lazy("%(num)d minute", "%(num)d minutes", 1)
