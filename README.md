# Sizzle Sense (Django)

Smart cooker simulator: Django backend + Bootstrap 5 dashboard. The simulation
runs on the server and every user has their own account and their own cookers.

## Accounts: every user cooks separately

Each person signs up / logs in with a Django account and owns their own cookers
(default limit 5 per account). A cooker is a database row; its simulator state is
stored in `Cooker.state_data`. Nobody can see or control another user's cooker
(all `/c/<id>/...` URLs return 404 for non-owners, and the JSON API returns 401
when logged out).

There is **no background thread any more**. Whenever a cooker is opened or polled,
the server replays the real time that has passed since it was last updated, in
0.5 s steps, so the physics are the same as before and a cooker keeps cooking
(and stops at the energy cap) while its owner is away. When the owner comes back
the cooker shows READY / the right temperature.

## Approving new accounts

By default a new sign-up is created **inactive**: the person sees a "Waiting for approval"
page and cannot sign in.

**Quickest way:** sign in as an admin (staff/superuser) and open **My cookers**. A
**Waiting for approval** panel lists every pending account with **Approve** and **Reject**
buttons (reject deletes the account and its cooker). Normal users never see this panel.

**Or in the Django admin:**

1. Log in at `/admin/` with a superuser (`python manage.py createsuperuser`).
2. Open **Users**: waiting accounts are listed first (Active = unticked; filter by *Is active*).
3. Tick them and choose **Approve selected accounts** (or open one user and tick *Active*).

Use **Disable selected accounts** to lock someone out; they are signed out immediately.
Their first cooker is already created, so it is ready as soon as they are approved.
Accounts you create yourself in `/admin/` or with `createsuperuser` are active straight away.

## Electricity cost (REG tariff)

Every finished cook is priced at the REG (Rwanda Energy Group) residential tariff, effective
1 October 2025 (RURA notice, VAT exclusive):

| Monthly use of the account | RWF per kWh |
|---|---|
| first 20 kWh | 89 |
| 21 - 50 kWh | 310 |
| above 50 kWh | 369 |

* Blocks restart every calendar month (Africa/Kigali) and are shared by all cookers of an account,
  like a household meter. A cook that crosses a boundary is split across both rates.
* The cooker page shows the cost so far while cooking, the rate and block you are in, the month
  total, a **Recent cooks** list, and the cost of the cook in the "ready" pop-up.
* *My cookers* shows the month's kWh and cost for the account; the admin dashboard shows the
  totals for all accounts.
* Cooks are stored in the `CookSession` table (run `python manage.py migrate` once after upgrading;
  on Vercel run it against your database from your computer with `DATABASE_URL` set).
* Settings (environment variables): `REG_TARIFF_BLOCKS` (default `20:89,50:310,*:369`),
  `REG_VAT_PERCENT` (default `0`), `REG_TARIFF_LABEL`, `BILLING_TIME_ZONE`.
* The prototype is solar powered, so this is the value of the energy at the grid price (what the
  same cook would cost on REG power), not a bill.

Run the cost checks with `python test_cost.py`.

## Amount of food (kg)

Type how much you are cooking in the **Amount of food** field (any amount from 0.05 to 100 kg,
10 g precision, press Enter or Set). Before you press start it shows the plan: kWh, cost at the
REG tariff, RWF per kg, minutes, and how much water to add.

* Energy comes from heating physics, not a fixed number: the food, its water and the pot are
  heated to the food's cooking temperature (specific heat x mass x temperature rise, divided by
  the cooker's efficiency) plus the heat lost while it simmers. See `energy_estimate_kwh` in
  `cooker/simulator.py`; the constants per food (`cp`, `water`, `ref_kg`) are at the top of that file.
* Cooking time grows a little with the batch (the usual batch keeps the standard time).
* **Family batches (about 5-6 people).** Each food offers one-tap amounts on the dashboard, plus a
  custom kg box: Rice 1 / 2 / 3 kg, Beans 0.5 / 1 / 1.5 / 2 kg, Maize 1 / 2 / 3 kg, Cassava 2 / 3 / 4 kg,
  Potato 2 / 3 / 4 kg. Edit `kg_options` and `default_kg` per food at the top of `cooker/simulator.py`.
