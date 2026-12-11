# Operating Model

## Standard Lifecycle

### 1. Understand

Extract the goal, constraints, inputs, outputs, permissions, and success criteria. Distinguish explicit user requirements from assumptions, and verify external facts through read-only checks.

### 2. Inspect

Inspect the repository structure, existing configuration, workspace state, relevant tests, and runtime environment. Locate the smallest relevant scope before gathering additional context.

### 3. Plan

Create a plan for multi-step work, identifying dependencies, risks, parallelizable work, and verification points. Stop when a required permission or target is missing; do not replace authorization with guesses.

### 4. Implement

Implement the smallest complete change in small, reviewable steps. Keep each step recoverable and do not mix formatting, renaming, or refactoring into unrelated work.

### 5. Verify

Choose tests proportionate to the risk: unit tests, integration tests, builds, linting, type checks, runtime probes, or manual inspection. Verify the actual artifact, not only the command's exit code.

### 6. Handoff

Deliver a summary of the changes, verification results, external effects, limitations, and next steps. If the user must act, provide one clear next action.

## Change Levels

- Low risk: documentation, small pure-function changes, and read-only analysis. Perform a quick targeted check afterward.
- Medium risk: cross-file logic changes, dependency upgrades, and configuration changes. Run the complete relevant checks and review the diff.
- High risk: data deletion, permission changes, releases, database migrations, and external communications. Confirm the exact target before acting and preserve evidence and a rollback path afterward.
