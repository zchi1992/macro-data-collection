# GitHub Actions workflow inventory

This repository owns its executable workflows under `.github/workflows/`.
Shared policy and the bot PR template come from
[`zchi1992/coding-agent-configs`](https://github.com/zchi1992/coding-agent-configs).
The installed bot workflow matches the current shared template at
`ef567b669a013b4f68941261e4593a899c90288d`. Shared guidance, templates,
helpers, and the initialize-project skill were refreshed from that main revision.
Ordinary tasks use the installed local copies.

Reusable documents, templates, and helpers live under `.agent/shared/`.
Helper adaptations resolve the project root from their installed location,
check the installed template paths, follow Ruff import ordering, and exclude
virtual environments and worktrees from Markdown traversal. The project keeps
its PostgreSQL/Python CI checks. The installed PR template matches its shared
copy. Workflow templates under `.agent/shared/templates/` are inert.

PR #9 continues on its existing `docs/sync-agent-guidance` branch under the
owner's explicit repair request; new branches use `agent/`.

| Workflow | Trigger | Checks or action | Credentials |
| --- | --- | --- | --- |
| `.github/workflows/ci.yml` | Push and PR | Python 3.13 with PostgreSQL 18; frozen uv install, lock check, workflow YAML syntax, local Markdown links and GitHub template parity, Ruff, Pyright, database upgrade and registry sync, full pytest suite | Repository `GITHUB_TOKEN` for checkout; local test database password |
| `.github/workflows/bot-pull-request.yml` | Manual dispatch on `main` | Open or locate an agent branch PR to `main` | `zchi1992-agent` GitHub App token with Contents: read and Pull requests: write |

Agents create `agent/<task-description>` branches and must use the bot Actions
workflow to create PRs. Do not use `gh pr create` or a direct PR creation API
call. Push the branch, then dispatch `bot-pull-request.yml` from `main` with
`head`, `title`, and `body` inputs. Include the data or schema impact,
validation results, risks, and review notes in the PR description. The
`bot-pull-request` GitHub environment must allow `main` and provide
`AGENT_APP_CLIENT_ID` as an environment variable and
`AGENT_APP_PRIVATE_KEY` as an environment secret. The App must be installed on
this repository with Contents: read and Pull requests: write. The workflow
checks the App slug, does not check out task-branch code with the App token,
does not merge, and leaves an existing PR unchanged.

The App creates the PR under its identity; it does not push commits or rewrite
their authors. The `agent/` convention is an instruction to agents and an input
validation rule in the bot workflow. It does not reject other branch names at push time.
Server-side branch restrictions require separately configured repository rules
and distinct automation credentials if agents and humans currently share a
GitHub identity.

Keep this inventory current when workflow triggers, checks, permissions, or
shared template revisions change. GitHub's completed runs, not YAML syntax
alone, establish whether a workflow operated successfully.
