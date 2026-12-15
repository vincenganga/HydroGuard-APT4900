// Runs dashboard/app.js against a tiny fake DOM and prints JSON results. No network, no browser.
const fs = require("fs"), vm = require("vm"), nodeCrypto = require("crypto");
const code = fs.readFileSync(process.argv[2], "utf8");

function b64url(obj) { return Buffer.from(JSON.stringify(obj)).toString("base64").replace(/=+$/, "").replace(/\+/g, "-").replace(/\//g, "_"); }
function jwt(payload) { return b64url({ alg: "none" }) + "." + b64url(payload) + ".sig"; }

class El {
  constructor(tag) { this.tag = tag; this.children = []; this.hidden = false; this._text = ""; this.className = ""; this.value = ""; this.disabled = false; this.attrs = {}; this.listeners = {}; }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(""); }
  set textContent(v) { this._text = String(v); this.children = []; }
  get firstChild() { return this.children[0] || null; }
  appendChild(c) { this.children.push(c); return c; }
  removeChild(c) { this.children = this.children.filter(x => x !== c); return c; }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(ev, fn) { this.listeners[ev] = fn; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 720, height: 320 }; }
}

async function run(scenario) {
  const ids = {};
  const document = {
    getElementById: id => (ids[id] = ids[id] || new El(id)), createElement: t => new El(t), createElementNS: (ns, t) => new El(t),
    activeElement: null,
  };
  const store = {};
  const sessionStorage = { getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; } };
  const calls = [];
  const fetch = async (url, opts) => {
    calls.push({ url, headers: (opts && opts.headers) || {}, method: (opts && opts.method) || "GET", body: opts && opts.body });
    const route = url.replace(/^.*\/v1/, "");
    const reply = scenario.api(route, opts || {});
    return { ok: reply.status < 400, status: reply.status, text: async () => JSON.stringify(reply.body) };
  };
  const assigned = [];
  const window = { location: { origin: "https://d111.cloudfront.net", search: scenario.search || "", assign: u => assigned.push(u) }, HYDROGUARD_CONFIG: scenario.config };
  const ctx = { window, document, sessionStorage, fetch, history: { replaceState() {} }, crypto: nodeCrypto.webcrypto, URLSearchParams, TextEncoder,
    btoa: s => Buffer.from(s, "binary").toString("base64"), atob: s => Buffer.from(s, "base64").toString("binary"),
    setInterval: () => 1, clearInterval: () => {}, console, Date, Math, JSON, Object, Promise, Uint8Array, String, parseFloat, isNaN, Error };
  Object.assign(store, scenario.store ? scenario.store(jwt) : {});
  vm.createContext(ctx);
  vm.runInContext(code, ctx);
  await new Promise(r => setTimeout(r, 60));
  return { ids, calls, assigned, store, click: id => ids[id].listeners.click && ids[id].listeners.click() };
}

const CONFIG = { apiUrl: "https://x.execute-api.af-south-1.amazonaws.com/v1", userPoolId: "p", clientId: "cid", hostedUiDomain: "hg-1.auth.af-south-1.amazoncognito.com", region: "af-south-1" };
const future = () => Math.floor(Date.now() / 1000) + 3600;
const DATA = route => {
  if (route.startsWith("/readings/latest")) return { status: 200, body: { reading: { timestamp: "2026-12-01T10:05:00.000000Z", level_m: "4.20" }, threshold_m: "4.00", status: "breach", last_status: "breach", age_seconds: 120, stale_after_minutes: 15 } };
  if (route.startsWith("/readings")) return { status: 200, body: { readings: [{ timestamp: "2026-12-01T10:05:00.000000Z", level_m: "4.20" }, { timestamp: "2026-12-01T10:00:00.000000Z", level_m: "2.51" }] } };
  if (route.startsWith("/alerts")) return { status: 200, body: { alerts: [{ reading_timestamp: "2026-12-01T10:05:00.000000Z", level_m: "4.20", threshold_m: "4.00", sent_at: "2026-12-01T10:05:03.000000Z", attempted_count: 3, accepted_count: 3, test_mode: true }] } };
  if (route.startsWith("/threshold")) return { status: 200, body: { limit_m: "4.00", min_m: "0.50", max_m: "10.00", last_changed: "x" } };
  return { status: 404, body: {} };
};
const session = groups => jwt_ => ({ "hydroguard.session": JSON.stringify({ idToken: jwt_({ exp: future(), "cognito:groups": groups, sub: "s" }), exp: future() }) });

