# GitHub Actions workflow inventory

This file combines shared bot PR guidance with the workflows installed in this repository. Refresh the inventory when a workflow's triggers, checks or permissions change.

| Installed workflow | Trigger | Checks or action | Credentials |
| --- | --- | --- | --- |
| [CI](../../../.github/workflows/ci.yml) | Push and pull request | Python 3.13 and PostgreSQL 18. Check frozen dependencies, the lockfile, workflow YAML, Markdown links and template parity. Run Ruff, Pyright, the database upgrade, registry sync and pytest. | Read-only repository token and disposable test database |
| [Bot PR](../../../.github/workflows/bot-pull-request.yml) | Manual dispatch on `main` | Open or locate a pull request from a same-repository `agent/` branch to `main`. | Repository-scoped GitHub App token |
| [Staging collection](../../../.github/workflows/collect-data.yml) | Hourly UTC and manual dispatch | Run the isolated R2 verification script by default. Only live mode runs the production CLI. One publisher runs at a time with a 25-minute timeout. | Read-only repository token, staging bucket writer, live FRED key |

The bot workflow comes from [coding-agent-configs/templates/github/bot-pull-request.yml](https://github.com/zchi1992/coding-agent-configs/blob/main/templates/github/bot-pull-request.yml). CI compares it with the [installed reference copy](../templates/github/bot-pull-request.yml). CI also compares the [repository PR template](../../../.github/PULL_REQUEST_TEMPLATE.md) with its [shared copy](../templates/github/PULL_REQUEST.md). Templates under `.agent/shared/templates/` are inert.

## Staging collection

Create the `r2-staging` environment under Settings → Environments. Set environment
variables `ASSET_DATA_R2_ENDPOINT_URL` and `ASSET_DATA_R2_BUCKET`, and environment
secrets `ASSET_DATA_R2_ACCESS_KEY_ID` and `ASSET_DATA_R2_SECRET_ACCESS_KEY`.
Scope the writer to the private staging bucket. The fixture reads the checked-in
Treasury and FRED responses and requires no provider credentials. The FRED adapter uses
`ASSET_DATA_FRED_API_KEY` when live collection is authorized.

After the workflow reaches the default branch, enable Actions, select **Staging
collection → Run workflow**, and inspect the summary for the bucket, full object
key and status counts. Read the reported JSON with staging reader credentials.
The first run publishes five July 1 Treasury points and the June 30 SOFR observation under `fixtures/schedule/`.
Hourly replays of that date record skipped checkpoints and a fresh run report.
If publication was interrupted after the pointer advanced, a replay looks up
the stable task key in the published release history and repairs the checkpoint.

For a deliberate catalog rollback, pause publishers and retain both the old
head ID and the verified ancestor ID. After restoring the pointer, run
`uv run asset-data schedule repair --dataset DATASET --from-release OLD_HEAD --restored-release RESTORED_HEAD`
for live data. For sample data, use
`uv run python scripts/verify_r2_pipeline.py repair` with the same three options.
Each command uses the original bucket credentials and its own key space. This
compares both manifest histories and requeues precisely the missing targets.
Repeat the repair if interrupted and resume scheduling after it finishes.
Replays run in the configured catch-up batch size even when the lost range
extends beyond the ordinary overlap.

Run the same check from a checkout with
`uv run python scripts/verify_r2_pipeline.py`. Add
`--offline` to run against a new in-memory store. Preview uses local configuration
and optional `--state` JSON with a `streams` mapping keyed by
`provider_id/dataset_id/resource_id`. Each value is the object from its
`ops/checkpoints/` key.

The resource schedule sets release windows, calendars, retry intervals and
bounded overlap. Treasury and NY Fed use the SIFMA US government securities
market calendar, including Columbus Day, Veterans Day and date-specific
Good Friday sessions. On its first invocation a stream starts at the current target.
Following an outage it catches up from its checkpoint in bounded chunks.
Unpublished periods stay pending across missed wakeups and retry deadlines.
Each attempt records its next retry. An interrupted attempt has a one-hour lease
to allow an active publisher to finish before a second invocation fetches data.

After verifying the staging probe and fixture read-back, set environment variables
`ASSET_DATA_R2_STAGING_ACCEPTED=true` and `COLLECTION_MODE=live` to run due
provider jobs using the current time. Set environment secret `ASSET_DATA_FRED_API_KEY`
for the FRED stream. Live releases use the configured bucket root. To resume
the staging fixture set `COLLECTION_MODE=fixture`.

## Bot PR prerequisites and operation

For every adopting repository:

1. Install the `zchi1992-agent` GitHub App with Contents: read and Pull requests:
   write access to that repository.
2. Create the `bot-pull-request` environment and configure its deployment branch
   policy for `main`. Configure approval rules according to the owner's policy.
3. In the adopting repository, open **Settings → Environments → bot-pull-request**.
   Under **Environment variables**, add `AGENT_APP_CLIENT_ID` with the GitHub
   App's Client ID. Under **Environment secrets**, add
   `AGENT_APP_PRIVATE_KEY` with the full contents of the App's PEM private
   key. The workflow reads these names through `vars` and `secrets` in the
   `bot-pull-request` environment; configure each adopting repository.
   Find the Client ID under **Personal settings → Developer settings → GitHub
   Apps → zchi1992-agent → Edit** (use the Client ID, not the App ID).
   Manage private keys on that App's **Credentials → Key pairs** page. GitHub
   only provides the private key when it is generated; use an existing securely
   stored key or generate a new one. Never store the key in Git or copy its
   contents into documentation.
4. Merge the workflow PR through human review. The dispatch entry point must
   exist on the default branch before normal manual operation.
5. Create and push an `agent/<task-description>` branch, then dispatch the
   GitHub Actions workflow from `main` with a complete title and description:
   `gh workflow run bot-pull-request.yml --ref main -f head=agent/TASK -f title="PR title" -f body="Purpose and verification"`.
   Run this from the target repository or pass `--repo OWNER/REPO`. Do not use
   `gh pr create` or a direct PR creation API call.
6. Inspect the Actions run and resulting PR. The workflow verifies the App slug,
   rejects invalid branches/empty titles, and returns an existing open PR for
   the same head/base pair. It does not update that existing PR's title/body.

The workflow runs from the default branch, performs no checkout, and executes
no task-branch code with the App token. Its GITHUB_TOKEN has no granted
permissions. It does not merge, approve, deploy, or enforce repository branch
protection.

The `agent/` branch rule is an instruction to agents and a validation rule in
the bot workflow. It does not prevent a user or token from pushing another
branch name or a human from creating a PR directly.

The App token creates the PR as `zchi1992-agent`; it does not push the branch or
change existing commit authors. GitHub attributes commits to their recorded
author and committer, independently of the PR author. When agents and humans
push with the same account, GitHub cannot reliably distinguish their branch
creations for a server-side naming rule. Separate automation credentials and
repository rules are needed to enforce that distinction at push time.

CI requires no App credentials. A missing App installation, variable, secret,
or environment approval can block bot PR creation independently of CI.

## Adoption and updates

- Read the target project's `AGENTS.md` and workflow inventory before editing.
- Copy the bot template to `.github/workflows/bot-pull-request.yml` through a
  task branch and PR. This template targets `main` and the `zchi1992-agent`
  App; review all branch and identity checks if adapting it elsewhere.
- Add a project-appropriate `ci.yml`; never claim skipped or absent application
  tests have passed.
- Keep the project's `AGENTS.md` short: link its workflow inventory and require
  agents to update that inventory when triggers, checks or permissions change.
- Record workflow purpose, triggers, exact checks, credential names, required
  repository settings, template provenance and local deviations.
- Validate YAML syntax and embedded scripts, inspect permissions and input
  handling, then inspect actual Actions results after opening the PR.
- New shared-template versions require explicit adoption PRs. No automatic
  default-branch overwrite or automatic merge is part of this policy.
- When duplication becomes costly, extract stable jobs into reusable workflows
  with `workflow_call`, pin callers to reviewed commit SHAs, and keep triggers
  and repository-specific settings local.

## Validation and enforcement boundaries

YAML parsing checks syntax only; it does not validate the complete GitHub
Actions schema. The local link check validates Markdown file destinations,
not external URLs or heading anchors. The parity checks prevent this
repository's installed bot workflow and pull request template from drifting
from their reusable copies.

Repository rules should require the appropriate CI job (`test` here)
and eligible human review where supported.
Verify the actual check names from a completed run before configuring them.
Repository settings and secrets are managed separately; committing these files
does not prove that protections or credentials are configured.

Rollback is a reviewed PR reverting the workflow/template change. Existing
consumer copies remain on their adopted version until separately updated.

Reference: [GitHub workflow reuse documentation](https://docs.github.com/en/actions/concepts/workflows-and-actions/reusing-workflow-configurations).
