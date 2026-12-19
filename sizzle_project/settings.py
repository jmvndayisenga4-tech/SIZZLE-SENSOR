"""Django settings for Sizzle Sense.

Configured through environment variables so the same code runs locally and in
production (Render / Railway / Fly / a VPS):

    DJANGO_SECRET_KEY         secret key (REQUIRED when DJANGO_DEBUG=0)
    DJANGO_DEBUG              "1" (default) or "0"
    DJANGO_ALLOWED_HOSTS      comma separated, default "*"
    DJANGO_CSRF_TRUSTED       comma separated origins, e.g. https://sizzle.onrender.com
    DATABASE_URL              optional postgres://user:pass@host:5432/dbname (default: SQLite file)
    DJANGO_DB_PATH            optional path of the SQLite file (default: ./db.sqlite3)
    DJANGO_REQUIRE_APPROVAL   "1" (default) = new sign-ups stay inactive until an admin approves them
    DJANGO_ALLOW_SIGNUP       "1" (default) lets anyone register; "0" = admin-created accounts only
    MAX_COOKERS_PER_USER      how many cookers one account may own (default 5)
    REG_TARIFF_BLOCKS         monthly kWh blocks "upper_kwh:RWF_per_kWh,...", "*" = no limit
                              (default "20:89,50:310,*:369" = REG residential, RURA notice 1 Oct 2025)
    REG_VAT_PERCENT           VAT added on top of the tariff (default 0 = tariff shown VAT-exclusive)
    REG_TARIFF_LABEL          text shown next to the cost on the dashboard
    BILLING_TIME_ZONE         month boundaries for the tariff blocks (default Africa/Kigali)
    DEFAULT_LANGUAGE          en (default), fr or rw: used when a visitor has not chosen a language and the
                              browser's language is none of these
    BATTERY_CAPACITY_AH, BATTERY_NOMINAL_V, BATTERY_RESERVE_PCT, INVERTER_EFFICIENCY, BATTERY_INTERNAL_OHM
                              the battery that the state-of-charge checker assumes (see cooker/battery.py;
                              defaults: 80 Ah, 12.8 V, 20 %, 0.90, 0.03 ohm)

On your own computer these settings are also read from a ``.env`` file (or ``env.local.txt``) next to
manage.py, so ``python manage.py runserver`` uses your online (Neon) database without any extra steps.
Real environment variables (Vercel / Render dashboard, ``$env:...``) always win over the file.
"""
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _clean_database_url(value):
    """Accept what Neon's Connect box gives: ``postgresql://...`` or ``psql 'postgresql://...'``, quoted or not."""
    value = (value or "").strip()
    if value.lower().startswith("psql"):
        value = value[4:].strip()
    return value.strip().strip("'\"").strip()


def _load_env_files(base=BASE_DIR):
    """Read KEY=VALUE lines from ``.env`` then ``env.local.txt`` into os.environ.

    * Variables that are already set in the real environment are never overwritten.
    * An explicit ``DJANGO_DB_PATH`` (a local SQLite file, used by the test scripts) means "use that
      file", so ``DATABASE_URL`` from the files is ignored then: tests can never touch the online database.
    * ``DJANGO_SKIP_DOTENV=1`` turns the file loading off completely.
    Returns the names of the variables that were loaded.
    """
    if os.environ.get("DJANGO_SKIP_DOTENV") == "1":
        return []
    loaded = []
    for name in (".env", "env.local.txt"):
        try:
            text = (Path(base) / name).read_text(encoding="utf-8-sig")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.lower().startswith("export "):
                line = line[7:].strip()
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if not key or key in os.environ:
                continue
            if key == "DATABASE_URL":
                if os.environ.get("DJANGO_DB_PATH"):
                    continue
                value = _clean_database_url(value)
            os.environ[key] = value
            loaded.append(key)
    return loaded


ENV_FILE_KEYS = _load_env_files()
# On your own computer: ``manage.py runserver`` or ``serve_local.py`` (plain http, same Wi-Fi as your phone).
DEV_SERVER = "runserver" in sys.argv or os.environ.get("DJANGO_DEV_SERVER") == "1"


