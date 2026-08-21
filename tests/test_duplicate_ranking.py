from discovery.config import load_config, Target, PriorArt
from discovery.duplicate import price
from discovery.economics import GateResult
from discovery.ranking import expected_value
from discovery.selectors import Signal


def test_duplicate_rises_with_audits_and_age():
    cfg = load_config()
    bare = Target(id="a", protocol="A", chain=1, address="0x" + "1" * 40)
    audited = Target(id="b", protocol="B", chain=1, address="0x" + "2" * 40,
                     prior_art=(PriorArt("audit", "x"), PriorArt("audit", "y"),
                                PriorArt("competition", "c")))
    r_bare = price(cfg, bare)
    r_aud = price(cfg, audited, deployed_days=800)
    assert r_aud.score > r_bare.score
    assert r_bare.score < 0.25  # LOW when nobody's watching


def _gate(ceiling, cost=1500):
    g = GateResult(target_key="k", passed=True)
    g.ceiling_realistic_usd = ceiling
    g.cost_usd = cost
    return g


def test_ev_hard_selector_beats_bigger_but_quiet_target():
    cfg = load_config()
    # Modest target ($ realistic ceiling 60k) with a hard fork_propagation signal...
    small = Target(id="s", protocol="Small", chain=1, address="0x" + "3" * 40)
    dup_small = price(cfg, small)
    ev_small = expected_value(_gate(60_000), dup_small,
                              [Signal("fork_propagation", "k", 0.95, "unfixed fork")])
    # ...vs a far bigger target (ceiling 300k) selected only for holding money (no signal).
    big = Target(id="g", protocol="Big", chain=1, address="0x" + "4" * 40,
                 prior_art=(PriorArt("audit", "x"), PriorArt("audit", "y")))
    dup_big = price(cfg, big, deployed_days=1200)
    ev_big = expected_value(_gate(300_000), dup_big, [])
    assert ev_small.ev_net_usd > ev_big.ev_net_usd, (ev_small.ev_net_usd, ev_big.ev_net_usd)


def test_ev_basis_string_has_terms():
    cfg = load_config()
    ev = expected_value(_gate(100_000), price(cfg, Target(id="t", protocol="T", chain=1,
                        address="0x" + "5" * 40)), [Signal("config_drift", "k", 0.55, "drift")])
    assert "P(bug)" in ev.basis and "P(no-dup)" in ev.basis and "ceiling" in ev.basis
