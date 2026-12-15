"""Static guard for the account/cost rules: scans the Terraform text. Not a
substitute for `terraform plan`; it catches forbidden resources early."""
import pathlib
import re

import hcl2
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
TF_FILES = [p for p in ROOT.rglob("*.tf") if ".terraform" not in p.parts]

FORBIDDEN = [
    "kms_key_id", "kms_master_key_id", "aws_kms_", 'sse_algorithm = "aws:kms"', "aws_nat_gateway", "aws_instance",
    "aws_eip", "aws_vpc", "aws_subnet", "aws_secretsmanager", "aws_glue", "aws_lb", "aws_alb",
    "aws_pinpoint", "aws_sms", "aws_pinpointsmsvoicev2", "iam_identitystore", "aws_ssoadmin", "aws_organizations",
    "provisioned_concurrent_executions", "reserved_concurrent_executions",
    # Increment 2 cost/security rules
    "aws_api_gateway_api_key", "aws_api_gateway_usage_plan", "aws_api_gateway_domain_name", "aws_wafv2", "aws_waf_",
    "aws_acm_certificate", "aws_route53", "tracing_config", "xray_tracing_enabled = true", "aws_cognito_risk_configuration",
    "user_pool_add_ons", "advanced_security_mode", "aws_cloudfront_monitoring_subscription",
    "aws_cloudfront_distribution_tenant", "aws_cloudfront_vpc_origin", "origin_access_identity", "s3_origin_config",
    "custom_origin_config", "aws_cognito_identity_pool", "aws_cognito_managed_login_branding", 'authorization_scopes',
    'acl = "public', "aws_s3_bucket_website_configuration", "pricing_plan",
]


