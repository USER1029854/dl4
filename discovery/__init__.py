"""dl4 --- upstream target-selection ("discovery") stage of a two-stage audit pipeline.

This package decides WHAT gets audited. It is strictly read-only: it queries
on-chain state, reads code, reads events and history, and emits a ranked queue
of audit targets with a dossier per entry. It never sends a transaction or calls
a state-changing function against live state --- all execution belongs downstream
and on a fork.
"""

__version__ = "0.1.0"
