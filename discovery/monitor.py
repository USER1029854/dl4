"""The standing monitor --- the main instrument.

A narrow, curated watchlist run continuously, alerting on STATE CHANGES rather
than scanning for candidates. The finding opportunities that pay are mostly
events, not properties: an upgrade lands, an admin changes, a fresh implementation
appears on top of live money. Those windows are hours-to-days wide, so latency is
everything --- and latency is what a monitor optimizes. Each pass:

  * resolves every target's proxy to its implementation,
  * snapshots (impl address, impl canonical codehash, admin),
  * diffs against the last pass and emits change EVENTS,
  * records first-seen for each codehash (feeds duplicate-risk's deployed-age),
  * on an implementation change, captures the pre-upgrade code so the divergence
    selector can diff old-vs-new (the pre-upgrade code WAS the audited code).

First pass establishes baselines (no events). All reads are read-only.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import bytecode as bc
from . import proxies
from .config import Config, Target


@dataclass
class TargetStatus:
    target_key: str
    protocol: str
    impl: str = ""
    codehash: str = ""
    admin: str = ""
    baseline: bool = False
    changes: list = field(default_factory=list)
    error: str = ""


@dataclass
class MonitorReport:
    passes: int = 0
    baselines: int = 0
    changed: int = 0
    events: list = field(default_factory=list)
    statuses: list = field(default_factory=list)


def _snapshot_target(cfg, client, store, t: Target) -> TargetStatus:
    ts = TargetStatus(target_key=t.key, protocol=t.protocol)
    try:
        code = client.get_code(t.chain, t.address, ttl=0)  # fresh read for monitoring
    except Exception as exc:
        ts.error = str(exc)[:120]
        return ts
    pr = proxies.resolve(client, t.chain, t.address, code=code, fresh=True)
    impl_addr = pr.implementation if (pr.is_proxy and pr.implementation) else t.address
    try:
        impl_code = client.get_code(t.chain, impl_addr, ttl=0) if impl_addr != t.address else code
    except Exception:
        impl_code = code
    ch = bc.canonical_codehash(impl_code)
    ts.impl, ts.codehash, ts.admin = impl_addr, ch, (pr.admin or "")

    # record first-seen for deployed-age
    store.first_seen(t.key, ch)

    events = []
    for kind, value in [("impl", impl_addr), ("impl_codehash", ch), ("admin", ts.admin)]:
        changed, old = store.observe(t.key, kind, value)
        if old is None:
            ts.baseline = True
        elif changed:
            ts.changes.append({"kind": kind, "old": old, "new": value})
            selector = "config_drift" if kind == "admin" else "freshness"
            eid = store.add_event(t.key, selector, kind, old, value, note=f"{t.protocol} {kind} changed")
            events.append({"id": eid, "target_key": t.key, "selector": selector,
                           "kind": kind, "old": old, "new": value})
    return ts, events  # type: ignore


def run_monitor(cfg: Config, client, store, targets: list[Target] | None = None) -> MonitorReport:
    targets = targets if targets is not None else cfg.targets
    rep = MonitorReport(passes=1)
    for t in targets:
        result = _snapshot_target(cfg, client, store, t)
        if isinstance(result, TargetStatus):  # error path
            rep.statuses.append(result)
            continue
        ts, events = result
        rep.statuses.append(ts)
        if ts.baseline and not ts.changes:
            rep.baselines += 1
        if ts.changes:
            rep.changed += 1
        rep.events.extend(events)
    return rep
