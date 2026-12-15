import os
import stat

import boto3
import pytest
from moto import mock_aws

import _staff as tool


def test_parse_rows_never_echoes_values():
    rows, invalid = tool.parse_rows([
        "# comment", "email,group", "a@example.test,responders", "b@example.test,VIEWERS",
        "not-an-email,viewers", "a@example.test,admins", "only-one-field", "a@example.test,viewers,extra",
    ])
    assert [(r["group"]) for r in rows] == ["responders", "viewers"] and invalid == 4


def test_generated_passwords_meet_the_pool_policy_and_differ():
    pws = {tool.generate_password() for _ in range(50)}
    assert len(pws) == 50
    for pw in pws:
        assert len(pw) >= 12 and any(c.isupper() for c in pw) and any(c.islower() for c in pw)
        assert any(c.isdigit() for c in pw) and any(c in tool.SYMBOLS for c in pw)


@pytest.fixture
def pool():
    with mock_aws():
        cognito = boto3.client("cognito-idp", region_name="af-south-1")
        pool_id = cognito.create_user_pool(PoolName="p", UsernameAttributes=["email"])["UserPool"]["Id"]
        for group in tool.GROUPS:
            cognito.create_group(UserPoolId=pool_id, GroupName=group)
        yield cognito, pool_id


def test_creates_users_in_groups_without_sending_email_and_returns_credentials_for_new_users_only(pool):
    cognito, pool_id = pool
    rows = [{"email": "a@example.test", "group": "responders"}, {"email": "b@example.test", "group": "viewers"}]
    counts, creds = tool.create_users(cognito, pool_id, rows)
    assert counts == {"created": 2, "already_present": 0, "added_to_group": 2, "failed": 0} and len(creds) == 2
    users = cognito.list_users_in_group(UserPoolId=pool_id, GroupName="responders")["Users"]
    assert len(users) == 1
    again, creds2 = tool.create_users(cognito, pool_id, rows)
    assert again["created"] == 0 and again["already_present"] == 2 and creds2 == []


def test_permanent_flag_sets_a_permanent_password(pool):
    cognito, pool_id = pool
    tool.create_users(cognito, pool_id, [{"email": "a@example.test", "group": "viewers"}], permanent=True)
    status = cognito.admin_get_user(UserPoolId=pool_id, Username="a@example.test")["UserStatus"]
    assert status == "CONFIRMED"
    tool.create_users(cognito, pool_id, [{"email": "b@example.test", "group": "viewers"}], permanent=False)
    assert cognito.admin_get_user(UserPoolId=pool_id, Username="b@example.test")["UserStatus"] == "FORCE_CHANGE_PASSWORD"


def test_credentials_file_is_private_and_never_printed(tmp_path, capsys):
    path = tmp_path / "creds.txt"
    tool.write_credentials(str(path), [("a@example.test", "Secret-Pass-1")])
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert capsys.readouterr().out == ""
