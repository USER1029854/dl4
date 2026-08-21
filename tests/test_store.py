import tempfile, os
from discovery.store import Store


def _store():
    return Store(tempfile.mktemp(suffix=".sqlite"))


def test_observe_baseline_then_change():
    s = _store()
    assert s.observe("k", "impl", "A") == (False, None)   # baseline
    assert s.observe("k", "impl", "A") == (False, "A")     # unchanged
    assert s.observe("k", "impl", "B") == (True, "A")      # changed


def test_first_seen_and_deployed_days():
    s = _store()
    t0 = s.first_seen("k", "hashX", now=1000.0)
    assert t0 == 1000.0
    assert s.first_seen("k", "hashX", now=9999.0) == 1000.0  # not overwritten


def test_instrumentation_and_stats():
    s = _store()
    s.log_promotion("k", "P", "fork_propagation", 0.1, 1500, 90000)
    s.record_outcome("k", anomaly_found=1, submitted=1, paid=1, payout_usd=40000, actual_cost_usd=1400)
    rows = {r["selector"]: r for r in s.selector_stats()}
    assert rows["fork_propagation"]["paid"] == 1
    assert rows["fork_propagation"]["payout"] == 40000


def test_rebuttal_recurring_shape():
    s = _store()
    s.add_rebuttal("shapeX", "guardY", "t1")
    s.add_rebuttal("shapeX", "guardY", "t2")
    s.add_rebuttal("shapeZ", "guardW", "t1")
    recur = s.rebuttal_shape_counts(min_count=2)
    assert len(recur) == 1 and recur[0]["shape"] == "shapeX" and recur[0]["targets"] == 2


def test_events_lifecycle():
    s = _store()
    eid = s.add_event("k", "freshness", "impl", "A", "B", note="x")
    assert len(s.pending_events()) == 1
    s.consume_events([eid])
    assert len(s.pending_events()) == 0
