# CI/CD setup (GitHub Actions with OIDC)

Two workflows. Nothing here uses AWS access keys.

| Workflow | Runs when | Does | AWS role |
|---|---|---|---|
| `ci.yml` | every pull request to `main` and every push to `main` | `terraform fmt -check`, `validate` (no AWS), unit tests, Checkov, then `terraform plan` | read-only `gha-hydroguard-plan` (jobs `checks` has **no** AWS access) |
| `deploy.yml` | **only** when you click *Run workflow* on `main` and type `APPLY` | plan (read-only role) then apply of **that saved plan** in the `production` environment | `gha-hydroguard-apply`, only in the `apply` job |

"On merge to main: the plan again plus a gated apply" is therefore: the push to `main` runs the plan again (`ci.yml`), and the apply is a
separate manual run of `deploy.yml` that stops at the environment's approval. Nothing is ever applied automatically.

The dashboard is a set of Terraform-managed S3 objects, so deploying the dashboard is just a normal apply. **No invalidation is needed:**
CloudFront uses the managed `CachingDisabled` policy, whose minimum, maximum and default TTL are all 0 seconds (AWS managed cache policies page),
and every object is also `Cache-Control: no-cache`.

## The one thing to check first: does your GitHub plan have approval gates?

GitHub's documentation says required reviewers (the manual approval) and wait timers are available **for public repositories on every plan,
but for private repositories only on GitHub Enterprise**, and that environments themselves are available for private repositories only on Pro,
Team and Enterprise. **Your repo is private.** I could not see your GitHub plan. Check Settings > Environments, then:

* **If you can create the `production` environment and add yourself as a required reviewer:** use the default (`apply_mode = "environment"`).
* **If not (likely on GitHub Free):** use `apply_mode = "main_ref"` in `ci/` and delete the `environment: production` line in `deploy.yml`.
  The gate is then (1) only people with write access can run it, (2) it runs only from `main`, (3) you must type `APPLY`, and (4) the role trusts only
  `repo:vincenganga/HydroGuard:ref:refs/heads/main`. That is weaker than a reviewer approval and I am telling you so plainly. A student
  plan (GitHub Education / Student Developer Pack) may include Pro, which has environments; whether it gives required reviewers on private
  repos is **not** something I could confirm.
* Do not leave `environment: production` in the workflow if the environment has no protection rules: the job would then run unattended
  once someone dispatches it, which is exactly what this design avoids.

If your plan allows it, also tick "prevent administrators from bypassing" on the environment, restrict deployment to the `main` branch, and add branch
protection on `main` requiring the `checks` and `plan` jobs. Branch protection on private repositories may be Pro/Team-only: unverified.

## GitHub Actions cost

GitHub's billing pages: private repositories on the Free plan get 2,000 included Linux minutes a month (Linux runs at 1x, other systems cost
more); extra minutes are billed. One `ci.yml` run is about 4 to 6 minutes, so about 20 runs a month is about 100 minutes: far below the allowance.
Set the Actions spending limit to $0 (Settings > Billing and plans) so it stops instead of charging. Artifacts: the saved plan is kept 1 day.
**Unverified:** GitHub's pricing changed during 2026 (one page lists $0.006 per Linux minute, an older cached page $0.008, and a third-party
article mentions further changes). It does not matter at this volume; check Billing > Usage once.

## One-time setup

1. **Provider check.** An account can have one GitHub OIDC provider:
   `aws iam list-open-id-connect-providers` (look for `token.actions.githubusercontent.com`). If present, set `create_oidc_provider = false`.
2. **Commit the lock file for Linux** so CI can use `-lockfile=readonly`:
   `terraform -chdir=infra providers lock -platform=linux_amd64 -platform=linux_arm64` (you are on Fedora, so keep that platform too), commit `infra/.terraform.lock.hcl`.
3. **Create the roles (you, by hand):**
   ```bash
   cd ci && cp backend.hcl.example backend.hcl && cp secrets.auto.tfvars.example secrets.auto.tfvars   # edit both (git-ignored)
   terraform init -backend-config=backend.hcl && terraform fmt -recursive && terraform validate
   terraform plan          # paste to me; expect 13 to add (12 if the OIDC provider already exists)
   terraform apply         # only after approval
   python ../scripts/verify_ci_policies.py --state-bucket <bucket>      # AWS policy simulator: expect "N of N checks match"
   ```
4. **GitHub secrets** (Settings > Secrets and variables > Actions > *Secrets*; these contain the account ID or your addresses, so they are not variables):
   `AWS_PLAN_ROLE_ARN` and `AWS_APPLY_ROLE_ARN` (from `terraform output`), `TF_STATE_BUCKET`, `SENDER_ADDRESS`, `NOTIFICATION_EMAIL`.
   Never add subscriber or staff lists: CI cannot and must not see them.
5. **Settings > Actions > General:** workflow permissions *Read repository contents*; allow actions from GitHub, hashicorp and aws-actions only.
6. **Environment** (if your plan allows): `production`, required reviewer = you, deployment branches = `main`.

## First run, in order

1. Open a pull request with the Increment 3 changes. Expect `checks` green and `plan` green with the plan in the run summary.
2. Merge. `ci.yml` runs again on `main`.
3. Actions > deploy > Run workflow on `main`, type `APPLY`. The `plan` job shows what will change; the `apply` job waits for your approval.
4. After the apply, `terraform plan` locally must say **No changes**.

## When something fails

| Symptom | Meaning | Do |
|---|---|---|
| "Not authorized to perform sts:AssumeRoleWithWebIdentity" | the token's `sub` does not match the trust policy | the failed step prints the `sub` claim (not a secret); compare with `terraform output`; send it to me |
| `AccessDenied ... not authorized to perform: <action>` | an action Terraform's provider needs is not in the role | add the action under the same statement in `ci/policies.tf`, re-apply `ci/` by hand, re-run. This is expected once or twice |
| "Saved plan is stale" | the state changed since the plan (for example a local apply) | run `deploy` again |
| `-lockfile=readonly` error | the committed lock file lacks the Linux hashes | step 2 above |
| the plan wants to disable the schedule | the rule was enabled by hand or by R-01; CI uses the default `schedule_enabled = false` | expected; do not deploy during R-01 |
