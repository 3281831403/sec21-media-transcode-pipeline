"""Quality estimates and downscale postings.

Every accepted clip is filed under each target rung, so a plan can walk the
short list for its rung instead of the whole library.  The estimate is the
percentage of the rung bitrate that reaches the screen, worked out from the bits
per pixel the rung receives.

Serialisation writes the whole structure out as JSON with one space of
indentation: easy to inspect by hand, which matters while the rung table is
still moving.

One unit is charged per clip and rung placement.
"""

from __future__ import annotations

import json
import time

from . import Meter

RUNGS = (
    {"name": "r240", "w": 320, "h": 180, "kbps": 400},
    {"name": "r360", "w": 640, "h": 360, "kbps": 800},
    {"name": "r480", "w": 854, "h": 480, "kbps": 1500},
    {"name": "r720", "w": 1280, "h": 720, "kbps": 2800},
    {"name": "r1080", "w": 1920, "h": 1080, "kbps": 5500},
)

RUNG_BY_NAME = {rung["name"]: rung for rung in RUNGS}

FPS = 30
QUALITY_MAX = 1000

_MAGIC = "MTC1"


def quality_of(record, rung):
    """Predicted quality for one clip at one rung, as a percentage."""
    pixels = rung["w"] * rung["h"] * FPS
    bits_per_pixel = rung["kbps"] * 1000 * 1000 / pixels
    return round(200 + bits_per_pixel * 6, 3)


def feeds(record, rung):
    """True when the rung only has to downscale the source."""
    return record["w"] >= rung["w"] and record["h"] >= rung["h"]


def _structure(records, postings):
    return {
        "records": list(records),
        "rungs": [dict(rung) for rung in RUNGS],
        "postings": postings,
        "indexed": sum(len(ids) for ids in postings.values()),
    }


def build(records, meter=None):
    """File every clip under every rung; one unit per placement."""
    meter = meter if meter is not None else Meter()
    postings = {rung["name"]: [] for rung in RUNGS}
    for record in records:
        for rung in RUNGS:
            meter.charge(1)
            postings[rung["name"]].append(record["id"])
    return _structure(records, postings)


def serialize(index):
    """Write the index out as bytes."""
    payload = {
        "magic": _MAGIC,
        "written_at": round(time.time(), 6),
        "records": index["records"],
        "postings": index["postings"],
    }
    return json.dumps(payload, indent=1).encode("utf-8")


def deserialize(data):
    """Rebuild an index from :func:`serialize` output."""
    payload = json.loads(data.decode("utf-8"))
    if payload.get("magic") != _MAGIC:
        raise ValueError("unknown index payload")
    postings = {name: list(ids) for name, ids in payload["postings"].items()}
    return _structure(payload["records"], postings)