"""The CI roles (ci/*.tf): trust pinned to exact subjects, no admin, no wildcard actions, every
wildcard resource justified in docs/CI_PERMISSIONS.md, size limits, and a small local IAM evaluator that
proves the scoping on the project's REAL resource names. Not a substitute for the AWS policy
simulator (scripts/verify_ci_policies.py) or for the first real CI run: conditions are not evaluated here."""
import fnmatch
import json
import pathlib
import re

import hcl2
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
CI = ROOT / "ci"
ACCT, REGION, P = "111111111111", "af-south-1", "hydroguard"
STATE_BUCKET, STATE_KEY = "hydroguard-tfstate-abc12345", "hydroguard/terraform.tfstate"
VARS = {"var.region": REGION, "var.project": P, "var.github_repo": "vincenganga/HydroGuard",
        "var.state_bucket": STATE_BUCKET, "var.state_key": STATE_KEY, "var.apply_environment": "production",
        "data.aws_caller_identity.current.account_id": ACCT}
PLAN_DOCS, APPLY_DOCS = ["plan_a", "plan_b"], ["apply_core", "apply_data", "apply_edge"]


def unq(v):
    if isinstance(v, str):
        return v.strip('"')
    if isinstance(v, list):
        return [unq(x) for x in v]
    return v


def parsed():
    out = {"locals": {}, "docs": {}, "text": ""}
    for path in sorted(CI.glob("*.tf")):
        text = path.read_text()
        out["text"] += text
        data = hcl2.loads(text)
        for block in data.get("locals", []):
            out["locals"].update({unq(k): unq(v) for k, v in block.items()})
        for block in data.get("data", []):
            for dtype, instances in block.items():
                if unq(dtype) == "aws_iam_policy_document":
                    for name, body in instances.items():
                        out["docs"][unq(name)] = body
    return out


P_ = parsed()


def resolve(value, depth=0):
    """Replace ${var.x}, ${local.y}, ${data...} with test values."""
    assert depth < 8
    def sub(m):
        expr = m.group(1).strip()
        if expr in VARS:
            return VARS[expr]
        if expr.startswith("local."):
            return resolve(P_["locals"][expr[6:]], depth + 1)
        raise AssertionError(f"cannot resolve ${{{expr}}}")
    return re.sub(r"\$\{([^}]+)\}", sub, value)


def statements(doc):
    out = []
    for st in P_["docs"][doc]["statement"]:
        out.append({
            "sid": unq(st["sid"]), "effect": unq(st.get("effect", "Allow")),
            "actions": unq(st.get("actions", [])),
            "resources": [resolve(r) for r in unq(st.get("resources", []))],
            "conditions": [(unq(c["test"]), unq(c["variable"]), [resolve(v) for v in unq(c["values"])]) for c in st.get("condition", [])],
        })
    return out


def allows(docs, action, resource):
    for doc in docs:
        for st in statements(doc):
            if st["effect"] == "Allow" and any(fnmatch.fnmatchcase(action, a) for a in st["actions"]) \
                    and any(fnmatch.fnmatchcase(resource, r) for r in st["resources"]):
                return True
    return False


def arn(service, rest, region=REGION):
    return f"arn:aws:{service}:{region}:{ACCT}:{rest}"


R = {
    "role_api": f"arn:aws:iam::{ACCT}:role/hydroguard-api", "role_eval": f"arn:aws:iam::{ACCT}:role/hydroguard-evaluation",
    "fn": arn("lambda", "function:hydroguard-api"), "table_readings": arn("dynamodb", "table/hydroguard-readings"),
    "table_thresholds": arn("dynamodb", "table/hydroguard-thresholds"), "table_subscribers": arn("dynamodb", "table/hydroguard-subscribers"),
    "table_alerts": arn("dynamodb", "table/hydroguard-alerts"), "bucket": "arn:aws:s3:::hydroguard-dashboard-abc12345",
    "object": "arn:aws:s3:::hydroguard-dashboard-abc12345/index.html", "state": f"arn:aws:s3:::{STATE_BUCKET}/{STATE_KEY}",
    "lock": f"arn:aws:s3:::{STATE_BUCKET}/{STATE_KEY}.tflock", "ci_state": f"arn:aws:s3:::{STATE_BUCKET}/hydroguard/ci.tfstate",
    "rule": arn("events", "rule/hydroguard-every-5-minutes"), "log": arn("logs", "log-group:/aws/lambda/hydroguard-ingestion"),
    "ses": arn("ses", "identity/someone@example.com"), "topic": arn("sns", "hydroguard-billing-alarm", "us-east-1"),
    "alarm": arn("cloudwatch", "alarm:hydroguard-estimated-charges", "us-east-1"), "budget": f"arn:aws:budgets::{ACCT}:budget/hydroguard-monthly-strict",
    "apis": f"arn:aws:apigateway:{REGION}::/restapis", "api_res": f"arn:aws:apigateway:{REGION}::/restapis/abc123/resources/x",
    "pool": arn("cognito-idp", "userpool/af-south-1_AbCdEf"), "dist": f"arn:aws:cloudfront::{ACCT}:distribution/E123ABC",
    "gha_apply": f"arn:aws:iam::{ACCT}:role/gha-hydroguard-apply", "gha_plan": f"arn:aws:iam::{ACCT}:role/gha-hydroguard-plan",
}