def _env_list(name, default=""):
    return [x.strip() for x in os.environ.get(name, default).split(",") if x.strip()]


DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "dev-only-insecure-key-change-me"
    else:
        raise RuntimeError("Set DJANGO_SECRET_KEY when DJANGO_DEBUG=0")

ALLOWED_HOSTS = _env_list("DJANGO_ALLOWED_HOSTS", "*")
CSRF_TRUSTED_ORIGINS = _env_list("DJANGO_CSRF_TRUSTED")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "cooker",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",          # language: cookie, then the browser, then DEFAULT_LANGUAGE
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

ROOT_URLCONF = "sizzle_project.urls"
WSGI_APPLICATION = "sizzle_project.wsgi.application"
ASGI_APPLICATION = "sizzle_project.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": [
            "django.template.context_processors.request",
            "django.template.context_processors.i18n",
            "django.contrib.auth.context_processors.auth",
            "django.contrib.messages.context_processors.messages",
        ]},
    }
]

def _database():
    url = _clean_database_url(os.environ.get("DATABASE_URL", ""))
    if os.environ.get("DJANGO_LOCAL_DB") == "1":
        url = ""        # test on this computer with the local SQLite file, even though DATABASE_URL is set
    if url.startswith(("postgres://", "postgresql://")):
        from urllib.parse import parse_qsl, unquote, urlparse

        u = urlparse(url)
        host = u.hostname or ""
        query = dict(parse_qsl(u.query))
        # keep the libpq options that cloud databases (Neon, Supabase...) put in the URL
        options = {k: query[k] for k in ("sslmode", "channel_binding", "connect_timeout") if k in query}
        options.setdefault("sslmode", "disable" if host in ("", "localhost", "127.0.0.1") else "require")
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": u.path.lstrip("/"),
            "USER": unquote(u.username or ""),
            "PASSWORD": unquote(u.password or ""),
            "HOST": host,
            "PORT": u.port or "",
            "CONN_MAX_AGE": 60,
            "OPTIONS": options,
            # pgbouncer "-pooler" hosts (Neon) do not support server-side cursors
            "DISABLE_SERVER_SIDE_CURSORS": "-pooler" in host,
        }
    if url:
        # Never fall back to a local SQLite file by mistake: that would hide every online account.
        raise RuntimeError("DATABASE_URL must start with postgresql:// (copy it from Neon: Dashboard -> Connect). "
                           "It starts with %r instead." % url.split(":")[0][:20])
    import django

    options = {"timeout": 20}          # seconds a writer waits for the database file
    if django.VERSION >= (5, 1):
        # Take the write lock when a transaction STARTS (so it waits its turn instead of
        # failing with "database is locked"), and let readers continue during writes.
        options["transaction_mode"] = "IMMEDIATE"
        options["init_command"] = "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;"
    return {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("DJANGO_DB_PATH", str(BASE_DIR / "db.sqlite3")),
        "OPTIONS": options,
    }


DATABASES = {"default": _database()}

if os.environ.get("RUN_MAIN") != "true":      # once, not again in the auto-reloader's second process
    _db = DATABASES["default"]
    print("Sizzle Sense database: %s%s" % (
        ("PostgreSQL at %s (online)" % _db["HOST"]) if "postgresql" in _db["ENGINE"]
        else ("SQLite file %s (local only: accounts made online are NOT here)" % _db["NAME"]),
        ("  [settings read from .env]" if ENV_FILE_KEYS else "")), file=sys.stderr)   # stderr: tools like Vercel read stdout as JSON

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Keep sessions and the dashboard's short-lived figures in memory: no database query per request for them.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "sizzle"}}
SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "login"
ALLOW_SIGNUP = os.environ.get("DJANGO_ALLOW_SIGNUP", "1") == "1"   # "0" = only admins create accounts
REQUIRE_APPROVAL = os.environ.get("DJANGO_REQUIRE_APPROVAL", "1") == "1"   # new sign-ups wait for an admin
MAX_COOKERS_PER_USER = int(os.environ.get("MAX_COOKERS_PER_USER", "5"))

