"""Check YAML syntax for installed workflows and shared templates."""

import sys
from pathlib import Path

import yaml


def main() -> int:
    root = Path(__file__).resolve().parents[3]
    paths = sorted(
        path
        for directory in (
            root / ".github/workflows",
            root / ".agent/shared/templates/github",
        )
        for pattern in ("*.yml", "*.yaml")
        for path in directory.glob(pattern)
    )
    errors = []
    for path in paths:
        try:
            with path.open(encoding="utf-8") as stream:
                yaml.safe_load(stream)
            print(path.relative_to(root))
        except (OSError, UnicodeError, yaml.YAMLError) as error:
            errors.append(f"{path.relative_to(root)}: {error}")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
