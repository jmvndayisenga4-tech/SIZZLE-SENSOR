import functools
import io
import json
import socket
import time

from django.conf import settings
from django.db import OperationalError
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from . import charcoal, i18n, tariff
from .models import Cooker
from .services import new_state, open_cooker, open_cooker_by_key, open_cooker_readonly

try:
    import qrcode

    HAS_QR = True
except Exception:  # optional dependency
    qrcode = None
    HAS_QR = False


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
_lan = {"ip": None, "at": 0.0}


def get_lan_ip():
    """This computer's address on the Wi-Fi (for the QR code). Looked up at most once a minute."""
    if _lan["ip"] and time.time() - _lan["at"] < 60:
        return _lan["ip"]
    _lan["ip"], _lan["at"] = _find_lan_ip(), time.time()
    return _lan["ip"]


def _find_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "127.0.0.1"


def _links(request, cooker):
    """URLs for the QR code / 'open on phone' box (they open THIS cooker; the phone must log in)."""
    host = request.get_host()
    hostname, _sep, port = host.partition(":")
    scheme = "https" if request.is_secure() else "http"
    public_host = host
    if hostname in ("localhost", "127.0.0.1", "[::1]"):
        public_host = get_lan_ip() + (":" + port if port else "")
    path = reverse("cooker_page", args=[cooker.pk])
    return {
        "local": "%s://%s%s" % (scheme, host, path),
        "lan": "%s://%s%s" % (scheme, public_host, path),
        "qr": "/qr.png",
        "health": "/healthz",
    }


def _device_info(request, cooker):
    """Where the Arduino posts its readings, and the secret key it must send."""
    host = request.get_host()
    hostname, _sep, port = host.partition(":")
    if hostname in ("localhost", "127.0.0.1", "[::1]"):
        host = get_lan_ip() + (":" + port if port else "")
    scheme = "https" if request.is_secure() else "http"
    return {"url": "%s://%s%s" % (scheme, host, reverse("api_sensor", args=[cooker.pk])),
            "key": cooker.device_key}


def _payload(request, handle, **extra):
    handle.settle()                                   # book a cook that just ended before pricing
    data = handle.sim.snapshot()
    data["cost"] = tariff.live_summary(handle.obj, handle.sim)
    data["charcoal"] = charcoal.summary(handle.obj.owner_id, int(getattr(handle.sim, "booked", 0)))
    data["device"] = _device_info(request, handle.obj)
    data["links"] = _links(request, handle.obj)
    data["cooker"] = {"id": handle.obj.pk, "name": handle.obj.name}
    data["ok"] = True
    data.update(extra)
    # stable English codes stay as they are; these are the same things in the active language
    data["state_text"] = i18n.state_names().get(data["state"], data["state"])
    data["food_text"] = i18n.food_name(data["food"])
    data["ready_reason_text"] = i18n.reason_text(data.get("ready_reason"))
    data["solar"]["message_text"] = i18n.solar_message(data["solar"])
    if extra.get("message") is not None:
        data["message_text"] = i18n.command_message(extra["message"])
    return data


def _err(error, status, **kw):
    """JSON error: ``error`` is the stable English text, ``error_text`` the same in the active language."""
    return JsonResponse({"ok": False, "error": error, "error_text": i18n.error_text(error), **kw}, status=status)


def api_login_required(view):
    """Like login_required, but answers JSON 401 instead of redirecting to an HTML page."""

    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return _err("login required", 401)
        return view(request, *args, **kwargs)

    return wrapper


def _busy():
    resp = _err("server busy, retrying", 503)
    resp["Retry-After"] = "1"
    return resp


def _not_found():
    return _err("cooker not found", 404)


# --------------------------------------------------------------------------
# accounts
# --------------------------------------------------------------------------
def signup(request):
    if not settings.ALLOW_SIGNUP:
        raise Http404(_("Sign-up is closed"))
    if request.user.is_authenticated:
        return redirect("home")
    form = UserCreationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save(commit=False)
        user.is_active = not settings.REQUIRE_APPROVAL      # waits for an admin when approval is required
        user.save()
        Cooker.objects.create(owner=user, name="Kitchen cooker", state_data=new_state())
        if settings.REQUIRE_APPROVAL:
            return redirect("signup_pending")
        login(request, user)
        return redirect("home")
    return render(request, "cooker/signup.html", {"form": form})


