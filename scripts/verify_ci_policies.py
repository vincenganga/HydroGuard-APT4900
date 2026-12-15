"""Check the two CI roles with the AWS IAM policy simulator (SimulatePrincipalPolicy: free, read-only, changes nothing).

Run AFTER you applied ci/ and BEFORE the first workflow run:
    AWS_PROFILE=hydroguard python scripts/verify_ci_policies.py --state-bucket <your state bucket>

It replays the same must-allow / must-deny lists as tests/unit/test_ci_permissions.py against the REAL roles in your
account, so a typo, a wrong resource pattern or a missing attachment shows up now. It cannot know every action Terraform
will call (that only the first real run proves); it proves the scoping and the denials. Prints counts and the
mismatching action names only.
"""
import argparse
import os
import sys

import boto3

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tests.unit import test_ci_permissions as spec  # noqa: E402  (the lists live next to the tests)

ROLES = {"plan": "gha-hydroguard-plan", "apply": "gha-hydroguard-apply"}


def localize(text, account, bucket):
    return text.replace(spec.ACCT, account).replace(spec.STATE_BUCKET, bucket)


def context_for(action, resource):
    if action == "iam:PassRole":
        return [{"ContextKeyName": "iam:PassedToService", "ContextKeyValues": ["lambda.amazonaws.com"], "ContextKeyType": "string"}]
    if action in ("lambda:CreateEventSourceMapping", "lambda:UpdateEventSourceMapping"):
        return [{"ContextKeyName": "lambda:FunctionArn", "ContextKeyValues": [resource_for_function(resource)], "ContextKeyType": "string"}]
    return []


def resource_for_function(_resource):
    return f"arn:aws:lambda:{spec.REGION}:{spec.ACCT}:function:hydroguard-api"


def build_cases(account, bucket):
    cases = []
    for role, allow, deny in (("plan", spec.PLAN_MUST_ALLOW, spec.PLAN_MUST_DENY), ("apply", spec.APPLY_MUST_ALLOW, spec.APPLY_MUST_DENY)):
        for expect, items in ((True, allow), (False, deny)):
            for action, token in items:
                resource = localize(spec.res(token), account, bucket)
                cases.append((role, action, resource, expect))
    return cases


def decision(iam, role_arn, action, resource, account):
    context = [dict(c, ContextKeyValues=[localize(v, account, "x") for v in c["ContextKeyValues"]]) for c in context_for(action, resource)]
    kwargs = {"PolicySourceArn": role_arn, "ActionNames": [action], "ResourceArns": [resource]}
    if context:
        kwargs["ContextEntries"] = context
    return iam.simulate_principal_policy(**kwargs)["EvaluationResults"][0]["EvalDecision"]


def verify(iam, account, bucket, say=print):
    role_arns = {k: f"arn:aws:iam::{account}:role/{v}" for k, v in ROLES.items()}
    mismatches, total = [], 0
    for role, action, resource, expect in build_cases(account, bucket):
        total += 1
        got = decision(iam, role_arns[role], action, resource, account) == "allowed"
        if got != expect:
            mismatches.append((role, action, "should be ALLOWED" if expect else "should be DENIED"))
    say(f"{total - len(mismatches)} of {total} checks match.")
    for role, action, problem in mismatches:
        say(f"  MISMATCH {role}: {action} {problem}")
    return mismatches


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state-bucket", required=True)
    args = ap.parse_args(argv)
    account = boto3.client("sts").get_caller_identity()["Account"]
    sys.exit(1 if verify(boto3.client("iam"), account, args.state_bucket) else 0)


if __name__ == "__main__":
    main()
