"""Integration tests run against the DEPLOYED stack in your AWS account.
They send real (sandbox) emails: each breach = one email per active subscriber
(about $0.0002 each on the Essentials plan) and counts toward the 200/day cap.

    export AWS_PROFILE=hydroguard
    HYDROGUARD_INTEGRATION=1 pytest tests/integration -v -s
"""
import json
import os
import subprocess

import boto3
import pytest

if os.environ.get("HYDROGUARD_INTEGRATION") != "1":
    pytest.skip("set HYDROGUARD_INTEGRATION=1 to run against AWS", allow_module_level=True)


@pytest.fixture(scope="session")
def stack():
    raw = subprocess.run(["terraform", "-chdir=infra", "output", "-json"], check=True, capture_output=True, text=True).stdout
    return {key: value["value"] for key, value in json.loads(raw).items()}


@pytest.fixture(scope="session")
def region():
    return os.environ.get("AWS_REGION", "af-south-1")


@pytest.fixture(scope="session")
def lam(region):
    return boto3.client("lambda", region_name=region)


@pytest.fixture(scope="session")
def tables(stack, region):
    db = boto3.resource("dynamodb", region_name=region)
    return {name: db.Table(stack[f"{name}_table"]) for name in ("readings", "alerts", "thresholds")}


@pytest.fixture(scope="session")
def logs(region):
    return boto3.client("logs", region_name=region)


@pytest.fixture(scope="session")
def cognito(region):
    return boto3.client("cognito-idp", region_name=region)


@pytest.fixture(scope="session")
def staff_tokens(stack, cognito):
    """Three TEMPORARY test users (responder, viewer, no group) signed in with admin credentials.
    Synthetic addresses, no email is sent, all deleted afterwards. Needs the Terraform variable
    enable_test_auth_flow = true (the default)."""
    import sys
    import uuid
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts"))
    from _staff import generate_password

    pool, client = stack["user_pool_id"], stack["app_client_id"]
    made, tokens = [], {}
    try:
        for label, group in (("responder", "responders"), ("viewer", "viewers"), ("nogroup", None)):
            username = f"hg-test-{label}-{uuid.uuid4().hex[:8]}@example.invalid"
            password = generate_password()
            cognito.admin_create_user(UserPoolId=pool, Username=username, MessageAction="SUPPRESS", TemporaryPassword=password,
                                      UserAttributes=[{"Name": "email", "Value": username}, {"Name": "email_verified", "Value": "true"}])
            made.append(username)
            cognito.admin_set_user_password(UserPoolId=pool, Username=username, Password=password, Permanent=True)
            if group:
                cognito.admin_add_user_to_group(UserPoolId=pool, Username=username, GroupName=group)
            try:
                result = cognito.admin_initiate_auth(UserPoolId=pool, ClientId=client, AuthFlow="ADMIN_USER_PASSWORD_AUTH",
                                                     AuthParameters={"USERNAME": username, "PASSWORD": password})
            except cognito.exceptions.InvalidParameterException as exc:
                pytest.fail("ADMIN_USER_PASSWORD_AUTH is not enabled on the app client: apply with enable_test_auth_flow = true. "
                            f"({type(exc).__name__})", pytrace=False)
            tokens[label] = result["AuthenticationResult"]["IdToken"]
        yield tokens
    finally:
        for username in made:
            try:
                cognito.admin_delete_user(UserPoolId=pool, Username=username)
            except Exception:  # best effort; the pool is deleted at teardown anyway
                pass
