"""Validate local Markdown links and GitHub template parity."""

import re
import sys
from pathlib import Path
from urllib.parse import unquote


def check_local_markdown_links(root: Path) -> list[str]:
    errors = []
    for document in sorted(root.rglob("*.md")):
        if any(part in {".git", ".venv", ".worktrees", "__pycache__"} for part in document.parts):
            continue
        for target in re.findall(
            r"(?<!!)\[[^\]]+\]\(([^\s)]+)\)", document.read_text()
        ):
            if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) or target.startswith("#"):
                continue
            target = unquote(target.split("#", 1)[0])
            if target and not (document.parent / target).exists():
                errors.append(f"{document.relative_to(root)}: missing {target}")
    return errors


def check_bot_workflow_template(root: Path) -> list[str]:
    installed = root / ".github/workflows/bot-pull-request.yml"
    template = root / ".agent/shared/templates/github/bot-pull-request.yml"
    if installed.read_bytes() != template.read_bytes():
        return ["Installed bot workflow differs from the canonical template."]
    return []


def check_pull_request_template(root: Path) -> list[str]:
    installed = root / ".github/PULL_REQUEST_TEMPLATE.md"
    template = root / ".agent/shared/templates/github/PULL_REQUEST.md"
    if installed.read_bytes() != template.read_bytes():
        return ["Installed pull request template differs from the reusable copy."]
    return []


def main() -> int:
    root = Path(__file__).resolve().parents[3]
    errors = check_local_markdown_links(root)
    errors.extend(check_bot_workflow_template(root))
    errors.extend(check_pull_request_template(root))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Local Markdown file links and GitHub templates are valid.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
