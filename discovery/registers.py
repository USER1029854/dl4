"""The two feedback loops --- the only parts of this pipeline that compound over time
in a way competitors can't copy, because they're derived from data only you hold.

  * Rebuttal register: candidates that repeatedly ALMOST worked --- a shape that keeps
    coming close and keeps dying to one specific guard. When the same near-miss
    appears across several unrelated targets, that is a vulnerability class nobody
    has named. `derive_selectors()` surfaces those to be turned into selectors.

  * Dormant-path register: paths that are live code behind a switch. When a monitored
    protocol flips one of those switches, that is a promotion trigger with a
    pre-written audit already attached --- and you know first, because you were
    watching the parameter.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class DerivedSelector:
    shape: str
    guard: str
    distinct_targets: int
    hits: int
    proposal: str


def derive_selectors(store, min_targets: int = 2) -> list[DerivedSelector]:
    """Recurring rebuttal shapes -> proposed new selectors."""
    out = []
    for row in store.rebuttal_shape_counts(min_count=min_targets):
        out.append(DerivedSelector(
            shape=row["shape"], guard=row["guard"],
            distinct_targets=row["targets"], hits=row["hits"],
            proposal=(f"Promote to a selector: find deployments exhibiting shape "
                      f"'{row['shape']}' where guard '{row['guard']}' is ABSENT or weakened. "
                      f"Seen almost-working across {row['targets']} unrelated targets "
                      f"--- likely an unnamed vulnerability class.")))
    return out


@dataclass
class DormantTrigger:
    target_key: str
    path: str
    switch_param: str
    precondition: str
    note: str


def dormant_triggers_for_target(store, target_key: str) -> list[DormantTrigger]:
    """Armed dormant paths for a target --- if the monitor reports the switch flipped,
    each becomes an instant promotion with a pre-written audit attached."""
    out = []
    for d in store.dormant_for_target(target_key):
        out.append(DormantTrigger(
            target_key=target_key, path=d["path"], switch_param=d["switch_param"],
            precondition=d["precondition"], note=d.get("note", "")))
    return out