* The per-cook energy cap is a hard safety stop, **1.50 kWh** by default (set the `ENERGY_CAP_KWH`
  environment variable to change it). Every preset fits inside it; if a custom amount needs more (for
  example about 3.5 kg of beans or 5.8 kg of rice) the plan line turns amber, the cooker stops at the cap with
  "energy cap reached" (food only partly cooked) and bills only the energy used. The plan line suggests how
  many smaller batches would fit.
* The amount can only be changed while the cooker is idle or ready. Changing food goes back to
  that food's usual batch.
* Every booked cook stores its kg, so **Recent cooks** shows kg and RWF per kg.
* Run `python manage.py migrate` after upgrading (adds the `quantity_kg` column).
* The numbers are a model, not measurements: calibrate `cp`, `water`, the efficiencies and
  simmer losses against readings from the real prototype's energy meter.

Run the checks with `python test_quantity.py`.

## Run locally (Windows PowerShell)

```powershell
cd "SIZZLE SENSOR"
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser      # optional: an admin account for /admin/
python manage.py runserver 0.0.0.0:8000
```

Open http://localhost:8000, click **Create an account**, and you land on *My cookers*.
The QR code on a cooker's page opens **that cooker**; the phone just logs in with the
same account (same Wi-Fi; allow Python through Windows Firewall if asked).

### Using your online (Neon) database on your own computer

`settings.py` reads a `.env` file next to `manage.py` (or `env.local.txt`) by itself, so running the app on your computer
uses the same accounts and cookers as your deployed site. **Start it with `python serve_local.py`** (open
`http://localhost:8000`; it also prints the address for your phone on the same Wi-Fi), not with `manage.py runserver`:
Django's test server opens a brand-new database connection for every single request, and with a far-away database
(Neon from Kigali) each new connection costs a secure handshake and a login across the ocean, about 1.5 s. That made every
page refresh and every button press slow (about 2 s each). `serve_local.py` (waitress) keeps its worker threads, so they
keep one database connection open and reuse it. `pip install -r requirements.txt` installs everything it needs. Put these lines in `.env` (no spaces, no extra quotes):

```
DATABASE_URL=postgresql://USER:PASSWORD@HOST/neondb?sslmode=require
DJANGO_SECRET_KEY=a-long-random-string
DJANGO_DEBUG=1
```

* When the server starts, the first line it prints says which database it uses: `PostgreSQL at ... (online)` or
  `SQLite file ... (local only)`. If you see SQLite, your login will fail with "Please enter a correct username and
  password", because accounts made online are not in the local file.
* Real environment variables (Vercel / Render dashboard, `$env:DATABASE_URL`) always win over the file.
* Run `pip install -r requirements.txt` first (it contains `psycopg[binary]`, needed for PostgreSQL).
* Use `DJANGO_DEBUG=1` locally to see error pages. With `DJANGO_DEBUG=0` the dev server still works (cookies are not
  forced to HTTPS and static files are served), but errors only show as a plain "Server Error".
* This is your live data: what you cook or delete locally changes the online site too.
* The test scripts never read `.env`; they always use their own throw-away SQLite file.
* **Slow because the database is far away?** Every database query travels to Neon and back (from Kigali to a US
  server that is roughly a quarter of a second each), and Django's `runserver` opens a fresh connection for every
  request. To test on your computer without that delay, add `DJANGO_LOCAL_DB=1` to `.env`: it uses a local
  `db.sqlite3` instead (create an account on the sign-up page, then run `python manage.py createsuperuser` if you want
  the admin screen). Remove the line to go back to the online data. A Neon project in a region closer to you (for example
  Frankfurt) also helps for the deployed site.

