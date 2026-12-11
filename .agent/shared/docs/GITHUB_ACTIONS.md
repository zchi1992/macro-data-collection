# Shared GitHub Actions and SDLC

This adopted document describes the central configuration repository. The
consumer workflow inventory and project overrides are in
[`docs/GITHUB_ACTIONS.md`](../../../docs/GITHUB_ACTIONS.md).

## Ownership and source of truth

This repository owns the shared SDLC policy and portable workflow templates.
Each adopting repository owns its executable files under `.github/workflows/`
and a local workflow inventory. Reading global agent instructions does not
install or activate GitHub Actions.

The canonical bot template is
[`templates/github/bot-pull-request.yml`](../templates/github/bot-pull-request.yml).
This is a manually adopted template, not a GitHub organization template or a
cross-repository runtime dependency. Changes are propagated through separate
reviewed PRs; consumers record the adopted revision in their local inventory.
Until those PRs merge, existing default-branch workflows remain authoritative.

The reusable pull request template is
[`templates/github/PULL_REQUEST.md`](../templates/github/PULL_REQUEST.md).
It is a copy of [`.github/PULL_REQUEST_TEMPLATE.md`](../../../.github/PULL_REQUEST_TEMPLATE.md),
which GitHub uses automatically for pull requests in this repository.

## Workflow inventory for this repository

| File | Trigger | Purpose | Credentials |
| --- | --- | --- | --- |
| `.github/workflows/ci.yml` | Push and PR | Check commit whitespace, parse installed/template workflow YAML, validate local Markdown file links and template parity | Read-only GITHUB_TOKEN |
| `.github/workflows/bot-pull-request.yml` | Manual dispatch on main | Open or locate a PR from an existing same-repository `agent/` branch to main | Repository-scoped GitHub App token |

CI checks documentation and configuration in this repository. Application
repositories should define checks against their own dependency manifest,
lockfile and test commands. Prefer Python for checks that can be implemented
in Python; keep check scripts readable and call them from the workflow.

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
protection. The `ci` workflow compares a newly created branch with its merge
base on `main`, so existing whitespace elsewhere in the repository cannot
block the first push.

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

Repository rules should require the appropriate CI job (`validate` here)
and eligible human review where supported.
Verify the actual check names from a completed run before configuring them.
Repository settings and secrets are managed separately; committing these files
does not prove that protections or credentials are configured.

Rollback is a reviewed PR reverting the workflow/template change. Existing
consumer copies remain on their adopted version until separately updated.

Reference: [GitHub workflow reuse documentation](https://docs.github.com/en/actions/concepts/workflows-and-actions/reusing-workflow-configurations).