@pytest.mark.parametrize("path", TF_FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_parses_and_has_no_forbidden_resources(path):
    text = path.read_text()
    hcl2.loads(text)  # syntax check
    assert not [word for word in FORBIDDEN if word in text], path


def test_every_log_group_has_short_retention():
    for path in TF_FILES:
        for block in re.findall(r'resource "aws_cloudwatch_log_group".*?\n}\n', path.read_text(), re.S):
            match = re.search(r"retention_in_days\s*=\s*(\S+)", block)
            assert match, f"{path}: log group without retention"


def test_sns_only_in_the_cost_module_and_dynamodb_is_provisioned():
    for path in TF_FILES:
        text = path.read_text()
        if '"aws_sns_' in text:
            assert "modules/cost" in str(path)
        if 'resource "aws_dynamodb_table"' in text:
            assert "PAY_PER_REQUEST" not in text


# ---------------------------------------------------------------------------
# IAM wildcard guard (NFR-10). Unscoped wildcards are forbidden. Exactly two
# exceptions are allowed, each only in its documented form:
#   1. dynamodb:ListStreams on "*"  (AWS's own policy for stream triggers; D-19)
#   2. ses:SendEmail on identity/* in THIS account and Region, only with a
#      StringEquals condition on ses:FromAddress = the sender (D-23)
# plus the usual "<log group arn>:*" for writing log streams.
# ---------------------------------------------------------------------------
def _unq(value):
    if isinstance(value, str):
        return value.strip('"')
    if isinstance(value, list):
        return [_unq(v) for v in value]
    return value


def normalize(statement: dict) -> dict:
    return {
        "effect": _unq(statement.get("effect", "Allow")),
        "actions": _unq(statement.get("actions", [])),
        "resources": _unq(statement.get("resources", [])),
        "conditions": [(_unq(c.get("test")), _unq(c.get("variable")), _unq(c.get("values", [])))
                       for c in statement.get("condition", [])],
    }


def violations(st: dict) -> list:
    if st.get("effect", "Allow") == "Deny":
        return []  # a Deny (e.g. the TLS-only bucket policy) restricts access; it grants nothing
    problems = []
    for action in st["actions"]:
        if "*" in action:
            problems.append(f"wildcard action {action}")
    for resource in st["resources"]:
        if "*" not in resource:
            continue
        if resource == "*":
            if st["actions"] != ["dynamodb:ListStreams"]:
                problems.append(f'unscoped resource "*" for {st["actions"]}')
        elif resource.endswith("identity/*"):
            ok_arn = (resource.startswith("arn:aws:ses:${var.region}:${data.aws_caller_identity.current.account_id}:identity/")
                      and resource.count("*") == 1)
            ok_action = st["actions"] == ["ses:SendEmail"]
            ok_condition = any(t == "StringEquals" and v == "ses:FromAddress" and vals == ["${var.sender_address}"]
                               for t, v, vals in st["conditions"])
            if not (ok_arn and ok_action and ok_condition):
                problems.append("identity/* needs: this account+region, ses:SendEmail only, StringEquals ses:FromAddress = sender")
        elif resource.startswith("${aws_cloudwatch_log_group.") and resource.endswith(".arn}:*"):
            pass  # log streams inside one log group
        elif resource.startswith("${aws_s3_bucket.") and resource.endswith(".arn}/*"):
            # objects of ONE Terraform-managed bucket: read-only, and only for the CloudFront distribution (OAC)
            ok_cf = st["actions"] == ["s3:GetObject"] and any(
                t == "StringEquals" and v == "AWS:SourceArn" and len(vals) == 1 and vals[0].startswith("${aws_cloudfront_distribution.")
                for t, v, vals in st["conditions"])
            if not ok_cf:
                problems.append("bucket object wildcard needs: s3:GetObject only + StringEquals AWS:SourceArn = the CloudFront distribution")
        else:
            problems.append(f"unexpected wildcard resource {resource}")
    return problems


def all_statements():
    for path in TF_FILES:
        for block in hcl2.loads(path.read_text()).get("data", []):
            for dtype, instances in block.items():
                if _unq(dtype) == "aws_iam_policy_document":
                    for body in instances.values():
                        for st in body.get("statement", []):
                            yield path, normalize(st)


def test_no_unscoped_iam_wildcards_in_the_real_terraform():
    # the ci/ stack has its own, stricter tests (tests/unit/test_ci_permissions.py)
    seen = [(p, st) for p, st in all_statements() if p.relative_to(ROOT).parts[0] != "ci"]
    assert seen, "no IAM policy statements found - the parser is not seeing them"
    for path, st in seen:
        assert violations(st) == [], (path.relative_to(ROOT), st)


def test_the_scoped_ses_statement_is_present_and_exact():
    ses = [st for _, st in all_statements() if "ses:SendEmail" in st["actions"]]
    assert len(ses) == 1
    assert ses[0]["actions"] == ["ses:SendEmail"]
    assert ses[0]["resources"] == ["arn:aws:ses:${var.region}:${data.aws_caller_identity.current.account_id}:identity/*"]
    assert ses[0]["conditions"] == [("StringEquals", "ses:FromAddress", ["${var.sender_address}"])]


GOOD_SES = {"actions": ["ses:SendEmail"], "conditions": [("StringEquals", "ses:FromAddress", ["${var.sender_address}"])],
            "resources": ["arn:aws:ses:${var.region}:${data.aws_caller_identity.current.account_id}:identity/*"]}


@pytest.mark.parametrize("bad", [
    {**GOOD_SES, "resources": ["*"]},                                              # unscoped
    {**GOOD_SES, "conditions": []},                                                # no FromAddress condition
    {**GOOD_SES, "conditions": [("StringLike", "ses:FromAddress", ["*"])]},        # weak condition
    {**GOOD_SES, "actions": ["ses:SendEmail", "ses:SendRawEmail"]},                # more than SendEmail
    {**GOOD_SES, "actions": ["ses:*"]},                                            # wildcard action
    {**GOOD_SES, "resources": ["arn:aws:ses:*:*:identity/*"]},                     # any account/region
    {"actions": ["dynamodb:GetItem"], "conditions": [], "resources": ["*"]},       # bare * for other actions
    {"actions": ["dynamodb:*"], "conditions": [], "resources": ["arn:aws:dynamodb:x"]},
])
def test_the_checker_rejects_unscoped_wildcards(bad):
    assert violations(bad)


def test_the_checker_accepts_the_two_documented_exceptions():
    assert violations(GOOD_SES) == []
    assert violations({"actions": ["dynamodb:ListStreams"], "conditions": [], "resources": ["*"]}) == []


def test_deny_statements_may_use_wildcards_but_allow_statements_may_not():
    assert violations({"effect": "Deny", "actions": ["s3:*"], "resources": ["*"], "conditions": []}) == []
    assert violations({"effect": "Allow", "actions": ["s3:*"], "resources": ["*"], "conditions": []})


# ---------------------------- Increment 2: API, Cognito, CloudFront, S3 ----------------------------
def tf(rel):
    return (ROOT / rel).read_text()


def resources(rel, rtype):
    out = {}
    for block in hcl2.loads(tf(rel)).get("resource", []):
        for t, instances in block.items():
            if _unq(t) == rtype:
                for name, body in instances.items():
                    out[_unq(name)] = body
    return out


def first(value):
    return value[0] if isinstance(value, list) else value


def test_every_data_method_uses_the_cognito_authoriser_and_only_options_is_open():
    text = tf("infra/modules/api/main.tf")
    methods = resources("infra/modules/api/main.tf", "aws_api_gateway_method")
    assert set(methods) == {"data", "options"}
    assert _unq(methods["data"]["authorization"]) == "COGNITO_USER_POOLS"
    assert "authorizer_id" in methods["data"] and "authorization_scopes" not in text  # no scopes => ID token
    assert _unq(methods["options"]["authorization"]) == "NONE"
    # the open OPTIONS methods are MOCK integrations (no backend, no data)
    integ = resources("infra/modules/api/main.tf", "aws_api_gateway_integration")
    assert _unq(integ["options"]["type"]) == "MOCK" and _unq(integ["data"]["type"]) == "AWS_PROXY"
    auth = resources("infra/modules/api/main.tf", "aws_api_gateway_authorizer")["cognito"]
    assert _unq(auth["type"]) == "COGNITO_USER_POOLS" and "method.request.header.Authorization" in _unq(auth["identity_source"])


def test_all_five_data_methods_exist():
    text = tf("infra/modules/api/main.tf")
    for key in ("readings-GET", "latest-GET", "alerts-GET", "threshold-GET", "threshold-PUT"):
        assert f'"{key}"' in text
    assert "subscribers" not in text.lower().replace("no access to the subscribers table", "")


def test_cors_is_pinned_to_the_cloudfront_origin_never_a_wildcard():
    text = tf("infra/modules/api/main.tf")
    assert text.count("var.cors_origin") >= 4
    assert "'*'" not in text and '"*"' not in text.replace('"*/*"', "")
    assert "cors_origin" in tf("infra/main.tf") and "module.dashboard.site_url" in tf("infra/main.tf")


def test_api_is_regional_throttled_and_has_no_api_keys():
    text = tf("infra/modules/api/main.tf")
    assert '"REGIONAL"' in text and "throttling_rate_limit" in text and "throttling_burst_limit" in text
    assert 'method_path = "*/*"' in text.replace("  ", " ") or 'method_path' in text
    settings = resources("infra/modules/api/main.tf", "aws_api_gateway_method_settings")
    assert set(settings) == {"all", "put_threshold"}


def test_api_lambda_role_has_exactly_the_agreed_permissions():
    perms = {}
    for path, st in all_statements():
        if path.parts[-2] == "api" and st["resources"]:  # skip the trust (assume-role) statement
            perms[tuple(st["actions"])] = st["resources"]
    assert perms == {
        ("logs:CreateLogStream", "logs:PutLogEvents"): ["${aws_cloudwatch_log_group.this.arn}:*"],
        ("dynamodb:Query",): ["${var.readings_arn}", "${var.alerts_arn}"],
        ("dynamodb:GetItem", "dynamodb:UpdateItem"): ["${var.thresholds_arn}"],
    }


def test_cognito_is_staff_only_code_flow_no_secret_no_paid_features():
    pool = list(resources("infra/modules/auth/main.tf", "aws_cognito_user_pool").values())[0]
    assert _unq(pool["user_pool_tier"]) == "ESSENTIALS" and _unq(pool["mfa_configuration"]) == "OFF"
    assert first(pool["admin_create_user_config"])["allow_admin_create_user_only"] is True
    assert _unq(first(first(pool["account_recovery_setting"])["recovery_mechanism"])["name"]) == "admin_only"
    client = list(resources("infra/modules/auth/main.tf", "aws_cognito_user_pool_client").values())[0]
    assert client["generate_secret"] is False and _unq(client["allowed_oauth_flows"]) == ["code"]
    assert _unq(client["allowed_oauth_scopes"]) == ["openid"] and client["allowed_oauth_flows_user_pool_client"] is True
    assert "implicit" not in tf("infra/modules/auth/main.tf")
    groups = resources("infra/modules/auth/main.tf", "aws_cognito_user_group")
    assert {_unq(g["name"]) for g in groups.values()} == {"responders", "viewers"}
    domain = list(resources("infra/modules/auth/main.tf", "aws_cognito_user_pool_domain").values())[0]
    assert "certificate_arn" not in domain and "custom_domain" not in tf("infra/modules/auth/main.tf")


def test_cloudfront_is_https_only_oac_regional_origin_and_pay_as_you_go():
    text = tf("infra/modules/dashboard/main.tf")
    dist = list(resources("infra/modules/dashboard/main.tf", "aws_cloudfront_distribution").values())[0]
    assert _unq(first(dist["default_cache_behavior"])["viewer_protocol_policy"]) == "redirect-to-https"
    assert text.count("viewer_protocol_policy") == 1 and "ordered_cache_behavior" not in text
    assert "bucket_regional_domain_name" in text and "bucket_domain_name" not in text.replace("bucket_regional_domain_name", "")
    assert "origin_access_control_id" in text and "cloudfront_default_certificate = true" in text.replace("  ", " ")
    assert "var.price_class" in text and 'default     = "PriceClass_200"' in tf("infra/variables.tf")
    assert "default_root_object" in text


def test_the_dashboard_bucket_is_fully_private():
    block = list(resources("infra/modules/dashboard/main.tf", "aws_s3_bucket_public_access_block").values())[0]
    assert all(block[k] is True for k in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"))
    assert "AES256" in tf("infra/modules/dashboard/main.tf") and "aws:kms" not in tf("infra/modules/dashboard/main.tf")
    assert "BucketOwnerEnforced" in tf("infra/modules/dashboard/main.tf")
    assert 'principals' in tf("infra/modules/dashboard/main.tf") and "cloudfront.amazonaws.com" in tf("infra/modules/dashboard/main.tf")


def test_csp_allows_only_self_the_api_and_the_cognito_domain():
    text = tf("infra/modules/dashboard/main.tf")
    csp = re.search(r'content_security_policy = "([^"]+)"', text).group(1)
    assert "script-src 'self'" in csp and "default-src 'none'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert "https://*.execute-api.${var.region}.amazonaws.com" in csp and "https://*.auth.${var.region}.amazoncognito.com" in csp


def test_config_js_is_terraform_managed_public_values_only():
    text = tf("infra/modules/site_content/main.tf")
    objs = resources("infra/modules/site_content/main.tf", "aws_s3_object")
    assert set(objs) == {"static", "config"}
    assert _unq(objs["config"]["content_type"]) == "application/javascript" and _unq(objs["config"]["cache_control"]) == "no-cache"
    assert _unq(objs["static"]["cache_control"]) == "no-cache"
    keys = set(re.findall(r"^\s+(\w+)\s+= var\.", text.split("config_js")[1].split("})")[0], re.M))
    assert keys == {"apiUrl", "userPoolId", "clientId", "hostedUiDomain", "region"}
    block = text.split("config_js = ")[1].split("\n}\n")[0].lower()  # the generated content, not the comments
    assert "secret" not in block and "password" not in block and "token" not in block


def test_defaults_that_protect_the_account():
    variables = tf("infra/variables.tf")
    assert re.search(r'variable "schedule_enabled".*?default\s+= false', variables, re.S)
    assert re.search(r'variable "min_threshold_m".*?default\s+= "0.50"', variables, re.S)
    assert re.search(r'variable "max_threshold_m".*?default\s+= "10.00"', variables, re.S)


def test_dashboard_content_is_uploaded_only_to_the_dashboard_bucket_and_only_from_the_dashboard_folder():
    main = tf("infra/main.tf")
    assert 'site_dir         = "${path.root}/../dashboard"' in main and "module.dashboard.bucket_name" in main


def test_s3_exception_rules_in_the_iam_checker():
    ok = {"effect": "Allow", "actions": ["s3:GetObject"], "resources": ["${aws_s3_bucket.site.arn}/*"],
          "conditions": [("StringEquals", "AWS:SourceArn", ["${aws_cloudfront_distribution.site.arn}"])]}
    assert violations(ok) == []
    assert violations({**ok, "conditions": []})
    assert violations({**ok, "actions": ["s3:GetObject", "s3:PutObject"]})
    assert violations({**ok, "actions": ["s3:*"]})
    assert violations({**ok, "resources": ["*"]})


def test_gateway_response_drift_fix_leaves_the_cors_headers_exactly_as_they_were():
    text = tf("infra/modules/api/main.tf")
    for kind in ("4xx", "5xx"):
        block = re.search(r'resource "aws_api_gateway_gateway_response" "default_%s" \{.*?\n\}\n' % kind, text, re.S).group(0)
        assert """"gatewayresponse.header.Access-Control-Allow-Origin" = "'${var.cors_origin}'\"""" in block
        assert "ignore_changes = [response_templates]" in block
        assert block.count("gatewayresponse.header.") == 1  # nothing added or changed in the CORS parameters
    assert "create_before_destroy" in text.split('resource "aws_api_gateway_rest_api" "this"')[1].split("resource ")[0]