APPLY_MUST_ALLOW = [
    ("iam:CreateRole", "role_api"), ("iam:PutRolePolicy", "role_eval"), ("iam:DeleteRolePolicy", "role_api"), ("iam:PassRole", "role_api"),
    ("lambda:CreateFunction", "fn"), ("lambda:UpdateFunctionCode", "fn"), ("lambda:AddPermission", "fn"), ("lambda:PutFunctionEventInvokeConfig", "fn"),
    ("lambda:CreateEventSourceMapping", "*"), ("lambda:DeleteEventSourceMapping", "*"),
    ("dynamodb:CreateTable", "table_readings"), ("dynamodb:UpdateTable", "table_alerts"), ("dynamodb:PutItem", "table_thresholds"),
    ("s3:CreateBucket", "bucket"), ("s3:PutBucketPolicy", "bucket"), ("s3:PutObject", "object"), ("s3:DeleteObject", "object"),
    ("s3:GetObject", "state"), ("s3:PutObject", "state"), ("s3:PutObject", "lock"), ("s3:DeleteObject", "lock"),
    ("events:PutRule", "rule"), ("events:PutTargets", "rule"), ("events:DisableRule", "rule"),
    ("logs:CreateLogGroup", "log"), ("logs:PutRetentionPolicy", "log"),
    ("ses:VerifyEmailIdentity", "ses"), ("sns:CreateTopic", "topic"), ("sns:Subscribe", "topic"),
    ("cloudwatch:PutMetricAlarm", "alarm"), ("budgets:ModifyBudget", "budget"),
    ("apigateway:POST", "apis"), ("apigateway:PUT", "api_res"), ("apigateway:DELETE", "api_res"),
    ("cognito-idp:CreateUserPool", "*"), ("cognito-idp:CreateUserPoolClient", "pool"), ("cognito-idp:CreateUserPoolDomain", "pool"),
    ("cloudfront:CreateDistributionWithTags", "*"), ("cloudfront:UpdateDistribution", "dist"), ("cloudfront:CreateOriginAccessControl", "*"),
]
APPLY_MUST_DENY = [
    # privilege escalation and the CI roles themselves
    ("iam:CreateUser", "*"), ("iam:CreateAccessKey", "*"), ("iam:AttachRolePolicy", "role_api"), ("iam:CreatePolicy", "*"),
    ("iam:PutRolePolicy", "gha_apply"), ("iam:PutRolePolicy", "gha_plan"), ("iam:UpdateAssumeRolePolicy", "gha_plan"),
    ("iam:DeleteRole", "gha_apply"), ("iam:CreateRole", f"arn:aws:iam::{ACCT}:role/AdminRole"), ("iam:PassRole", "gha_apply"),
    ("sts:AssumeRole", "gha_apply"), ("iam:CreateOpenIDConnectProvider", "*"), ("iam:DeleteOpenIDConnectProvider", "*"),
    # contacts, data and email
    ("dynamodb:GetItem", "table_subscribers"), ("dynamodb:Query", "table_subscribers"), ("dynamodb:Scan", "table_subscribers"),
    ("dynamodb:GetItem", "table_readings"), ("dynamodb:Query", "table_alerts"), ("dynamodb:PutItem", "table_readings"),
    ("dynamodb:DeleteItem", "table_subscribers"), ("ses:SendEmail", "*"), ("ses:SendRawEmail", "*"), ("sns:Publish", "topic"),
    ("lambda:InvokeFunction", "fn"),
    # state: only the application's own state and lock
    ("s3:GetObject", "ci_state"), ("s3:PutObject", "ci_state"), ("s3:DeleteObject", "ci_state"),
    ("s3:GetObject", f"arn:aws:s3:::{STATE_BUCKET}/other.tfstate"), ("s3:PutObject", "arn:aws:s3:::some-other-bucket/x"),
    # not our names
    ("lambda:CreateFunction", arn("lambda", "function:other-fn")), ("dynamodb:CreateTable", arn("dynamodb", "table/other-table")),
    ("events:PutRule", arn("events", "rule/other-rule")), ("s3:CreateBucket", "arn:aws:s3:::other-bucket"),
    ("cloudwatch:PutMetricAlarm", arn("cloudwatch", "alarm:other", "us-east-1")), ("sns:CreateTopic", arn("sns", "other-topic", "us-east-1")),
    ("apigateway:POST", "arn:aws:apigateway:us-east-1::/restapis"), ("logs:CreateLogGroup", arn("logs", "log-group:/aws/lambda/other")),
    # services the project must never use
    ("kms:CreateKey", "*"), ("kms:Encrypt", "*"), ("ec2:RunInstances", "*"), ("ec2:CreateVpc", "*"), ("ec2:CreateNatGateway", "*"),
    ("ec2:AllocateAddress", "*"), ("secretsmanager:CreateSecret", "*"), ("glue:CreateJob", "*"),
    ("elasticloadbalancing:CreateLoadBalancer", "*"), ("wafv2:CreateWebACL", "*"), ("route53:CreateHostedZone", "*"),
    ("acm:RequestCertificate", "*"), ("sso:CreateInstance", "*"), ("organizations:CreateAccount", "*"),
    ("sms-voice:SendTextMessage", "*"), ("sns:SetSMSAttributes", "*"), ("ce:GetCostAndUsage", "*"), ("xray:PutTraceSegments", "*"),
    ("cognito-idp:AdminCreateUser", "pool"), ("cognito-idp:AdminSetUserPassword", "pool"),
]
PLAN_MUST_ALLOW = [
    ("s3:GetObject", "state"), ("s3:ListBucket", f"arn:aws:s3:::{STATE_BUCKET}"), ("dynamodb:DescribeTable", "table_readings"),
    ("dynamodb:GetItem", "table_thresholds"), ("lambda:GetFunction", "fn"), ("lambda:GetPolicy", "fn"), ("iam:GetRole", "role_api"),
    ("iam:GetRolePolicy", "role_eval"), ("events:DescribeRule", "rule"), ("logs:DescribeLogGroups", f"arn:aws:logs:{REGION}:{ACCT}:log-group:*"),
    ("ses:GetIdentityVerificationAttributes", "ses"), ("sns:GetTopicAttributes", "topic"), ("cloudwatch:DescribeAlarms", "*"),
    ("budgets:ViewBudget", "budget"), ("apigateway:GET", "api_res"), ("cognito-idp:DescribeUserPool", "pool"),
    ("cloudfront:GetDistribution", "dist"), ("s3:GetBucketPolicy", "bucket"), ("s3:GetObject", "object"),
]
PLAN_MUST_DENY = [
    ("s3:PutObject", "state"), ("s3:DeleteObject", "lock"), ("s3:PutObject", "lock"), ("s3:GetObject", "ci_state"), ("s3:PutObject", "object"),
    ("iam:CreateRole", "role_api"), ("iam:PassRole", "role_api"), ("lambda:UpdateFunctionCode", "fn"), ("lambda:InvokeFunction", "fn"),
    ("dynamodb:PutItem", "table_thresholds"), ("dynamodb:UpdateItem", "table_thresholds"), ("dynamodb:CreateTable", "table_readings"),
    ("dynamodb:GetItem", "table_subscribers"), ("dynamodb:GetItem", "table_readings"), ("dynamodb:GetItem", "table_alerts"),
    ("dynamodb:Query", "table_subscribers"), ("dynamodb:Scan", "table_readings"), ("ses:VerifyEmailIdentity", "ses"), ("ses:SendEmail", "*"),
    ("sns:Subscribe", "topic"), ("sns:Publish", "topic"), ("apigateway:PUT", "api_res"), ("apigateway:POST", "apis"), ("apigateway:DELETE", "api_res"),
    ("cloudfront:UpdateDistribution", "dist"), ("cloudfront:CreateDistribution", "*"), ("cognito-idp:DeleteUserPool", "pool"),
    ("cognito-idp:AdminGetUser", "pool"), ("cognito-idp:ListUsers", "pool"), ("kms:Decrypt", "*"), ("ec2:DescribeInstances", "*"),
    ("ce:GetCostAndUsage", "*"), ("sts:AssumeRole", "gha_apply"),
]


