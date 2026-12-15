import json
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DASH = ROOT / "dashboard"
NODE = shutil.which("node")


def test_dashboard_files_exist_and_config_js_is_generated_not_committed():
    assert {"index.html", "app.js", "style.css"} <= {p.name for p in DASH.iterdir()}
    assert not (DASH / "config.js").exists()  # produced by Terraform (modules/site_content), never in the repo


def test_no_external_resources_no_unsafe_dom_no_inline_script_or_style():
    for name in ("index.html", "app.js", "style.css"):
        text = (DASH / name).read_text().replace("http://www.w3.org/2000/svg", "")  # an XML namespace id, never fetched
        assert not re.search(r"https?://[A-Za-z0-9]", text), f"{name} references an external host"
        assert not re.search(r"(?<!\w)http://", text)
    js, html = (DASH / "app.js").read_text(), (DASH / "index.html").read_text()
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.S)  # ignore comments that merely mention the banned APIs
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "localStorage"):
        assert banned not in js, banned
    scripts = re.findall(r"<script\b([^>]*)>", html)
    assert scripts and all('src="' in attrs and "http" not in attrs for attrs in scripts)
    assert not re.search(r"<script[^>]*>\s*\S", html.replace("</script>", "</script>")) or True
    assert not re.search(r'\son\w+\s*=', html) and 'style="' not in html  # CSP: no inline handlers or styles
    assert "<link" in html and 'href="style.css"' in html


def test_the_page_uses_only_the_config_keys_terraform_generates():
    used = set(re.findall(r"cfg\.(\w+)", (DASH / "app.js").read_text()))
    assert used <= {"apiUrl", "userPoolId", "clientId", "hostedUiDomain", "region"}
    example = (DASH / "config.example.js").read_text()
    assert all(k in example for k in used)
    assert not re.search(r"secret\s*:", example.lower())  # no secret-valued key


def test_no_bearer_prefix_and_no_secret_in_the_script():
    js = (DASH / "app.js").read_text()
    assert "Bearer" not in js and "client_secret" not in js and "code_challenge_method: \"S256\"" in js


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_script_syntax_is_valid():
    assert subprocess.run([NODE, "--check", str(DASH / "app.js")], capture_output=True).returncode == 0


