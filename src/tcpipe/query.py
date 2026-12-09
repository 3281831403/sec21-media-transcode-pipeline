"""Plan validation and result assembly.

A spec is valid only when it is a plain dict with exactly the three documented
keys, a known target rung, an integer quality floor in the quality domain and
an integer limit in ``1..LIMIT_MAX`` (booleans are not integers here).

Assembly walks the rung's pre-sorted ranked prefix.  The ranking already
follows the contract order (descending integer quality, then ascending clip
id) and quality is non-increasing along it, so the walk stops at the first
clip below the floor or once the limit is filled.  This reproduces the
reference order exactly: dimension eligibility, floor filter, sort, truncate.

Accounting (abstract units, only on a cache miss): one unit for the request
and one unit per emitted hit.  A cache hit does no counted work.
"""

from __future__ import annotations

from . import Meter
from . import index as index_mod

QUALITY_MAX = 1000
LIMIT_MAX = 50

_FIELDS = ("rung", "min_quality", "limit")
_FIELD_SET = frozenset(_FIELDS)


def validate(spec):
    """Return ``(ok, reason)`` for a plan request."""
    if not isinstance(spec, dict):
        return False, "bad_spec"
    if frozenset(spec.keys()) != _FIELD_SET:
        return False, "bad_keys"

    rung = spec["rung"]
    if not isinstance(rung, str) or rung not in index_mod.RUNG_BY_NAME:
        return False, "bad_rung"

    floor = spec["min_quality"]
    # ``type(...) is int`` deliberately rejects bool (True/False subclass int).
    if type(floor) is not int or floor < 0 or floor > QUALITY_MAX:
        return False, "bad_quality"

    limit = spec["limit"]
    if type(limit) is not int or limit < 1 or limit > LIMIT_MAX:
        return False, "bad_limit"

    return True, ""


def _hit(record, name, quality):
    return {
        "id": record["clip"],
        "rung": name,
        "quality": quality,
        "kbps": record["kbps"],
    }


def run(index, cache, spec, meter=None):
    """Assemble the hits for an already validated plan."""
    meter = meter if meter is not None else Meter()
    name = spec["rung"]
    limit = spec["limit"]
    floor = spec["min_quality"]
    rung = index_mod.RUNG_BY_NAME[name]

    hits = cache.get(spec) if cache is not None else None
    if hits is None:
        meter.charge(1)  # one request touched
        records = index["records"]
        ordered = index["order"][name]
        hits = []
        for record_index in ordered:
            record = records[record_index]
            quality = index_mod.quality_of(record, rung)
            if quality < floor:
                # The ranking is quality-sorted; every later entry is no better.
                break
            hits.append(_hit(record, name, quality))
            meter.charge(1)  # one emitted hit assembled
            if len(hits) >= limit:
                break
        if cache is not None:
            cache.put(spec, hits)
    return hits
