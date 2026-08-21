import tempfile
from discovery.config import load_config, Target
from discovery import bytecode as bc
from discovery.exclusions import check_exclusions
from discovery.store import Store
from tests.fakes import FakeClient


def _store():
    return Store(tempfile.mktemp(suffix=".sqlite"))


def test_known_good_excluded():
    cfg = load_config()
    code = "0x6080604052600160005560ff"
    kg = {bc.canonical_codehash(code): "Test Template"}
    t = Target(id="c", protocol="Clone", chain=1, address="0x" + "1" * 40)
    cl = FakeClient(codes={(1, t.address): code})
    r = check_exclusions(cfg, cl, _store(), t, code=code, known_good=kg)
    assert r.excluded and "known-good template" in r.reasons[0]


def test_empty_code_excluded():
    cfg = load_config()
    t = Target(id="e", protocol="EOA", chain=1, address="0x" + "2" * 40)
    cl = FakeClient(codes={(1, t.address): "0x"})
    r = check_exclusions(cfg, cl, _store(), t, code="0x", known_good={})
    assert r.excluded and "no code" in r.reasons[0]


def test_minimal_proxy_flagged():
    cfg = load_config()
    impl = "1234567890abcdef1234567890abcdef12345678"
    code = "0x363d3d373d3d3d363d73" + impl + "5af43d82803e903d91602b57fd5bf3"
    t = Target(id="p", protocol="Clone", chain=1, address="0x" + "3" * 40)
    cl = FakeClient(codes={(1, t.address): code})
    r = check_exclusions(cfg, cl, _store(), t, code=code, known_good={})
    assert any("minimal-proxy" in f for f in r.flags)