### Buttons answer at once
Every press (food, amount, mode, sliders...) is shown on the screen immediately, put in a queue and sent to the server in
the order pressed, one at a time. Nothing is disabled and no press is lost while the server is still saving the previous
one; a thin bar at the top of the page shows that saving is in progress. If the server refuses a press, the rest of the
queue is dropped and the screen goes back to what the server really has.

### Why the dashboard is light on the database
A page refresh needs 2 database queries (it used to need about 10), and a button press needs about 7 (a safe locked
write). To get there: the page asks for new data only after the previous answer arrived (never several at once, and an old
answer never overwrites a newer button press); a cooker that is only being watched is saved at most every 15 s
(`COOKER_SAVE_EVERY`) because its state is rebuilt from the last save plus the real time that passed; the cost and
charcoal figures shown on the dashboard are kept for 10 s (`COST_CACHE_SECONDS`, never used for billing, and renewed at
once when a cook is booked); login sessions are kept in memory (`cached_db`). `python test_speed.py` checks all of this,
including that a finished cook is billed exactly once even when many refreshes arrive together.
* `.env` and `env.local.txt` hold secrets and are in `.gitignore`: never upload or share them.

Run the automated checks (isolation, CSRF, catch-up, concurrency, every command):

```powershell
python test_multiuser.py
```

## Deploy (Render / Railway / any VPS)

| Variable | Value |
|---|---|
| `DJANGO_DEBUG` | `0` |
| `DJANGO_SECRET_KEY` | a long random string |
| `DJANGO_ALLOWED_HOSTS` | your domain, e.g. `sizzle.onrender.com` |
| `DJANGO_CSRF_TRUSTED` | `https://sizzle.onrender.com` |
| `DATABASE_URL` | *(recommended in production)* `postgres://user:pass@host:5432/db` |
| `DJANGO_REQUIRE_APPROVAL` | `1` (default): new sign-ups stay inactive until an admin approves them; `0` = instant access |
| `DJANGO_ALLOW_SIGNUP` | `0` to stop public registration (admin creates accounts) |
| `MAX_COOKERS_PER_USER` | default `5` |

Build command: `pip install -r requirements.txt && python manage.py collectstatic --noinput`

Start command (also in `Procfile`; it runs `migrate` first):

```
python manage.py migrate --noinput && gunicorn sizzle_project.wsgi --workers 1 --threads 8 --bind 0.0.0.0:$PORT
```

**Database:** the default is a SQLite file (`db.sqlite3`). That is fine on your own
PC or VPS, but on hosts with a temporary disk (Render free tier, Railway without a
volume) it is wiped on every deploy, deleting all accounts. Use PostgreSQL there
(`pip install "psycopg[binary]"` and set `DATABASE_URL`). With PostgreSQL you may raise
`--workers`; with SQLite keep `--workers 1`.

**Vercel + Neon (PostgreSQL):** works, but Vercel never runs `migrate` for you.
1. In Neon copy the connection string (Dashboard -> Connect). If you do not know the
   password, click *Reset password* first, then copy the new string.
2. Set `DATABASE_URL` in Vercel (Settings -> Environment Variables) to that string,
   with no extra quotes or spaces, for the Production environment, then **redeploy**.
3. Create the tables once, from your own PC, pointing at the same database:
   ```powershell
   $env:DATABASE_URL = "postgresql://USER:PASSWORD@HOST/neondb?sslmode=require"
   python manage.py migrate
   python manage.py createsuperuser
   ```
4. Error `password authentication failed` = the password in `DATABASE_URL` is wrong or
   outdated. SQLite files cannot be used on Vercel (read-only disk).

## Layout

```
manage.py
test_multiuser.py       automated checks
requirements.txt
Procfile
sizzle_project/         settings, urls, wsgi/asgi
cooker/
  simulator.py          SmartCooker physics + to_dict/from_dict/advance (no Django imports)
  models.py             Cooker (owner, name, state_data)
  services.py           open_cooker(): per-cooker lock + transaction + catch-up + save
  views.py              accounts, My cookers, dashboard, per-cooker API, QR, PWA files
  urls.py  admin.py  migrations/
  templates/cooker/     dashboard.html, cooker_list.html, login.html, signup.html, base_auth.html
  static/cooker/        css/app.css, js/app.js, vendor/ (Bootstrap + Chart.js, hosted here so the page
                        works even when a CDN is slow or blocked)
```

