"""Print the current value of every counted target next to its threshold.

Run from the repository root::

    python tools/bench.py

The batch is generated here, so the numbers move only when the implementation
moves.  Every line is one target: current value, comparison, threshold, verdict.
"""

from __future__ import annotations

import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tcpipe import Meter, index, pipeline  # noqa: E402

GEOMETRIES = (
    (3840, 2160), (2560, 1440), (1920, 1080), (1280, 720),
    (960, 540), (640, 360), (480, 270), (320, 180),
)
RATES = (400, 600, 900, 1400, 2200, 3500, 5500, 9000, 14000)
CODECS = ("h264", "hevc", "av1", "vp9")
DURATIONS = (4000, 8000, 15000, 30000, 60000, 120000)
FLOORS = (250, 400, 550, 700)
TIGHT_FLOORS = (200, 300, 400, 500, 600, 700, 800, 900)
LIMITS = (3, 5, 8, 12)

RUNGS = index.RUNGS
RUNG_BY_NAME = index.RUNG_BY_NAME
FPS = 30

CORPUS = 200
BAD = 20
PLANS = 36
CAPACITY = 8

SCALE_CORPUS = 2000
SCALE_BAD = 200

BUILD_OPS_MAX = 399
INDEX_BYTES_MAX = 3148
PLAN_OPS_MAX = 525
TIGHT_OPS_MAX = 72
WARM_RATIO_MAX = 0.05
ACC_MIN = 0.98
SCALE_BUILD_OPS_MAX = 3990
SCALE_BYTES_MAX = 29962
SCALE_PLAN_OPS_MAX = 525
SCALE_TIGHT_OPS_MAX = 72
ACCEPTED_EXPECT = CORPUS - BAD
SCALE_ACCEPTED_EXPECT = SCALE_CORPUS - SCALE_BAD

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
    """Twenty malformed manifest lines, covering every rejection reason."""
    return [
        "not-a-manifest-line",
        "c0001|h264|1920|1080|8000",
        "c0001|h264|1920|1080|8000|120000|extra",
        "",
        "C0001|h264|1920|1080|8000|120000",
        "0001|h264|1920|1080|8000|120000",
        "c|h264|1920|1080|8000|120000",
        "c0001|h265|1920|1080|8000|120000",
        "c0001||1920|1080|8000|120000",
        "c0001|h264x|1920|1080|8000|120000",
        "c0001|h264|1921|1080|8000|120000",
        "c0001|h264|1920|1081|8000|120000",
        "c0001|h264|0|1080|8000|120000",
        "c0001|h264|1920|99999|8000|120000",
        "c0001|h264|abcdef|1080|8000|120000",
        "c0001|h264|1920|1080|100|120000",
        "c0001|h264|1920|1080|90000|120000",
        "c0001|h264|1920|1080|8000|500",
        "c0001|h264|1920|1080|8000|5000000",
        "c0001|h264|1920|1080|8000|1s",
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


def make_plans(seed, n, limit=None):
    rng = random.Random(seed)
    floors = FLOORS if limit is None else TIGHT_FLOORS
    plans = []
    seen = set()
    attempts = 0
    while len(plans) < n:
        attempts += 1
        if attempts > 20000:
            raise ValueError("cannot build %d distinct plans" % n)
        spec = {
            "rung": rng.choice([rung["name"] for rung in RUNGS]),
            "min_quality": rng.choice(floors),
            "limit": limit if limit is not None else rng.choice(LIMITS),
        }
        key = (spec["rung"], spec["min_quality"], spec["limit"])
        if key in seen:
            continue
        seen.add(key)
        plans.append(spec)
    return plans


def batch_with_rejects(seed, total, bad):
    good = make_lines(seed, total - bad)
    half = len(good) // 2
    noisy = bad_lines() * (bad // len(bad_lines()))
    return good[:half] + noisy + good[half:]


def f1(got, want):
    got_ids = {hit["id"] for hit in got}
    want_ids = {hit["id"] for hit in want}
    if not want_ids:
        return 1.0 if not got_ids else 0.0
    if not got_ids:
        return 0.0
    common = len(got_ids & want_ids)
    if not common:
        return 0.0
    precision = common / len(got_ids)
    recall = common / len(want_ids)
    return 2 * precision * recall / (precision + recall)


def rows():
    out = []
    lines = batch_with_rejects(49, CORPUS, BAD)

    build_meter = Meter()
    state = pipeline.build(lines, capacity=CAPACITY, meter=build_meter)
    out.append(("intake ops", build_meter.ops, "<=", BUILD_OPS_MAX))

    report = pipeline.summarize(state)
    out.append(("clips accepted", report.get("clips"), "==", ACCEPTED_EXPECT))
    out.append(("lines rejected", report.get("rejected"), "==", BAD))

    payload_lines = batch_with_rejects(48, CORPUS, BAD)
    payload_state = pipeline.build(payload_lines, capacity=CAPACITY)
    out.append(("serialized bytes", len(index.serialize(payload_state["index"])), "<=", INDEX_BYTES_MAX))

    plan_lines = batch_with_rejects(44, CORPUS, BAD)
    plan_reference = parse_reference(plan_lines)
    plan_state = pipeline.build(plan_lines, capacity=CAPACITY)
    plans = make_plans(103, PLANS)
    scores = []
    for spec in plans:
        got = pipeline.plan(plan_state, spec)["hits"]
        scores.append(f1(got, reference_hits(plan_reference, spec)))
    out.append(("mean quality f1", round(sum(scores) / len(scores), 4), ">=", ACC_MIN))
    out.append(("plan ops (36)", plan_state["meter"].ops, "<=", PLAN_OPS_MAX))

    tight_lines = batch_with_rejects(45, CORPUS, BAD)
    tight_state = pipeline.build(tight_lines, capacity=CAPACITY)
    for spec in make_plans(111, PLANS, limit=1):
        pipeline.plan(tight_state, spec)
    out.append(("plan ops (limit 1)", tight_state["meter"].ops, "<=", TIGHT_OPS_MAX))

    warm_lines = batch_with_rejects(46, CORPUS, BAD)
    warm_reference = parse_reference(warm_lines)
    warm_state = pipeline.build(warm_lines, capacity=CAPACITY)
    warm_specs = [
        {"rung": RUNGS[position % 5]["name"], "min_quality": FLOORS[position % 4], "limit": 5}
        for position in range(8)
    ]
    before = warm_state["meter"].ops
    first = [pipeline.plan(warm_state, spec)["hits"] for spec in warm_specs]
    first_cost = warm_state["meter"].ops - before
    before = warm_state["meter"].ops
    second = [pipeline.plan(warm_state, spec)["hits"] for spec in warm_specs]
    second_cost = warm_state["meter"].ops - before
    ratio = 1.0 if not first_cost else second_cost / first_cost
    out.append(("warm/cold ops ratio", round(ratio, 3), "<=", WARM_RATIO_MAX))
    warm_wrong = sum(
        1
        for spec, hits in zip(warm_specs, second)
        if f1(hits, reference_hits(warm_reference, spec)) < 1.0
    )
    out.append(("warm plans wrong", warm_wrong, "==", 0))

    cold = pipeline.build(plan_lines, capacity=CAPACITY)
    mismatches = 0
    for spec in plans[:12]:
        want = reference_hits(plan_reference, spec)
        a = pipeline.plan(cold, spec)["hits"]
        b = pipeline.plan(cold, spec)["hits"]
        if a != b or f1(a, want) < 1.0:
            mismatches += 1
    out.append(("consistency mismatches", mismatches, "==", 0))

    capacity_wrong = 0
    for capacity in (0, 1, 3, 8):
        probe = pipeline.build(plan_lines, capacity=capacity)
        for spec in plans[:8]:
            if pipeline.plan(probe, spec)["hits"] != reference_hits(plan_reference, spec):
                capacity_wrong += 1
    out.append(("answers vs capacity", capacity_wrong, "==", 0))

    store = pipeline.build(plan_lines, capacity=4)
    for spec in make_plans(33, 20):
        pipeline.plan(store, spec)
    out.append(("store size at cap 4", store["cache"].stats()["size"], "<=", 4))

    poisoned = pipeline.build(
        make_lines(24, CORPUS - BAD)[:90]
        + ["zzclip|h265|1920|1080|9000|60000"]
        + make_lines(24, CORPUS - BAD)[90:],
        capacity=CAPACITY,
    )
    poison_report = pipeline.summarize(poisoned)
    out.append(("clips kept", poison_report.get("clips"), "==", ACCEPTED_EXPECT))

    probe = pipeline.build(plan_lines, capacity=CAPACITY)
    before_text = pipeline.text(probe)
    before_bytes = index.serialize(probe["index"])
    leaked = 0
    for spec in (
        {"rung": "r720", "min_quality": 400, "limit": 5, "extra": 1},
        {"rung": "r999", "min_quality": 400, "limit": 5},
        {"rung": "r720", "min_quality": -1, "limit": 5},
        {"rung": "r720", "min_quality": 400, "limit": 0},
        {"rung": "r720", "min_quality": 400, "limit": 99},
        {"rung": "r720", "min_quality": True, "limit": 5},
        {"rung": "r720", "min_quality": 400, "limit": "5"},
        {"rung": 7, "min_quality": 400, "limit": 5},
        {"rung": "r720", "min_quality": 400},
        "not a plan",
    ):
        try:
            answer = pipeline.plan(probe, spec)
            if answer.get("ok"):
                leaked += 1
        except Exception:
            leaked += 1
    if pipeline.text(probe) != before_text or index.serialize(probe["index"]) != before_bytes:
        leaked += 1
    out.append(("bad plans accepted", leaked, "==", 0))

    malformed_state = pipeline.build(bad_lines(), capacity=CAPACITY)
    malformed_report = pipeline.summarize(malformed_state)
    out.append(("malformed rejected", malformed_report.get("rejected"), "==", len(bad_lines())))

    one = pipeline.build(plan_lines, capacity=CAPACITY)
    two = pipeline.build(plan_lines, capacity=CAPACITY)
    same_bytes = index.serialize(one["index"]) == index.serialize(two["index"])
    out.append(("identical bytes", 1 if same_bytes else 0, "==", 1))
    same_text = pipeline.text(one) == pipeline.text(two)
    out.append(("identical summary", 1 if same_text else 0, "==", 1))

    scale_lines = batch_with_rejects(71, SCALE_CORPUS, SCALE_BAD)
    scale_meter = Meter()
    scale_state = pipeline.build(scale_lines, capacity=CAPACITY, meter=scale_meter)
    out.append(("intake ops (2000)", scale_meter.ops, "<=", SCALE_BUILD_OPS_MAX))
    out.append(
        (
            "clips accepted (2000)",
            pipeline.summarize(scale_state).get("clips"),
            "==",
            SCALE_ACCEPTED_EXPECT,
        )
    )
    out.append(
        ("serialized bytes (2000)", len(index.serialize(scale_state["index"])), "<=", SCALE_BYTES_MAX)
    )
    for spec in make_plans(72, PLANS):
        pipeline.plan(scale_state, spec)
    out.append(("plan ops (2000, 36)", scale_state["meter"].ops, "<=", SCALE_PLAN_OPS_MAX))
    scale_tight = pipeline.build(scale_lines, capacity=CAPACITY)
    for spec in make_plans(73, PLANS, limit=1):
        pipeline.plan(scale_tight, spec)
    out.append(("plan ops (2000, limit 1)", scale_tight["meter"].ops, "<=", SCALE_TIGHT_OPS_MAX))
    return out


def main():
    print("%-24s %14s %5s %-10s %s" % ("target", "value", "", "threshold", "verdict"))
    failures = 0
    try:
        measured = rows()
    except Exception as exc:  # pragma: no cover - the initial build can raise
        print("measurement failed: %r" % (exc,))
        return 1
    for name, value, op, limit in measured:
        if op == "<=":
            ok = value is not None and value <= limit
        elif op == ">=":
            ok = value is not None and value >= limit
        else:
            ok = value == limit
        failures += 0 if ok else 1
        print(
            "%-24s %14s %5s %-10s %s"
            % (name, value, "", op + " " + str(limit), "PASS" if ok else "FAIL")
        )
    print("\n%d/%d targets met" % (len(measured) - failures, len(measured)))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())