# GitHub Actions and SDLC

Shared policy: [coding-agent-configs SDLC](https://github.com/zchi1992/coding-agent-configs/blob/main/docs/SDLC.md).
Shared workflow management: [GitHub Actions guide](https://github.com/zchi1992/coding-agent-configs/blob/main/docs/GITHUB_ACTIONS.md).

## Workflow inventory

| File | Trigger | Checks or behavior | Credentials |
| --- | --- | --- | --- |
| `.github/workflows/ci.yml` | Every push and PR | Python 3.13; PostgreSQL 18; frozen uv install; lock check; Ruff; Pyright; database migrations; registry sync; full pytest suite | Ephemeral PostgreSQL test credentials; no provider API secrets |
| `.github/workflows/bot-pull-request.yml` | Manual dispatch on main | Open or locate a PR from an existing task branch to main as zchi1992-agent | AGENT_APP_CLIENT_ID variable and AGENT_APP_PRIVATE_KEY secret in scope of bot-pull-request environment |

CI commands, in order:

```sh
uv sync --frozen
uv lock --check
uv run ruff check .
uv run pyright
uv run asset-data db upgrade
uv run asset-data registry sync
uv run pytest
```

The CI service uses a disposable database. Its test password is not a production
credential. Keep live provider calls and production credentials out of CI.

## Shared template and local ownership

This repository's bot workflow at commit
`d5b7236e8ecae2a1f00a8efa0ba2caef1ee12d60` is the initial source of the
[shared bot template](https://github.com/zchi1992/coding-agent-configs/blob/main/templates/github-workflows/bot-pull-request.yml).
There are no local bot-template deviations at this baseline. The shared guide
and template links become available after the companion coding-agent-configs
PR merges. The executable files in this repository remain authoritative.

Adopt future shared-template updates through a task branch and PR, record the
adopted coding-agent-configs commit here, and validate changes before human
merge. Project-specific database, dependency and test settings remain local.

## Bot setup and use

Install the zchi1992-agent App on this repository with Contents: read and Pull
requests: write. Configure the bot-pull-request environment, restrict deployment
to main, and provide the named variable and secret. Their existence and repository
protection settings must be verified separately; this document does not certify
them.

After the workflow exists on main, push a task branch and dispatch:

```sh
gh workflow run bot-pull-request.yml --repo zchi1992/macro-data-collection --ref main -f head=TASK_BRANCH -f title="PR title" -f body="Purpose and verification"
```

Inspect the run and PR link. Existing open PRs for the same head/base are
returned unchanged. The workflow never checks out task-branch code, approves,
merges, or deploys. Human review and merge remain required by policy.

## Maintenance and verification

When editing Actions, update this inventory alongside triggers, check commands,
permissions, credential names and template revisions. Validate YAML and shell
syntax and inspect actual CI results. For branch protection, confirm the
`test` job's actual status-check name from a completed run. Do not infer
enforcement from AGENTS.md alone.

Revert workflow changes through a reviewed PR if rollback is needed.