def signup_pending(request):
    return render(request, "cooker/pending.html")


# --------------------------------------------------------------------------
# pages
# --------------------------------------------------------------------------
@login_required
@require_GET
def home(request):
    rows = []
    for c in Cooker.objects.filter(owner=request.user):
        with open_cooker_readonly(request.user, c.pk) as h:      # advances each cooker (saved only when due)
            snap = h.sim.snapshot()
        rows.append({
            "cooker": c, "state": snap["state"], "temp": snap["temperature"],
            "icon": snap["food_icon"], "food": i18n.food_name(snap["food"]), "pct": snap["energy_pct"],
            "ready": snap["ready"], "state_text": i18n.state_names().get(snap["state"], snap["state"]),
            "battery": snap["battery"],
        })
    limit = settings.MAX_COOKERS_PER_USER
    pending = _pending_users() if request.user.is_staff else []
    return render(request, "cooker/cooker_list.html", {
        "rows": rows, "limit": limit, "can_add": len(rows) < limit, "pending": pending,
        "month": tariff.owner_month(request.user),
    })


def _pending_users():
    """Sign-ups waiting for an admin (never staff / superusers)."""
    User = get_user_model()
    return list(User.objects.filter(is_active=False, is_staff=False, is_superuser=False).order_by("-date_joined"))


@login_required
@require_POST
def user_approve(request, pk):
    if not request.user.is_staff:
        raise Http404
    u = get_object_or_404(get_user_model(), pk=pk, is_active=False, is_staff=False, is_superuser=False)
    u.is_active = True
    u.save(update_fields=["is_active"])
    messages.success(request, _("%(name)s was approved and can now sign in.") % {"name": u.get_username()})
    return redirect("home")


@login_required
@require_POST
def user_reject(request, pk):
    if not request.user.is_staff:
        raise Http404
    u = get_object_or_404(get_user_model(), pk=pk, is_active=False, is_staff=False, is_superuser=False)
    name = u.get_username()
    u.delete()          # also removes that user's cookers
    messages.success(request, _("%(name)s was rejected and removed.") % {"name": name})
    return redirect("home")


@login_required
@require_GET
@ensure_csrf_cookie
def cooker_page(request, pk):
    cooker = get_object_or_404(Cooker, pk=pk, owner=request.user)
    from .simulator import ENERGY_CAP_KWH
    return render(request, "cooker/dashboard.html", {
        "cooker": cooker, "energy_cap": ENERGY_CAP_KWH, "js_i18n": i18n.js_strings(),
    })


@login_required
@require_POST
def cooker_create(request):
    if Cooker.objects.filter(owner=request.user).count() >= settings.MAX_COOKERS_PER_USER:
        messages.error(request, _("You can have up to %(n)d cookers.") % {"n": settings.MAX_COOKERS_PER_USER})
        return redirect("home")
    name = (request.POST.get("name") or "").strip()[:60] or "My cooker"
    c = Cooker.objects.create(owner=request.user, name=name, state_data=new_state())
    return redirect("cooker_page", pk=c.pk)


@login_required
@require_POST
def cooker_rename(request, pk):
    c = get_object_or_404(Cooker, pk=pk, owner=request.user)
    name = (request.POST.get("name") or "").strip()[:60]
    if name:
        c.name = name
        c.save(update_fields=["name", "updated_at"])
    return redirect("home")


@login_required
@require_POST
def cooker_delete(request, pk):
    get_object_or_404(Cooker, pk=pk, owner=request.user).delete()
    return redirect("home")


@require_GET
@never_cache
def healthz(request):
    return JsonResponse({"ok": True, "uptime": round(time.time(), 1)})


# --------------------------------------------------------------------------
# API (one cooker per URL; only its owner may use it)
# --------------------------------------------------------------------------
@require_GET
@never_cache
@api_login_required
def api_state(request, pk):
    try:
        with open_cooker_readonly(request.user, pk) as h:
            return JsonResponse(_payload(request, h))
    except Cooker.DoesNotExist:
        return _not_found()
    except OperationalError:
        return _busy()


