"""Agent runtime (module #5): Opus planner, DAG executor, Claude workers, verifiers and report synthesis.

Public entry points live in :mod:`ipo_intel.agents.runtime`; event helpers in :mod:`ipo_intel.agents.events`.
Heavy submodules are imported lazily so that importing the package never needs credentials or sibling modules.
See README.md in this directory.
"""
from __future__ import annotations

__all__ = ["runtime", "events"]
