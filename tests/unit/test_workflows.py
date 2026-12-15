"""The GitHub Actions workflows: OIDC only, least privilege, manual gated apply, pinned tools."""
import pathlib
import re

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"
CI, DEPLOY = (yaml.safe_load((WF / n).read_text()) for n in ("ci.yml", "deploy.yml"))
CI_TEXT, DEPLOY_TEXT = (WF / "ci.yml").read_text(), (WF / "deploy.yml").read_text()
ALLOWED_SECRETS = {"AWS_PLAN_ROLE_ARN", "AWS_APPLY_ROLE_ARN", "TF_STATE_BUCKET", "SENDER_ADDRESS", "NOTIFICATION_EMAIL", "GITHUB_TOKEN"}


def on(wf):  # PyYAML reads the key `on` as boolean True
    return wf.get("on", wf.get(True))


@pytest.mark.parametrize("text", [CI_TEXT, DEPLOY_TEXT])
def test_no_long_lived_aws_keys_anywhere(text):
    code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
    for banned in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "aws-access-key-id", "aws-secret-access-key", "AWS_SESSION_TOKEN"):
        assert banned not in code, banned
    assert "role-to-assume" in code and "id-token: write" in code


@pytest.mark.parametrize("text", [CI_TEXT, DEPLOY_TEXT])
def test_only_the_documented_secrets_are_used_and_never_contacts(text):
    used = set(re.findall(r"secrets\.([A-Za-z0-9_]+)", text))
    assert used <= ALLOWED_SECRETS, used - ALLOWED_SECRETS
    code = "\n".join(l for l in text.lower().splitlines() if not l.lstrip().startswith("#"))
    for banned in ("subscribers", "staff", "recipients", ".csv", "credentials.local"):
        assert banned not in code, banned  # subscriber and staff lists never go to CI


def test_ci_workflow_is_checks_and_a_read_only_plan_and_never_applies():
    assert set(CI["jobs"]) == {"checks", "plan"}
    if set(on(CI)) == {"workflow_dispatch"}:  # the public copy: manual only
        assert "Public copy: manual only" in CI_TEXT
    else:
        assert set(on(CI)) == {"pull_request", "push"} and on(CI)["pull_request"]["branches"] == ["main"]
    assert "terraform -chdir=infra apply" not in CI_TEXT and "-auto-approve" not in CI_TEXT
    assert "AWS_APPLY_ROLE_ARN" not in CI_TEXT
    assert "pull_request_target" not in CI_TEXT + DEPLOY_TEXT
    assert "-lock=false" in CI_TEXT and "-lockfile=readonly" in CI_TEXT


def test_the_checks_job_has_no_aws_access_at_all():
    job = CI["jobs"]["checks"]
    assert "permissions" not in job or "id-token" not in job.get("permissions", {})
    assert "configure-aws-credentials" not in str(job) and "secrets." not in str(job)
    steps = " ".join(str(s.get("run", "")) for s in job["steps"])
    assert "terraform fmt -check" in steps and "validate" in steps and "pytest" in steps and "checkov" in steps


def test_workflow_default_permissions_are_read_only_and_oidc_is_per_job():
    for wf in (CI, DEPLOY):
        assert wf["permissions"] == {"contents": "read"}
    assert CI["jobs"]["plan"]["permissions"] == {"id-token": "write", "contents": "read"}
    assert "id-token" not in CI["jobs"]["checks"].get("permissions", {})


def test_the_plan_job_skips_fork_pull_requests():
    cond = CI["jobs"]["plan"]["if"]
    assert "github.event.pull_request.head.repo.full_name == github.repository" in cond


def test_plan_uses_only_the_read_only_role():
    for wf in (CI, DEPLOY):
        plan = wf["jobs"]["plan"]
        creds = [s for s in plan["steps"] if "configure-aws-credentials" in str(s.get("uses", ""))]
        assert len(creds) == 1 and creds[0]["with"]["role-to-assume"] == "${{ secrets.AWS_PLAN_ROLE_ARN }}"


