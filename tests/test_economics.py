from discovery.config import load_config
from discovery.crypto import selector
from discovery.economics import evaluate, sum_live_value
from tests.fakes import FakeClient


def test_view_uint_value_summed_to_usd():
    cfg = load_config()
    lido = next(t for t in cfg.targets if t.id == "lido-steth-eth")
    # getTotalPooledEther() -> 1000 ETH
    data = selector("getTotalPooledEther()")
    amt_hex = "0x" + (1000 * 10**18).to_bytes(32, "big").hex()
    cl = FakeClient(calls={(1, lido.address, data): amt_hex})
    total, is_lead, breakdown = sum_live_value(cfg, cl, lido)
    assert not is_lead
    assert abs(total - 1000 * cfg.price_usd("ETH")) < 1e-6


def test_gate_rejects_no_venue():
    cfg = load_config()
    weth = next(t for t in cfg.targets if t.id == "weth9-eth")
    cl = FakeClient(balances={(1, weth.address): 10**24})
    r = evaluate(cfg, cl, weth)
    assert not r.passed and "no payment venue" in r.reject_reason


def test_gate_rejects_ceiling_below_cost():
    cfg = load_config()
    from discovery.config import Target, ValueCall
    t = Target(id="x", protocol="X", chain=1, address="0x" + "1" * 40,
               program="example-small-cap", value_calls=(ValueCall("native", "ETH", 18),))
    cl = FakeClient(balances={(1, t.address): 10**24})
    r = evaluate(cfg, cl, t)
    assert not r.passed and "ceiling below cost" in r.reject_reason


def test_gate_passes_with_scope_and_value():
    cfg = load_config()
    aave = next(t for t in cfg.targets if t.id == "aave-v3-pool-eth")
    cl = FakeClient()  # uses tvl_hint lead
    r = evaluate(cfg, cl, aave)
    assert r.passed and r.scope_status == "in_scope" and r.venue == "immunefi"