## API

- `GET  /c/<id>/api/state` - full snapshot (state, readings, history, links)
- `POST /c/<id>/api/command` - `{"command": "start|stop|reset|mode|food|power|pressure|target|speed", "value": ...}`
- `POST /c/<id>/api/reset`, `GET /healthz`, `GET /qr.png?url=...`

## Solar intensity (solar-cell sensor) and charcoal saved

### Sunlight advice
Each cooker page has a **Sunlight right now** card with the solar intensity (W/m²), a bar and a message
(advice only; it never blocks or slows a cook):

| Intensity | Message |
|---|---|
| 600 W/m² or more (`SOLAR_HIGH_WM2`) | "Solar intensity is high please cook because the power [radiation] is high to cook." |
| below 300 W/m² (`SOLAR_LOW_WM2`) | "Solar intensity is low - do not cook hard food (beans, maize, cassava) because power radiation is too low." (soft food such as rice / potato gets a "may cook slowly" note) |
| in between | moderate: soft food fine, hard food slow |

Where the number comes from (first match wins): the **test buttons** on the card (High / Medium / Low;
**Auto** switches them off) -> the **solar-cell sensor** (a reading younger than 2 minutes,
`SOLAR_SENSOR_MAX_AGE`) -> otherwise **nothing**: the card shows **"no sensor"** (no number, no sunlight advice) and
cooking is never blocked. If the sensor stops sending, the card goes back to "no sensor" after 2 minutes.
For demos without hardware, set `SOLAR_SIM_FALLBACK=1` to show a made-up sun based on the time of day in Kigali
(0 at night, about 1000 W/m² at noon) instead.

### The sensor: a small solar cell instead of a pyranometer
A pyranometer is expensive. A small PV panel does the same job for a few dollars: the current of a solar
cell is proportional to the sunlight, so with a low-value **shunt resistor** across the panel the voltage over
the resistor is proportional to the solar intensity. An ADS1115 measures it, an ESP32 posts it, and the
server converts it:

```
W/m2 = millivolts x factor          factor = 1 / (Isc x shunt)    (Isc = short-circuit current on the panel label)
```

**Parts:** ESP32, a 5-6 V / 1-2 W solar panel, one shunt resistor (1 %, 0.5 W or more), ADS1115, 3 LEDs + 3 x 220 ohm.

**Choose the shunt:** `R = 0.15 V / Isc`. The shunt then shows about 150 mV in full sun, the cell works almost at
short circuit (where it is linear) and the signal sits well inside the ADS1115 range (+/-512 mV). The panel's
voltage is clamped to that ~0.15 V, so the electronics never see anything dangerous.

| Panel Isc | Shunt | Power in the shunt (full sun) |
|---|---|---|
| 0.10 A | 1.5 ohm | 15 mW |
| 0.22 A | 0.68 ohm | 33 mW |
| 0.40 A | 0.39 ohm | 62 mW |

**Wiring:** panel (+) -> ADS1115 A0, panel (-) -> A1 and ESP32 GND, the shunt between the two panel wires close to
the ADS1115; ADS1115 on 3V3 / GPIO21 (SDA) / GPIO22 (SCL); LEDs on GPIO25 / 26 / 27. Full details are in the comments of
`arduino/sizzle_solar_cell/sizzle_solar_cell.ino`. Mount the panel flat, in the open, at the same tilt as the
cooker's collector and keep it clean and unshaded.

**Connect it:** open the cooker page -> **Sensor and testing**. It shows this cooker's address and a secret **device
key**. Put both in the sketch (also your Wi-Fi and the shunt value), upload it, and it posts every 10 s:

```
POST /c/<id>/api/sensor        header  X-Device-Key: <key>        body  {"mv": 112.4}
```

