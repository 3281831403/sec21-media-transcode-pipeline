"""Intake for raw encoder manifest lines.

Every line is validated against the same contract the independent reference
reader uses, so the records that reach the planner are exactly the well formed
manifest rows:

    * exactly six ``|`` separated segments;
    * clip id matching ``[a-z][a-z0-9_-]{1,15}``;
    * codec one of ``h264`` / ``hevc`` / ``av1`` / ``vp9`` (case insensitive);
    * the four numeric fields are 1..7 digit integers;
    * width/height are even and inside the documented geometry range;
    * bitrate is within 200..80000 kbps and duration within 1000..3600000 ms.

A rejected line is counted once under its first failing reason; ids are assigned
in acceptance order starting at 0.  One abstract unit is charged per raw line
touched (validation of the whole row is bundled into that touch).
"""

from __future__ import annotations

import re

from . import Meter

CODECS = ("h264", "hevc", "av1", "vp9")
CODEC_SET = frozenset(CODECS)

_CLIP_RE = re.compile(r"[a-z][a-z0-9_-]{1,15}\Z")
_DIGITS_RE = re.compile(r"[0-9]{1,7}\Z")

WIDTH_RANGE = (128, 7680)
HEIGHT_RANGE = (128, 4320)
KBPS_RANGE = (200, 80000)
MS_RANGE = (1000, 3600000)


def clean_codec(codec):
    """Normalise a codec spelling for display."""
    return codec.strip()


def _bump(reasons, code):
    reasons[code] = reasons.get(code, 0) + 1


def _in_range(value, bounds):
    low, high = bounds
    return low <= value <= high


def parse_line(line):
    """Validate one raw line.

    Returns ``(record, reason)`` where exactly one is ``None``: ``record`` is
    the normalised dict for an accepted line, otherwise ``reason`` is the short
    rejection code.
    """
    parts = line.strip().split("|")
    if len(parts) != 6:
        return None, "bad_fields"

    clip, codec_text, w_text, h_text, kbps_text, ms_text = parts

    if _CLIP_RE.fullmatch(clip) is None:
        return None, "bad_clip"

    codec = codec_text.lower()
    if codec not in CODEC_SET:
        return None, "bad_codec"

    if (
        _DIGITS_RE.fullmatch(w_text) is None
        or _DIGITS_RE.fullmatch(h_text) is None
        or _DIGITS_RE.fullmatch(kbps_text) is None
        or _DIGITS_RE.fullmatch(ms_text) is None
    ):
        return None, "bad_number"

    width, height = int(w_text), int(h_text)
    kbps, ms = int(kbps_text), int(ms_text)

    if width % 2 or height % 2:
        return None, "bad_dimension"

    if not _in_range(width, WIDTH_RANGE):
        return None, "bad_range"
    if not _in_range(height, HEIGHT_RANGE):
        return None, "bad_range"
    if not _in_range(kbps, KBPS_RANGE):
        return None, "bad_range"
    if not _in_range(ms, MS_RANGE):
        return None, "bad_range"

    return (
        {
            "id": 0,
            "clip": clip,
            "codec": codec,
            "w": width,
            "h": height,
            "kbps": kbps,
            "ms": ms,
        },
        None,
    )


def parse_lines(lines, meter=None):
    """Split and validate raw lines into records.

    Returns ``(records, reasons)``.  ``reasons`` maps a short code to the number
    of lines dropped for it; ids are assigned in acceptance order starting at 0.
    """
    meter = meter if meter is not None else Meter()
    records = []
    reasons = {}
    for line in lines:
        meter.charge(1)
        record, reason = parse_line(line)
        if record is None:
            _bump(reasons, reason)
            continue
        record["id"] = len(records)
        records.append(record)
    return records, reasons
