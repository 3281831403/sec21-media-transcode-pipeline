"""Plan validation and result assembly.

Validation is kept shallow on purpose: the caller is the planning entry point,
the rung table already types the target, and a deep check would duplicate the
work.

Assembly walks the clip table, orders the result best first and trims it to the
limit before the quality floor is applied, so a floor never has to look at more
entries than the caller asked for.

One unit is charged per clip examined.
"""

from __future__ import annotations

from . import Meter
from . import index as index_mod

QUALITY_MAX = 1000
LIMIT_MAX = 50

_FIELDS = ("rung", "min_quality", "limit")


def validate(spec):
    """Return ``(ok, reason)`` for a plan."""
    if not isinstance(spec, dict):
        return False, "bad_spec"
    if "rung" not in spec or "min_quality" not in spec or "limit" not in spec:
        return False, "bad_keys"
    if spec["rung"] not in index_mod.RUNG_BY_NAME:
        return False, "bad_rung"
    return True, ""


def _hit(record, name, quality):
    return {
        "id": record["clip"],
        "rung": name,
        "quality": round(float(quality), 3),
        "kbps": record["kbps"],
    }


def run(index, cache, spec, meter=None):
    """Assemble the hits for a plan."""
    meter = meter if meter is not None else Meter()
    name = spec["rung"]
    limit = spec["limit"]
    floor = spec["min_quality"]
    rung = index_mod.RUNG_BY_NAME[name]

    hits = cache.get(spec)
    if hits is None:
        hits = []
        for record in index["records"]:
            meter.charge(1)
            hits.append(_hit(record, name, index_mod.quality_of(record, rung)))
        cache.put(spec, hits)
    hits.sort(key=lambda hit: -hit["quality"])
    del hits[limit:]
    return [hit for hit in hits if hit["quality"] >= floor]