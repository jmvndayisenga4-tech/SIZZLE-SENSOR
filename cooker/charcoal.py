"""Charcoal saved compared with the solar energy used, reported every ``TRIALS_PER_REPORT`` cooks.

A *trial* is one finished cook (it ran to the end, or to the 0.50 kWh cap); cooks that were stopped
or reset part-way are not counted. Trials are counted per account, like the REG tariff blocks.

For the same heat in the pot, a charcoal stove would need::

    charcoal_kg = kWh / (CHARCOAL_KWH_PER_KG x CHARCOAL_STOVE_EFF)

Saved = what that charcoal would cost - what the solar energy is worth at the REG tariff (the cost
already stored on each CookSession). Sunlight itself is free, so this is a cautious figure.
"""
from django.conf import settings
from django.db.models import Count, Sum

from .models import CookSession

COUNTED_REASONS = ("cook complete", "energy cap reached")


def charcoal_for(kwh):
    """(kg, cost) of charcoal that gives the same heat in the pot as ``kwh`` of solar electricity."""
    kg = float(kwh) / (settings.CHARCOAL_KWH_PER_KG * settings.CHARCOAL_STOVE_EFF)
    return kg, kg * settings.CHARCOAL_PRICE_PER_KG


def _block(trials, kwh, solar_cost):
    kg, cost = charcoal_for(kwh)
    return {"trials": trials, "kwh": round(kwh, 3), "solar_cost": round(solar_cost, 2),
            "charcoal_kg": round(kg, 2), "charcoal_cost": round(cost, 2),
            "saved": round(cost - solar_cost, 2)}


def summary(owner_id, token=0):
    """Charcoal report for an account. Kept a few seconds like the cost figures (see tariff.cached)."""
    from . import tariff
    return tariff.cached("ss:charcoal:%s:%s:%s" % (owner_id, tariff.owner_stamp(owner_id), token),
                         lambda: _summary(owner_id))


def _summary(owner_id):
    per = max(1, int(settings.TRIALS_PER_REPORT))
    qs = CookSession.objects.filter(owner_id=owner_id, reason__in=COUNTED_REASONS)
    agg = qs.aggregate(n=Count("pk"), kwh=Sum("kwh"), cost=Sum("cost"))
    n = agg["n"] or 0
    total = _block(n, float(agg["kwh"] or 0), float(agg["cost"] or 0))

    reports = n // per
    last = None
    if reports:
        rows = list(qs.order_by("ended_at", "pk")[(reports - 1) * per: reports * per])
        last = _block(len(rows), sum(r.kwh for r in rows), sum(float(r.cost) for r in rows))
        last.update({"number": reports, "from": (reports - 1) * per + 1, "to": reports * per})
    return {
        "currency": settings.CURRENCY, "trials": n, "per_report": per,
        "progress": n % per, "to_next": per - n % per, "reports": reports,
        "price_per_kg": settings.CHARCOAL_PRICE_PER_KG, "kwh_per_kg": settings.CHARCOAL_KWH_PER_KG,
        "stove_eff": settings.CHARCOAL_STOVE_EFF,
        "total": total, "last_report": last,
    }
