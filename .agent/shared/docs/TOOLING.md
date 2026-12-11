# Tooling Guidance

## Selection Order

1. Task-specific APIs or connectors.
2. Authorized command-line tools.
3. Browser interaction for sites without the required API or when the user explicitly requests page interaction.
4. Lower-level alternatives only as a last resort, with the limitation explained.

## Parallelization

- Safe to parallelize: independent read-only queries, static checks against different files, and unrelated build preparation.
- Do not parallelize: writes to the same path, API calls that depend on earlier output, or updates to a shared branch or reference.
- Verify parallel results separately; partial success must not be treated as overall success.

## Command Execution

- Confirm the target with a read-only command before running a write command.
- Keep secrets out of command arguments; redirect long output to a temporary file and inspect it before handoff.
- Do not use broad recursive deletion, forced resets, or unverified globs.
- Record the purpose and verification result of important commands rather than dumping complete terminal logs.

## Evidence Levels

- Strong evidence: a successful response from the target system, a commit SHA, a deployment ID, a test report, or a reproducible command result.
- Medium evidence: a file diff, repository status, or a visible success message on a page.
- Weak evidence: a command was issued, a page was opened, or no immediate error appeared.

Prefer strong evidence in the handoff. When only weak evidence exists, state the uncertainty explicitly.
