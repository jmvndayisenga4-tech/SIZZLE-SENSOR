"""Electricity cost at the REG (Rwanda Energy Group) residential tariff.

The tariff is a set of monthly blocks (default, RURA notice effective 1 Oct 2025, VAT exclusive):

    first 20 kWh        89 RWF/kWh
    next 30 kWh (to 50) 310 RWF/kWh
    above 50 kWh        369 RWF/kWh

Blocks restart each calendar month (Africa/Kigali) for every account, and are shared by all of
an account's cookers. A cook is priced for the kWh slice it adds on top of what the account had
already used that month, so a cook that crosses a block boundary is split across both rates.

Money is returned as plain floats rounded to 2 decimals (RWF); the database keeps Decimals.
"""
import os
import time
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from . import i18n
from .models import CookSession


# --- a short cache for what the dashboard SHOWS (never for billing) -------------------------------
# The page refreshes about twice a second and every figure below comes from the database. With a
# database far away each query costs a network round trip, so they are kept for a few seconds. The key
# contains the cooker's own cook counter (``sim.booked``, read with the cooker anyway) and a per-account
# stamp that ``record_cook`` renews, so a finished cook shows up at once; only another cooker of the same
# account, finishing on a different server, can show a total that is a few seconds old.
CACHE_SECONDS = float(os.environ.get("COST_CACHE_SECONDS", "10"))
_MISS = object()


def cached(key, compute):
    if CACHE_SECONDS <= 0:
        return compute()
    value = cache.get(key, _MISS)
    if value is _MISS:
        value = compute()
        cache.set(key, value, CACHE_SECONDS)
    return value


def owner_stamp(owner_id):
    return cache.get("ss:stamp:%s" % owner_id, 0)


def touch_owner(owner_id):
    """Forget the cached figures of this account (called when a cook is booked)."""
    cache.set("ss:stamp:%s" % owner_id, time.time(), None)


def blocks():
    return list(settings.REG_TARIFF_BLOCKS)       # [(upper_kwh or None, rate), ...]


def _vat_factor():
    return 1.0 + float(settings.REG_VAT_PERCENT) / 100.0


def price(used_kwh, kwh):
    """Cost of ``kwh`` consumed after ``used_kwh`` were already used this month.

    Returns ``(cost, parts)``; ``parts`` is one dict per block touched. VAT (if any) is included.
    """
    pos, left = max(0.0, float(used_kwh)), max(0.0, float(kwh))
    total, parts = 0.0, []
    for i, (upto, rate) in enumerate(blocks()):
        if left <= 1e-12:
            break
        top = float("inf") if upto is None else float(upto)
        if pos >= top:
            continue
        take = min(left, top - pos)
        cost = take * rate * _vat_factor()
        parts.append({"block": i + 1, "kwh": round(take, 4), "rate": rate, "cost": round(cost, 2)})
        total += cost
        pos += take
        left -= take
    return round(total, 2), parts


def block_at(used_kwh):
    """The block the next kWh falls into: ``(index, rate, kwh_left_in_block or None)``."""
    used = max(0.0, float(used_kwh))
    bl = blocks()
    for i, (upto, rate) in enumerate(bl):
        if upto is None or used < upto - 1e-12:
            return i + 1, rate, (None if upto is None else round(upto - used, 3))
    return len(bl), bl[-1][1], None


def block_label(index):
    """'0-20 kWh', '20-50 kWh', 'above 50 kWh' for block ``index`` (1-based)."""
    bl, lo = blocks(), 0.0
    for i, (upto, _rate) in enumerate(bl):
        if i + 1 == index:
            if upto is None:
                return "above %g kWh" % lo
            return "%g-%g kWh" % (lo, upto)
        lo = upto if upto is not None else lo
    return ""


def _tz():
    try:
        return ZoneInfo(settings.BILLING_TIME_ZONE)
    except Exception:  # tzdata missing: fall back to UTC rather than crash billing
        return dt_timezone.utc


def month_window(when=None):
    """(start, next_start) of the billing month containing ``when`` (default: now), as aware datetimes."""
    tz = _tz()
    when = (when or timezone.now()).astimezone(tz)
    start = when.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    nxt = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start, nxt


def month_used(owner_id, when=None):
    """kWh the account has already used (in finished cooks) in the billing month of ``when``."""
    start, nxt = month_window(when)
    total = CookSession.objects.filter(owner_id=owner_id, ended_at__gte=start, ended_at__lt=nxt) \
        .aggregate(t=Sum("kwh"))["t"]
    return float(total or 0.0)


def month_used_cached(owner_id, token=""):
    """``month_used`` for the dashboard (kept for a few seconds). Billing always uses ``month_used``."""
    start, _ = month_window()
    return cached("ss:month:%s:%s:%s:%s" % (owner_id, start.strftime("%Y%m"), owner_stamp(owner_id), token),
                  lambda: month_used(owner_id))


def recent_sessions(cooker, token=0):
    """The cooker's 5 latest finished cooks as plain dicts (kept for a few seconds)."""
    def load():
        out = []
        for s in cooker.sessions.all()[:5]:
            d = _session_dict(s)
            d["_kwh"], d["_cost"], d["_breakdown"] = s.kwh, float(s.cost), s.breakdown
            out.append(d)
        return out
    return cached("ss:recent:%s:%s:%s" % (cooker.pk, owner_stamp(cooker.owner_id), token), load)


