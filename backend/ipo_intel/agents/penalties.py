"""Red-flag penalties shared by the ranking (rank.py) and the report verdict (synthesis.verdict)."""
from __future__ import annotations

from typing import Any

PENALTY_FLAG = 0.05          # per rule-engine red flag of severity concern or critical
PENALTY_FINDING = 0.02       # per verified high-materiality red-flag finding from the research agents
PENALTY_FINDING_CAP = 0.20
VERIFIED = ("quote_matched", "recomputed")


def verified_findings(tasks: dict[str, Any], all_tasks: list[Any] | None = None) -> list[dict]:
    out = []
    for t in (all_tasks if all_tasks is not None else tasks.values()):
        if t is None or t.status != "succeeded" or getattr(t, "executor", "llm") == "code":
            continue
        for f in (t.envelope or {}).get("findings") or []:
            if f.get("type") == "red_flag" and f.get("materiality") == "high" and any(
                    (ev or {}).get("verification") in VERIFIED for ev in f.get("evidence") or []):
                out.append(f)
    return out


def penalties(tasks: dict[str, Any], all_tasks: list[Any] | None = None) -> dict:
    """The penalties for one run's tasks (by task_type; `all_tasks` = every task, for findings), with their inputs."""
    t = tasks.get("red_flags")
    out = ((t.envelope or {}).get("output") or {}) if t is not None and t.status == "succeeded" else {}
    flags = out.get("flags") or []
    n_rule = sum(1 for f in flags if f.get("severity") in ("concern", "critical"))
    findings = verified_findings(tasks, all_tasks)
    rules = PENALTY_FLAG * n_rule
    found = min(PENALTY_FINDING * len(findings), PENALTY_FINDING_CAP)
    return {"flags": flags, "findings": findings, "n_rule_flags": n_rule, "penalty_rules": rules,
            "penalty_findings": found, "total": rules + found}