def res(token):
    return R.get(token, token)


@pytest.mark.parametrize("action,token", APPLY_MUST_ALLOW)
def test_apply_role_can_do_what_terraform_needs_on_the_projects_real_names(action, token):
    assert allows(APPLY_DOCS, action, res(token)), f"{action} on {token} is not allowed"


@pytest.mark.parametrize("action,token", APPLY_MUST_DENY)
def test_apply_role_cannot_escalate_read_contacts_send_email_or_leave_the_project(action, token):
    assert not allows(APPLY_DOCS, action, res(token)), f"{action} on {token} IS allowed"


@pytest.mark.parametrize("action,token", PLAN_MUST_ALLOW)
def test_plan_role_can_read_what_a_plan_needs(action, token):
    assert allows(PLAN_DOCS, action, res(token)), f"{action} on {token} is not allowed"


@pytest.mark.parametrize("action,token", PLAN_MUST_DENY)
def test_plan_role_cannot_write_or_read_any_data(action, token):
    assert not allows(PLAN_DOCS, action, res(token)), f"{action} on {token} IS allowed"


def test_plan_role_actions_are_read_verbs_only():
    for doc in PLAN_DOCS:
        for st in statements(doc):
            for action in st["actions"]:
                verb = action.split(":")[1]
                assert re.match(r"(Get|Describe|List|View|GET)", verb), f"{doc}/{st['sid']}: {action} is not a read action"


