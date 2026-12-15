"""Every local file that can hold real contacts or credentials must be
git-ignored, including the default filenames the scripts read and write, and
the scratch names that slipped through last time (r02.csv)."""
import fnmatch
import pathlib
import subprocess

import pytest

import _staff
import _subscribers

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _patterns():
    lines = (ROOT / ".gitignore").read_text().splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]


def _matches(path: str, pattern: str) -> bool:
    """Small .gitignore matcher for the simple patterns we use."""
    if pattern.endswith("/"):
        return any(fnmatch.fnmatch(part, pattern[:-1]) for part in path.split("/")[:-1])
    if pattern.startswith("/"):
        return "/" not in path and fnmatch.fnmatch(path, pattern[1:])
    return any(fnmatch.fnmatch(part, pattern) for part in path.split("/"))


def is_ignored(path: str) -> bool:
    git = subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT, capture_output=True)
    if git.returncode in (0, 1):  # a real git repository gave an answer
        return git.returncode == 0
    return any(_matches(path, p) for p in _patterns())  # no repo (e.g. unpacked tarball)


@pytest.mark.parametrize("path", [
    _subscribers.DEFAULT_FILE, _staff.DEFAULT_FILE, _staff.CREDENTIALS_FILE,
    "r02.csv", "scratch.csv", "any-list.csv",                       # root-level CSVs
    "recipients.csv", "subscribers.csv", "staff.csv",
    "infra/secrets.auto.tfvars", "infra/backend.hcl", "infra/terraform.tfvars", "notes.local.txt",
])
def test_files_that_can_hold_contacts_or_secrets_are_ignored(path):
    assert is_ignored(path), f"{path} is NOT git-ignored"


@pytest.mark.parametrize("path", ["README.md", "scripts/_staff.py", "scripts/create_staff_user.sh",
                                  "dashboard/index.html", "infra/main.tf", "docs/COSTS.md", "tests/unit/test_gitignore.py"])
def test_normal_project_files_are_not_ignored(path):
    assert not is_ignored(path), f"{path} must stay tracked"


def test_the_scripts_read_the_ignored_names_by_default():
    import inspect
    assert _staff.DEFAULT_FILE in inspect.getsource(_staff.main) or "DEFAULT_FILE" in inspect.getsource(_staff.main)
    assert "DEFAULT_FILE" in inspect.getsource(_subscribers.main)
