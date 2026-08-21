"""The six selectors, in descending order of expected value.

Each is required to be MECHANICAL: it computes a signal from on-chain/bytecode
facts, it does not read code and form an impression (that is a downstream audit
step). Each fires as a claim about one of the EV terms:

  1. divergence         P(bug): deployed bytecode diverges from the audited commit
  2. fork_propagation   P(bug)+latency: a just-exploited codebase's fork is unfixed
  3. freshness          latency: a fresh upgrade/deploy on live money, pre-coverage
  4. acknowledged       P(bug): a documented valid-but-unfixed finding, possibly re-severitied
  5. unaudited_value    P(bug): value above the floor with no published audit
  6. config_drift       P(bug): impl/role/param differs across a system's deployments

Signals carry a mechanical `strength` in [0,1] and the `computed` evidence that
the dossier and ranker consume.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from . import bytecode as bc
from . import proxies
from .config import Config, Target, _load_toml


@dataclass
class Signal:
    selector: str
    target_key: str
    strength: float
    summary: str
    computed: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def implementation_code(client, target: Target, code: str | None = None):
    """Return (impl_address, impl_code, proxy_resolution). For a non-proxy, impl==target."""
    if code is None:
        code = client.get_code(target.chain, target.address)
    pr = proxies.resolve(client, target.chain, target.address, code=code)
    if pr.is_proxy and pr.implementation:
        try:
            icode = client.get_code(target.chain, pr.implementation)
        except Exception:
            icode = "0x"
        return pr.implementation, icode, pr
    return target.address, code, pr


def selector_contains(code, sel: str) -> bool:
    """Cheap heuristic: does this 4-byte selector appear in the bytecode?"""
    b = bc.to_bytes(code)
    needle = bc.to_bytes(sel)
    return len(needle) == 4 and needle in b


# --------------------------------------------------------------------------- #
# 1. divergence from the audited commit
# --------------------------------------------------------------------------- #
def selector_divergence(cfg: Config, client, store, target: Target,
                        code: str | None = None, reference_code: str | None = None,
                        reference_label: str = "") -> list[Signal]:
    """Compare deployed (implementation) bytecode against an audited reference.

    Full reproducible-build comparison needs solc; absent that we use the two
    documented fallbacks and SAY which: (A) diff against a supplied reference
    bytecode (e.g. the pre-upgrade implementation, which WAS the audited code), or
    (B) note verification status when no reference is available. Ranked by the size
    and location of the delta --- a change in a value path outranks an event change.
    """
    impl_addr, impl_code, pr = implementation_code(client, target, code)
    out: list[Signal] = []

    if reference_code:
        d = bc.diff(reference_code, impl_code)
        if d.changed_opcodes == 0:
            return out
        strength = max(0.0, min(1.0, d.weight / 400.0))
        if d.touches_value_path:
            strength = max(strength, 0.6)
        out.append(Signal(
            selector="divergence", target_key=target.key, strength=round(strength, 3),
            summary=(f"deployed impl diverges from audited reference "
                     f"({reference_label or 'prior impl'}): {d.changed_opcodes} opcodes changed, "
                     f"location={d.location}, similarity={d.similarity:.3f} "
                     f"--- method: reference-bytecode diff"),
            computed={"method": "reference-bytecode-diff", "impl": impl_addr,
                      "reference_label": reference_label, "changed_opcodes": d.changed_opcodes,
                      "value_op_delta": d.value_op_delta, "log_op_delta": d.log_op_delta,
                      "location": d.location, "similarity": round(d.similarity, 4),
                      "weight": round(d.weight, 1)}))
        return out

    # no reference: report verification status as a weak divergence proxy
    try:
        src = client.get_source(target.chain, impl_addr)
        verified = bool(src.get("verified"))
    except Exception:
        verified = False
    if not verified:
        out.append(Signal(
            selector="divergence", target_key=target.key, strength=0.4,
            summary=(f"implementation {impl_addr} is UNVERIFIED --- deployed code reviewed by "
                     f"nobody visibly; divergence from any audit cannot be ruled out "
                     f"--- method: verification-status"),
            computed={"method": "verification-status", "impl": impl_addr, "verified": False}))
    return out


# --------------------------------------------------------------------------- #
# 2. fork propagation after an incident
# --------------------------------------------------------------------------- #
def selector_fork_propagation(cfg: Config, client, store,
                              incidents: list[dict] | None = None) -> list[Signal]:
    """For each active incident, scan candidate deployments for bytecode-similar code
    that is MISSING the fix. Ranked by similarity and value. Meant to run as an
    alerting job --- the window is hours to days."""
    data = incidents if incidents is not None else _load_toml("incidents.toml").get("incident", [])
    out: list[Signal] = []
    for inc in data:
        try:
            ref_code = client.get_code(inc["ref_chain"], inc["ref_address"])
        except Exception:
            continue
        thr = float(inc.get("similarity_threshold", 0.85))
        fix_sels = inc.get("fix_selectors", [])
        for cand in inc.get("candidates", []):
            try:
                ccode = client.get_code(cand["chain"], cand["address"])
            except Exception:
                continue
            if bc.is_empty(ccode):
                continue
            sim = bc.similarity(ref_code, ccode)
            if sim < thr:
                continue
            has_fix = any(selector_contains(ccode, s) for s in fix_sels) if fix_sels else False
            if has_fix:
                continue
            key = f"{cand['chain']}:{cand['address'].lower()}"
            out.append(Signal(
                selector="fork_propagation", target_key=key, strength=round(min(1.0, sim), 3),
                summary=(f"fork of just-exploited '{inc['name']}': similarity={sim:.3f} to vulnerable "
                         f"code, fix markers {fix_sels or '[none given]'} ABSENT --- unfixed fork"),
                computed={"incident": inc["name"], "incident_date": inc.get("date", ""),
                          "ref": f"{inc['ref_chain']}:{inc['ref_address']}", "similarity": round(sim, 4),
                          "fix_selectors": fix_sels, "fix_present": False,
                          "chain": cand["chain"], "address": cand["address"]}))
    return out


# --------------------------------------------------------------------------- #
# 3. freshness windows
# --------------------------------------------------------------------------- #
def freshness_signal_from_change(cfg: Config, target: Target, kind: str,
                                 old: str, new: str, block: int | None) -> Signal:
    """Build a freshness signal from a monitor-detected change (upgrade/redeploy)."""
    return Signal(
        selector="freshness", target_key=target.key, strength=0.8,
        summary=(f"FRESH {kind} change on live money: {(old or '-')[:14]} -> {(new or '-')[:14]} "
                 f"(block {block}); unreviewed value path landing on top of funds, "
                 f"inside the {cfg.policy.freshness_window_days}d pre-coverage window"),
        computed={"kind": kind, "old": old, "new": new, "block": block,
                  "window_days": cfg.policy.freshness_window_days})


def selector_freshness(cfg: Config, client, store, target: Target,
                       code: str | None = None) -> list[Signal]:
    """Standalone freshness: is the current implementation codehash newly seen?

    On first observation this establishes a baseline (no signal). If the codehash
    changed since last monitor pass, that is a fresh upgrade.
    """
    impl_addr, impl_code, pr = implementation_code(client, target, code)
    ch = bc.canonical_codehash(impl_code)
    changed, old = store.observe(target.key, "impl_codehash", ch,
                                 block=None)
    if changed:
        return [freshness_signal_from_change(cfg, target, "impl_codehash", old, ch, None)]
    return []


# --------------------------------------------------------------------------- #
# 4. acknowledged-but-unfixed findings
# --------------------------------------------------------------------------- #
def selector_acknowledged(cfg: Config, client, store, target: Target,
                          code: str | None = None,
                          findings: list[dict] | None = None) -> list[Signal]:
    data = findings if findings is not None else _load_toml("acknowledged.toml").get("finding", [])
    out: list[Signal] = []
    impl_addr, impl_code, pr = implementation_code(client, target, code)
    cur_hash = bc.canonical_codehash(impl_code)
    for f in data:
        if f.get("address", "").lower() != target.address.lower():
            if f.get("protocol", "").lower() not in target.protocol.lower():
                continue
        ack_hash = f.get("acknowledged_codehash", "")
        drifted = bool(ack_hash) and ack_hash != cur_hash
        strength = 0.7 if drifted else 0.45
        out.append(Signal(
            selector="acknowledged", target_key=target.key, strength=strength,
            summary=(f"documented {f.get('severity','?')} finding still live: '{f.get('title','?')}' "
                     f"[{f.get('status','acknowledged')}]"
                     + (" --- deployment DRIFTED since acknowledgement (re-check severity)" if drifted
                        else " --- unchanged since acknowledgement")),
            computed={"title": f.get("title"), "severity": f.get("severity"),
                      "status": f.get("status"), "source_url": f.get("source_url"),
                      "acknowledged_codehash": ack_hash, "current_codehash": cur_hash,
                      "drifted": drifted}))
    return out


# --------------------------------------------------------------------------- #
# 5. funded but unaudited
# --------------------------------------------------------------------------- #
def selector_unaudited_value(cfg: Config, target: Target, gate) -> list[Signal]:
    """Value above the severity floor with no published audit."""
    audits = [p for p in target.prior_art if p.kind == "audit"]
    if audits:
        return []
    if not gate.passed:
        return []
    strength = 0.5
    if gate.live_value_usd >= 10 * cfg.policy.min_live_value_usd:
        strength = 0.65
    return [Signal(
        selector="unaudited_value", target_key=target.key, strength=strength,
        summary=(f"${gate.live_value_usd:,.0f} live value, NO published audit in prior art, "
                 f"program floor={gate.severity_floor} --- funded-but-unaudited"),
        computed={"live_value_usd": gate.live_value_usd, "n_audits": 0,
                  "severity_floor": gate.severity_floor})]


# --------------------------------------------------------------------------- #
# 6. configuration drift across deployments
# --------------------------------------------------------------------------- #
def selector_config_drift(cfg: Config, client, store, instances: list[Target]) -> list[Signal]:
    """Compare implementation canonical codehash + admin across instances of one system.

    A capability/impl left different on one chain, an older implementation on
    another, an admin present on one and not the rest --- source review cannot see
    this by construction; cross-deployment comparison can.
    """
    if len(instances) < 2:
        return []
    infos = []
    for t in instances:
        try:
            code = client.get_code(t.chain, t.address)
            impl_addr, impl_code, pr = implementation_code(client, t, code)
            infos.append({"target": t, "impl": impl_addr, "admin": pr.admin,
                          "canon": bc.canonical_codehash(impl_code)})
        except Exception:
            continue
    if len(infos) < 2:
        return []

    out: list[Signal] = []
    # impl bytecode drift
    hashes: dict[str, list] = {}
    for i in infos:
        hashes.setdefault(i["canon"], []).append(i)
    if len(hashes) > 1:
        sizes = sorted((len(g) for g in hashes.values()), reverse=True)
        strict_majority = len(sizes) > 1 and sizes[0] > sizes[1]
        majority = max(hashes.values(), key=len)
        maj_hash = majority[0]["canon"]
        for canon, group in hashes.items():
            # with a strict majority, flag only the outliers; on a tie (no canonical
            # baseline exists), every variant is suspect --- flag them all.
            if strict_majority and canon == maj_hash:
                continue
            for i in group:
                t = i["target"]
                if strict_majority:
                    ref = f"the {len(majority)}-instance majority ({maj_hash[:12]}...)"
                    tail = "older/patched/forked build on one chain?"
                else:
                    others = sorted({h[:12] + "..." for h in hashes if h != canon})
                    ref = f"the other deployment(s) ({', '.join(others)})"
                    tail = "no canonical baseline --- every variant is suspect"
                out.append(Signal(
                    selector="config_drift", target_key=t.key, strength=0.55,
                    summary=(f"implementation bytecode DIFFERS across the '{t.group}' deployments: "
                             f"{t.protocol} on chain {t.chain} (impl {i['impl'][:12]}..., "
                             f"canon {canon[:12]}...) vs {ref} --- {tail}"),
                    computed={"group": t.group, "chain": t.chain, "impl": i["impl"],
                              "canon_codehash": canon, "majority_codehash": maj_hash,
                              "strict_majority": strict_majority, "instances": len(infos)}))
    # admin drift
    admins = {(i["admin"] or "").lower() for i in infos if i["admin"] is not None}
    admins.discard("")
    if len(admins) > 1:
        for i in infos:
            if not i["admin"]:
                continue
        out.append(Signal(
            selector="config_drift", target_key=infos[0]["target"].key, strength=0.35,
            summary=(f"admin/owner differs across '{infos[0]['target'].group}' deployments: "
                     f"{sorted(admins)} --- a role revoked everywhere but one?"),
            computed={"group": infos[0]["target"].group, "admins": sorted(admins)}))
    return out
