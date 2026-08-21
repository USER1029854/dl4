from discovery import bytecode as bc

# a tiny runtime with a Solidity-style CBOR metadata tail (ipfs), length 0x0033
_META = "a2646970667358221220" + "aa" * 32 + "64736f6c63430008130033"
_RUNTIME = "6080604052600160005560ff"


def test_strip_metadata():
    full = "0x" + _RUNTIME + _META
    stripped = bc.canonical(full)
    assert stripped.hex().startswith(_RUNTIME)
    assert len(stripped) < len(bc.to_bytes(full))


def test_metadata_only_stripped_when_valid():
    # no metadata tail -> unchanged
    code = "0x6080604052"
    assert bc.canonical(code) == bc.to_bytes(code)


def test_codehash_changes_but_canonical_stable():
    a = "0x" + _RUNTIME + "a2646970667358221220" + "11" * 32 + "64736f6c63430008130033"
    b = "0x" + _RUNTIME + "a2646970667358221220" + "99" * 32 + "64736f6c63430008130033"
    assert bc.codehash(a) != bc.codehash(b)          # metadata differs
    assert bc.canonical_codehash(a) == bc.canonical_codehash(b)  # logic identical


def test_eip1167_detection():
    impl = "1234567890abcdef1234567890abcdef12345678"
    code = "0x363d3d373d3d3d363d73" + impl + "5af43d82803e903d91602b57fd5bf3"
    assert bc.eip1167_implementation(code) == "0x" + impl


def test_similarity_and_diff_classification():
    base = "0x6001600201" + "00" * 20
    assert bc.similarity(base, base) == 1.0
    # inject a value opcode (DELEGATECALL 0xf4) vs a log opcode (LOG1 0xa1)
    with_call = "0x6001600201f4" + "00" * 20
    with_log = "0x6001600201a1" + "00" * 20
    d_call = bc.diff(base, with_call)
    d_log = bc.diff(base, with_log)
    assert d_call.value_op_delta >= 1 and d_call.touches_value_path
    assert d_log.log_op_delta >= 1 and not d_log.touches_value_path
    # a value-path change outranks an event-only change of equal size
    assert d_call.weight > d_log.weight