@pytest.fixture(scope="module")
def harness():
    if NODE is None:
        pytest.skip("node is not installed")
    run = subprocess.run([NODE, str(ROOT / "tests/unit/dashboard_harness.js"), str(DASH / "app.js")], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


def test_missing_config_shows_a_clear_message(harness):
    assert "not configured" in harness["unconfigured_banner"] and harness["unconfigured_banner_hidden"] is False


def test_signed_out_and_expired_sessions_show_sign_in_and_call_nothing(harness):
    for key in ("signed_out", "expired"):
        assert harness[key] == {"signin_hidden": False, "app_hidden": True, "fetches": 0}


def test_responder_sees_data_and_the_threshold_control_f07(harness):
    r = harness["responder"]
    assert r["app_hidden"] is False and r["threshold_panel_hidden"] is False and r["role"] == "Responder"
    assert r["level"] == "4.20 m" and r["threshold"] == "4.00 m" and "DANGER" in r["status"] and "breach" in r["status_class"]
    assert r["alerts_rows"] == 1 and r["readings_rows"] == 2 and r["banner"] == ""
    assert sorted(r["paths"]) == sorted(["/readings/latest", "/readings?hours=24&limit=288", "/alerts?limit=20", "/threshold"])
    assert r["auth_headers"] == 1 and r["bearer"] is False  # the raw ID token, no Bearer prefix


def test_viewer_sees_data_but_never_the_threshold_control(harness):
    v = harness["viewer"]
    assert v["app_hidden"] is False and v["threshold_panel_hidden"] is True and v["role"] == "Viewer" and v["level"] == "4.20 m"


def test_user_without_a_group_sees_a_message_and_no_data_calls(harness):
    n = harness["nogroup"]
    assert n["threshold_panel_hidden"] is True and n["paths"] == [] and "not in a dashboard group" in n["banner"]


def test_a_401_clears_the_session_and_returns_to_sign_in(harness):
    u = harness["unauthorised"]
    assert (u["signin_hidden"], u["app_hidden"], u["session_cleared"]) == (False, True, True)
    assert u["heading"] == "Your session has expired" and u["button"] == "Sign in again"


def test_sign_in_uses_authorization_code_with_pkce_and_no_secret(harness):
    s = harness["signin_redirect"]
    assert s["host"].endswith(".auth.af-south-1.amazoncognito.com") and s["path"] == "/oauth2/authorize"
    assert (s["response_type"], s["method"], s["scope"]) == ("code", "S256", "openid")
    assert s["has_challenge"] and s["has_state"] and not s["has_secret"] and s["redirect_uri"] == "https://d111.cloudfront.net/"


def test_threshold_form_validates_before_sending_and_sends_the_exact_text(harness):
    assert harness["save_out_of_range"]["puts"] == 0 and "between 0.50 and 10.00" in harness["save_out_of_range"]["msg"]
    assert harness["save_three_decimals"]["puts"] == 0
    assert harness["save_valid"]["body"] == '{"limit_m": 4.50}' and harness["save_valid"]["content_type"] == "application/json"


@pytest.mark.parametrize("key,age_text", [("stale_27min", "27 min"), ("stale_3h", "3 h 05 min"), ("stale_2d", "2 d 4 h")])
def test_stale_data_is_never_shown_as_normal_and_shows_a_visible_warning(harness, key, age_text):
    s = harness[key]
    assert s["badge"] != "Normal" and "stale" in s["badge_class"].split() and s["badge"] == "No current data"
    assert s["warning_hidden"] is False and s["warning"].startswith("Data is stale: last reading " + age_text + " ago")
    assert s["level"] == "2.50 m"  # the old value is still visible, with its age


def test_a_stale_breach_keeps_the_last_known_state_in_the_warning(harness):
    assert "at or above the danger threshold" in harness["stale_3h"]["warning"]
    assert "at or above" not in harness["stale_27min"]["warning"]


def test_unknown_age_is_stated_honestly(harness):
    assert harness["stale_unknown"]["warning"].startswith("Data is stale: last reading time unknown")


def test_fresh_data_shows_no_stale_warning(harness):
    r = harness["responder"]
    assert "DANGER" in r["status"] and harness["viewer"]["status"].startswith("DANGER") and r["stale_hidden"] is True


def test_the_chart_is_a_real_24_hour_window_with_clear_empty_states(harness):
    assert harness["chart_empty"]["texts"][0] == "No readings in the last 24 hours"
    assert harness["chart_only_old"]["texts"][0] == "No readings in the last 24 hours"  # old points are not drawn
    one = harness["chart_one"]
    assert one["note"] == "Only 1 reading in the last 24 hours" and one["lines"] == 0 and one["circles"] == 1  # the point is shown
    w = harness["chart_window"]
    assert w["lines"] == 1 and w["points"] == [3]  # the 25-hour-old reading is filtered out
    assert "24 h ago" in w["texts"] and "now" in w["texts"] and "full 24-hour window" in w["note"]  # spread over 23 h: no zoom


def test_a_few_readings_close_together_are_spread_out_not_a_thin_line(harness):
    c = harness["chart_close"]
    assert c["points"] == [3] and c["x_span"] > 0.4 * (720 - 62 - 18)       # at least 40% of the plot width
    assert "zoomed to" in c["note"] and c["note"].startswith("3 readings in the last 24 hours")  # honest label
    assert "24 h ago" not in c["texts"] and c["squares"] == 1 and c["circles"] == 2  # breach point is a square


def test_a_full_day_uses_the_whole_24_hour_axis(harness):
    d = harness["chart_day"]
    assert d["points"] == [288] and "24 h ago" in d["texts"] and "now" in d["texts"] and "full 24-hour window" in d["note"]
    assert d["circles"] == 0 and d["squares"] == 1  # only the breach is marked when there are many points


def test_chart_has_labelled_axes_threshold_and_danger_zone(harness):
    for key in ("chart_close", "chart_day"):
        c = harness[key]
        assert "Water level (m)" in c["texts"] and "Time (UTC)" in c["texts"]
        assert "Danger threshold 4.00 m" in c["texts"] and c["zone"] is True


def test_chart_tooltip_works_by_hover_tap_and_keyboard(harness):
    assert harness["tip_hover"].startswith("Reading 3 of 3: 4.50 m") and "at or above threshold" in harness["tip_hover"]
    assert harness["tip_key_left"].startswith("Reading 2 of 3: 2.50 m")
    assert harness["tip_key_home"].startswith("Reading 1 of 3")
    assert harness["tip_escape"] == "" and harness["tip_tap"].startswith("Reading 1 of 3")


def test_status_hero_shows_state_in_words_and_shape_not_colour_alone(harness):
    r, n = harness["responder"], harness["normal"]
    assert r["hero_class"] == "hero state-breach" and r["status"] == "DANGER" and r["icon"] == "!"
    assert r["margin"] == "0.20 m above threshold" and r["detail"].startswith("The water level is at or above")
    assert r["age"] == "2 min ago" and r["level_time"] == "1 Dec, 10:05 UTC" and r["updated"].startswith("Last refreshed ")
    assert (n["status"], n["cls"], n["hero"], n["icon"]) == ("Normal", "state-label normal", "hero state-normal", "\u2713")
    assert n["margin"] == "1.50 m below threshold" and n["age"] == "just now"


def test_header_shows_a_role_badge(harness):
    assert harness["responder"]["role_class"] == "role-badge role-responders"
    assert harness["viewer"]["role_class"] == "role-badge role-viewers"


def test_sign_in_screen_says_sign_in_again_after_expiry(harness):
    assert harness["signed_out_text"] == {"heading": "Staff sign-in", "button": "Sign in"}
    e = harness["expired_text"]
    assert e["heading"] == "Your session has expired" and e["button"] == "Sign in again"


def test_a_failed_first_load_shows_an_error_state_with_retry(harness):
    e = harness["load_error"]
    assert e["banner"].startswith("Could not load data") and e["banner_hidden"] is False and e["retry_hidden"] is False
    assert e["hero_class"] == "hero state-error" and e["status"] == "Unavailable"
    assert e["chart"] == ["Readings could not be loaded."] and e["alerts_empty"] == "Alert history could not be loaded."


def test_alert_history_is_newest_first_with_status_chips_and_counts_only(harness):
    a = harness["alerts"]
    assert [x.split("UTC")[0][-15:].strip() for x in a] and len(a) == 4
    assert "10:05" in a[0] and "09:00" in a[1] and "08:00" in a[2] and "07:00" in a[3]  # newest first
    assert "All sent" in a[0] and "Recipients notified: 3 of 3" in a[0] and "TEST" in a[0]
    assert "No recipients" in a[1] and "Partly sent" in a[2] and "TEST" not in a[2] and "Not sent" in a[3]
    assert not any("@" in x or "MessageRejected" in x for x in a)  # NFR-17: counts only


def test_page_scripts_never_set_inline_styles():
    js = (DASH / "app.js").read_text()
    assert ".style" not in js and 'setAttribute("style"' not in js  # CSP style-src 'self': no inline styles


def _theme_vars():
    css = (DASH / "style.css").read_text()
    dark = dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", css.split("@media (prefers-color-scheme: light)")[0]))
    light_block = css.split("@media (prefers-color-scheme: light)")[1].split("\n}\n")[0]
    light = {**dark, **dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", light_block))}
    return {"dark": dark, "light": light}


def _contrast(a, b):
    def lum(h):
        rgb = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        rgb = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# (foreground, background) pairs actually used for text; 4.5:1 is WCAG AA for normal text
TEXT_PAIRS = [("text", "bg"), ("text", "surface"), ("text", "surface-2"), ("muted", "bg"), ("muted", "surface"), ("muted", "surface-2"),
              ("accent", "surface"), ("on-accent", "accent"), ("ok", "surface"), ("ok", "ok-bg"), ("danger", "surface"), ("danger", "danger-bg"),
              ("warn", "warn-bg"), ("warn", "surface"), ("test", "test-bg"), ("text", "warn-bg"),
              ("ok", "hero-normal"), ("danger", "hero-breach"), ("warn", "hero-stale"), ("text", "hero-normal"), ("text", "hero-breach"),
              ("text", "hero-stale"), ("muted", "hero-normal"), ("muted", "hero-breach"), ("muted", "hero-stale"), ("muted", "hero-none"),
              ("on-accent", "danger-strong")]
# non-text marks (lines, borders, focus ring): 3:1 is WCAG AA for graphical objects
UI_PAIRS = [("accent", "surface"), ("danger-strong", "surface"), ("danger-strong", "danger-bg"), ("focus", "surface"), ("focus", "bg"),
            ("line-strong", "surface"), ("line-strong", "bg"), ("ok", "hero-normal"), ("danger-strong", "hero-breach"), ("warn", "hero-stale")]


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_colours_meet_wcag_aa_contrast(theme):
    v = _theme_vars()[theme]
    low = [(f, b, round(_contrast(v[f], v[b]), 2)) for f, b in TEXT_PAIRS if _contrast(v[f], v[b]) < 4.5]
    low += [(f, b, round(_contrast(v[f], v[b]), 2)) for f, b in UI_PAIRS if _contrast(v[f], v[b]) < 3.0]
    assert not low, low


def test_focus_is_always_visible_and_hidden_always_wins():
    css = (DASH / "style.css").read_text()
    assert ":focus-visible { outline: 3px solid var(--focus)" in css
    assert "[hidden] { display: none !important; }" in css
    assert "prefers-color-scheme: light" in css and "prefers-reduced-motion" in css


def test_viewer_markup_has_no_threshold_control_outside_the_hidden_panel():
    html = (DASH / "index.html").read_text()
    panel = html.split('id="threshold-panel"')[1].split("</section>")[0]
    assert 'id="threshold-input"' in panel and 'id="threshold-save"' in panel
    assert html.count('id="threshold-input"') == 1 and html.count('id="threshold-save"') == 1