def test_deploy_is_manual_only_main_only_and_needs_a_typed_confirmation():
    assert set(on(DEPLOY)) == {"workflow_dispatch"}
    assert on(DEPLOY)["workflow_dispatch"]["inputs"]["confirm"]["required"] is True
    cond = DEPLOY["jobs"]["plan"]["if"]
    assert "github.ref == 'refs/heads/main'" in cond and "inputs.confirm == 'APPLY'" in cond


def test_apply_runs_in_the_protected_environment_after_the_plan_with_the_apply_role():
    apply = DEPLOY["jobs"]["apply"]
    assert apply["environment"] == "production" and apply["needs"] == "plan"
    creds = [s for s in apply["steps"] if "configure-aws-credentials" in str(s.get("uses", ""))]
    assert len(creds) == 1 and creds[0]["with"]["role-to-assume"] == "${{ secrets.AWS_APPLY_ROLE_ARN }}"
    assert "AWS_APPLY_ROLE_ARN" not in str(DEPLOY["jobs"]["plan"])


def test_apply_applies_only_the_saved_plan_never_auto_approve_never_destroy():
    commands = [line.strip() for job in DEPLOY["jobs"].values() for step in job["steps"] for line in str(step.get("run", "")).splitlines()]
    applies = [c for c in commands if re.search(r"\bterraform\b.*\bapply\b", c)]
    assert applies == ["terraform -chdir=infra apply -input=false tfplan"]
    for banned in ("-auto-approve", "destroy", "-target", "-refresh=false"):
        assert banned not in DEPLOY_TEXT


def test_deploys_cannot_overlap_and_the_saved_plan_is_short_lived():
    assert DEPLOY["concurrency"] == {"group": "terraform-apply", "cancel-in-progress": False}
    upload = next(s for s in DEPLOY["jobs"]["plan"]["steps"] if "upload-artifact" in str(s.get("uses", "")))
    assert upload["with"]["retention-days"] == 1


def test_secrets_reach_terraform_as_tf_var_environment_variables_only():
    for job in (CI["jobs"]["plan"], DEPLOY["jobs"]["plan"], DEPLOY["jobs"]["apply"]):
        env = job["env"]
        assert env["TF_VAR_sender_address"] == "${{ secrets.SENDER_ADDRESS }}"
        assert env["TF_VAR_notification_email"] == "${{ secrets.NOTIFICATION_EMAIL }}"
        assert env["TF_STATE_BUCKET"] == "${{ secrets.TF_STATE_BUCKET }}"


def test_the_dashboard_needs_no_upload_step_and_no_invalidation():
    for text in (CI_TEXT, DEPLOY_TEXT):
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
        assert "s3 sync" not in code and "s3 cp" not in code and "create-invalidation" not in code


def test_tools_are_version_pinned():
    assert CI["env"]["TF_VERSION"] == "1.17.2" == DEPLOY["env"]["TF_VERSION"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", CI["env"]["CHECKOV_VERSION"]) and 'checkov==${CHECKOV_VERSION}' in CI_TEXT
    assert CI["env"]["PYTHON_VERSION"] == "3.13"
    for text in (CI_TEXT, DEPLOY_TEXT):
        for use in re.findall(r"uses:\s*(\S+)", text):
            assert re.fullmatch(r"[\w./-]+@v\d+", use), f"{use} must be pinned to a version tag"
            assert use.split("/")[0] in {"actions", "hashicorp", "aws-actions"}  # first-party and HashiCorp/AWS actions only


def test_a_failed_aws_login_prints_the_oidc_subject_for_diagnosis():
    for text in (CI_TEXT, DEPLOY_TEXT):
        assert "OIDC subject (sub claim)" in text
        assert '["sub"]' in text and "ACTIONS_ID_TOKEN_REQUEST_URL" in text
    assert 'print("OIDC subject (sub claim):", json.loads(base64.urlsafe_b64decode(part))["sub"])' in CI_TEXT  # prints the claim, never the token
