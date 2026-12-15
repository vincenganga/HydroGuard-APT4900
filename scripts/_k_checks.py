"""K-02 helper (and the evidence for K-01): usage against the free allowances, using ONLY free read APIs.

It never calls the Cost Explorer API (each request costs $0.01). K-01 itself (the bill is $0.00, no credits, no
alarm) is read in the Billing console: see docs/K_TESTS.md.

Used here: DynamoDB DescribeTable, Lambda GetFunctionConfiguration, CloudWatch GetMetricStatistics (a handful of calls;
CloudWatch's free tier for these API requests is stated as 1,000,000 a month, UNVERIFIED this session), CloudWatch DescribeAlarms,
SES GetSendQuota, CloudWatch Logs DescribeLogGroups. Allowances are the Always Free figures from AWS's pricing pages as
checked on 2026-12-02; API Gateway's free tier for this account is UNVERIFIED (shown for information only).
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import boto3

ALLOWANCES = {
    "Lambda requests (30 days)": 1_000_000,
    "Lambda GB-seconds (30 days)": 400_000,
    "DynamoDB provisioned read units": 25,
    "DynamoDB provisioned write units": 25,
    "CloudFront requests (30 days)": 10_000_000,
    "CloudWatch alarms": 10,
    "CloudWatch Logs stored (GB)": 5,
    "SES emails (last 24 h, sandbox cap)": 200,
    "API Gateway REST calls (30 days, free tier UNVERIFIED)": 1_000_000,
}


def percent(used, allowance):
    return round(100.0 * used / allowance, 4)


def row(name, used):
    allowance = ALLOWANCES[name]
    pct = percent(used, allowance)
    return {"service": name, "used": round(used, 4), "allowance": allowance, "percent": pct, "ok": pct < 100.0}


def provisioned_totals(descriptions):
    rcu = sum(d["Table"]["ProvisionedThroughput"]["ReadCapacityUnits"] for d in descriptions)
    wcu = sum(d["Table"]["ProvisionedThroughput"]["WriteCapacityUnits"] for d in descriptions)
    return rcu, wcu


def metric_sum(client, namespace, metric, dimensions, start, end, stat="Sum"):
    points = client.get_metric_statistics(Namespace=namespace, MetricName=metric, Dimensions=dimensions, StartTime=start, EndTime=end,
                                          Period=86400, Statistics=[stat])["Datapoints"]
    return sum(p[stat] for p in points)


def collect(names, region, clients, now=None):
    now = now or datetime.now(timezone.utc)
    start = now - timedelta(days=30)
    ddb, lam, cw, cw_us, ses, logs = (clients[k] for k in ("dynamodb", "lambda", "cloudwatch", "cloudwatch_us", "ses", "logs"))
    tables = [names[k] for k in ("readings_table", "thresholds_table", "alerts_table", "subscribers_table")]
    rcu, wcu = provisioned_totals([ddb.describe_table(TableName=t) for t in tables])
    invocations, gb_seconds = 0.0, 0.0
    for fn in (names["ingestion_function"], names["evaluation_function"], names["api_function"]):
        dim = [{"Name": "FunctionName", "Value": fn}]
        invocations += metric_sum(cw, "AWS/Lambda", "Invocations", dim, start, now)
        memory_gb = lam.get_function_configuration(FunctionName=fn)["MemorySize"] / 1024
        gb_seconds += metric_sum(cw, "AWS/Lambda", "Duration", dim, start, now) / 1000.0 * memory_gb
    api_calls = metric_sum(cw, "AWS/ApiGateway", "Count", [{"Name": "ApiName", "Value": "hydroguard-api"}], start, now)
    cf = metric_sum(cw_us, "AWS/CloudFront", "Requests", [{"Name": "DistributionId", "Value": names["cloudfront_distribution_id"]},
                                                          {"Name": "Region", "Value": "Global"}], start, now)
    alarms = len(cw_us.describe_alarms(AlarmNamePrefix="hydroguard-")["MetricAlarms"]) + len(cw.describe_alarms(AlarmNamePrefix="hydroguard-")["MetricAlarms"])
    stored = sum(g.get("storedBytes", 0) for g in logs.describe_log_groups(logGroupNamePrefix="/aws/lambda/hydroguard-")["logGroups"])
    quota = ses.get_send_quota()
    return [row("Lambda requests (30 days)", invocations), row("Lambda GB-seconds (30 days)", gb_seconds),
            row("DynamoDB provisioned read units", rcu), row("DynamoDB provisioned write units", wcu),
            row("CloudFront requests (30 days)", cf), row("CloudWatch alarms", alarms), row("CloudWatch Logs stored (GB)", stored / 1e9),
            row("SES emails (last 24 h, sandbox cap)", float(quota["SentLast24Hours"])),
            row("API Gateway REST calls (30 days, free tier UNVERIFIED)", api_calls)]


def main():
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "af-south-1"
    out = json.loads(subprocess.run(["terraform", "-chdir=infra", "output", "-json"], check=True, capture_output=True, text=True).stdout)
    names = {k: v["value"] for k, v in out.items()}
    clients = {"dynamodb": boto3.client("dynamodb", region_name=region), "lambda": boto3.client("lambda", region_name=region),
               "cloudwatch": boto3.client("cloudwatch", region_name=region), "cloudwatch_us": boto3.client("cloudwatch", region_name="us-east-1"),
               "ses": boto3.client("ses", region_name=region), "logs": boto3.client("logs", region_name=region)}
    rows = collect(names, region, clients)
    print(f"{'service':<58}{'used':>14}{'allowance':>12}{'percent':>10}")
    for r in rows:
        print(f"{r['service']:<58}{r['used']:>14}{r['allowance']:>12}{r['percent']:>9.3f}%  {'ok' if r['ok'] else 'OVER'}")
    print("\nK-02:", "PASS (every service is below 100% of its allowance)" if all(r["ok"] for r in rows) else "FAIL (a service is over its allowance)")
    print("K-01 is read by eye in the Billing console (see docs/K_TESTS.md). This script never calls Cost Explorer ($0.01 per API request).")
    sys.exit(0 if all(r["ok"] for r in rows) else 1)


if __name__ == "__main__":
    main()
