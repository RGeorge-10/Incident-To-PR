"""Versioned prompts, loaded from `prompts/<name>_v<N>.txt` (docs/PLAN.md, M6 task 3).

The highest version of each name is used. A prompt carries its version so every model call can
record exactly which text it sent. A missing prompt stops the application at start.
"""
from __future__ import annotations

import re
from pathlib import Path

PROMPT_DIR = Path(__file__).resolve().parents[3] / "prompts"


class Prompt(str):
    """Prompt text that knows its own version label, for example `decider_v1`."""

    version: str = "unversioned"


def load_prompt(name: str, directory: Path = PROMPT_DIR) -> Prompt:
    """The newest version of a prompt."""
    found = {int(match.group(1)): path for path in directory.glob(f"{name}_v*.txt")
             if (match := re.fullmatch(rf"{re.escape(name)}_v(\d+)\.txt", path.name))}
    if not found:
        raise FileNotFoundError(f"No prompt file {name}_v<N>.txt in {directory}")
    number = max(found)
    prompt = Prompt(found[number].read_text(encoding="utf-8").strip())
    prompt.version = f"{name}_v{number}"
    return prompt
