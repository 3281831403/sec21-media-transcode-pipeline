"""Public checks for the media transcode planning pipeline.

The batch below is generated deterministically so a failure is reproducible.
Nothing here measures a budget; it pins the contract the counted targets are
built on: what a batch reports about itself, what a hit looks like, how the
quality floor narrows a result, that the payload round-trips and that the
summary carries the documented fields.
"""

from __future__ import annotations

import json
import random
import re

from tcpipe import cache, index, pipeline, query

GEOMETRIES = (
    (3840, 2160), (2560, 1440), (1920, 1080), (1280, 720),
    (960, 540), (640, 360), (480, 270), (320, 180),
)
RATES = (400, 600, 900, 1400, 2200, 3500, 5500, 9000, 14000)
CODECS = ("h264", "hevc", "av1", "vp9")
DURATIONS = (4000, 8000, 15000, 30000, 60000, 120000)
RUNGS = index.RUNGS
RUNG_BY_NAME = index.RUNG_BY_NAME
FPS = 30

_CLIP = re.compile(r"[a-z][a-z0-9_-]{1,15}\Z")
_DIGITS = re.compile(r"[0-9]{1,7}\Z")


def make_lines(seed, n):
    """Deterministic batch of well formed manifest lines."""
    rng = random.Random(seed)
    lines = []
    for position in range(n):
        width, height = rng.choice(GEOMETRIES)
        codec = rng.choice(CODECS)
        if rng.random() < 0.15:
            codec = codec.upper()
        lines.append(
            "c%04d|%s|%d|%d|%d|%d"
            % (position + 1, codec, width, height, rng.choice(RATES), rng.choice(DURATIONS))
        )
    return lines


def bad_lines():
    """Eight malformed manifest lines covering the rejection reasons."""
    return [
        "not-a-manifest-line",
        "c0001|h264|1920|1080|8000",
        "c0001|h264|1920|1080|8000|120000|extra",
        "C0001|h264|1920|1080|8000|120000",
        "c0001|h265|1920|1080|8000|120000",
        "c0001|h264|1921|1080|8000|120000",
        "c0001|h264|1920|1080|100|120000",
        "c0001|h264|1920|1080|8000|500",
    ]


def parse_reference(lines):
    """Independent reading of a batch, used as ground truth."""
    clips = []
    for line in lines:
        parts = line.strip().split("|")
        if len(parts) != 6:
            continue
        clip, codec, w_text, h_text, kbps_text, ms_text = parts
        if not _CLIP.match(clip):
            continue
        codec = codec.lower()
        if codec not in CODECS:
            continue
        if not _DIGITS.match(w_text) or not _DIGITS.match(h_text):
            continue
        if not _DIGITS.match(kbps_text) or not _DIGITS.match(ms_text):
            continue
        width, height = int(w_text), int(h_text)
        kbps, ms = int(kbps_text), int(ms_text)
        if width % 2 or height % 2:
            continue
        if not (128 <= width <= 7680 and 128 <= height <= 4320):
            continue
        if not (200 <= kbps <= 80000):
            continue
        if not (1000 <= ms <= 3600000):
            continue
        clips.append(
            {
                "id": len(clips),
                "clip": clip,
                "codec": codec,
                "w": width,
                "h": height,
                "kbps": kbps,
                "ms": ms,
            }
        )
    return clips


def reference_quality(clip, rung):
    pixels = rung["w"] * rung["h"] * FPS
    rate = clip["kbps"] if clip["kbps"] < rung["kbps"] else rung["kbps"]
    return min(1000, max(0, 200 + 6 * ((rate * 1000 * 1000) // pixels)))


def reference_hits(clips, spec):
    rung = RUNG_BY_NAME[spec["rung"]]
    rows = []
    for clip in clips:
        if clip["w"] < rung["w"] or clip["h"] < rung["h"]:
            continue
        quality = reference_quality(clip, rung)
        if quality < spec["min_quality"]:
            continue
        rows.append((quality, clip))
    rows.sort(key=lambda pair: (-pair[0], pair[1]["clip"]))
    return [
        {"id": clip["clip"], "rung": rung["name"], "quality": quality, "kbps": clip["kbps"]}
        for quality, clip in rows[: spec["limit"]]
    ]


def test_batch_counts_clean_and_malformed():
    lines = make_lines(11, 40) + bad_lines()
    state = pipeline.build(lines)
    report = pipeline.summarize(state)
    assert report["clips"] == 40
    assert report["rejected"] == len(bad_lines())
    assert report["total"] == len(lines)
    assert sum(report["reject_reasons"].values()) == len(bad_lines())


def test_plan_shape_and_order():
    lines = make_lines(12, 60)
    state = pipeline.build(lines)
    spec = {"rung": "r720", "min_quality": 250, "limit": 5}
    answer = pipeline.plan(state, spec)
    assert answer["ok"] is True
    hits = answer["hits"]
    assert isinstance(hits, list) and len(hits) == 5
    for hit in hits:
        assert set(hit) == {"id", "rung", "quality", "kbps"}
        assert isinstance(hit["id"], str)
        assert hit["rung"] == "r720"
        assert isinstance(hit["quality"], int) and not isinstance(hit["quality"], bool)
        assert isinstance(hit["kbps"], int) and not isinstance(hit["kbps"], bool)
    order = [(-hit["quality"], hit["id"]) for hit in hits]
    assert order == sorted(order)


def test_quality_floor_narrows_result():
    lines = make_lines(13, 80)
    clips = parse_reference(lines)
    state = pipeline.build(lines)
    for spec in (
        {"rung": "r480", "min_quality": 550, "limit": 4},
        {"rung": "r1080", "min_quality": 400, "limit": 3},
        {"rung": "r240", "min_quality": 250, "limit": 6},
    ):
        got = [hit["id"] for hit in pipeline.plan(state, spec)["hits"]]
        want = [hit["id"] for hit in reference_hits(clips, spec)]
        assert got == want, spec


def test_serialized_payload_roundtrips():
    lines = make_lines(14, 60) + bad_lines()
    clips = parse_reference(lines)
    state = pipeline.build(lines)
    data = index.serialize(state["index"])
    assert isinstance(data, bytes) and data
    restored = index.deserialize(data)
    assert index.serialize(restored) == data
    for spec in (
        {"rung": "r360", "min_quality": 400, "limit": 4},
        {"rung": "r720", "min_quality": 550, "limit": 2},
        {"rung": "r1080", "min_quality": 250, "limit": 6},
    ):
        from_copy = query.run(restored, cache.Cache(8), spec)
        assert [hit["id"] for hit in from_copy] == [
            hit["id"] for hit in reference_hits(clips, spec)
        ], spec


def test_summary_schema_and_rendered_text():
    lines = make_lines(15, 50)
    state = pipeline.build(lines)
    assert pipeline.plan(state, {"rung": "r360", "min_quality": 400, "limit": 3})["ok"] is True
    report = pipeline.summarize(state)
    expected = {
        "clips",
        "rejected",
        "reject_reasons",
        "total",
        "indexed",
        "plans",
        "candidates",
        "cache_hits",
        "cache_misses",
        "top_codecs",
        "version",
    }
    assert set(report) == expected
    assert report["version"] == "1"
    assert report["plans"] == 1
    assert report["clips"] == 50
    rendered = pipeline.text(state)
    parsed = json.loads(rendered)
    assert parsed == report
    assert parsed["top_codecs"]
    for entry in parsed["top_codecs"]:
        assert isinstance(entry, list) and len(entry) == 2
        assert isinstance(entry[0], str) and isinstance(entry[1], int)