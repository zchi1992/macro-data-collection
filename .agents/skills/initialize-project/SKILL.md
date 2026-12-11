---
name: initialize-project
description: Use when initializing a local or cloud project with coding-agent-configs, or updating its shared rules while preserving project-specific requirements.
---

# Initialize Project

Integrate the general rules and all available skills from `https://github.com/zchi1992/coding-agent-configs` into the target project, then check the effective configuration. This file is self-contained and can be read directly before the skill is installed.

## Integrate

1. Read the target's applicable instructions and inspect its Git state. Preserve existing work and use a task branch. Follow applicable worktree requirements for complex planned work; report missing required capabilities before dependent work. If the project has no remote or base branch, complete authorized local setup and report the PR limitation.
2. Obtain current `main` in a temporary directory with `mktemp -d` and `git clone --depth 1 --branch main https://github.com/zchi1992/coding-agent-configs.git <temporary-directory>/source`, unless the user supplies another source. Read its `AGENTS.md`, `.agent/PLANS.md`, and relevant guidance, including `docs/SDLC.md`. No release, pin, or version manifest is required.
3. Inspect the actual source files. Merge central instructions into the project's root `AGENTS.md` and planning rules into `.agent/PLANS.md`. Copy reusable guidance, templates, and helpers to `.agent/shared/docs/`, `.agent/shared/templates/`, and `.agent/shared/scripts/`. Exclude central development plans, historical reports, Git metadata, caches, and credentials. Keep workflow templates inert unless activation is separately requested.
4. Copy every available skill package from `.agents/skills/` or the documented source skills directory to the target's `.agents/skills/<name>/`, including references, scripts, assets, and licenses. For a name collision, select one active implementation according to project requirements and record the decision. A mentioned third-party skill is not necessarily included.
5. Compare before writing: leave identical files unchanged and patch differing files while preserving project customizations. Do not blindly use `--force` or follow destination symlinks outside the project. An installer is optional; inspect it first and use explicit copying/patching if absent or unsuitable.
6. State the loading paths and override precedence in the target `AGENTS.md`. Explicit project requirements override central defaults within platform instructions and user authorization. Record each replacement's scope and reason there, then reconcile affected documents and skills. Preserve the user's branch, PR, and human-merge requirements. Resolve consequential ambiguity before dependent changes.
7. Repair relocated links and script paths. For example, root `docs/SDLC.md` becomes `.agent/shared/docs/SDLC.md`; the planning file's `../templates/PLAN.md` becomes `shared/templates/PLAN.md`. Ordinary work must use installed local copies without needing the temporary source checkout.

## Verify and deliver

- Re-read root/nested instructions, plans, SDLC, and affected skills for agreement on language, commands, worktrees, tests, and review/merge authority. Explicit consistent overrides pass; unexplained contradictions do not.
- Check local paths, unique skill names, `name`/`description` metadata, package assets, and required dependencies. Verify runtime discovery separately; report missing skills or a necessary session restart.
- Run relevant project checks and `git diff --check`. Compare again with unchanged source and requirements: no duplicate sections or loss of overrides should result.
- Summarize installed/adapted/skipped items, overrides, checks, and remaining blockers in the PR or final response. No separate integration report or development-plan document is required by this skill.
- Submit changes through the project's PR workflow; leave merge to the human. For a no-change rerun, report no change. Remove only the task-created temporary checkout after verifying installed references are independent of it.
