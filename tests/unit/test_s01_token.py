import io
import json
import os
import stat
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest

import _s01_token as t

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
TOKEN = "eyJhbGciOiJSUzI1NiJ9.SECRET-PAYLOAD.SECRET-SIG"
PASSWORD = "<fake-password-for-tests>"  # never a real value (the public export scans for password-like text)
EMAIL = "tester@example.test"


class Cognito:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result or {"AuthenticationResult": {"IdToken": TOKEN}}, error, []

    def admin_initiate_auth(self, **kw):
        self.calls.append(kw)
        if self.error:
            raise self.error
        return self.result


def do_save(tmp_path, cognito=None):
    said, path = [], str(tmp_path / "tok.txt")
    cog = cognito or Cognito()
    t.save(cog, "pool", "client", "https://x.execute-api.af-south-1.amazonaws.com/v1/", ask=lambda _: EMAIL, secret=lambda _: PASSWORD,
           path=path, now=lambda: NOW, say=said.append)
    return path, said, cog


def test_the_password_is_asked_hidden_and_never_printed_or_stored(tmp_path):
    prompts = []
    said = []
    t.save(Cognito(), "pool", "client", "https://api", ask=lambda p: (prompts.append(("ask", p)) or EMAIL),
           secret=lambda p: (prompts.append(("secret", p)) or PASSWORD), path=str(tmp_path / "tok.txt"), now=lambda: NOW, say=said.append)
    assert [k for k, _ in prompts] == ["ask", "secret"] and "hidden" in prompts[1][1].lower()
    saved = open(tmp_path / "tok.txt").read()
    assert PASSWORD not in saved and EMAIL not in saved and PASSWORD not in "".join(said) and TOKEN not in "".join(said) and EMAIL not in "".join(said)


def test_the_token_file_is_mode_600_even_if_it_already_existed_with_looser_permissions(tmp_path):
    path = tmp_path / "tok.txt"
    path.write_text("old")
    os.chmod(path, 0o644)
    do_save(tmp_path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert json.load(open(path)) == {"token": TOKEN, "api_url": "https://x.execute-api.af-south-1.amazonaws.com/v1", "saved_at": NOW.isoformat()}


def test_sign_in_uses_the_admin_flow_and_failures_do_not_echo_the_address():
    cog = Cognito(error=RuntimeError(f"user {EMAIL} not found"))
    with pytest.raises(SystemExit) as err:
        t.sign_in(cog, "p", "c", EMAIL, PASSWORD)
    assert EMAIL not in str(err.value) and PASSWORD not in str(err.value) and "RuntimeError" in str(err.value)
    ok = Cognito()
    assert t.sign_in(ok, "p", "c", EMAIL, PASSWORD) == TOKEN and ok.calls[0]["AuthFlow"] == "ADMIN_USER_PASSWORD_AUTH"
    with pytest.raises(SystemExit, match="permanent password"):
        t.sign_in(Cognito(result={"ChallengeName": "NEW_PASSWORD_REQUIRED"}), "p", "c", EMAIL, PASSWORD)


class Resp:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener_for(status, seen=None):
    def opener(request, timeout=0):
        if seen is not None:
            seen.append((request.full_url, request.get_header("Authorization")))
        if status >= 400:
            raise urllib.error.HTTPError(request.full_url, status, "x", {}, io.BytesIO(b"body that must not be printed"))
        return Resp(status)
    return opener


@pytest.mark.parametrize("status", [200, 401, 403])
def test_check_prints_only_the_http_status_on_stdout(tmp_path, status):
    path, _, _ = do_save(tmp_path)
    out, err, seen = [], [], []
    got = t.check(path, opener_for(status, seen), now=lambda: NOW + timedelta(minutes=61), out=out.append, err=err.append)
    assert got == status and out == [f"{status:03d}"] and err == []
    assert seen == [("https://x.execute-api.af-south-1.amazonaws.com/v1/threshold", TOKEN)]  # raw token, no Bearer


def test_before_60_minutes_a_hint_goes_to_stderr_not_stdout(tmp_path):
    path, _, _ = do_save(tmp_path)
    out, err = [], []
    t.check(path, opener_for(200), now=lambda: NOW + timedelta(minutes=5), out=out.append, err=err.append)
    assert out == ["200"] and len(err) == 1 and "5 minutes old" in err[0] and TOKEN not in err[0]


def test_a_network_failure_prints_000_and_explains_on_stderr(tmp_path):
    path, _, _ = do_save(tmp_path)

    def broken(request, timeout=0):
        raise OSError("down")
    out, err = [], []
    assert t.check(path, broken, now=lambda: NOW + timedelta(minutes=90), out=out.append, err=err.append) == 0 and out == ["000"] and "No response" in err[0]


def test_check_without_a_saved_token_says_what_to_do(tmp_path):
    with pytest.raises(SystemExit, match="scripts/s01_token.sh save"):
        t.check(str(tmp_path / "missing.txt"))


def test_clear_deletes_the_file(tmp_path):
    path, _, _ = do_save(tmp_path)
    t.clear(path, say=lambda *_: None)
    assert not os.path.exists(path)


def test_the_script_has_no_password_argument_and_the_default_file_is_git_ignored():
    import inspect
    src = inspect.getsource(t)
    assert "add_argument(\"--password" not in src and "sys.argv" not in src and "getpass" in src
    from tests.unit.test_gitignore import is_ignored
    assert is_ignored(t.TOKEN_FILE)
