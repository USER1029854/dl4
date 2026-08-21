from discovery import proxies
from tests.fakes import FakeClient

IMPL = "0x00000000000000000000000043506849d7c04f9138d1a2050bbf3a0c054402dd"


def test_slot_constants_are_canonical():
    assert proxies.SLOT_EIP1967_IMPL == \
        "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"
    assert proxies.SLOT_ZEPPELINOS == \
        "0x7050c9e0f4ca769c69bd3a8ef740bc37934f8e2c036e5a723fd8ee048ed3f8c3"
    assert proxies.SEL_IMPLEMENTATION == "0x5c60da1b"


def test_resolve_eip1967():
    addr = "0xProxy".ljust(42, "0")
    cl = FakeClient(codes={(1, addr): "0x6080"},
                    storage={(1, addr, proxies.SLOT_EIP1967_IMPL): IMPL})
    r = proxies.resolve(cl, 1, addr)
    assert r.is_proxy and r.method == "eip1967"
    assert r.implementation == "0x43506849d7c04f9138d1a2050bbf3a0c054402dd"


def test_resolve_eip1167_from_bytecode():
    impl = "1234567890abcdef1234567890abcdef12345678"
    code = "0x363d3d373d3d3d363d73" + impl + "5af43d82803e903d91602b57fd5bf3"
    addr = "0xClone".ljust(42, "0")
    cl = FakeClient(codes={(1, addr): code})
    r = proxies.resolve(cl, 1, addr)
    assert r.is_proxy and r.method == "eip1167"
    assert r.implementation == "0x" + impl


def test_non_proxy():
    addr = "0xPlain".ljust(42, "0")
    cl = FakeClient(codes={(1, addr): "0x6080604052"})
    r = proxies.resolve(cl, 1, addr)
    assert not r.is_proxy