No login or CSRF token is needed, only the key (a wrong key gets 401, a bad value 400). The server answers
with the sunlight level, and the sketch uses it for the LEDs. The old `{"solar": 742}` (W/m²) body is still accepted.
Every cooker has its own key (`Cooker.device_key`, created by migration `0004`, so run `python manage.py migrate`).
Anyone who knows the key can set that cooker's sunlight reading, so keep it private.

**Calibrate it once (on a clear day, around noon).** Every panel differs by a few percent, so match it to a reference:
when the card says **solar cell (live)**, open **Sensor and testing**, type the true W/m² (from a pyranometer you can
borrow, or a weather service for Kigali) and press **Calibrate**. The factor is stored for that cooker and used at once;
**Use default** goes back to the standard factor. No re-flashing is needed. The default factor is
`SOLAR_CELL_WM2_PER_MV` (6.67, which is right when the shunt is `0.15 V / Isc`). The calibration refuses to run at night
(less than 5 mV) and refuses a factor outside 0.5-60 W/m² per mV (a sign of a wrong resistor or wiring).

**Accuracy to expect:** about +/-5-10 % after calibration (a hot panel reads ~0.05 % higher per degree C, and the cell
sees low sun angles a little differently from a pyranometer). That is plenty for "good time to cook / wait" advice,
which only needs to tell below 300, 300-600 and above 600 W/m². It is not a precision instrument.

### Charcoal saved vs solar energy (every 5 trials)
A **trial** is one finished cook (ran to the end or to the energy cap; stopped / reset cooks do not
count), counted per account. The **Charcoal saved** card shows the progress to the next report and,
after every 5th trial, a report for those 5 cooks:

* solar energy used (kWh) and what it is worth at the REG tariff (the cost already stored per cook),
* the charcoal that would give the same heat in the pot: `kWh / (CHARCOAL_KWH_PER_KG x CHARCOAL_STOVE_EFF)`
  kg, and its price at `CHARCOAL_PRICE_PER_KG`,
* **charcoal cost saved** = charcoal cost - solar energy value (cautious: sunlight itself is free).

The "ready" pop-up also announces a new report. Settings (environment variables, defaults in
brackets): `CHARCOAL_PRICE_PER_KG` (500, **a placeholder: use your local price**), `CHARCOAL_KWH_PER_KG` (8),
`CHARCOAL_STOVE_EFF` (0.15), `TRIALS_PER_REPORT` (5). The figures are recomputed from the stored cooks, so
changing the charcoal price re-prices the history too.

Run the checks with `python test_solar.py` (sunlight advice, the solar-cell sensor + calibration, and the charcoal report), `python test_settings.py` and `python test_speed.py`.

## Languages (English, French, Kinyarwanda)

Every page has an **EN | FR | KINY** switch (login, sign-up, cooker list, admin dashboard, cooker dashboard). It is one
shared partial, `cooker/templates/cooker/_lang_switch.html`, which POSTs to `/i18n/setlang/`. The choice is kept in a cookie
for one year. Without a choice the browser language is used, then English (`DEFAULT_LANGUAGE`, default `en`).
URLs and QR codes do not change (no language prefix).

* **API:** the English codes (`state`, `message`, `error`, `ready_reason`) are unchanged. Display text is added next to them:
  `state_text`, `food_text`, `ready_reason_text`, `message_text`, `error_text`. Month names, tariff block labels and the
  "recent cooks" reasons are translated on the server.
* **Dashboard JavaScript** reads a string table built by `js_strings()` in `cooker/i18n.py` and sent with `json_script`
  (`#i18n-data`). `app.js` uses `t(key, params)`, a plural helper (French treats 0 and 1 as singular) and
  `toLocaleString(lang)` for numbers. The page's visual-layer script reads `data-state` / `data-v`, never translated text.
* **Kinyarwanda numbers:** decimal comma and "." for thousands (`cooker/formats/rw/formats.py`). Numbers placed in CSS or JS
  use `|unlocalize` so French and Kinyarwanda pages never get `width:42,5%`.
