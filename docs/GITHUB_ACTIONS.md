# GitHub Actions workflow inventory

This repository owns its executable workflows under `.github/workflows/`.
Shared policy and the bot PR template come from
[`zchi1992/coding-agent-configs`](https://github.com/zchi1992/coding-agent-configs).
The bot workflow here adopts the proposed shared revision `7477134` from
PR #10; it requires separate review and merge in this repository.

| Workflow | Trigger | Checks or action | Credentials |
| --- | --- | --- | --- |
| `.github/workflows/ci.yml` | Push and PR | Python 3.13 with PostgreSQL 18; frozen uv install, lock check, Ruff, Pyright, database upgrade and registry sync, full pytest suite | Repository `GITHUB_TOKEN` for checkout; local test database password |
| `.github/workflows/bot-pull-request.yml` | Successful `ci` push run on `agent/**`, or manual dispatch on `main` | Open or locate an agent branch PR to `main` | `zchi1992-agent` GitHub App token with Contents: read and Pull requests: write |

Agents create `agent/<task-description>` branches and must use the bot Actions
workflow to create PRs. Do not use `gh pr create` or a direct PR creation API
call. A successful push run of `ci` starts the bot workflow after this change
is merged into `main`. It accepts only same-repository push runs on `agent/`
branches and checks that the successful commit is still the branch tip. The
automatic PR has a short branch-based description; update it with the data or
schema impact, validation results, risks, and review notes before review.

For a manual retry, dispatch `bot-pull-request.yml` from `main` with `head`,
`title`, and `body` inputs. The `bot-pull-request` GitHub environment must allow
`main` and provide `AGENT_APP_CLIENT_ID` as an environment variable and
`AGENT_APP_PRIVATE_KEY` as an environment secret. The App must be installed on
this repository with Contents: read and Pull requests: write. The workflow
checks the App slug, does not check out task-branch code with the App token,
does not merge, and leaves an existing PR unchanged.

The App creates the PR under its identity; it does not push commits or rewrite
their authors. The `agent/` convention is an instruction to agents and a filter
for automatic PR creation. It does not reject other branch names at push time.
Server-side branch restrictions require separately configured repository rules
and distinct automation credentials if agents and humans currently share a
GitHub identity.

Keep this inventory current when workflow triggers, checks, permissions, or
shared template revisions change. GitHub's completed runs, not YAML syntax
alone, establish whether a workflow operated successfully.