def code_only(text):
    return "\n".join(re.sub(r"\s#.*$", "", line) for line in text.splitlines() if not line.lstrip().startswith("#"))


def test_no_admin_no_managed_policies_no_wildcard_actions():
    text = code_only(P_["text"])
    for banned in ("AdministratorAccess", "PowerUserAccess", "arn:aws:iam::aws:policy", "managed_policy_arns"):
        assert banned not in text, banned
    for doc in PLAN_DOCS + APPLY_DOCS:
        for st in statements(doc):
            assert st["effect"] == "Allow"
            for action in st["actions"]:
                assert re.fullmatch(r"[a-z0-9-]+:[A-Za-z]+", action) or action == "apigateway:GET", f"wildcard or odd action {action}"
                assert "*" not in action and "?" not in action


# ------------------------------------------------------------------ wildcard resources must be justified
def is_name_scoped(resource):
    return bool(re.search(r"hydroguard-[^/:]*\*", resource)) or "*" not in resource


def wild_statements():
    return [(d, st) for d in PLAN_DOCS + APPLY_DOCS for st in statements(d) if not all(is_name_scoped(r) for r in st["resources"])]


def test_every_wildcard_statement_is_named_wild_and_justified_in_the_docs():
    docs = (ROOT / "docs" / "CI_PERMISSIONS.md").read_text()
    wild = wild_statements()
    assert wild
    for doc, st in wild:
        assert st["sid"].startswith("Wild"), f"{doc}/{st['sid']} has a wildcard resource but is not named Wild*"
        assert st["sid"] in docs, f"{st['sid']} is not explained in docs/CI_PERMISSIONS.md"
    names = {st["sid"] for _, st in wild}
    for doc in PLAN_DOCS + APPLY_DOCS:
        for st in statements(doc):
            if st["sid"].startswith("Wild"):
                assert st["sid"] in names, f"{st['sid']} is named Wild but has no wildcard resource"


def test_bare_star_resources_are_only_for_calls_aws_cannot_scope():
    allowed = {"lambda:GetEventSourceMapping", "lambda:ListEventSourceMappings", "lambda:CreateEventSourceMapping",
               "lambda:UpdateEventSourceMapping", "lambda:DeleteEventSourceMapping", "cloudwatch:DescribeAlarms",
               "cognito-idp:DescribeUserPoolDomain", "cognito-idp:CreateUserPool", "cloudfront:ListCachePolicies",
               "cloudfront:CreateDistribution", "cloudfront:CreateDistributionWithTags", "cloudfront:CreateOriginAccessControl",
               "cloudfront:CreateResponseHeadersPolicy"}
    for doc in PLAN_DOCS + APPLY_DOCS:
        for st in statements(doc):
            if "*" in st["resources"]:
                assert set(st["actions"]) <= allowed, f"{doc}/{st['sid']}: bare * for {set(st['actions']) - allowed}"