def record_cook(cooker, d):
    """Price one finished cook ``d`` (see SmartCooker._end_cook) and store it as a CookSession."""
    ended = datetime.fromtimestamp(d.get("ended_at") or timezone.now().timestamp(), tz=dt_timezone.utc)
    started = d.get("started_at")
    cost, parts = price(month_used(cooker.owner_id, ended), d["kwh"])
    kwh = float(d["kwh"])
    owner_id = cooker.owner_id
    transaction.on_commit(lambda: touch_owner(owner_id))     # after the commit, so no one re-caches old data
    return CookSession.objects.create(
        owner_id=cooker.owner_id, cooker=cooker, cooker_name=cooker.name, food=d.get("food", ""),
        mode=d.get("mode", ""), quantity_kg=float(d.get("kg") or 0), ended_at=ended, seconds=float(d.get("seconds") or 0), kwh=kwh,
        started_at=datetime.fromtimestamp(started, tz=dt_timezone.utc) if started else None,
        cost=Decimal(str(cost)), avg_rate=Decimal(str(round(cost / kwh, 2) if kwh else 0)),
        breakdown=parts, reason=d.get("reason", ""),
    )


def _session_dict(s):
    return {
        "food": s.food, "kwh": round(s.kwh, 4), "cost": float(s.cost), "reason": s.reason,
        "kg": round(s.quantity_kg, 2),
        "cost_per_kg": round(float(s.cost) / s.quantity_kg, 2) if s.quantity_kg > 0 else None,
        "ended_at": s.ended_at.timestamp(), "cooker": s.cooker_name,
    }


def _info():
    return {
        "currency": settings.CURRENCY, "tariff_label": settings.REG_TARIFF_LABEL,
        "vat_percent": float(settings.REG_VAT_PERCENT),
        "blocks": [{"upto": u, "rate": r} for u, r in blocks()],
    }


def live_summary(cooker, sim):
    """Everything the dashboard shows about cost for one cooker (cheap: two small queries)."""
    token = int(getattr(sim, "booked", 0))
    used = month_used_cached(cooker.owner_id, "%s:%s" % (cooker.pk, token))
    recent = recent_sessions(cooker, token)
    live = bool(sim.cook_open)
    if live:
        kwh = float(sim.energy)
        this_cost, parts = price(used, kwh)
    else:
        last = recent[0] if (recent and sim.energy > 1e-6) else None
        kwh = last["_kwh"] if last else 0.0
        this_cost = last["_cost"] if last else 0.0
        parts = last["_breakdown"] if last else []
    # plan for the chosen amount: what a full cook of it will use and cost, before pressing start
    from .simulator import ENERGY_CAP_KWH
    need_kwh = float(sim.energy_budget)                # what the batch needs
    plan_kwh = min(need_kwh, ENERGY_CAP_KWH)           # what the cooker can actually use (cap stops it)
    plan_cost, _ = price(used, plan_kwh)
    kg = float(sim.quantity_kg)
    total_kwh = used + (float(sim.energy) if live else 0.0)
    month_cost, _ = price(0.0, total_kwh)
    idx, rate, left = block_at(total_kwh)
    out = _info()
    out.update({
        "live": live, "quantity_kg": kg,
        "plan_kwh": round(plan_kwh, 4), "plan_need_kwh": round(need_kwh, 4), "plan_cost": plan_cost,
        "plan_cost_per_kg": round(plan_cost / kg, 2) if kg > 0 else None,
        "this_cook": this_cost, "this_kwh": round(kwh, 4), "breakdown": parts,
        "avg_rate": round(this_cost / kwh, 2) if kwh > 1e-9 else rate * _vat_factor(),
        "rate": round(rate * _vat_factor(), 2), "block": idx, "block_label": block_label(idx),
        "block_left": left,
        "month_kwh": round(total_kwh, 4), "month_cost": month_cost,
        "month_name": month_window()[0].strftime("%B %Y"), "month_name_text": i18n.month_label(month_window()[0]),
        "block_label_text": i18n.block_label_text(block_label(idx)),
        "recent": [{k: v for k, v in s.items() if not k.startswith("_")} for s in recent],
    })
    return out


def owner_month(owner):
    """Month-to-date kWh and cost for one account (all its cookers)."""
    used = month_used_cached(owner.pk)
    cost, _ = price(0.0, used)
    idx, rate, left = block_at(used)
    out = _info()
    out.update({"month_kwh": round(used, 3), "month_cost": cost, "rate": round(rate * _vat_factor(), 2),
                "block": idx, "block_label": block_label(idx), "block_left": left,
                "month_name": month_window()[0].strftime("%B %Y"), "month_name_text": i18n.month_label(month_window()[0]),
                "block_label_text": i18n.block_label_text(block_label(idx)),
                "tariff_label_text": i18n.tariff_label_text(settings.REG_TARIFF_LABEL)})
    return out


def all_month():
    """Totals for the admin dashboard: every account's kWh and billed cost this month."""
    start, nxt = month_window()
    agg = CookSession.objects.filter(ended_at__gte=start, ended_at__lt=nxt).aggregate(k=Sum("kwh"), c=Sum("cost"))
    n = CookSession.objects.filter(ended_at__gte=start, ended_at__lt=nxt).count()
    return {"kwh": round(float(agg["k"] or 0), 3), "cost": round(float(agg["c"] or 0), 2), "cooks": n}
