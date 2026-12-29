"""Apply source-bound Read 92 window deltas before duration and layout selection."""
from dataclasses import replace
from functools import lru_cache
import hashlib
import json
from pathlib import Path

WINDOW_HASH = "c2441b0683513ba839be134f05d5c2fbd88a4ff052b3aa12b84b472537e52dbc"


@lru_cache(maxsize=1)
def _windows():
    raw = Path(__file__).with_name("word_windows.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != WINDOW_HASH:
        raise ValueError("Read 92 window evidence changed")
    return json.loads(raw)


def _adjust(key, start, end):
    delta = _windows().get(key)
    if delta is None:
        return start, end
    if delta[:2] != [start, end]:
        raise ValueError(f"Read 92 source window changed at {key}")
    return delta[2], delta[3]


def adjust_record(key, item):
    source = item["source"]
    start, end = _adjust(key, source["start"], source["end"])
    return {**item, "source": {**source, "start": start, "end": end}}


def adjust_timings(surah, timings):
    result = []
    previous = 0
    for timing in timings:
        key = f"{surah}:{timing.ayah_number}"
        start, end = _adjust(key, timing.start_ms, timing.end_ms)
        if timing.surah_number != surah or not previous <= start < end:
            raise ValueError(f"Invalid Read 92 ordering at {key}")
        previous = end
        result.append(replace(timing, start_ms=start, end_ms=end))
    return tuple(result)
