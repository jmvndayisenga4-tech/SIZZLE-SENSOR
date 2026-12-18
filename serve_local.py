"""Run Sizzle Sense on your own computer, fast, also with an online (Neon) database.

    python serve_local.py            (then open http://localhost:8000)
    python serve_local.py 8080       (another port)

Why not ``manage.py runserver``? Django's test server opens a brand-new database connection for EVERY request and
closes it again. With a far-away database (Neon from Kigali) each new connection costs a secure handshake and a login
across the ocean, about 1.5 seconds, so every refresh and every button press felt slow. This server (waitress) keeps its
worker threads, so they keep their database connection open and reuse it.

Needs:  pip install waitress      (it is in requirements.txt)
"""
import os
import socket
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "sizzle_project.settings")
os.environ["DJANGO_DEV_SERVER"] = "1"        # plain http, static files served from the app folders (see settings.py)

try:
    from waitress import serve
except ImportError:
    sys.exit("waitress is not installed. Run:  pip install waitress")

port = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT", "8000"))
threads = int(os.environ.get("SERVE_THREADS", "4"))


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))          # no data is sent: it only finds the address of your Wi-Fi
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


from sizzle_project.wsgi import application   # noqa: E402  (importing it prints which database is used)

ip = lan_ip()
print("Sizzle Sense is running.  Open  http://localhost:%d" % port)
if ip:
    print("On your phone (same Wi-Fi):  http://%s:%d" % (ip, port))
print("Stop it with CTRL+C.")
serve(application, host="0.0.0.0", port=port, threads=threads, ident="sizzle")