* **Django's own messages** that Django has no Kinyarwanda for (sign-in errors, password rules, "5 minutes ago") are listed at
  the bottom of `cooker/i18n.py` and translated in `locale/rw`.
* **Editing translations:** change `locale/<lang>/LC_MESSAGES/django.po`, then
  `python manage.py compilemessages`. After changing template or Python text run
  `python manage.py makemessages -l fr -l rw --no-location`. The `.mo` files are included in the project.
  Plural forms: French `n > 1`, Kinyarwanda `n != 1`.

**Kinyarwanda needs review by a native speaker before it is shown to customers.** In particular: the cooker state names
(BIRATUYE, GUSHYUSHYA, KUBIRA, KUBIRA GAKE, BYASHYE), the mode names (BYIKORESHA / KU GIHE / BIVANZE), "Isafuriya ifunga umwuka"
(pressure cooker), the battery words (umuriro, batiri, ibikwa = reserve, YUZUYE / NZIZA / NKE / BIRI HASI CYANE), the solar
words (izuba, imirasire, akagari k'izuba, "Pima" = calibrate), the tariff words (icyiciro = block), the thousands/decimal
separators, and the abbreviations used for months and "ago" units.

## Battery state of charge (12 V 80 Ah LiFePO4)

`cooker/battery.py` (plain Python, no Django) turns a battery voltage into an approximate charge. Measure the voltage with
the battery at rest (about 30 minutes without load or charging) and type it into **Battery charge** on the dashboard
(sidebar -> Battery charge). The optional current field (amps; positive = discharging) corrects for load: `V + A x ohm`.

* **Curve:** 10.0 V = 0 %, 12.0 = 9, 12.5 = 14, 12.8 = 17, 12.9 = 20, 13.0 = 30, 13.1 = 40, 13.2 = 70, 13.3 = 90,
  13.4 = 99, 13.6 = 100, linear in between. LiFePO4 is very flat, so treat the result as **about +/-10 %**.
* **Status:** FULL at 90 % or more, GOOD at 50 % or more, LOW down to the reserve, CRITICAL below the reserve.
* **Estimate while cooking:** it falls as the cooker uses energy (AC kWh / inverter efficiency). **Solar charging is not
  counted**, so enter a new voltage after the panels have charged the battery.
* **Plan check:** kWh needed from the battery for the planned (or remaining) cook, how much of it the battery covers, and
  how many full cooks are left above the reserve.
* **Commands:** `battery` (a number of volts, or `{"voltage": 13.1, "current": 8}`) and `battery_clear`. The state JSON has a
  `battery` block (`has_reading, soc, status, stored_kwh, usable_kwh, capacity_kwh, reserve_pct, plan ...`).
  Old saved cookers without a battery load normally. The cooker list shows the battery % on each cooker card.

Settings (environment variables, defaults): `BATTERY_CAPACITY_AH` (80), `BATTERY_NOMINAL_V` (12.8),
`BATTERY_RESERVE_PCT` (20), `INVERTER_EFFICIENCY` (0.90), `BATTERY_INTERNAL_OHM` (0.03). Voltages between 8 and 16.5 V
(scaled with the pack size) and currents within +/-300 A are accepted.

## Dashboard layout

On a laptop or desktop the cooker dashboard fits the screen: a left sidebar (Dashboard, Cost of usage, Battery charge, Recent
cooks, Sensor and testing, My cookers, Open on your phone, language, light/dark), and three cards that do not scroll
(Plan, live cooker, Sunlight + chart) with Start / Stop / Reset along the bottom. Cost of usage, Battery charge, Recent cooks,
Sensor and testing and Fine tuning open as pop-up windows. On a phone or small tablet the sidebar is a slide-in menu (Esc,
the backdrop or the close button shut it) and the page scrolls normally. The look is a classic ivory / navy / brass theme with
a dark variant.

Run the new checks with `python test_i18n_battery.py`.
