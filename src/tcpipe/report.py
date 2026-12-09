"""Run summary.

The summary is the only thing most operators look at, so it stays small and
flat: exact schema counters plus the busiest codecs as ``[name, count]``
pairs ordered by count descending and name ascending.  Everything is derived
from deterministic state with no wall-clock or random input, so two replays
of the same batch render byte-identical text.
"""

from __future__ import annotations

import json

from . import __version__


def build(state):
    """Collect the counters for a run."""
    stats = state["stats"]

    per_codec = {}
    for record in state.get("records", []):
        name = record.get("codec", "unknown")
        per_codec[name] = per_codec.get(name, 0) + 1
    busiest = sorted(per_codec.items(), key=lambda item: (-item[1], item[0]))[:3]
    top_codecs = [[name, count] for name, count in busiest]

    accepted = int(stats.get("accepted", 0))
    rejected = int(stats.get("rejected", 0))
    reasons = stats.get("reject_reasons", {})
    cache = state.get("cache")

    index_obj = state.get("index") or {}
    indexed = int(index_obj.get("indexed", accepted))

    return {
        "clips": accepted,
        "rejected": rejected,
        "reject_reasons": {
            code: int(count) for code, count in sorted(reasons.items())
        },
        "total": accepted + rejected,
        "indexed": indexed,
        "plans": int(stats.get("plans", 0)),
        "candidates": int(stats.get("candidates", 0)),
        "cache_hits": int(getattr(cache, "hits", 0)),
        "cache_misses": int(getattr(cache, "misses", 0)),
        "top_codecs": top_codecs,
        "version": __version__,
    }


def render(report):
    """Render a summary as deterministic JSON text."""
    return json.dumps(report, indent=1)