def test_the_event_source_mapping_create_is_limited_to_this_projects_functions():
    st = next(s for s in statements("apply_core") if s["sid"] == "WildLambdaMappingsCreateUpdate")
    assert st["conditions"] == [("ArnLike", "lambda:FunctionArn", [f"arn:aws:lambda:{REGION}:{ACCT}:function:hydroguard-*"])]


def test_pass_role_goes_to_lambda_only():
    st = next(s for s in statements("apply_core") if s["actions"] == ["iam:PassRole"])
    assert st["conditions"] == [("StringEquals", "iam:PassedToService", ["lambda.amazonaws.com"])]


# ------------------------------------------------------------------ trust policies
def trust(name):
    st = P_["docs"][name]["statement"][0]
    return {"actions": unq(st["actions"]), "conds": [(unq(c["test"]), unq(c["variable"]), unq(c["values"])) for c in st["condition"]]}


def test_trust_is_oidc_with_audience_and_exact_subjects_only():
    for name in ("trust_plan", "trust_apply"):
        t = trust(name)
        assert t["actions"] == ["sts:AssumeRoleWithWebIdentity"]
        tests = {(c[0], c[1]) for c in t["conds"]}
        assert tests == {("StringEquals", "token.actions.githubusercontent.com:aud"), ("StringEquals", "token.actions.githubusercontent.com:sub")}
        aud = next(c for c in t["conds"] if c[1].endswith(":aud"))
        assert aud[2] == ["sts.amazonaws.com"]
    assert "StringLike" not in P_["text"] and "ForAnyValue" not in P_["text"]


def test_subjects_are_pinned_to_the_repo_and_contain_no_wildcards():
    plan = resolve(P_["locals"]["plan_subjects"][0] if isinstance(P_["locals"]["plan_subjects"], list) else P_["locals"]["plan_subjects"])
    text = P_["text"]
    assert 'plan_subjects = ["repo:${local.repo}:pull_request", "repo:${local.repo}:ref:refs/heads/main"]' in text.replace("  ", " ")
    assert 'repo:${local.repo}:environment:${var.apply_environment}' in text and 'repo:${local.repo}:ref:refs/heads/main"' in text
    assert "*" not in "".join(re.findall(r'"repo:[^"]*"', text))
    assert plan.startswith("repo:vincenganga/HydroGuard:")
    assert 'default     = "vincenganga/HydroGuard"' in (CI / "variables.tf").read_text().replace("  ", " ") or "vincenganga/HydroGuard" in (CI / "variables.tf").read_text()


def test_role_names_cannot_be_matched_by_the_apply_roles_own_iam_scope():
    assert 'name                 = "gha-${local.p}-plan"' in P_["text"] and 'name                 = "gha-${local.p}-apply"' in P_["text"]
    assert not fnmatch.fnmatchcase(R["gha_apply"], R["role_api"].replace("hydroguard-api", "hydroguard-*"))
    assert "max_session_duration = 3600" in P_["text"]


def test_the_ci_state_key_differs_from_the_application_state_key():
    assert 'key          = "hydroguard/ci.tfstate"' in (CI / "versions.tf").read_text()
    assert 'default     = "hydroguard/terraform.tfstate"' in (CI / "variables.tf").read_text()


# ------------------------------------------------------------------ IAM size limits
@pytest.mark.parametrize("doc", PLAN_DOCS + APPLY_DOCS)
def test_each_managed_policy_fits_iams_6144_character_limit_with_margin(doc):
    body = {"Version": "2012-10-17", "Statement": []}
    for st in statements(doc):
        item = {"Sid": st["sid"], "Effect": "Allow", "Action": st["actions"], "Resource": st["resources"]}
        if st["conditions"]:
            item["Condition"] = {t: {v: vals} for t, v, vals in st["conditions"]}
        body["Statement"].append(item)
    size = len(json.dumps(body, separators=(",", ":")))
    assert size <= 5800, f"{doc} is about {size} characters (limit 6144; keep a margin)"


def test_at_most_five_managed_policies_are_attached_and_none_inline():
    assert "aws_iam_role_policy\"" not in P_["text"]
    assert P_["text"].count('resource "aws_iam_policy"') == 5
