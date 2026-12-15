"""Every Checkov skip needs an in-code reason and a matching entry in docs/DEVIATIONS.md (and the reverse)."""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from checkov_reasons import REASONS  # noqa: E402

TF = [p for d in ("bootstrap", "infra", "ci") for p in (ROOT / d).rglob("*.tf") if ".terraform" not in p.parts]
SKIP = re.compile(r"#checkov:skip=([A-Z0-9_]+):(.*)")
DOC = (ROOT / "docs" / "DEVIATIONS.md").read_text()


def skips():
    for path in TF:
        for line in path.read_text().splitlines():
            m = SKIP.search(line)
            if m:
                yield path, m.group(1), m.group(2).strip()
    for path in (ROOT / ".github" / "workflows").glob("*.yml"):
        for line in path.read_text().splitlines():
            m = SKIP.search(line)
            if m:
                yield path, m.group(1), m.group(2).strip()


def test_every_skip_has_a_real_reason_in_the_code():
    found = list(skips())
    assert len(found) >= 70
    for path, cid, reason in found:
        assert len(reason) >= 30, f"{path.name}: {cid} has no real reason"
        assert "TODO" not in reason.upper() and "FIXME" not in reason.upper()


def test_every_skipped_check_is_documented_with_its_reason():
    section = DOC.split("## Checkov skips (Increment 3)")[1]
    for path, cid, reason in skips():
        if cid == "CKV_GHA_7":
            assert "CKV_GHA_7" in DOC, "CKV_GHA_7 (workflow input) must be documented"
            continue
        assert f"| {cid} |" in section, f"{cid} (skipped in {path.name}) is not in docs/DEVIATIONS.md"
        assert cid in REASONS and reason == REASONS[cid][1], f"{cid}: code and reason table differ"


def test_the_document_lists_no_skip_that_the_code_does_not_use():
    section = DOC.split("## Checkov skips (Increment 3)")[1]
    used = {cid for _, cid, _ in skips()}
    for cid in re.findall(r"^\| ((?:CKV2?_AWS_\d+)) \|", section, re.M):
        assert cid in used, f"{cid} is documented but never skipped"


def test_no_skip_hides_a_rule_the_project_forbids_being_violated():
    # the forbidden-resources guard still scans these same files, so a skip can never be used to add one
    for path in TF:
        text = path.read_text()
        for banned in ("aws_wafv2", "aws_kms_key", "aws_nat_gateway", "aws_vpc", "aws_acm_certificate"):
            assert banned not in text, (path, banned)