# Cookies only travel over HTTPS in production. Not on your own computer (runserver is plain http, and
# a phone on the same Wi-Fi opens http://192.168.x.x), even if the .env file says DJANGO_DEBUG=0.
SESSION_COOKIE_SECURE = not DEBUG and not DEV_SERVER
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
LANGUAGE_COOKIE_SECURE = SESSION_COOKIE_SECURE
# Serve /static/ straight from the app folders when running locally, so no collectstatic is needed.
WHITENOISE_USE_FINDERS = DEBUG or DEV_SERVER
WHITENOISE_AUTOREFRESH = DEV_SERVER

# --- Electricity cost: REG (Rwanda Energy Group) residential tariff, VAT exclusive ---------------
# Blocks restart every calendar month for each account: the first 20 kWh cost 89 RWF/kWh, the
# next 30 kWh (to 50) 310 RWF/kWh and everything above 369 RWF/kWh (RURA notice, 1 Oct 2025).
def _tariff_blocks():
    raw = os.environ.get("REG_TARIFF_BLOCKS", "20:89,50:310,*:369")
    blocks, last = [], 0.0
    for part in raw.split(","):
        limit, _, rate = part.strip().partition(":")
        upto = None if limit.strip() in ("*", "") else float(limit)
        if upto is not None and upto <= last:
            raise RuntimeError("REG_TARIFF_BLOCKS limits must increase: %r" % raw)
        blocks.append((upto, float(rate)))
        last = upto if upto is not None else last
    if blocks[-1][0] is not None:
        raise RuntimeError("REG_TARIFF_BLOCKS must end with a '*:rate' block")
    return blocks


REG_TARIFF_BLOCKS = _tariff_blocks()
REG_VAT_PERCENT = float(os.environ.get("REG_VAT_PERCENT", "0"))
REG_TARIFF_LABEL = os.environ.get("REG_TARIFF_LABEL", "REG residential tariff (Oct 2025)")
BILLING_TIME_ZONE = os.environ.get("BILLING_TIME_ZONE", "Africa/Kigali")
CURRENCY = "RWF"

# --- Charcoal saved vs solar energy used (report every TRIALS_PER_REPORT finished cooks) ----------
# PLACEHOLDER numbers: set the real charcoal price where you live. Heat of 1 kg of charcoal is about
# 29 MJ = 8 kWh, but a traditional charcoal stove only puts ~10-20 % of it into the pot.
CHARCOAL_PRICE_PER_KG = float(os.environ.get("CHARCOAL_PRICE_PER_KG", "500"))   # RWF per kg
CHARCOAL_KWH_PER_KG = float(os.environ.get("CHARCOAL_KWH_PER_KG", "8"))
CHARCOAL_STOVE_EFF = float(os.environ.get("CHARCOAL_STOVE_EFF", "0.15"))
TRIALS_PER_REPORT = int(os.environ.get("TRIALS_PER_REPORT", "5"))

# --- Languages: English, French and Kinyarwanda ("KINY" on the switcher) ------------------------------
# Django ships no Kinyarwanda locale, so it is registered here (this is the documented way to add a
# language Django does not know). Its texts live in locale/rw/ (see README, "Languages").
import django.conf.locale

django.conf.locale.LANG_INFO = dict(django.conf.locale.LANG_INFO, rw={
    "bidi": False, "code": "rw", "name": "Kinyarwanda", "name_local": "Ikinyarwanda",
})
LANGUAGES = [("en", "English"), ("fr", "Fran\u00e7ais"), ("rw", "Kinyarwanda")]
_default_language = os.environ.get("DEFAULT_LANGUAGE", "en").strip().lower()
LANGUAGE_CODE = _default_language if _default_language in ("en", "fr", "rw") else "en"
LOCALE_PATHS = [BASE_DIR / "locale"]
FORMAT_MODULE_PATH = "cooker.formats"                 # number format of Kinyarwanda (comma decimals)
LANGUAGE_COOKIE_NAME = "django_language"
LANGUAGE_COOKIE_AGE = 365 * 24 * 60 * 60              # the visitor's choice is remembered for a year
LANGUAGE_COOKIE_SAMESITE = "Lax"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Behind a proxy (Render, Railway, ...) trust the forwarded scheme.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
