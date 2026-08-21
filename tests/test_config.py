from discovery.config import load_config


def test_config_loads():
    c = load_config()
    assert c.chains.by_id(1).name == "ethereum"
    assert c.chains.by_id(8453).etherscan_v2 is False  # base gated -> blockscout
    assert c.programs.get("aave-v3").venue == "immunefi"
    assert c.price_usd("ETH") > 0


def test_scope_resolution():
    c = load_config()
    ag = c.programs.get("aave-v3")
    assert ag.in_scope(1, "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2") == "in_scope"
    assert ag.in_scope(1, "0x" + "0" * 39 + "1") == "out_of_scope"
    assert ag.in_scope(999, "0xabc") == "unconfirmed"


def test_groups():
    c = load_config()
    assert "aave-v3-pool" in c.targets_by_group
    assert len(c.targets_by_group["multicall3"]) == 2
