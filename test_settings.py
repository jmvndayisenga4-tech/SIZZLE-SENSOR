"""Checks for how settings.py reads .env and picks the database (never connects to anything).
Run:  python test_settings.py"""
import os, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["DJANGO_SKIP_DOTENV"] = "1"          # importing settings must not read the real .env here
for k in ("DATABASE_URL", "DJANGO_DB_PATH", "DJANGO_DEBUG", "DJANGO_SECRET_KEY"):
    os.environ.pop(k, None)
from pathlib import Path
import sizzle_project.settings as S

n = 0
def check(cond, label):
    global n
    print(("PASS " if cond else "FAIL ") + label)
    if not cond: sys.exit(1)
    n += 1

def fresh(env_text=None, local_text=None, **real):
    """Empty the relevant variables, set ``real`` ones, write the files, run the loader."""
    for k in ("DATABASE_URL", "DJANGO_DB_PATH", "DJANGO_DEBUG", "DJANGO_SECRET_KEY", "DJANGO_SKIP_DOTENV", "FOO"):
        os.environ.pop(k, None)
    os.environ.update(real)
    d = Path(tempfile.mkdtemp())
    if env_text is not None: (d / ".env").write_text(env_text, encoding="utf-8")
    if local_text is not None: (d / "env.local.txt").write_text(local_text, encoding="utf-8")
    return S._load_env_files(d)

URL = "postgresql://user:p%40ss@ep-x-pooler.c-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"

# --- the .env file is read -------------------------------------------------------------------
loaded = fresh("DATABASE_URL=%s\nDJANGO_DEBUG=0\n# a comment\n\nFOO = bar\n" % URL)
check(os.environ["DATABASE_URL"] == URL and os.environ["DJANGO_DEBUG"] == "0" and os.environ["FOO"] == "bar", ".env lines are loaded (comments, blanks and spaces handled)")
check(set(loaded) == {"DATABASE_URL", "DJANGO_DEBUG", "FOO"}, "the loader reports which keys it loaded")
fresh("export DATABASE_URL='%s'\nFOO=\"a b\"\r\n" % URL)
check(os.environ["DATABASE_URL"] == URL and os.environ["FOO"] == "a b", "'export' prefix, quotes and Windows line endings are accepted")
fresh("DATABASE_URL=psql '%s'\n" % URL)
check(os.environ["DATABASE_URL"] == URL, "Neon's \"psql '...'\" copy-paste form is cleaned")
fresh("\ufeffDATABASE_URL=%s\n" % URL)
check(os.environ.get("DATABASE_URL") == URL, "a file saved with a BOM (Notepad) still works")

# --- precedence -------------------------------------------------------------------------------
fresh("DJANGO_DEBUG=0\n", DJANGO_DEBUG="1")
check(os.environ["DJANGO_DEBUG"] == "1", "a real environment variable beats the .env file")
fresh("FOO=from_env\n", "FOO=from_local\nDJANGO_DEBUG=0\n")
check(os.environ["FOO"] == "from_env" and os.environ["DJANGO_DEBUG"] == "0", ".env wins over env.local.txt, which fills the gaps")
check(fresh() == [] and "DATABASE_URL" not in os.environ, "no files = nothing loaded")
fresh("DATABASE_URL=%s\n" % URL, DJANGO_DB_PATH="/tmp/x.sqlite3")
check("DATABASE_URL" not in os.environ, "an explicit DJANGO_DB_PATH (tests) means the online URL in .env is ignored")
check(fresh("FOO=1\n", DJANGO_SKIP_DOTENV="1") == [] and "FOO" not in os.environ, "DJANGO_SKIP_DOTENV=1 turns file loading off")

# --- database choice ---------------------------------------------------------------------------
for k in ("DATABASE_URL", "DJANGO_DB_PATH"): os.environ.pop(k, None)
check("sqlite3" in S._database()["ENGINE"], "no DATABASE_URL -> local SQLite file")
os.environ["DATABASE_URL"] = URL
db = S._database()
check(db["ENGINE"].endswith("postgresql") and db["HOST"] == "ep-x-pooler.c-1.aws.neon.tech" and db["NAME"] == "neondb" and db["USER"] == "user", "Neon URL -> PostgreSQL with the right host / database / user")
check(db["PASSWORD"] == "p@ss", "percent-encoded characters in the password are decoded")
check(db["OPTIONS"].get("sslmode") == "require" and db["OPTIONS"].get("channel_binding") == "require", "Neon's sslmode / channel_binding options are kept")
check(db["DISABLE_SERVER_SIDE_CURSORS"] is True, "the pooler host disables server-side cursors")
os.environ["DATABASE_URL"] = "psql '%s'" % URL
check(S._database()["HOST"] == "ep-x-pooler.c-1.aws.neon.tech", "a psql '...' value set in the real environment is cleaned too")
os.environ["DATABASE_URL"] = "postgre://oops"
try: S._database(); ok = False
except RuntimeError as e: ok = "postgresql://" in str(e) and "oops" not in str(e)
check(ok, "a malformed DATABASE_URL stops with a clear message instead of silently using SQLite")
os.environ["DATABASE_URL"] = ""
check("sqlite3" in S._database()["ENGINE"], "an empty DATABASE_URL is the same as none (Vercel build step)")
os.environ["DATABASE_URL"] = URL; os.environ["DJANGO_LOCAL_DB"] = "1"
check("sqlite3" in S._database()["ENGINE"], "DJANGO_LOCAL_DB=1 tests on this computer with SQLite although DATABASE_URL is set")
os.environ.pop("DJANGO_LOCAL_DB")

# --- serve_local.py really starts, with the production-style DJANGO_DEBUG=0 that .env has -----------------------
import socket, subprocess, urllib.request
here = os.path.dirname(os.path.abspath(__file__))
env = dict(os.environ, DJANGO_DB_PATH=os.path.join(tempfile.mkdtemp(), "t.sqlite3"), DJANGO_SKIP_DOTENV="1",
           DJANGO_DEBUG="0", DJANGO_SECRET_KEY="test-secret-" + "x" * 40, DJANGO_REQUIRE_APPROVAL="0")
env.pop("DATABASE_URL", None); env.pop("DJANGO_LOCAL_DB", None)
subprocess.run([sys.executable, "manage.py", "migrate", "-v", "0"], cwd=here, env=env, check=True, capture_output=True)
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
proc = subprocess.Popen([sys.executable, "serve_local.py", str(port)], cwd=here, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
try:
    up = False
    for _ in range(80):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close(); up = True; break
        except OSError:
            time.sleep(0.25)
    check(up, "serve_local.py starts and listens")
    def get(path):
        return urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=10)
    r = get("/accounts/login/")
    cookies = " ".join(r.headers.get_all("Set-Cookie") or [])
    check(r.status == 200 and "csrftoken" in cookies and "Secure" not in cookies, "login page works and its cookie is not HTTPS-only (phone over Wi-Fi can log in)")
    check(get("/static/cooker/js/app.js").status == 200 and get("/static/cooker/vendor/bootstrap.min.css").status == 200, "static files are served without collectstatic")
finally:
    proc.terminate()
    try: proc.wait(timeout=10)
    except Exception: proc.kill()

print("\nALL %d SETTINGS CHECKS PASSED" % n)
