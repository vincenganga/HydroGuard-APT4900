/* HydroGuard dashboard: plain JavaScript, no build step, no external scripts.
 *
 * Sign-in: Cognito hosted UI, authorization code + PKCE (the page keeps no secret).
 * The ID token (carries cognito:groups) is sent as the Authorization header; API Gateway
 * validates it and the API Lambda checks the group. Page content is written with
 * textContent only (never innerHTML). Everything shown is public configuration or API data. */
(function () {
  "use strict";

  var cfg = window.HYDROGUARD_CONFIG;
  var KEY = "hydroguard.session";      // { idToken, exp }
  var PKCE = "hydroguard.pkce";        // { verifier, state } while signing in
  var REFRESH_MS = 5 * 60 * 1000;     // a new reading arrives every 5 minutes; fewer calls = lower API cost
  var $ = function (id) { return document.getElementById(id); };
  var role = null;                     // "responders" | "viewers" | null
  var bounds = { min: null, max: null };
  var expiredSeen = false;             // a stored session ran out: say "Sign in again", not a first-time welcome

  // ---------- small helpers ----------
  function show(id, on) { $(id).hidden = !on; }
  function banner(text, retry) {
    $("banner-text").textContent = text || "";
    show("banner-retry", !!(text && retry));
    show("banner", !!text);
  }
  function el(tag, text, cls) {
    var node = document.createElement(tag);
    if (text !== undefined && text !== null) { node.textContent = text; }
    if (cls) { node.className = cls; }
    return node;
  }
  function fmtTime(iso) { return iso ? iso.replace("T", " ").replace(/\.\d+Z$/, "").replace("Z", "") + " UTC" : "--"; }
  function fmtAge(sec) {
    if (sec === null || sec === undefined) { return null; }
    if (sec < 60) { return sec + " s"; }
    var min = Math.floor(sec / 60);
    if (min < 60) { return min + " min"; }
    var h = Math.floor(min / 60), m = min % 60;
    if (h < 24) { return h + " h " + (m < 10 ? "0" : "") + m + " min"; }
    return Math.floor(h / 24) + " d " + (h % 24) + " h";
  }
  function fmtM(text) { return text === null || text === undefined ? "--" : text + " m"; }

  // ---------- PKCE ----------
  function b64url(bytes) {
    var s = "";
    for (var i = 0; i < bytes.length; i++) { s += String.fromCharCode(bytes[i]); }
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  function randomString(n) {
    var a = new Uint8Array(n);
    crypto.getRandomValues(a);
    return b64url(a);
  }
  function redirectUri() { return window.location.origin + "/"; }

  function startSignIn() {
    var verifier = randomString(48), state = randomString(16);
    sessionStorage.setItem(PKCE, JSON.stringify({ verifier: verifier, state: state }));
    crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)).then(function (digest) {
      var params = new URLSearchParams({
        response_type: "code", client_id: cfg.clientId, redirect_uri: redirectUri(), scope: "openid",
        state: state, code_challenge: b64url(new Uint8Array(digest)), code_challenge_method: "S256"
      });
      window.location.assign("https://" + cfg.hostedUiDomain + "/oauth2/authorize?" + params.toString());
    });
  }

  function finishSignIn(code, state) {
    var saved = JSON.parse(sessionStorage.getItem(PKCE) || "null");
    sessionStorage.removeItem(PKCE);
    history.replaceState(null, "", redirectUri());          // remove ?code=...&state=... from the address bar
    if (!saved || saved.state !== state) { banner("Sign-in could not be verified. Please sign in again."); return Promise.resolve(false); }
    var body = new URLSearchParams({
      grant_type: "authorization_code", client_id: cfg.clientId, code: code,
      redirect_uri: redirectUri(), code_verifier: saved.verifier
    });
    return fetch("https://" + cfg.hostedUiDomain + "/oauth2/token", {
      method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body: body.toString()
    }).then(function (r) { return r.ok ? r.json() : Promise.reject(new Error("token")); })
      .then(function (t) {
        var claims = parseJwt(t.id_token);
        sessionStorage.setItem(KEY, JSON.stringify({ idToken: t.id_token, exp: claims.exp }));
        return true;
      }).catch(function () { banner("Sign-in failed. Please try again."); return false; });
  }

  function parseJwt(token) {            // display only: API Gateway does the real validation
    try {
      var part = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
      return JSON.parse(atob(part + "===".slice((part.length + 3) % 4)));
    } catch (e) { return {}; }
  }
  function session() {
    var s = JSON.parse(sessionStorage.getItem(KEY) || "null");
    if (!s || !s.exp || s.exp * 1000 < Date.now() + 15000) { if (s) { expiredSeen = true; } sessionStorage.removeItem(KEY); return null; }
    return s;
  }
  function signOut() {
    sessionStorage.removeItem(KEY);
    var params = new URLSearchParams({ client_id: cfg.clientId, logout_uri: redirectUri() });
    window.location.assign("https://" + cfg.hostedUiDomain + "/logout?" + params.toString());
  }

  // ---------- API ----------
  function api(path, options) {
    var s = session();
    if (!s) { return Promise.reject({ status: 401 }); }
    options = options || {};
    var headers = { Authorization: s.idToken };
    if (options.body) { headers["Content-Type"] = "application/json"; }
    return fetch(cfg.apiUrl + path, { method: options.method || "GET", headers: headers, body: options.body })
      .then(function (r) {
        return r.text().then(function (text) {
          var data = null;
          try { data = text ? JSON.parse(text) : null; } catch (e) { /* not JSON */ }
          if (!r.ok) { return Promise.reject({ status: r.status, data: data }); }
          return data;
        });
      });
  }
  function handleApiError(err) {
    if (err && err.status === 401) { sessionStorage.removeItem(KEY); showSignIn("expired"); return; }
    if (err && err.status === 403) { banner("Your account does not have access to this."); return; }
    var when = lastLoaded ? " Showing data from " + clock(lastLoaded) + "." : "";
    if (err && err.status === 503) { banner("The service is busy." + when + " It will retry automatically.", true); }
    else { banner("Could not load data." + when + " It will retry automatically in 5 minutes.", true); }
    if (!lastLoaded) { showLoadError(); }
  }
  function showLoadError() {                 // nothing loaded yet: say so instead of "Loading..." forever
    setHero("error");
    var svg = $("chart");
    while (svg.firstChild) { svg.removeChild(svg.firstChild); }
    svgNode(svg, "text", { x: CW / 2, y: CH / 2, "text-anchor": "middle", class: "empty-hint" }, "Readings could not be loaded.");
    $("alerts-empty").textContent = "Alert history could not be loaded.";
    show("alerts-empty", true);
    if (!bounds.min) { $("bounds").textContent = "unavailable until the data loads"; }
  }

  // ---------- rendering ----------
  // Status is always shown as words and an icon shape, never by colour alone.
  var STATES = {
    breach:  { label: "DANGER", icon: "!", detail: "The water level is at or above the danger threshold. Alerts go to subscribers automatically." },
    normal:  { label: "Normal", icon: "✓", detail: "The water level is below the danger threshold." },
    stale:   { label: "No current data", icon: "?", detail: "No recent reading. The values below may be out of date." },
    no_data: { label: "No data", icon: "–", detail: "No readings have been stored yet." },
    loading: { label: "Loading", icon: "…", detail: "Fetching the latest reading…" },
    error:   { label: "Unavailable", icon: "×", detail: "The latest reading could not be loaded." }
  };
  var latestAge = null;     // { ageSec, at } for the "updated N min ago" ticker (text only, no API calls)

  function setHero(state) {
    var info = STATES[state] || STATES.no_data;
    $("hero").className = "hero state-" + state;
    $("hero").setAttribute("aria-busy", state === "loading" ? "true" : "false");
    $("status").className = "state-label " + state;
    $("status").textContent = info.label;
    $("status-icon").textContent = info.icon;
    $("status-detail").textContent = info.detail;
  }
  function clock(ms) { return new Date(ms).toISOString().slice(11, 16) + " UTC"; }
  function shortTime(iso) {
    var t = Date.parse(iso);
    if (isNaN(t)) { return "--"; }
    var d = new Date(t), months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    return d.getUTCDate() + " " + months[d.getUTCMonth()] + ", " + d.toISOString().slice(11, 16) + " UTC";
  }
  function relAge(sec) { var a = fmtAge(sec); return a === null ? "time unknown" : a === "0 s" || sec < 30 ? "just now" : a + " ago"; }
  function tickAge() {
    if (!latestAge) { return; }
    $("age").textContent = relAge(latestAge.ageSec + Math.floor((Date.now() - latestAge.at) / 1000));
  }

  function renderLatest(d) {
    var state = d.status === "breach" || d.status === "normal" || d.status === "stale" ? d.status : "no_data";
    setHero(state);
    $("level").textContent = d.reading ? fmtM(d.reading.level_m) : "--";
    $("threshold").textContent = fmtM(d.threshold_m);
    $("level-time").textContent = d.reading ? shortTime(d.reading.timestamp) : "No readings yet";
    var margin = "";
    if (d.reading && d.threshold_m !== null && d.threshold_m !== undefined) {
      var diff = Math.round((parseFloat(d.reading.level_m) - parseFloat(d.threshold_m)) * 100) / 100;
      margin = diff > 0 ? diff.toFixed(2) + " m above threshold" : diff < 0 ? (-diff).toFixed(2) + " m below threshold" : "exactly at the threshold";
    }
    $("margin").textContent = margin;
    latestAge = d.reading && d.age_seconds !== null && d.age_seconds !== undefined ? { ageSec: d.age_seconds, at: Date.now() } : null;
    $("age").textContent = d.reading ? (latestAge ? relAge(d.age_seconds) : "time unknown") : "--";
    // Passive health indicator: an old reading is never shown as Normal.
    var stale = $("stale");
    if (d.status === "stale") {
      var age = fmtAge(d.age_seconds);
      stale.textContent = "Data is stale: last reading " + (age ? age + " ago" : "time unknown")
        + (d.stale_after_minutes ? " (more than " + d.stale_after_minutes + " min)" : "") + "."
        + (d.last_status === "breach" ? " The last reading was at or above the danger threshold." : "");
    }
    show("stale", d.status === "stale");
  }

  // ---------- chart (plain SVG) ----------
  var NS = "http://www.w3.org/2000/svg", CW = 720, CH = 320, PL = 62, PR = 18, PT = 20, PB = 62;
  var lastChart = null;      // the last data drawn, so a resize can redraw at the new size
  var chart = null;          // { pts, x, y, thr, sel } for hover, tap and keyboard
  var FEW = 12;              // fewer readings than this, all within 6 hours: scale the x-axis to their span
                             // (the title stays "last 24 hours" and the note says it is zoomed)
  var STEPS_MIN = [5, 10, 15, 30, 60, 120, 180, 240, 360];

  function svgNode(parent, name, attrs, text) {
    var n = document.createElementNS(NS, name);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (text !== undefined && text !== null) { n.textContent = text; }
    parent.appendChild(n);
    return n;
  }
  function hhmm(t) { return new Date(t).toISOString().slice(11, 16); }

  function chartDomain(pts, now) {
    var winStart = now - 24 * 3600 * 1000;
    var first = pts[0].t, last = pts[pts.length - 1].t;
    if (pts.length >= FEW || last - first > 6 * 3600 * 1000) { return { t0: winStart, t1: now, zoomed: false }; }
    var span = Math.max(last - first, 20 * 60 * 1000);           // never narrower than 20 minutes
    var pad = Math.max(span * 0.15, 3 * 60 * 1000), mid = (first + last) / 2;
    var t0 = Math.max(winStart, Math.min(first - pad, mid - span / 2 - pad));
    var t1 = Math.min(now + 60000, Math.max(last + pad, mid + span / 2 + pad));
    return { t0: t0, t1: t1, zoomed: true };
  }

  function sizeChart(svg) {
    // The viewBox follows the on-screen width, so text stays readable on a 360 px phone.
    var w = svg.getBoundingClientRect ? svg.getBoundingClientRect().width : 0;
    CW = w > 0 ? Math.round(Math.max(320, Math.min(760, w))) : 720;
    CH = CW < 520 ? 280 : 320;
    PL = CW < 520 ? 50 : 62;
    svg.setAttribute("viewBox", "0 0 " + CW + " " + CH);
  }

  function renderChart(readings, thresholdText) {
    var svg = $("chart");
    lastChart = { readings: readings, thresholdText: thresholdText };
    while (svg.firstChild) { svg.removeChild(svg.firstChild); }
    sizeChart(svg);
    chart = null;
    hideTip();
    var now = Date.now(), winStart = now - 24 * 3600 * 1000;
    var pts = readings.slice().reverse().map(function (r) { return { t: Date.parse(r.timestamp), v: parseFloat(r.level_m), ts: r.timestamp, text: r.level_m }; })
      .filter(function (p) { return p.t >= winStart && p.t <= now + 60000; })   // a real 24-hour window
      .sort(function (a, b) { return a.t - b.t; });
    var note = $("chart-note");
    if (pts.length === 0) {
      note.textContent = "";
      svgNode(svg, "text", { x: CW / 2, y: CH / 2 - 8, "text-anchor": "middle", class: "empty-title" }, "No readings in the last 24 hours");
      svgNode(svg, "text", { x: CW / 2, y: CH / 2 + 18, "text-anchor": "middle", class: "empty-hint" }, "Readings appear here when the 5-minute schedule runs or a test reading is sent.");
      return;
    }
    var thr = parseFloat(thresholdText);
    var hi = Math.max.apply(null, pts.map(function (p) { return p.v; }).concat(isNaN(thr) ? [] : [thr]));
    var top = Math.ceil((hi + 0.3) * 2) / 2;
    if (!isNaN(thr)) { top = Math.max(top, Math.ceil(thr + 0.5)); }      // leave room to see the danger zone
    var step = top <= 3 ? 0.5 : 1;
    var dom = chartDomain(pts, now), t0 = dom.t0, t1 = dom.t1;
    function x(t) { return PL + (CW - PL - PR) * (t - t0) / ((t1 - t0) || 1); }
    function y(v) { return PT + (CH - PT - PB) * (1 - v / top); }
    var plotB = CH - PB;

    note.textContent = pts.length === 1 ? "Only 1 reading in the last 24 hours"
      : dom.zoomed ? pts.length + " readings in the last 24 hours · zoomed to " + hhmm(t0) + "–" + hhmm(t1) + " UTC"
      : pts.length + " readings · full 24-hour window";

    var defs = svgNode(svg, "defs", {});
    var pat = svgNode(defs, "pattern", { id: "hatch", width: 8, height: 8, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" });
    svgNode(pat, "rect", { width: 8, height: 8, class: "hatch-bg" });
    svgNode(pat, "line", { x1: 0, y1: 0, x2: 0, y2: 8, class: "hatch-line" });

    // danger zone above the threshold (hatched, so it does not rely on colour)
    if (!isNaN(thr) && thr < top) {
      svgNode(svg, "rect", { x: PL, y: PT, width: CW - PL - PR, height: Math.max(0, y(thr) - PT), class: "zone", fill: "url(#hatch)" });
    }
    // y grid and labels
    for (var g = 0; g <= top + 1e-9; g += step) {
      svgNode(svg, "line", { x1: PL, y1: y(g), x2: CW - PR, y2: y(g), class: g === 0 ? "axis" : "grid" });
      svgNode(svg, "text", { x: PL - 10, y: y(g) + 4, "text-anchor": "end", class: "tick" }, g.toFixed(step < 1 ? 1 : 0));
    }
    svgNode(svg, "text", { x: 16, y: (PT + plotB) / 2, "text-anchor": "middle", class: "axis-title", transform: "rotate(-90 16 " + (PT + plotB) / 2 + ")" }, "Water level (m)");
    // x ticks at round UTC times
    var spanMin = (t1 - t0) / 60000, stepMin = STEPS_MIN[STEPS_MIN.length - 1];
    var maxTicks = CW < 520 ? 4 : 7;
    for (var i = 0; i < STEPS_MIN.length; i++) { if (spanMin / STEPS_MIN[i] <= maxTicks) { stepMin = STEPS_MIN[i]; break; } }
    var stepMs = stepMin * 60000;
    for (var t = Math.ceil(t0 / stepMs) * stepMs; t <= t1; t += stepMs) {
      svgNode(svg, "line", { x1: x(t), y1: plotB, x2: x(t), y2: plotB + 5, class: "axis" });
      svgNode(svg, "text", { x: x(t), y: plotB + 20, "text-anchor": "middle", class: "tick" }, hhmm(t));
    }
    svgNode(svg, "text", { x: (PL + CW - PR) / 2, y: CH - 10, "text-anchor": "middle", class: "axis-title" }, "Time (UTC)");
    if (!dom.zoomed) {
      svgNode(svg, "text", { x: PL, y: CH - 10, class: "tick" }, "24 h ago");
      svgNode(svg, "text", { x: CW - PR, y: CH - 10, "text-anchor": "end", class: "tick" }, "now");
    }
    // threshold line with its label
    if (!isNaN(thr)) {
      svgNode(svg, "line", { x1: PL, y1: y(thr), x2: CW - PR, y2: y(thr), class: "thr" });
      svgNode(svg, "text", { x: PL + 8, y: y(thr) - 7, class: "thr-label" }, "Danger threshold " + thresholdText + " m");
    }
    // the line and its points (breach points are squares, others circles)
    if (pts.length > 1) {
      svgNode(svg, "polyline", { class: "line", points: pts.map(function (p) { return x(p.t).toFixed(1) + "," + y(p.v).toFixed(1); }).join(" ") });
    }
    pts.forEach(function (p) {
      var breach = !isNaN(thr) && p.v >= thr;
      if (breach) { svgNode(svg, "rect", { x: x(p.t) - 5, y: y(p.v) - 5, width: 10, height: 10, class: "pt pt-breach" }); }
      else if (pts.length <= 48) { svgNode(svg, "circle", { cx: x(p.t), cy: y(p.v), r: 4, class: "pt" }); }
    });
    // invisible hit area for hover and tap
    svgNode(svg, "rect", { x: PL, y: PT, width: CW - PL - PR, height: plotB - PT, class: "hit" });
    chart = { pts: pts, x: x, y: y, thr: thr, sel: null, plotB: plotB };
  }

  function hideTip() {
    if (chart && chart.tipNode) { $("chart").removeChild(chart.tipNode); chart.tipNode = null; }
    $("chart-tip").textContent = "";
  }
  function selectPoint(index) {
    if (!chart || !chart.pts.length) { return; }
    index = Math.max(0, Math.min(chart.pts.length - 1, index));
    hideTip();
    chart.sel = index;
    var p = chart.pts[index], px = chart.x(p.t), py = chart.y(p.v);
    var breach = !isNaN(chart.thr) && p.v >= chart.thr;
    var line1 = p.text + " m" + (breach ? " – at or above threshold" : ""), line2 = shortTime(p.ts);
    var g = svgNode($("chart"), "g", { class: "tip" });
    svgNode(g, "line", { x1: px, y1: PT, x2: px, y2: chart.plotB, class: "crosshair" });
    svgNode(g, "circle", { cx: px, cy: py, r: 7, class: "pt-focus" });
    var w = Math.max(line1.length, line2.length) * 7.4 + 22, h = 46;
    if (w > CW - PL - PR) { line1 = p.text + " m" + (breach ? " (breach)" : ""); w = Math.max(line1.length, line2.length) * 7.4 + 22; }
    var bx = px + 14 + w > CW - PR ? px - 14 - w : px + 14, by = Math.max(PT, Math.min(chart.plotB - h, py - h / 2));
    svgNode(g, "rect", { x: bx, y: by, width: w, height: h, rx: 6, class: "tip-box" });
    svgNode(g, "text", { x: bx + 11, y: by + 19, class: "tip-strong" }, line1);
    svgNode(g, "text", { x: bx + 11, y: by + 36, class: "tip-text" }, line2);
    chart.tipNode = g;
    $("chart-tip").textContent = "Reading " + (index + 1) + " of " + chart.pts.length + ": " + line1 + ", " + line2;
  }
  function nearestIndex(clientX) {
    var box = $("chart").getBoundingClientRect(), vx = (clientX - box.left) * CW / (box.width || CW), best = 0;
    chart.pts.forEach(function (p, i) { if (Math.abs(chart.x(p.t) - vx) < Math.abs(chart.x(chart.pts[best].t) - vx)) { best = i; } });
    return best;
  }
  function wireChart() {
    var svg = $("chart");
    function pick(e) { if (chart && chart.pts.length) { selectPoint(nearestIndex(e.clientX)); } }
    svg.addEventListener("pointermove", pick);
    svg.addEventListener("click", pick);                       // tap on phones
    svg.addEventListener("pointerleave", function (e) { if (e.pointerType === "mouse") { hideTip(); } });
    svg.addEventListener("blur", hideTip);
    var resizeTimer = null;
    if (window.addEventListener) {
      window.addEventListener("resize", function () {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(function () { if (lastChart) { renderChart(lastChart.readings, lastChart.thresholdText); } }, 150);
      });
    }
    svg.addEventListener("keydown", function (e) {
      if (!chart || !chart.pts.length) { return; }
      var last = chart.pts.length - 1, cur = chart.sel === null ? last : chart.sel;
      var next = { ArrowLeft: cur - 1, ArrowRight: cur + 1, Home: 0, End: last }[e.key];
      if (e.key === "Escape") { hideTip(); return; }
      if (next === undefined) { return; }
      if (e.preventDefault) { e.preventDefault(); }
      selectPoint(chart.sel === null ? last : next);
    });
  }

  function renderReadings(readings) {
    var body = $("readings-body");
    while (body.firstChild) { body.removeChild(body.firstChild); }
    readings.forEach(function (r) {
      var tr = el("tr"); tr.appendChild(el("td", fmtTime(r.timestamp))); tr.appendChild(el("td", r.level_m)); body.appendChild(tr);
    });
  }

  // Delivery summary from counts only (NFR-17: the API never returns contacts).
  function delivery(a) {
    var tried = a.attempted_count || 0, ok = a.accepted_count || 0;
    if (tried === 0) { return { label: "No recipients", icon: "–", cls: "chip-muted" }; }
    if (ok === tried) { return { label: "All sent", icon: "✓", cls: "chip-ok" }; }
    if (ok === 0) { return { label: "Not sent", icon: "×", cls: "chip-bad" }; }
    return { label: "Partly sent", icon: "!", cls: "chip-warn" };
  }
  function chip(text, icon, cls) {
    var c = el("span", null, "chip " + cls);
    c.appendChild(el("span", icon, "chip-icon"));
    c.appendChild(el("span", text));
    return c;
  }
  function renderAlerts(alerts) {
    var body = $("alerts-body");
    while (body.firstChild) { body.removeChild(body.firstChild); }
    var empty = $("alerts-empty");
    empty.textContent = "No alerts yet. An alert is sent when a reading reaches the danger threshold.";
    show("alerts-empty", alerts.length === 0);
    alerts.slice().sort(function (a, b) { return a.reading_timestamp < b.reading_timestamp ? 1 : a.reading_timestamp > b.reading_timestamp ? -1 : 0; })
      .forEach(function (a) {
        var li = el("li", null, "alert-item"), top = el("div", null, "alert-top"), chips = el("div", null, "chips"), d = delivery(a);
        chips.appendChild(chip(d.label, d.icon, d.cls));
        if (a.test_mode) { chips.appendChild(chip("TEST", "T", "chip-test")); }
        top.appendChild(chips);
        top.appendChild(el("span", shortTime(a.reading_timestamp), "alert-time"));
        li.appendChild(top);
        li.appendChild(el("p", "Level " + fmtM(a.level_m) + " · threshold " + fmtM(a.threshold_m), "alert-level"));
        li.appendChild(el("p", "Recipients notified: " + (a.accepted_count || 0) + " of " + (a.attempted_count || 0)
          + (a.sent_at ? " · sent " + shortTime(a.sent_at) : ""), "alert-meta"));
        body.appendChild(li);
      });
  }

  function renderThreshold(d) {
    bounds.min = d.min_m; bounds.max = d.max_m;
    $("bounds").textContent = d.min_m + " to " + d.max_m + " m";
    var input = $("threshold-input");
    if (document.activeElement !== input && d.limit_m) { input.value = d.limit_m; }
  }

  // ---------- load + refresh ----------
  var lastLoaded = null;
  function showLoading() {
    setHero("loading");
    var svg = $("chart");
    while (svg.firstChild) { svg.removeChild(svg.firstChild); }
    svgNode(svg, "text", { x: CW / 2, y: CH / 2, "text-anchor": "middle", class: "empty-hint" }, "Loading readings…");
    var empty = $("alerts-empty");
    empty.textContent = "Loading alert history…";
    show("alerts-empty", true);
  }
  function load() {
    $("refresh").disabled = true;
    return Promise.all([
      api("/readings/latest"), api("/readings?hours=24&limit=288"), api("/alerts?limit=20"), api("/threshold")
    ]).then(function (r) {
      banner("");
      lastLoaded = Date.now();
      renderLatest(r[0]); renderChart(r[1].readings, r[0].threshold_m); renderReadings(r[1].readings.slice(0, 48));
      renderAlerts(r[2].alerts); renderThreshold(r[3]);
      $("updated").textContent = "Last refreshed " + clock(lastLoaded);
    }).catch(handleApiError).then(function () { $("refresh").disabled = false; });
  }

  function saveThreshold() {
    var text = $("threshold-input").value.trim(), msg = $("threshold-msg");
    msg.className = "muted";
    if (!/^\d+(\.\d{1,2})?$/.test(text)) { msg.textContent = "Enter a number with at most 2 decimals."; msg.className = "msg-err"; return; }
    var value = parseFloat(text);
    if (bounds.min && (value < parseFloat(bounds.min) || value > parseFloat(bounds.max))) {
      msg.textContent = "Must be between " + bounds.min + " and " + bounds.max + " m."; msg.className = "msg-err"; return;
    }
    $("threshold-save").disabled = true;
    msg.textContent = "Saving...";
    // the JSON number is written from the text so 4.50 is never altered by float formatting
    api("/threshold", { method: "PUT", body: '{"limit_m": ' + text + "}" })
      .then(function (d) { msg.textContent = "Saved: " + d.limit_m + " m."; msg.className = "msg-ok"; return load(); })
      .catch(function (err) {
        if (err && err.status === 400 && err.data) { msg.textContent = "Rejected (" + err.data.reason + "). Allowed: " + err.data.min_m + " to " + err.data.max_m + " m."; }
        else if (err && err.status === 403) { msg.textContent = "Only responders can change the threshold."; }
        else { msg.textContent = "Could not save. Try again."; }
        msg.className = "msg-err";
        if (err && err.status === 401) { handleApiError(err); }
      }).then(function () { $("threshold-save").disabled = false; });
  }

  // ---------- screens ----------
  var timer = null, ticker = null;
  var ROLE_LABEL = { responders: "Responder", viewers: "Viewer" };
  function showSignIn(reason) {
    if (timer) { clearInterval(timer); timer = null; }
    if (ticker) { clearInterval(ticker); ticker = null; }
    var expired = reason === "expired" || expiredSeen;
    $("signin-h").textContent = expired ? "Your session has expired" : "Staff sign-in";
    $("signin-msg").textContent = expired ? "For security, sessions last one hour. Sign in again to continue."
      : "Sign in with your staff account to see the water level and alert history.";
    $("signin-btn").textContent = expired ? "Sign in again" : "Sign in";
    banner("");
    show("app", false); show("session", false); show("signin", true);
  }
  function showApp(s) {
    var groups = parseJwt(s.idToken)["cognito:groups"] || [];
    groups = typeof groups === "string" ? groups.split(/[\s,\[\]]+/).filter(Boolean) : groups;
    role = groups.indexOf("responders") >= 0 ? "responders" : groups.indexOf("viewers") >= 0 ? "viewers" : null;
    $("role").textContent = role ? ROLE_LABEL[role] : "No access role";
    $("role").className = "role-badge" + (role ? " role-" + role : "");
    $("role").setAttribute("title", role === "responders" ? "Can view data and change the threshold" : role === "viewers" ? "Can view data only" : "No dashboard group");
    show("signin", false); show("session", true); show("app", true);
    show("threshold-panel", role === "responders");      // viewers never see the control
    if (!role) { banner("Your account is not in a dashboard group. Ask an administrator."); return; }
    showLoading();
    load();
    timer = setInterval(function () {
      if (document.hidden) { return; }                 // no calls from a background tab
      if (session()) { load(); } else { showSignIn("expired"); }
    }, REFRESH_MS);
    ticker = setInterval(tickAge, 30 * 1000);          // updates the "N min ago" text only; no API calls
  }

  function init() {
    if (!cfg || !cfg.clientId || !cfg.hostedUiDomain || !cfg.apiUrl) {
      banner("The dashboard is not configured (config.js is missing or incomplete).");
      return;
    }
    $("signin-btn").addEventListener("click", startSignIn);
    $("signout").addEventListener("click", signOut);
    $("refresh").addEventListener("click", function () { if (session()) { load(); } else { showSignIn("expired"); } });
    $("banner-retry").addEventListener("click", function () { if (session()) { load(); } else { showSignIn("expired"); } });
    wireChart();
    $("threshold-save").addEventListener("click", saveThreshold);
    var q = new URLSearchParams(window.location.search);
    var done = q.get("code") ? finishSignIn(q.get("code"), q.get("state")) : Promise.resolve(true);
    done.then(function () {
      var s = session();
      if (s) { showApp(s); } else { showSignIn(); }
    });
  }
  init();
})();