@require_POST
@never_cache
@api_login_required
def api_command(request, pk):
    """Body: {"command": "start|stop|reset|mode|food|power|pressure|target|speed", "value": ...}"""
    try:
        data = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict):
        return _err("body must be a JSON object", 400)

    command = data.get("command")
    if not isinstance(command, str) or not command.strip():
        return _err("missing 'command'", 400)

    try:
        with open_cooker(request.user, pk) as h:
            error = None
            try:
                ok, msg = h.sim.run_command(command.strip().lower(), data.get("value"))
                h.dirty = True
            except ValueError as exc:
                error, status = str(exc), 400
            except Exception as exc:  # never crash on a bad command
                error, status = "internal error: %s" % exc, 500
            if error is not None:
                return _err(error, status)
            return JsonResponse(_payload(request, h, ok=bool(ok), message=msg), status=200 if ok else 409)
    except Cooker.DoesNotExist:
        return _not_found()
    except OperationalError:
        return _busy()


@csrf_exempt
@require_POST
@never_cache
def api_sensor(request, pk):
    """The solar-cell sensor (Arduino / ESP32) posts {"mv": millivolts} here with header X-Device-Key.

    ``{"solar": W/m2}`` (already converted by the device) is accepted too, for older sketches.
    """
    try:
        data = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict):
        return _err("body must be a JSON object", 400)
    key = request.headers.get("X-Device-Key") or data.get("key") or ""
    if not isinstance(key, str) or not key:
        return _err("missing device key", 401)
    try:
        with open_cooker_by_key(pk, key) as h:
            try:
                h.sim.feed_sensor(data.get("solar"), mv=data.get("mv"))
            except ValueError as exc:
                return _err(str(exc), 400)
            h.dirty = True
            adv = h.sim.solar_advice()
            return JsonResponse({"ok": True, "level": adv["level"], "state": h.sim.state, "solar": adv["w"],
                                 "mv": adv["mv"], "factor": adv["factor"]})
    except Cooker.DoesNotExist:
        return _err("wrong cooker or device key", 401)
    except OperationalError:
        return _busy()


@require_POST
@never_cache
@api_login_required
def api_reset(request, pk):
    try:
        with open_cooker(request.user, pk) as h:
            h.sim.reset_to_idle()
            h.dirty = True
            return JsonResponse(_payload(request, h, message="reset"))
    except Cooker.DoesNotExist:
        return _not_found()
    except OperationalError:
        return _busy()


# --------------------------------------------------------------------------
# QR + PWA bits
# --------------------------------------------------------------------------
@require_GET
def qr_png(request):
    url = (request.GET.get("url") or request.build_absolute_uri("/"))[:500]
    if not HAS_QR:
        return JsonResponse(
            {"ok": False, "error": "qrcode not installed", "hint": "pip install qrcode[pil]", "url": url},
            status=503,
        )
    try:
        img = qrcode.make(url)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
    except Exception as exc:
        return JsonResponse({"ok": False, "error": "qr failed: %s" % exc}, status=500)
    return HttpResponse(buf.getvalue(), content_type="image/png")


@require_GET
def manifest(request):
    data = {
        "name": "Sizzle Sense",
        "short_name": "Sizzle",
        "description": "Smart cooker simulator dashboard",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0f0f1a",
        "theme_color": "#e94560",
        "orientation": "portrait-primary",
        "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}],
    }
    return HttpResponse(json.dumps(data), content_type="application/manifest+json")


@require_GET
def icon_svg(request):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">'
        '<rect width="192" height="192" rx="40" fill="#0f0f1a"/>'
        '<circle cx="96" cy="96" r="58" fill="none" stroke="#e94560" stroke-width="10"/>'
        '<path d="M96 52c14 18 22 28 22 40a22 22 0 1 1-44 0c0-12 8-22 22-40z" fill="#e94560"/>'
        "</svg>"
    )
    return HttpResponse(svg, content_type="image/svg+xml")


@require_GET
def service_worker(request):
    js = (
        "self.addEventListener('install',e=>{self.skipWaiting();});\n"
        "self.addEventListener('activate',e=>{e.waitUntil(self.clients.claim());});\n"
        "self.addEventListener('fetch',e=>{\n"
        "  const u=new URL(e.request.url);\n"
        "  if(u.pathname.indexOf('/api/')!==-1){return;}\n"
        "  e.respondWith(fetch(e.request).catch(()=>caches.match(e.request)));\n"
        "});\n"
    )
    resp = HttpResponse(js, content_type="application/javascript")
    resp["Service-Worker-Allowed"] = "/"
    return resp
