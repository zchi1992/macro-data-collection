# Software Development Lifecycle for Cloud Agents

This policy applies whenever a cloud coding agent changes a GitHub repository, including this configuration repository. It is a collaboration contract: the agent prepares a reviewable change and the human repository owner decides whether it enters the default branch. A task ends with a pull request (PR) ready for human review unless the user explicitly requests a different stopping point. Agent instructions do not by themselves prevent a GitHub credential from writing to a branch; repository rules provide that enforcement where available.

## 1. Intake and Scope

Read the applicable `AGENTS.md` files and task-specific guidance before changing code. Identify the requested outcome, acceptance criteria, repository, default branch, and current working tree. Clarify material ambiguity with the user. Use an ExecPlan under `.agent/PLANS.md` for complex features or significant refactors. Keep the issue or task reference in the branch name or PR body when one exists.

## 2. Branch and Implementation

Fetch the latest default branch, then create an `agent/<task-description>` branch from it. Every new branch created by an agent must use the `agent/` prefix; use a readable task description such as `agent/update-ci`. Do not write to the default branch. Inspect pre-existing work before editing, keep the diff focused, and make commits that explain the change. Push the task branch only after checking for secrets, generated files, and unrelated changes. Do not force-push a shared branch or rewrite another contributor's commits.

If a branch already exists for the task, continue there after checking its base and current state. If another agent owns the branch, coordinate through the PR or task record instead of overwriting its work.

## 3. Validation

Run checks relevant to the change: tests, linting, type checks, builds, documentation links, or a focused manual scenario. Record exact commands, results, and any checks that could not run. Confirm the diff against the default branch and verify that the user-visible outcome works when applicable. A passed build alone is not proof of behavior.

## 4. Pull Request and Review

Create a PR from the task branch to the default branch by dispatching the repository's bot GitHub Actions workflow. Never run `gh pr create` or call a PR creation API directly. If the workflow cannot run, report the blocker and preserve the branch. Use the repository PR template to explain the user outcome, implementation, validation evidence, risks, rollback considerations, and any open questions. Mark the PR as draft while work or validation remains; mark it ready when the agent believes it is reviewable. Do not claim that a draft or an opened PR has been merged.

Wait for required CI checks and human review. Address comments with new commits on the task branch and update the PR description when the scope or evidence changes. After changes that invalidate earlier approval or checks, request fresh review as required by repository rules.

## 5. Human Merge Gate

Only the human repository owner decides whether to merge and performs the final merge into `main` or another protected default branch. No coding agent, reviewer agent, automation, or service account may merge, enable auto-merge, bypass required checks, approve on behalf of the human, or push directly to the protected branch. An explicit user request for a particular merge is a separate decision and must be handled under the active platform's authorization rules.

After the human merges, an agent may verify the merged commit and report the result when asked. The agent must not describe a PR as deployed unless deployment was separately verified.

## 6. Multiple-Agent Responsibilities

The implementation agent owns the task branch, code, tests, and PR description. A review agent reads the PR diff and supporting evidence, identifies concrete defects or risks, and leaves review comments; it does not silently alter the implementation branch or act as human approval. A test agent can run checks and report reproducible results. A release agent may prepare deployment notes or a release PR, but production release and merge remain subject to the user's explicit authorization and repository controls. Keep roles and handoffs visible in the PR.

## 7. Exceptions and Recovery

When branch creation, push, or PR creation fails, preserve the proposed diff and report the exact blocker. Do not switch to a direct default-branch commit. For urgent fixes, use the same branch and PR path with expedited human review unless the user explicitly defines an exception. If a PR conflicts with the target branch, update the task branch safely, re-run relevant checks, and document the conflict resolution. Never use a force push or destructive reset to conceal a failed attempt.

## 8. Repository Controls

Configure GitHub rules or branch protection for the default branch where the account plan and permissions allow it. Require a PR before merging, required CI status checks, and review by an eligible human; disallow force pushes and deletion. Restrict bypass permissions and direct default-branch writes. Set automatic merge behavior according to the owner's preference; this policy requires human execution of the final merge.

GitHub cannot treat a PR author as an independent reviewer of the same PR. A reviewer agent may provide useful comments, but it does not satisfy a required human approval. On a personal private repository, some rule features may require a paid plan; verify the current GitHub plan and settings before relying on enforcement. Until protection is active, this document is an instruction to agents, not a technical guarantee. Review GitHub's branch rules after enabling them by attempting a harmless test PR, not by testing a direct push to `main`.
