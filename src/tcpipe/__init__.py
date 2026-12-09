"""Media transcode planning pipeline.

Stages talk to each other through plain dicts.  The shapes below are part of the
public contract and must stay stable:

    Record = {"id": int, "clip": str, "codec": str, "w": int, "h": int,
              "kbps": int, "ms": int}
    Hit    = {"id": str, "rung": str, "quality": int, "kbps": int}
    Spec   = {"rung": str, "min_quality": int, "limit": int}
    State  = see :mod:`tcpipe.pipeline`

Target rungs are ``r240``, ``r360``, ``r480``, ``r720`` and ``r1080``; the rung
table lives in :mod:`tcpipe.index`.

Work is accounted in abstract units.  Every stage charges a unit for each item
it touches (a manifest line, a filed clip, a posting entry, an emitted hit).
When a caller supplies a meter the stage charges that one, otherwise it charges
a throw-away meter; that keeps the accounting free of module level state and
reproducible from run to run.
"""

__all__ = ["Meter", "__version__"]

__version__ = "1"


class Meter:
    """Accumulates abstract work units."""

    __slots__ = ("ops",)

    def __init__(self):
        self.ops = 0

    def charge(self, units=1):
        units = int(units)
        if units > 0:
            self.ops += units

    def reset(self):
        self.ops = 0

    def __repr__(self):  # pragma: no cover - debugging aid
        return "Meter(ops=%d)" % self.ops