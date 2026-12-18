"""counter: the plumbing every app needs.

The package is deliberately client-neutral.  The client's business rules live in
``rules`` and are wired in by :mod:`counter.pipeline`.
"""

__all__ = ["env", "world", "store", "kinds", "server", "pipeline"]
