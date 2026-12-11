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

  var FOODS = {
    beans:   { label: "Beans",   icon: "🫘" },
    maize:   { label: "Maize",   icon: "🌽" },
    cassava: { label: "Cassava", icon: "🍠" },
    rice:    { label: "Rice",    icon: "🍚" },
    potato:  { label: "Potato",  icon: "🥔" }
  };
  var MODES = ["AUTO", "MANUAL", "SEMI"];

  var readyModal = new bootstrap.Modal($("readyModal"));
  var toastEl = $("toast");
  var toastObj = new bootstrap.Toast(toastEl, { delay: 2000 });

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
      b.innerHTML = '<span class="ic">' + FOODS[k].icon + "</span>" + FOODS[k].label;
      b.addEventListener("click", function () { send("food", k); });
      fr.appendChild(b);
    });
    var mr = $("modeRow");
    MODES.forEach(function (m) {
      var b = document.createElement("button");
      b.className = "chip"; b.dataset.mode = m; b.textContent = m;
      b.addEventListener("click", function () { send("mode", m); });
      mr.appendChild(b);
    });
  }

  function setBusy(b) {
    ["startBtn", "stopBtn", "resetBtn", "pressureBtn"].forEach(function (id) { $(id).disabled = b; });
    document.querySelectorAll(".chip").forEach(function (c) { c.disabled = b; });
  }

  /* ---------- commands ---------- */
  function send(cmd, value) {
    if (inflight) return;
    inflight = true; setBusy(true);
    fetch(COMMAND_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": CSRF },
      credentials: "same-origin",
      body: JSON.stringify({ command: cmd, value: value })
    }).then(function (r) {
      if (r.status === 401) { location.reload(); }   // session expired -> login page
      return r.json().then(function (j) { return { ok: r.ok, j: j }; });
    }).then(function (res) {
      if (!res.ok || res.j.ok === false) throw new Error(res.j.error || "request failed");
      toast("✓ " + (res.j.message || cmd));
      if (res.j.state) render(res.j);
    }).catch(function (e) {
      toast("⚠ " + e.message, true);
      poll();
    }).then(function () {
      inflight = false; setBusy(false);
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
          y: { min: min, max: max, ticks: { color: "#8b8ba7", maxTicksLimit: 3, font: { size: 9 } },
               grid: { color: "rgba(255,255,255,.06)" }, border: { display: false } }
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
      $("cTemp").textContent = l.temp.toFixed(1) + "°";
      $("cEnergy").textContent = l.energy.toFixed(3);
      $("cPower").textContent = Math.round(l.power) + "%";
    }
  }

  /* ---------- cost (REG tariff) ---------- */
  function money(v, d) {
    return Number(v).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });
  }

  function renderCost(c) {
    if (!c || !$("costNow")) return;
    $("costNow").textContent = money(c.this_cook, 2);
    $("costCur").textContent = c.currency + (c.live ? " so far this cook" : " last cook");
    $("costRate").textContent = money(c.rate, c.rate % 1 ? 2 : 0);
    $("costRateUnit").textContent = c.currency + "/kWh";
    $("monthName").textContent = c.month_name;
    $("monthKwh").textContent = money(c.month_kwh, 2);
    $("monthCost").textContent = money(c.month_cost, 0);
    var hint = "Block " + c.block + " (" + c.block_label + ")";
    if (c.block_left !== null) hint += " · " + money(c.block_left, 1) + " kWh left at this rate";
    hint += " · " + (c.vat_percent ? "incl. " + c.vat_percent + "% VAT" : "excl. VAT") + " · " + c.tariff_label;
    $("costHint").textContent = hint;

    var list = $("recentList");
    list.textContent = "";
    if (!c.recent.length) {
      var none = document.createElement("div");
      none.className = "recent-row";
      none.textContent = "No finished cooks yet.";
      list.appendChild(none);
    }
    c.recent.forEach(function (r) {
      var row = document.createElement("div");
      row.className = "recent-row";
      var left = document.createElement("span");
      var when = new Date(r.ended_at * 1000);
      left.textContent = (r.food ? r.food.charAt(0).toUpperCase() + r.food.slice(1) : "Cook") + " ";
      var sm = document.createElement("small");
      sm.textContent = when.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) +
        (r.kg ? " · " + money(r.kg, 2) + " kg" : "") +
        (r.cost_per_kg ? " · " + money(r.cost_per_kg, 0) + " " + c.currency + "/kg" : "") +
        (r.reason ? " · " + r.reason : "");
      left.appendChild(sm);
      var kwh = document.createElement("span");
      kwh.textContent = money(r.kwh, 3) + " kWh";
      var cost = document.createElement("b");
      cost.textContent = money(r.cost, 2) + " " + c.currency;
      row.appendChild(left); row.appendChild(kwh); row.appendChild(cost);
      list.appendChild(row);
    });
    var rc = $("readyCost");
    if (rc) rc.textContent = "This cook: " + (c.recent.length && c.recent[0].kg ? money(c.recent[0].kg, 2) + " kg, " : "") +
      money(c.this_kwh, 3) + " kWh = " + money(c.this_cook, 2) + " " + c.currency;
  }

  /* ---------- pyranometer (solar intensity) ---------- */
  function renderSolar(s, dev) {
    var card = $("solarCard");
    if (!card || !s) return;
    card.dataset.level = s.level;
    $("solarVal").textContent = s.w;
    $("solarLevel").textContent = s.level;
    $("solarSrc").textContent = s.source === "SENSOR" ? "live sensor" : s.source === "MANUAL" ? "test value" : "simulated sun";
    $("solarBar").style.width = Math.min(100, s.w / 1200 * 100) + "%";
    $("solarMsg").textContent = s.message;
    document.querySelectorAll("[data-solar]").forEach(function (b) {
      var on = b.dataset.solar === "auto" ? s.source !== "MANUAL" : (s.source === "MANUAL" && String(s.w) === b.dataset.solar);
      b.classList.toggle("on", on);
    });
    if (dev) { $("devUrl").textContent = dev.url; $("devKey").textContent = dev.key; }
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
    var t = c.total, cur = c.currency;
    $("ccSaved").textContent = money(t.saved, 0);
    $("ccCur").textContent = cur + " charcoal saved so far";
    $("ccBar").style.width = (c.progress / c.per_report * 100) + "%";
    $("ccProgress").textContent = c.trials + " trial" + (c.trials === 1 ? "" : "s") + " done \u00b7 next report after " + c.to_next + " more";
    $("ccKwh").textContent = money(t.kwh, 2);
    $("ccSolarCost").textContent = money(t.solar_cost, 0);
    $("ccKg").textContent = money(t.charcoal_kg, 2);
    $("ccCharCost").textContent = money(t.charcoal_cost, 0);

    var box = $("ccReport"), r = c.last_report;
    box.textContent = "";
    if (!r) {
      box.textContent = "Finish " + c.per_report + " cooks to get the first charcoal-savings report.";
    } else {
      ccLine(box, "t", "\ud83c\udfc6 Report #" + r.number + " \u00b7 trials " + r.from + "\u2013" + r.to);
      ccLine(box, "", "Solar energy used: " + money(r.kwh, 2) + " kWh (worth " + money(r.solar_cost, 0) + " " + cur + " at the REG tariff)");
      ccLine(box, "", "Charcoal it replaces: " + money(r.charcoal_kg, 2) + " kg (" + money(r.charcoal_cost, 0) + " " + cur + ")");
      ccLine(box, "s", "Charcoal cost saved: " + money(r.saved, 0) + " " + cur);
    }
    var rr = $("readyReport");
    if (rr) {
      rr.textContent = (st && st.ready && r && c.trials > 0 && c.trials % c.per_report === 0)
        ? "\ud83c\udfc6 " + c.per_report + "-trial report ready: charcoal saved " + money(r.saved, 0) + " " + cur + " over the last " + c.per_report + " cooks."
        : "";
    }
  }

  /* ---------- amount (kg) presets: one tap per family-size amount ---------- */
  var presetKey = "";
  function buildPresets(f, kg, cooking) {
    var box = $("qtyPresets");
    if (!box || !f || !f.kg_options) return;
    var key = f.label + "|" + f.kg_options.join(",") + "|" + (cooking ? 1 : 0);
    if (key !== presetKey) {                       // rebuild only when the food (or cooking state) changes
      presetKey = key;
      box.innerHTML = "";
      f.kg_options.forEach(function (v) {
        var b = document.createElement("button");
        b.type = "button"; b.dataset.kg = v; b.disabled = !!cooking;
        b.innerHTML = v + " kg" + (v === f.default_kg ? "<small>5\u20136 people</small>" : "<small>&nbsp;</small>");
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
    var line = (f ? f.label + ", " : "") + Number(st.quantity_kg).toFixed(2) + " kg: ";
    var line2 = Math.round(st.plan_minutes) + " min, add " + money(st.water_litres, 2) + " L water.";
    var pl = $("planLine");
    if (st.over_cap) {
      line += "needs about " + money(st.energy_budget, 2) + " kWh, more than the " + money(st.energy_cap, 2) +
        " kWh cap. The cooker would stop at the cap (about " + Math.round(st.cap_fraction * 100) +
        "% cooked, up to " + money(c.plan_cost, 0) + " " + c.currency + "). Cook it in " + st.batches_needed +
        " batches of up to " + f.max_kg.toFixed(2) + " kg instead.";
    } else {
      line += "about " + money(st.energy_budget, 2) + " kWh, " + money(c.plan_cost, 0) + " " + c.currency;
      if (c.plan_cost_per_kg) line += " (" + money(c.plan_cost_per_kg, 0) + " " + c.currency + "/kg)";
      line += ", " + line2;
    }
    pl.textContent = line;
    pl.classList.toggle("warn", !!st.over_cap);
  }

  /* ---------- render ---------- */
  function render(st) {
    lastState = st;
    renderCost(st.cost);
    renderAmount(st);
    renderSolar(st.solar, st.device);
    renderCharcoal(st.charcoal, st);

    $("temp").textContent = st.temperature.toFixed(1);
    $("energy").textContent = st.energy.toFixed(3);
    $("power").textContent = Math.round(st.power);
    $("timer").textContent = fmtTime(st.remaining);

    $("tempBar").style.width = Math.min(100, st.temperature / 130 * 100) + "%";
    $("energyBar").style.width = st.energy_pct + "%";
    $("powerBar").style.width = st.power + "%";
    $("progBar").style.width = (st.progress * 100) + "%";

    var sb = $("stateBadge");
    sb.textContent = st.state;
    sb.className = "badge rounded-pill state-badge st-" + st.state;
    $("modeBadge").textContent = st.mode;

    document.querySelectorAll("[data-food]").forEach(function (c) { c.classList.toggle("on", c.dataset.food === st.food); });
    document.querySelectorAll("[data-mode]").forEach(function (c) { c.classList.toggle("on", c.dataset.mode === st.mode); });

    $("pressureTxt").textContent = st.pressure ? "on" : "off";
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

    if (!SIMPLE) drawCharts(st.history || []);

    if (st.ready && !readyShown) {
      readyShown = true;
      var r = st.ready_reason;
      $("readyReason").textContent = r ? r.charAt(0).toUpperCase() + r.slice(1) + "." : "Cook complete.";
      readyModal.show();
      if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
    }
    if (!st.ready) readyShown = false;
  }

  /* ---------- polling ---------- */
  function setOnline(on) {
    $("netDot").className = "bi bi-circle-fill me-1 " + (on ? "text-success" : "text-danger");
    $("netTxt").textContent = on ? "live" : "offline";
  }

  function poll() {
    if (document.hidden) return;   // save phone battery
    fetch(STATE_URL, { cache: "no-store", credentials: "same-origin" })
      .then(function (r) {
        if (r.status === 401) { location.reload(); throw new Error("login required"); }
        return r.json();
      })
      .then(function (j) { if (j && j.ok === false) throw new Error(j.error); render(j); setOnline(true); pollFails = 0; })
      .catch(function () { if (++pollFails >= 3) setOnline(false); });
  }

  /* ---------- init ---------- */
  function init() {
    buildChips();

    document.querySelectorAll("[data-solar]").forEach(function (b) {
      b.addEventListener("click", function () { send("solar", b.dataset.solar); });
    });
    document.querySelectorAll("[data-copy]").forEach(function (b) {
      b.addEventListener("click", function () {
        var txt = $(b.dataset.copy).textContent;
        if (navigator.clipboard) navigator.clipboard.writeText(txt).then(function () { toast("\u2713 Copied"); });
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
      if (!isFinite(v) || v < 0.05 || v > 100) { toast("⚠ Enter an amount from 0.05 to 100 kg", true); return; }
      send("quantity", v);
    }
    $("qtyBtn").addEventListener("click", setAmount);
    $("qtyInput").addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); setAmount(); } });
    $("qtyInput").addEventListener("change", setAmount);

    if (SIMPLE) {
      $("charts").classList.add("d-none");
      $("simpleNote").classList.remove("d-none");
    } else {
      makeChart("tempChart", "#e94560", 20, 130);
      makeChart("energyChart", "#f1c40f", 0, ENERGY_CAP);
      makeChart("powerChart", "#2ecc71", 0, 100);
    }

    document.addEventListener("visibilitychange", function () { if (!document.hidden) poll(); });

    poll();
    setInterval(poll, POLL_MS);

    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register(SW_URL).catch(function () {});
    }
  }

  init();
})();
