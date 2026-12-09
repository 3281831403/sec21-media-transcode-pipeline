"""Quality estimates and the compact ranked index.

Every accepted clip is filed once.  For each target rung the index keeps the
eligible clips (the rung only downscales the source) in the exact best-first
order the reference planner uses: descending integer quality, then ascending
clip id.  A plan can therefore walk the short ranked prefix instead of the
whole library.

Quality is the integer bits-per-pixel estimate from the manifest contract:

    quality = clamp(200 + 6 * floor(min(clip.kbps, rung.kbps) * 1e6
                                   / (rung.w * rung.h * FPS)), 0, 1000)

The landed structure is a compact canonical binary record table (the five
ranked views are derived from it on load), so bytes stay flat as the library
grows and a write/read/write cycle is byte identical.  A unit is charged per
accepted clip filed.
"""

from __future__ import annotations

import json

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
QUALITY_MIN = 0

_MAGIC = b"MTC2"
_FORMAT_VERSION = 1
_LEGACY_MAGIC = "MTC1"


def quality_of(record, rung):
    """Predicted quality for one clip at one rung, as an integer in [0, 1000]."""
    pixels = rung["w"] * rung["h"] * FPS
    rate = record["kbps"] if record["kbps"] < rung["kbps"] else rung["kbps"]
    quality = 200 + 6 * ((rate * 1000 * 1000) // pixels)
    if quality > QUALITY_MAX:
        quality = QUALITY_MAX
    if quality < QUALITY_MIN:
        quality = QUALITY_MIN
    return quality


def feeds(record, rung):
    """True when the rung only has to downscale the source."""
    return record["w"] >= rung["w"] and record["h"] >= rung["h"]


def rank_records(records):
    """Build ``{rung_name: [record_index, ...]}`` in reference answer order."""
    order = {}
    for rung in RUNGS:
        entries = []
        for index, record in enumerate(records):
            if feeds(record, rung):
                quality = quality_of(record, rung)
                entries.append((quality, record["clip"], index))
        # Stable sort on the contract key: (-quality, clip id).  Ties keep
        # acceptance order, matching the independent reference reader.
        entries.sort(key=lambda entry: (-entry[0], entry[1]))
        order[rung["name"]] = [entry[2] for entry in entries]
    return order


def _structure(records, order):
    postings = {
        name: [records[index]["id"] for index in sequence]
        for name, sequence in order.items()
    }
    return {
        "records": records,
        "rungs": [dict(rung) for rung in RUNGS],
        "order": order,
        "postings": postings,
        "indexed": sum(len(sequence) for sequence in order.values()),
    }


def build(records, meter=None):
    """File every accepted clip and derive the five ranked views."""
    meter = meter if meter is not None else Meter()
    order = rank_records(records)
    meter.charge(len(records))
    return _structure(records, order)


# ---------------------------------------------------------------------------
# Compact canonical wire format:
#   magic "MTC2" | version u8 | record count uvarint
#   per record: clip length uvarint + UTF-8 clip | w uvarint | h uvarint |
#               kbps uvarint
# Unsigned LEB128 (uvarint) keeps small integers to one or two bytes.
# ---------------------------------------------------------------------------


def _encode_uvarint(value):
    value = int(value)
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _read_uvarint(data, position):
    result = 0
    shift = 0
    while True:
        if position >= len(data):
            raise ValueError("truncated index payload")
        byte = data[position]
        position += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, position
        shift += 7
        if shift > 63:
            raise ValueError("invalid index payload")


def serialize(index):
    """Write the index's canonical record table out as deterministic bytes."""
    records = index["records"]
    payload = bytearray(_MAGIC)
    payload.append(_FORMAT_VERSION)
    payload += _encode_uvarint(len(records))
    for record in records:
        clip = str(record["clip"]).encode("utf-8")
        payload += _encode_uvarint(len(clip))
        payload += clip
        payload += _encode_uvarint(record["w"])
        payload += _encode_uvarint(record["h"])
        payload += _encode_uvarint(record["kbps"])
    return bytes(payload)


def _deserialize_binary(data):
    if len(data) < len(_MAGIC) + 1 or data[: len(_MAGIC)] != _MAGIC:
        raise ValueError("unknown index payload")
    position = len(_MAGIC)
    version = data[position]
    position += 1
    if version != _FORMAT_VERSION:
        raise ValueError("unsupported index payload version")

    count, position = _read_uvarint(data, position)
    records = []
    for record_id in range(count):
        clip_len, position = _read_uvarint(data, position)
        clip = data[position : position + clip_len].decode("utf-8")
        position += clip_len
        width, position = _read_uvarint(data, position)
        height, position = _read_uvarint(data, position)
        kbps, position = _read_uvarint(data, position)
        records.append(
            {
                "id": record_id,
                "clip": clip,
                "codec": "unknown",
                "w": width,
                "h": height,
                "kbps": kbps,
                "ms": 0,
            }
        )
    if position != len(data):
        raise ValueError("trailing bytes in index payload")
    return _structure(records, rank_records(records))


def _deserialize_legacy_json(data):
    payload = json.loads(data.decode("utf-8"))
    if payload.get("magic") != _LEGACY_MAGIC:
        raise ValueError("unknown index payload")
    records = payload["records"]
    for position, record in enumerate(records):
        record["id"] = position
    return _structure(records, rank_records(records))


def deserialize(data):
    """Rebuild an index from :func:`serialize` output (and the old JSON form)."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    if data[:1] == b"{":
        return _deserialize_legacy_json(data)
    return _deserialize_binary(data)
