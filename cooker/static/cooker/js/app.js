(function () {
  "use strict";

  var body = document.body;
  var STATE_URL = body.dataset.stateUrl;
  var COMMAND_URL = body.dataset.commandUrl;
  var QR_URL = body.dataset.qrUrl;
  var SW_URL = body.dataset.swUrl;
  var CSRF = body.dataset.csrf || "";

  var SIMPLE = new URLSearchParams(location.search).has("simple");
  var POLL_MS = SIMPLE ? 1500 : 500;
  var inflight = false;
  var pollFails = 0;
  var lastState = null;
  var readyShown = false;
  var charts = {};
  var ENERGY_CAP = parseFloat(body.dataset.energyCap) || 1.5;

  var $ = function (id) { return document.getElementById(id); };

  /* ---------- translations ----------
     The server sends one string table (cooker/i18n.py js_strings) in <script id="i18n-data">.
     t(key, params) fills %(name)s values ("%%" is a literal percent sign); plural(key, n, params) picks the
     singular or plural form with the same rule as the .po files: French treats 0 and 1 as singular. */
  var I18N = { lang: document.documentElement.lang || "en", strings: {}, plurals: {} };
  try { I18N = JSON.parse($("i18n-data").textContent); } catch (e) {}
  var LANG = I18N.lang || "en";

  function fill(text, params) {
    return String(text).replace(/%\((\w+)\)s|%%/g, function (m, k) {
      if (m === "%%") return "%";
      return params && params[k] !== undefined ? params[k] : m;
    });
  }
  function t(key, params) {
    var s = I18N.strings[key];
    return fill(s === undefined ? key : s, params);
  }
  function nf(v, d) {                              // number in the language of the page (fr: 1,5 and 1 234)
    try { return Number(v).toLocaleString(LANG, { minimumFractionDigits: d, maximumFractionDigits: d }); }
    catch (e) { return Number(v).toFixed(d); }
  }
  function plural(key, n, params) {
    var forms = I18N.plurals[key];
    if (!forms) return key;
    var one = LANG === "fr" ? !(n > 1) : n === 1;
    var p = { n: nf(n, n % 1 ? 1 : 0) };
    if (params) Object.keys(params).forEach(function (k) { p[k] = params[k]; });
    return fill(one ? forms[0] : forms[1], p);
  }
  function cap1(x) { x = String(x || ""); return x.charAt(0).toUpperCase() + x.slice(1); }
  function capWord(x) { x = String(x || ""); return x.charAt(0).toUpperCase() + x.slice(1).toLowerCase(); }

  var FOODS = {
    beans:   { icon: "🫘" },
    maize:   { icon: "🌽" },
    cassava: { icon: "🍠" },
    rice:    { icon: "🍚" },
    potato:  { icon: "🥔" }
  };
  var MODES = ["AUTO", "MANUAL", "SEMI"];

  /* Bootstrap and Chart.js are served from /static/cooker/vendor/. If one still fails to load (blocked,
     broken cache) the page must keep working: only the pop-up / charts are simplified. */
  var HAS_BS = typeof bootstrap !== "undefined";
  var HAS_CHART = typeof Chart !== "undefined";
  var toastEl = $("toast");
  var toastObj = HAS_BS ? new bootstrap.Toast(toastEl, { delay: 2000 }) : {
    show: function () {
      toastEl.classList.add("show");
      clearTimeout(this.t);
      this.t = setTimeout(function () { toastEl.classList.remove("show"); }, 2000);
    }
  };
  var readyModal = HAS_BS ? new bootstrap.Modal($("readyModal")) : {
    show: function () { toast("\u2705 " + t("toast.done")); },
    hide: function () {}
  };

  function toast(msg, isErr) {
    $("toastBody").textContent = msg;
    toastEl.classList.toggle("err", !!isErr);
    toastObj.show();
  }

  function fmtTime(s) {
    s = Math.max(0, Math.round(s));
    var m = Math.floor(s / 60), r = s % 60;
    return (m < 10 ? "0" : "") + m + ":" + (r < 10 ? "0" : "") + r;
  }

  /* ---------- build chips ---------- */
  function buildChips() {
    var fr = $("foodRow");
    Object.keys(FOODS).forEach(function (k) {
      var b = document.createElement("button");
      b.className = "chip"; b.dataset.food = k;
      b.innerHTML = '<span class="ic">' + FOODS[k].icon + "</span>";
      b.appendChild(document.createTextNode(t("food." + k)));
      b.addEventListener("click", function () { send("food", k); });
      fr.appendChild(b);
    });
    var mr = $("modeRow");
    MODES.forEach(function (m) {
      var b = document.createElement("button");
      b.className = "chip"; b.dataset.mode = m; b.textContent = capWord(t("mode." + m));
      b.dataset.s = t("mode." + m + ".desc");
      b.addEventListener("click", function () { send("mode", m); });
      mr.appendChild(b);
    });
  }

  /* ---------- commands ----------
     Every press is shown on the screen at once, put in a queue and sent to the server one after the other, in
     the order pressed. Nothing is disabled and no press is lost while the server is still busy with the
     previous one (with a far-away database that can take a second or two). A thin bar at the top of the page
     shows that something is still being saved. If the server refuses a press, the rest of the queue is dropped
     and the screen goes back to what the server really has. */
  var queue = [], flight = null, needSync = false;
  var SETTINGS = { food: 1, mode: 1, quantity: 1, speed: 1, power: 1, target: 1, pressure: 1, solar: 1, solar_cal: 1, battery: 1, battery_clear: 1 };

  function busyUI() { return inflight || queue.length > 0; }
  function markSaving() { document.body.setAttribute("data-saving", busyUI() ? "1" : "0"); }

  function preview(cmd, value) {                 // show the choice now; the server's answer confirms it
    if (cmd === "food") {
      document.querySelectorAll("[data-food]").forEach(function (c) { c.classList.toggle("on", c.dataset.food === value); });
    } else if (cmd === "mode") {
      document.querySelectorAll("[data-mode]").forEach(function (c) { c.classList.toggle("on", c.dataset.mode === value); });
    } else if (cmd === "quantity") {
      var q = $("qtyInput");
      if (q && document.activeElement !== q) q.value = Number(value).toFixed(2);
      document.querySelectorAll("#qtyPresets button").forEach(function (b) {
        b.classList.toggle("active", Math.abs(parseFloat(b.dataset.kg) - Number(value)) < 0.005);
      });
    } else if (cmd === "pressure") {
      $("pressureTxt").textContent = value ? t("pressure.on") : t("pressure.off");
    }
  }

  function send(cmd, value) {
    var last = queue[queue.length - 1];
    if (SETTINGS[cmd] && last && last.cmd === cmd) {
      last.value = value;                        // the same setting pressed again before it was sent: newest wins
    } else if (!SETTINGS[cmd] && ((flight && flight.cmd === cmd) || queue.some(function (q) { return q.cmd === cmd; }))) {
      return;                                    // double click on Start / Stop / Reset
    } else {
      queue.push({ cmd: cmd, value: value });
    }
    preview(cmd, value);
    markSaving();
    pump();
  }

  function pump() {
    if (inflight || !queue.length) return;
    flight = queue.shift(); inflight = true; markSaving();
    var cmd = flight.cmd;
    var ctl = window.AbortController ? new AbortController() : null;
    var timer = setTimeout(function () { if (ctl) ctl.abort(); }, 25000);     // never wait for ever
    fetch(COMMAND_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": CSRF },
      credentials: "same-origin",
      signal: ctl ? ctl.signal : undefined,
      body: JSON.stringify({ command: cmd, value: flight.value })
    }).then(function (r) {
      if (r.status === 401) { location.reload(); }   // session expired -> login page
      return r.json().then(function (j) { return { ok: r.ok, j: j }; });
    }).then(function (res) {
      if (!res.ok || res.j.ok === false) throw new Error(res.j.error_text || res.j.error || t("toast.failed"));
      toast("✓ " + (res.j.message_text || res.j.message || cmd));
      lastCmdDone = Date.now();
      if (res.j.state && queue.length === 0) render(res.j);   // while more presses wait, keep showing the user's choice
    }).catch(function (e) {
      toast("⚠ " + (e && e.name === "AbortError" ? t("toast.slow") : e.message), true);
      queue.length = 0; needSync = true;
    }).then(function () {
      clearTimeout(timer); inflight = false; flight = null; markSaving();
      if (queue.length) pump();
      else if (needSync) { needSync = false; poll(); }
    });
  }

  /* ---------- charts ---------- */
  function makeChart(id, color, min, max) {
    charts[id] = new Chart($(id).getContext("2d"), {
      type: "line",
      data: {
        labels: [],
        datasets: [{
          data: [], borderColor: color, borderWidth: 2, pointRadius: 0, tension: 0.3, fill: true,
          backgroundColor: function (c) {
            var ch = c.chart, a = ch.chartArea;
            if (!a) return color + "33";
            var g = ch.ctx.createLinearGradient(0, a.top, 0, a.bottom);
            g.addColorStop(0, color + "66"); g.addColorStop(1, color + "00");
            return g;
          }
        }]
      },
      options: {
        animation: false, responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false }, tooltip: { enabled: false } },
        scales: {
          x: { display: false },
          y: { min: min, max: max, ticks: { color: "#8a8574", maxTicksLimit: 3, font: { size: 9 } },
               grid: { color: "rgba(127,127,127,.18)" }, border: { display: false } }
        }
      }
    });
  }

  function drawCharts(h) {
    var labels = h.map(function (_, i) { return i; });
    var series = {
      tempChart: h.map(function (p) { return p.temp; }),
      energyChart: h.map(function (p) { return p.energy; }),
      powerChart: h.map(function (p) { return p.power; })
    };
    Object.keys(series).forEach(function (id) {
      var c = charts[id];
      if (!c) return;
      c.data.labels = labels;
      c.data.datasets[0].data = series[id];
      c.update("none");
    });
    if (h.length) {
      var l = h[h.length - 1];
      $("cTemp").textContent = nf(l.temp, 1) + "°";
      $("cEnergy").textContent = nf(l.energy, 3);
      $("cPower").textContent = Math.round(l.power) + "%";
    }
  }

  /* ---------- cost (REG tariff) ---------- */
  var money = nf;

  function renderCost(c) {
    if (!c || !$("costNow")) return;
    $("costNow").textContent = money(c.this_cook, 2);
    $("costCur").textContent = t(c.live ? "cost.cur_live" : "cost.cur_last", { cur: c.currency });
    $("costRate").textContent = money(c.rate, c.rate % 1 ? 2 : 0);
    $("costRateUnit").textContent = c.currency + "/kWh";
    $("monthName").textContent = c.month_name_text || c.month_name;
    var nb = $("navCost");
    if (nb) { nb.hidden = !(c.month_cost > 0); nb.textContent = money(c.month_cost, 0); nb.title = (c.month_name_text || c.month_name) + ": " + money(c.month_cost, 0) + " " + c.currency; }
    $("monthKwh").textContent = money(c.month_kwh, 2);
    $("monthCost").textContent = money(c.month_cost, 0);
    var hint = [t("cost.block", { n: c.block, label: c.block_label_text || c.block_label })];
    if (c.block_left !== null) hint.push(t("cost.left", { kwh: money(c.block_left, 1) }));
    hint.push(c.vat_percent ? t("cost.vat_incl", { vat: nf(c.vat_percent, c.vat_percent % 1 ? 1 : 0) }) : t("cost.vat_excl"));
    hint.push(c.tariff_label_text || c.tariff_label);
    $("costHint").textContent = hint.join(" · ");

    var list = $("recentList");
    list.textContent = "";
    if (!c.recent.length) {
      var none = document.createElement("div");
      none.className = "recent-row";
      none.textContent = t("cost.none");
      list.appendChild(none);
    }
    c.recent.forEach(function (r) {
      var row = document.createElement("div");
      row.className = "recent-row";
      var left = document.createElement("span");
      var when = new Date(r.ended_at * 1000);
      left.textContent = (r.food_text || (r.food ? cap1(r.food) : t("cost.cook"))) + " ";
      var sm = document.createElement("small");
      sm.textContent = when.toLocaleString(LANG, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) +
        (r.kg ? " · " + money(r.kg, 2) + " kg" : "") +
        (r.cost_per_kg ? " · " + t("cost.per_kg", { cost: money(r.cost_per_kg, 0), cur: c.currency }) : "") +
        (r.reason ? " · " + (r.reason_text || r.reason) : "");
      left.appendChild(sm);
      var kwh = document.createElement("span");
      kwh.textContent = money(r.kwh, 3) + " kWh";
      var cost = document.createElement("b");
      cost.textContent = money(r.cost, 2) + " " + c.currency;
      row.appendChild(left); row.appendChild(kwh); row.appendChild(cost);
      list.appendChild(row);
    });
    var rc = $("readyCost");
    if (rc) {
      var kg0 = c.recent.length && c.recent[0].kg ? c.recent[0].kg : 0;
      rc.textContent = t(kg0 ? "cost.ready" : "cost.ready_nokg",
        { kg: money(kg0, 2), kwh: money(c.this_kwh, 3), cost: money(c.this_cook, 2), cur: c.currency });
    }
  }

  /* ---------- solar-cell sensor (solar intensity) ---------- */
  function renderSolar(s, dev) {
    var card = $("solarCard");
    if (!card || !s) return;
    card.dataset.level = s.level;
    var none = s.source === "NONE";                      // nothing connected: show no number at all
    $("solarVal").textContent = none ? "--" : s.w;
    $("solarLevel").textContent = s.level_text || t("solar.level." + (none ? "NONE" : s.level));
    $("solarSrc").textContent = s.source_text || t("solar.src." + s.source);
    $("solarBar").style.width = none ? "0%" : Math.min(100, s.w / 1200 * 100) + "%";
    $("solarMsg").textContent = s.message_text || s.message;
    document.querySelectorAll("[data-solar]").forEach(function (b) {
      var on = b.dataset.solar === "auto" ? s.source !== "MANUAL" : (s.source === "MANUAL" && String(s.w) === b.dataset.solar);
      b.classList.toggle("on", on);
    });
    if (dev) { $("devUrl").textContent = dev.url; $("devKey").textContent = dev.key; }
    if ($("cellMv")) {
      $("cellMv").textContent = s.mv === null || s.mv === undefined ? "--" : s.mv;
      $("cellFactor").textContent = s.factor;
      $("cellCal").textContent = t(s.calibrated ? "solar.cal" : "solar.default");
    }
  }

  /* ---------- charcoal saved vs solar energy (report every 5 trials) ---------- */
  function ccLine(parent, cls, text) {
    var d = document.createElement("div");
    if (cls) d.className = cls;
    d.textContent = text;
    parent.appendChild(d);
    return d;
  }

  function renderCharcoal(c, st) {
    if (!c || !$("ccSaved")) return;
    var tt = c.total, cur = c.currency;
    $("ccSaved").textContent = money(tt.saved, 0);
    $("ccCur").textContent = t("cc.saved_cur", { cur: cur });
    $("ccBar").style.width = (c.progress / c.per_report * 100) + "%";
    $("ccProgress").textContent = plural("cc.trials", c.trials) + " \u00b7 " + t("cc.next", { more: c.to_next });
    $("ccKwh").textContent = money(tt.kwh, 2);
    $("ccSolarCost").textContent = money(tt.solar_cost, 0);
    $("ccKg").textContent = money(tt.charcoal_kg, 2);
    $("ccCharCost").textContent = money(tt.charcoal_cost, 0);

    var box = $("ccReport"), r = c.last_report;
    box.textContent = "";
    if (!r) {
      box.textContent = plural("cc.first", c.per_report);
    } else {
      ccLine(box, "t", "\ud83c\udfc6 " + t("cc.report_h", { n: r.number, a: r.from, b: r.to }));
      ccLine(box, "", t("cc.report_solar", { kwh: money(r.kwh, 2), cost: money(r.solar_cost, 0), cur: cur }));
      ccLine(box, "", t("cc.report_char", { kg: money(r.charcoal_kg, 2), cost: money(r.charcoal_cost, 0), cur: cur }));
      ccLine(box, "s", t("cc.report_saved", { saved: money(r.saved, 0), cur: cur }));
    }
    var rr = $("readyReport");
    if (rr) {
      rr.textContent = (st && st.ready && r && c.trials > 0 && c.trials % c.per_report === 0)
        ? "\ud83c\udfc6 " + t("cc.ready", { per: c.per_report, saved: money(r.saved, 0), cur: cur })
        : "";
    }
  }

  /* ---------- amount (kg) presets: one tap per family-size amount ---------- */
  var presetKey = "";
  function buildPresets(f, kg, cooking) {
    var box = $("qtyPresets");
    if (!box || !f || !f.kg_options) return;
    var key = LANG + "|" + f.label + "|" + f.kg_options.join(",") + "|" + (cooking ? 1 : 0);
    if (key !== presetKey) {                       // rebuild only when the food (or cooking state) changes
      presetKey = key;
      box.innerHTML = "";
      f.kg_options.forEach(function (v) {
        var b = document.createElement("button");
        b.type = "button"; b.dataset.kg = v; b.disabled = !!cooking;
        b.innerHTML = nf(v, v % 1 ? 2 : 0).replace(/</g, "&lt;") + " kg" + (v === f.default_kg ? "<small>" + t("people") + "</small>" : "<small>&nbsp;</small>");
        b.addEventListener("click", function () { send("quantity", v); });
        box.appendChild(b);
      });
    }
    box.querySelectorAll("button").forEach(function (b) {
      b.classList.toggle("active", Math.abs(parseFloat(b.dataset.kg) - kg) < 0.005);
    });
  }

  /* ---------- amount (kg) + plan ---------- */
  function renderAmount(st) {
    var q = $("qtyInput");
    if (!q || st.quantity_kg === undefined) return;
    var cooking = ["PREHEAT", "BOIL", "SIMMER"].indexOf(st.state) >= 0;
    if (document.activeElement !== q) q.value = Number(st.quantity_kg).toFixed(2);
    q.disabled = cooking;
    var pf = st.foods && st.foods[st.food];
    if (st.energy_cap) ENERGY_CAP = st.energy_cap;
    buildPresets(pf, st.quantity_kg, cooking);
    $("qtyBtn").disabled = cooking;
    var c = st.cost, f = st.foods && st.foods[st.food];
    if (!c) return;
    var P = {
      food: st.food_text || (f ? f.label : ""), kg: nf(st.quantity_kg, 2), need: money(st.energy_budget, 2),
      cap: money(st.energy_cap, 2), cost: money(c.plan_cost, 0), cur: c.currency,
      min: Math.round(st.plan_minutes), water: money(st.water_litres, 2)
    };
    var pl = $("planLine"), line;
    if (st.over_cap) {
      P.pct = Math.round(st.cap_fraction * 100); P.batches = st.batches_needed; P.max = nf(f.max_kg, 2);
      line = t("plan.over", P);
    } else if (c.plan_cost_per_kg) {
      P.perkg = money(c.plan_cost_per_kg, 0);
      line = t("plan.ok", P);
    } else {
      line = t("plan.ok_nokg", P);
    }
    pl.textContent = line;
    pl.classList.toggle("warn", !!st.over_cap);
  }

  /* ---------- battery state of charge ---------- */
  function renderBattery(b, st) {
    var card = $("batteryCard");
    if (!card || !b) return;
    var has = !!b.has_reading, plan = b.plan || {};
    var cooking = st && ["PREHEAT", "BOIL", "SIMMER"].indexOf(st.state) >= 0;
    card.dataset.status = has ? b.status : "NONE";
    $("batStatus").textContent = has ? (b.status_text || t("battery.status." + b.status)) : "--";
    $("batPct").textContent = has ? nf(b.soc, 0) : "--";
    $("batBar").style.width = (has ? Math.max(0, Math.min(100, b.soc)) : 0) + "%";
    $("batGauge").setAttribute("aria-valuenow", has ? Math.round(b.soc) : 0);
    var res = b.reserve ? b.reserve.pct : 20;
    $("batReserve").style.left = res + "%";
    $("batReserveLbl").style.left = res + "%";
    $("batReserveLbl").textContent = t("battery.reserve", { pct: nf(res, 0) });
    if (has) {
      var when = new Date(b.reading_at * 1000).toLocaleString(LANG, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
      $("batLast").textContent = b.current === null || b.current === undefined
        ? t("battery.last", { v: nf(b.voltage, 2), time: when })
        : t("battery.last_amps", { v: nf(b.voltage, 2), a: nf(b.current, 1), time: when });
      $("batStored").textContent = nf(b.stored_kwh, 3) + " kWh \u00b7 " + t("battery.of", { cap: nf(b.capacity.kwh, 2) });
      $("batUsable").textContent = nf(b.usable_kwh, 3) + " kWh";
    } else {
      $("batLast").textContent = t("battery.none");
      $("batStored").textContent = "--";
      $("batUsable").textContent = "--";
    }
    $("batNeedLbl").textContent = t(cooking ? "battery.need_left" : "battery.need");
    $("batNeed").textContent = nf(plan.need_kwh || 0, 3) + " kWh";
    var v = $("batVerdict");
    if (has && plan.verdict) {
      var text = plan.verdict_text || t("battery.verdict." + plan.verdict, { pct: nf(plan.covers_pct, 0) });
      if (plan.cooks_left !== null && plan.cooks_left !== undefined) text += " " + plural("battery.cooks_left", plan.cooks_left);
      v.textContent = text; v.dataset.verdict = plan.verdict;
    } else { v.textContent = ""; v.dataset.verdict = ""; }
    var nb = $("navBat");
    if (nb) {
      nb.hidden = !has;
      if (has) { nb.textContent = nf(b.soc, 0) + "%"; nb.dataset.status = b.status; nb.title = $("batStatus").textContent; }
    }
  }

  function checkBattery() {
    var vTxt = $("batV").value.trim().replace(",", "."), aTxt = $("batA").value.trim().replace(",", ".");
    if (!vTxt) { toast("\u26a0 " + t("battery.v_first"), true); return; }
    var volts = Number(vTxt);
    if (!isFinite(volts)) { toast("\u26a0 " + t("battery.v_bad"), true); return; }
    if (aTxt) {
      var amps = Number(aTxt);
      if (!isFinite(amps)) { toast("\u26a0 " + t("battery.a_bad"), true); return; }
      send("battery", { voltage: volts, current: amps });
    } else {
      send("battery", volts);
    }
    $("batV").value = "";
  }

  /* ---------- render ---------- */
  function render(st) {
    lastState = st;
    renderCost(st.cost);
    renderAmount(st);
    renderSolar(st.solar, st.device);
    renderCharcoal(st.charcoal, st);
    renderBattery(st.battery, st);

    $("temp").textContent = nf(st.temperature, 1); $("temp").dataset.v = st.temperature;      // data-v = plain number for the visual layer
    $("energy").textContent = nf(st.energy, 3); $("energy").dataset.v = st.energy;
    $("power").textContent = Math.round(st.power); $("power").dataset.v = st.power;
    $("timer").textContent = fmtTime(st.remaining);

    $("tempBar").style.width = Math.min(100, st.temperature / 130 * 100) + "%";
    $("energyBar").style.width = st.energy_pct + "%";
    $("powerBar").style.width = st.power + "%";
    $("progBar").style.width = (st.progress * 100) + "%";

    var sb = $("stateBadge");
    sb.textContent = st.state_text || t("state." + st.state);
    sb.dataset.state = st.state;                                   // the visual layer reads this, never the text
    sb.className = "badge rounded-pill state-badge st-" + st.state;
    $("modeBadge").textContent = st.mode_text || t("mode." + st.mode);
    var fn = $("foodNow");
    if (fn && FOODS[st.food]) fn.textContent = FOODS[st.food].icon + " " + (st.food_text || t("food." + st.food));
    document.querySelectorAll("#foodRow [data-food]").forEach(function (c) {
      var pf = st.foods && st.foods[c.dataset.food];
      if (pf) c.dataset.m = pf.kind_text || t(pf.pressure ? "kind.pressure" : "kind.open");
    });

    document.querySelectorAll("[data-food]").forEach(function (c) { c.classList.toggle("on", c.dataset.food === st.food); });
    document.querySelectorAll("[data-mode]").forEach(function (c) { c.classList.toggle("on", c.dataset.mode === st.mode); });

    $("pressureTxt").textContent = st.pressure ? t("pressure.on") : t("pressure.off");
    $("pressureBtn").classList.toggle("on", !!st.pressure);

    // sliders follow the server unless the user is dragging one
    if (document.activeElement !== $("powerSlider")) {
      $("powerSlider").value = Math.round(st.power);
      $("powerVal").textContent = Math.round(st.power) + "%";
    }
    if (document.activeElement !== $("tempSlider")) {
      $("tempSlider").value = Math.round(st.target_temp);
      $("tempVal").textContent = Math.round(st.target_temp) + "°";
    }
    if (document.activeElement !== $("speedSlider")) {
      $("speedSlider").value = Math.round(st.sim_speed);
      $("speedVal").textContent = Math.round(st.sim_speed) + "x";
    }

    if (st.links && st.links.lan) {
      $("lanUrl").textContent = st.links.lan;
      var q = $("qrImg");
      if (!q.dataset.set) {
        q.src = QR_URL + "?url=" + encodeURIComponent(st.links.lan);
        q.dataset.set = "1";
      }
    }

    if (!SIMPLE && HAS_CHART) drawCharts(st.history || []);

    if (st.ready && !readyShown) {
      readyShown = true;
      var r = st.ready_reason;
      var rt = st.ready_reason_text || r || t("ready.default");
      $("readyReason").textContent = cap1(rt) + ".";
      readyModal.show();
      if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
    }
    if (!st.ready) readyShown = false;
  }

  /* ---------- polling ---------- */
  function setOnline(on) {
    $("netDot").className = "bi bi-circle-fill me-1 " + (on ? "text-success" : "text-danger");
    $("netTxt").textContent = t(on ? "net.live" : "net.offline");
  }

  /* One poll at a time: the next one is scheduled only after the previous answer arrived, and never sooner
     than the last answer took. With a slow connection or a far-away database the page therefore slows down
     by itself instead of piling up requests (which made every button wait behind them). */
  var pollTimer = null, pollBusy = false, lastCmdDone = 0;
  function schedulePoll(ms) { clearTimeout(pollTimer); pollTimer = setTimeout(poll, ms); }
  function poll() {
    clearTimeout(pollTimer);
    if (document.hidden) { schedulePoll(POLL_MS * 4); return; }   // save phone battery
    if (pollBusy) return;
    pollBusy = true;
    var t0 = Date.now();
    fetch(STATE_URL, { cache: "no-store", credentials: "same-origin" })
      .then(function (r) {
        if (r.status === 401) { location.reload(); throw new Error("login required"); }
        return r.json();
      })
      .then(function (j) {
        if (j && j.ok === false) throw new Error(j.error);
        if (t0 >= lastCmdDone && !busyUI()) render(j);   // never overwrite a press that is still being saved
        setOnline(true); pollFails = 0;
      })
      .catch(function (e) { if (window.console) console.warn("state poll failed:", e); if (++pollFails >= 3) setOnline(false); })
      .then(function () {
        pollBusy = false;
        schedulePoll(Math.max(POLL_MS, Math.min(4000, Date.now() - t0)));
      });
  }

  /* ---------- init ---------- */
  function init() {
    buildChips();

    document.querySelectorAll("[data-solar]").forEach(function (b) {
      b.addEventListener("click", function () { send("solar", b.dataset.solar); });
    });
    if ($("calBtn")) {
      var doCal = function () {
        var v = $("calRef").value.trim();
        if (!v) { toast("\u26a0 " + t("toast.cal_need"), true); return; }
        send("solar_cal", v);
      };
      $("calBtn").addEventListener("click", doCal);
      $("calRef").addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); doCal(); } });
      $("calReset").addEventListener("click", function () { send("solar_cal", "default"); });
    }
    document.querySelectorAll("[data-copy]").forEach(function (b) {
      b.addEventListener("click", function () {
        var txt = $(b.dataset.copy).textContent;
        if (navigator.clipboard) navigator.clipboard.writeText(txt).then(function () { toast("\u2713 " + t("toast.copied")); });
      });
    });

    $("startBtn").addEventListener("click", function () { send("start"); });
    $("stopBtn").addEventListener("click", function () { send("stop"); });
    $("resetBtn").addEventListener("click", function () { send("reset"); });
    $("pressureBtn").addEventListener("click", function () {
      send("pressure", !(lastState && lastState.pressure));
    });

    [["powerSlider", "powerVal", "%", "power"],
     ["tempSlider", "tempVal", "°", "target"],
     ["speedSlider", "speedVal", "x", "speed"]].forEach(function (a) {
      var s = $(a[0]);
      s.addEventListener("input", function () { $(a[1]).textContent = s.value + a[2]; });
      s.addEventListener("change", function () { send(a[3], Number(s.value)); s.blur(); });
    });

    function setAmount() {
      var q = $("qtyInput"), v = parseFloat(String(q.value).replace(",", "."));
      if (!isFinite(v) || v < 0.05 || v > 100) { toast("⚠ " + t("toast.amount_range"), true); return; }
      send("quantity", v);
    }
    $("qtyBtn").addEventListener("click", setAmount);
    $("qtyInput").addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); setAmount(); } });
    $("qtyInput").addEventListener("change", setAmount);

    if ($("batCheck")) {
      $("batCheck").addEventListener("click", checkBattery);
      $("batV").addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); checkBattery(); } });
      $("batA").addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); checkBattery(); } });
      $("batClear").addEventListener("click", function () { send("battery_clear"); });
    }

    if (SIMPLE || !HAS_CHART) {
      $("charts").classList.add("d-none");
      if (SIMPLE) $("simpleNote").classList.remove("d-none");
    } else {
      var cv = function (n, fb) { return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb; };
      makeChart("tempChart", cv("--flame", "#9c3b22"), 20, 130);
      makeChart("energyChart", cv("--sun", "#b3822a"), 0, ENERGY_CAP);
      makeChart("powerChart", cv("--leaf", "#2f6b4f"), 0, 100);
    }

    document.addEventListener("visibilitychange", function () { if (!document.hidden) poll(); });

    poll();

    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register(SW_URL).catch(function () {});
    }
  }

  init();
})();
