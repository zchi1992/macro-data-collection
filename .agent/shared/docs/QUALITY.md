# Quality Gates

## Pre-Delivery Checks

- The actual diff matches the requested scope.
- Formatting, linting, type checks, and tests have been run according to project conventions.
- Documentation, configuration, examples, error handling, and implementation remain consistent.
- New behavior has the smallest necessary test or reproducible verification.
- No secrets, temporary files, build caches, or unrelated renames are included.
- External writes have a confirmed result; failures are not presented as success.

## Review Focus

1. Correctness: normal paths, edge cases, and failure paths.
2. Security: permissions, inputs, logs, dependencies, and data exposure.
3. Maintainability: naming, complexity, duplication, compatibility, and documentation.
4. Operability: diagnostics, rollback, migration, and deployment instructions.

## Final Report

Include at least what changed, which verification was run, the verification result, known limitations, and the next action the user should take.