(async () => {
  const out = {};
  let r = await run({ config: undefined, api: DATA });
  out.unconfigured_banner = r.ids["banner-text"].textContent; out.unconfigured_banner_hidden = r.ids.banner.hidden;

  r = await run({ config: CONFIG, api: DATA });
  out.signed_out = { signin_hidden: r.ids.signin.hidden, app_hidden: r.ids.app.hidden, fetches: r.calls.length };
  out.signed_out_text = { heading: r.ids["signin-h"].textContent, button: r.ids["signin-btn"].textContent };

  r = await run({ config: CONFIG, api: DATA, store: jwt_ => ({ "hydroguard.session": JSON.stringify({ idToken: jwt_({ exp: 1, "cognito:groups": ["viewers"] }), exp: 1 }) }) });
  out.expired = { signin_hidden: r.ids.signin.hidden, app_hidden: r.ids.app.hidden, fetches: r.calls.length };
  out.expired_text = { heading: r.ids["signin-h"].textContent, button: r.ids["signin-btn"].textContent, msg: r.ids["signin-msg"].textContent };

  for (const [name, groups] of [["responder", ["responders"]], ["viewer", ["viewers"]], ["nogroup", []]]) {
    r = await run({ config: CONFIG, api: DATA, store: session(groups) });
    const T = id => (r.ids[id] ? r.ids[id].textContent : ""), C = id => (r.ids[id] ? r.ids[id].className : ""), N = id => (r.ids[id] ? r.ids[id].children.length : 0);
    out[name] = { app_hidden: r.ids.app.hidden, threshold_panel_hidden: r.ids["threshold-panel"].hidden, role: T("role"),
      level: T("level"), status: T("status"), status_class: C("status"), threshold: T("threshold"),
      alerts_rows: N("alerts-body"), readings_rows: N("readings-body"),
      auth_headers: [...new Set(r.calls.map(c => c.headers.Authorization))].length, bearer: r.calls.some(c => /^Bearer /i.test(c.headers.Authorization || "")),
      paths: r.calls.map(c => c.url.replace(/^.*\/v1/, "")), banner: T("banner-text"),
      role_class: C("role"), hero_class: C("hero"), icon: T("status-icon"), detail: T("status-detail"), margin: T("margin"),
      age: T("age"), level_time: T("level-time"), updated: T("updated"), stale_hidden: r.ids.stale ? r.ids.stale.hidden : null };
  }

  // stale data: the badge must not say Normal and a visible warning appears; fresh data shows no warning
  const staleApi = (age, last) => route => route.startsWith("/readings/latest")
    ? { status: 200, body: { reading: { timestamp: "2026-12-01T10:05:00.000000Z", level_m: "2.50" }, threshold_m: "4.00", status: "stale", last_status: last, age_seconds: age, stale_after_minutes: 15 } } : DATA(route);
  for (const [name, age, last] of [["stale_27min", 1620, "normal"], ["stale_3h", 11100, "breach"], ["stale_unknown", null, "normal"], ["stale_2d", 190000, "normal"]]) {
    r = await run({ config: CONFIG, api: staleApi(age, last), store: session(["viewers"]) });
    out[name] = { badge: r.ids.status.textContent, badge_class: r.ids.status.className, warning: r.ids.stale.textContent, warning_hidden: r.ids.stale.hidden, level: r.ids.level.textContent };
  }
  r = await run({ config: CONFIG, api: () => ({ status: 401, body: { message: "Unauthorized" } }), store: session(["responders"]) });
  out.unauthorised = { signin_hidden: r.ids.signin.hidden, app_hidden: r.ids.app.hidden, session_cleared: !("hydroguard.session" in r.store),
    heading: r.ids["signin-h"].textContent, button: r.ids["signin-btn"].textContent };

  r = await run({ config: CONFIG, api: DATA });
  r.click("signin-btn"); await new Promise(res => setTimeout(res, 60));
  const url = new URL(r.assigned[0] || "https://none/");
  out.signin_redirect = { host: url.host, path: url.pathname, response_type: url.searchParams.get("response_type"), method: url.searchParams.get("code_challenge_method"),
    has_challenge: (url.searchParams.get("code_challenge") || "").length >= 43, scope: url.searchParams.get("scope"), redirect_uri: url.searchParams.get("redirect_uri"),
    has_state: (url.searchParams.get("state") || "").length > 10, has_secret: url.search.includes("secret") };

  r = await run({ config: CONFIG, api: DATA, store: session(["responders"]) });
  r.ids["threshold-input"].value = "400"; r.click("threshold-save"); await new Promise(res => setTimeout(res, 30));
  out.save_out_of_range = { puts: r.calls.filter(c => c.method === "PUT").length, msg: r.ids["threshold-msg"].textContent };
  r.ids["threshold-input"].value = "4.505"; r.click("threshold-save"); await new Promise(res => setTimeout(res, 30));
  out.save_three_decimals = { puts: r.calls.filter(c => c.method === "PUT").length };
  r.ids["threshold-input"].value = "4.50"; r.click("threshold-save"); await new Promise(res => setTimeout(res, 60));
  const put = r.calls.find(c => c.method === "PUT");
  out.save_valid = { body: put && put.body, content_type: put && put.headers["Content-Type"] };
  // chart: a real 24-hour window with a clear empty state
  const readingsApi = list => route => route.startsWith("/readings?") ? { status: 200, body: { readings: list } } : DATA(route);
  const ago = ms => new Date(Date.now() - ms).toISOString().replace("Z", "000Z").replace(/\.(\d{3})000Z$/, ".$1000Z");
  const chartRun = async (list, thr) => {
    const api = route => route.startsWith("/readings?") ? { status: 200, body: { readings: list } }
      : route.startsWith("/readings/latest") && thr ? { status: 200, body: { ...DATA(route).body, threshold_m: thr } } : DATA(route);
    return run({ config: CONFIG, api, store: session(["viewers"]) });
  };
  const chartInfo = rr => {
    const kids = rr.ids.chart.children, poly = kids.filter(c => c.tag === "polyline");
    const xs = poly.length ? poly[0].attrs.points.split(" ").map(p => parseFloat(p.split(",")[0])) : [];
    return { texts: kids.map(c => c.textContent).filter(Boolean), lines: poly.length, points: poly.map(c => c.attrs.points.split(" ").length),
      x_span: xs.length ? Math.max(...xs) - Math.min(...xs) : 0, circles: kids.filter(c => c.tag === "circle").length,
      squares: kids.filter(c => c.tag === "rect" && /pt-breach/.test(c.attrs.class || "")).length,
      zone: kids.some(c => c.tag === "rect" && c.attrs.class === "zone"), note: rr.ids["chart-note"].textContent, viewBox: rr.ids.chart.attrs.viewBox };
  };
  const chartText = async list => chartInfo(await chartRun(list));
  out.chart_empty = await chartText([]);
  out.chart_only_old = await chartText([{ timestamp: ago(30 * 3600 * 1000), level_m: "2.50" }, { timestamp: ago(26 * 3600 * 1000), level_m: "2.60" }]);
  out.chart_one = await chartText([{ timestamp: ago(60 * 1000), level_m: "2.50" }, { timestamp: ago(30 * 3600 * 1000), level_m: "2.60" }]);
  out.chart_window = await chartText([{ timestamp: ago(60 * 1000), level_m: "2.5" }, { timestamp: ago(3600 * 1000), level_m: "2.6" }, { timestamp: ago(23 * 3600 * 1000), level_m: "2.4" }, { timestamp: ago(25 * 3600 * 1000), level_m: "9.9" }]);
  // three readings within ten minutes (the demo case): must spread across the plot, not a thin vertical line
  const close = [{ timestamp: ago(2 * 60000), level_m: "4.50" }, { timestamp: ago(7 * 60000), level_m: "2.50" }, { timestamp: ago(11 * 60000), level_m: "2.50" }];
  out.chart_close = await chartText(close);
  const day = [];
  for (let i = 0; i < 288; i++) { day.push({ timestamp: ago(i * 300000 + 30000), level_m: i === 14 ? "4.35" : "2.50" }); }
  out.chart_day = await chartText(day);
  // hover, tap and keyboard on the close readings
  r = await chartRun(close);
  r.ids.chart.listeners.pointermove({ clientX: 700, pointerType: "mouse" });
  out.tip_hover = r.ids["chart-tip"].textContent;
  r.ids.chart.listeners.keydown({ key: "ArrowLeft", preventDefault() {} });
  out.tip_key_left = r.ids["chart-tip"].textContent;
  r.ids.chart.listeners.keydown({ key: "Home", preventDefault() {} });
  out.tip_key_home = r.ids["chart-tip"].textContent;
  r.ids.chart.listeners.keydown({ key: "Escape" });
  out.tip_escape = r.ids["chart-tip"].textContent;
  r.ids.chart.listeners.click({ clientX: 0 });
  out.tip_tap = r.ids["chart-tip"].textContent;

  // alert history: newest first, chips, counts only
  const alertList = [
    { reading_timestamp: "2026-12-01T08:00:00.000000Z", level_m: "4.10", threshold_m: "4.00", sent_at: "2026-12-01T08:00:03.000000Z", attempted_count: 3, accepted_count: 2, test_mode: false, failure_codes: { MessageRejected: 1 } },
    { reading_timestamp: "2026-12-01T10:05:00.000000Z", level_m: "4.20", threshold_m: "4.00", sent_at: "2026-12-01T10:05:03.000000Z", attempted_count: 3, accepted_count: 3, test_mode: true },
    { reading_timestamp: "2026-12-01T09:00:00.000000Z", level_m: "4.00", threshold_m: "4.00", sent_at: "2026-12-01T09:00:01.000000Z", attempted_count: 0, accepted_count: 0, test_mode: true },
    { reading_timestamp: "2026-12-01T07:00:00.000000Z", level_m: "4.30", threshold_m: "4.00", sent_at: "2026-12-01T07:00:02.000000Z", attempted_count: 2, accepted_count: 0, test_mode: true },
  ];
  r = await run({ config: CONFIG, api: route => route.startsWith("/alerts") ? { status: 200, body: { alerts: alertList } } : DATA(route), store: session(["viewers"]) });
  out.alerts = r.ids["alerts-body"].children.map(li => li.textContent);

  // first load fails: a clear error state with a retry button, not "Loading..." forever
  r = await run({ config: CONFIG, api: () => ({ status: 502, body: { message: "Internal server error" } }), store: session(["responders"]) });
  out.load_error = { banner: r.ids["banner-text"].textContent, banner_hidden: r.ids.banner.hidden, retry_hidden: r.ids["banner-retry"].hidden,
    hero_class: r.ids.hero.className, status: r.ids.status.textContent, chart: r.ids.chart.children.map(c => c.textContent), alerts_empty: r.ids["alerts-empty"].textContent };
  // a normal reading
  r = await run({ config: CONFIG, api: route => route.startsWith("/readings/latest") ? { status: 200, body: { reading: { timestamp: "2026-12-01T10:05:00.000000Z", level_m: "2.50" }, threshold_m: "4.00", status: "normal", last_status: "normal", age_seconds: 20, stale_after_minutes: 15 } } : DATA(route), store: session(["viewers"]) });
  out.normal = { status: r.ids.status.textContent, cls: r.ids.status.className, hero: r.ids.hero.className, icon: r.ids["status-icon"].textContent, margin: r.ids.margin.textContent, age: r.ids.age.textContent };
  console.log(JSON.stringify(out));
})();
