"""System prompts per role. Prompts are static text so they are cacheable (no dates or ids inside);
anything run-specific goes in the user message."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

_DIR = Path(__file__).resolve().parent


@lru_cache
def load(name: str) -> str:
    return (_DIR / f"{name}.md").read_text(encoding="utf-8").strip()


STANDALONE = frozenset({"discovery", "news_classifier"})   # complete prompts with their own output contract


@lru_cache
def system_prompt(role_prompt: str) -> str:
    """Common contract + role-specific instructions (envelope, evidence, untrusted data, research language)."""
    if role_prompt in STANDALONE:
        return load(role_prompt)
    return load("common") + "\n\n" + load(role_prompt)


@lru_cache
def planner_prompt() -> str:
    from ..catalogue import describe_for_planner
    return load("planner") + "\n" + describe_for_planner()
