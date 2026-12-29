"""Source-bound, candidate-only word clocks for Read-92 recordings."""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.renderer import RenderAyah

AUDIO_SHA256 = "d390ae18bf320e6073e4736a72e8dd4a24ea363a80ab4696281e2b990d2aeb25"
SAMPLE_SHA256 = "54d8556ec24b381950d4167c0f92c4502ae6204d09a86d326c8b27d6c2c7b1f8"
MIN_CONFIDENCE = .5  # Pilot threshold, not a publication decision.


class SyncError(ValueError):
    """The recording, sources, timing or semantic boundaries cannot be trusted."""


class TimingRefusal(SyncError):
    """Only candidate-specific timing failures can advance an automatic slot."""

    def __init__(self, verse_key, issue, message):
        super().__init__(message)
        self.verse_key = verse_key
        self.issue = issue


def verify_audio(path: Path) -> None:
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != AUDIO_SHA256:
            raise SyncError("Recording does not match the pinned Read-92 surah")


def source_identity(ayah: RenderAyah) -> dict:
    def digest(value):
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    return {
        "verse": f"{ayah.surah_number}:{ayah.ayah_number}",
        "start": ayah.start_ms, "end": ayah.end_ms, "ar": digest(ayah.arabic_text),
        **{v.language: [v.translation_key, v.translation_version, digest(v.text), digest(v.footnotes)]
           for v in ayah.ordered_translations},
    }


def sample(number: int) -> dict:
    raw = Path(__file__).with_name("word_samples.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != SAMPLE_SHA256:
        raise SyncError("Word timing or semantic review bundle changed")
    result = json.loads(raw).get(str(number))
    if not result:
        raise SyncError("No source-bound word timing candidate")
    return result


@dataclass(frozen=True)
class Cue:
    start: int
    end: int
    arabic: tuple[str, ...]
    word: int | None
    texts: tuple[str, ...]


def spoken_units(text: str) -> list[str]:
    """Keep pause marks and the rub el hizb sign, without counting them as spoken words."""
    units = []
    prefix = ""
    for token in text.split():
        if token == "۞":
            prefix += token + " "
        elif token in ("ۖ", "ۗ", "ۘ", "ۙ", "ۚ", "ۛ", "ۜ", "۩") and units:
            units[-1] += " " + token
        else:
            units.append(prefix + token)
            prefix = ""
    if not units or " ".join(units) != text:
        raise SyncError("Arabic cannot be reconstructed exactly")
    return units


def translated_spans(text, spans, count):
    tokens = text.split()
    result = {}
    offset = 0
    last = 0
    for start, stop in spans:
        if not (last < start <= count and offset < stop <= len(tokens)):
            raise SyncError("Invalid translation span")
        result[start] = " ".join(tokens[offset:stop])
        offset, last = stop, start
    if 1 not in result or " ".join(result.values()) != text:
        raise SyncError("Incomplete translation")
    return result


def timeline(ayah: RenderAyah, data: dict) -> list[Cue]:
    """Compile logical word positions in *heard* order. Never infer a translation by ratio."""
    expected = data["source"]
    if any(expected.get(k) != v for k, v in source_identity(ayah).items()):
        raise SyncError("Word alignment source mismatch")
    words = spoken_units(ayah.arabic_text)
    count = len(words)
    starts = data["ar"]
    if not starts or starts[0] != 1 or starts != sorted(set(starts)) or starts[-1] > count:
        raise SyncError("Invalid Arabic boundaries")
    translations = [translated_spans(t.text, data[t.language], count) for t in ayah.ordered_translations]
    boundaries = set(starts).union(*translations)
    pages = {pos: (start, tuple(words[start-1:stop-1]))
             for start, stop in zip(starts, starts[1:] + [count+1]) for pos in range(start, stop)}
    events = data["events"]
    retry = data.get("retry")
    if retry is not None and [r[0] for r in retry] != [r[0] for r in events]:
        raise SyncError("Recheck changed word order")
    muted = set()
    previous = ayah.start_ms
    furthest = 0
    for i, (pos, left, right, score) in enumerate(events):
        if not (1 <= pos <= min(count, furthest+1) and 0 <= score <= 1
                and previous <= left < ayah.end_ms and left + 10 <= right
                and right <= ayah.end_ms + 500):
            raise TimingRefusal(expected["verse"], "window", "Missing, overlapping or out-of-window word")
        furthest = max(furthest, pos)
        previous = right
        if score < MIN_CONFIDENCE:
            if retry is None:
                raise TimingRefusal(expected["verse"], "weak", "Missing acoustic recheck")
            _, new_left, new_right, confidence = retry[i]
            if not (0 <= confidence <= 1 and new_left < new_right):
                raise SyncError("Invalid acoustic recheck")
            if (confidence < MIN_CONFIDENCE or abs(new_left-left) > 160 or abs(new_right-right) > 160):
                # A repeat can re-enter a page or meaning span partway through it.
                prior = events[i - 1][0] if i else 0
                if pos in boundaries or any(pos < b <= prior for b in boundaries):
                    raise TimingRefusal(expected["verse"], "boundary", "Uncertain panel boundary")
                muted.add(pages[pos][0])
    if furthest != count or events[-1][0] != count:
        raise SyncError("Incomplete word coverage")

    cues = []
    for i, (pos, left, right, _) in enumerate(events):
        page, arabic = pages[pos]
        texts = tuple(spans[max(k for k in spans if k <= pos)] for spans in translations)
        end = min(right, ayah.end_ms)
        cues.append(Cue(left, end, arabic, None if page in muted else pos-page, texts))
        next_left = events[i+1][1] if i+1 < len(events) else ayah.end_ms
        if end < next_left:
            cues.append(Cue(end, next_left, arabic, None, texts))
    return cues


def _check_rows(rows: list) -> None:
    if not isinstance(rows, list) or not rows:
        raise SyncError("Missing word timing rows")
    previous = 0
    for row in rows:
        if (not isinstance(row, list) or len(row) != 4
                or any(type(value) is not int for value in row[:3])
                or type(row[3]) not in (int, float) or not 0 <= row[3] <= 1
                or not previous <= row[1] < row[2]):
            raise SyncError("Invalid word timing row")
        previous = row[2]


def _page_starts(count, record):
    # A shorter visual page can avoid a weak page turn. Translation anchors
    # and heard events are immutable and still checked by timeline().
    weak = {r[0] for r in record["events"] if r[3] < MIN_CONFIDENCE} if record.get("adaptive_pages") else set()
    starts = [1]
    while starts[-1] + 4 <= count:
        limit = starts[-1] + 4
        starts.append(next((i for i in range(limit, starts[-1], -1) if i not in weak), limit))
    return starts


def reviewed_repeat(original, proof):
    """Replace only the reviewed interior span, preserving both outer clock edges."""
    _check_rows(original)
    contexts = proof["contexts"]
    if len(contexts) != 2 or not (2 <= proof["matching"] <= proof["attempts"] < 2 * proof["matching"]):
        raise SyncError("Insufficient repeat evidence")
    first, second = contexts.values()
    _check_rows(first)
    _check_rows(second)
    lo, hi = proof["span"]
    positions = [row[0] for row in original]
    if lo <= 1 or lo > hi or lo not in positions or hi + 1 not in positions:
        raise SyncError("Invalid repeat span")
    left = positions.index(lo) - proof["lead"]
    right = positions.index(hi + 1)
    if proof["lead"] not in (0, 1) or not 0 < left < right:
        raise SyncError("Invalid repeat anchor")
    expected = positions[:positions.index(lo)] + list(range(lo, hi + 1)) * 2 + positions[right:]
    stop = len(expected) - (len(original) - right)
    start_ms, end_ms = original[left][1], original[right-1][2]
    for rows in (first, second):
        if ([r[0] for r in rows] != expected or abs(rows[left][1] - start_ms) > 40
                or abs(rows[stop-1][2] - end_ms) > 40):
            raise SyncError("Repeat order or edge mismatch")
    patch = []
    for a, b in zip(first[left:stop], second[left:stop], strict=True):
        if max(abs(a[j] - b[j]) for j in (1, 2)) > 160:
            raise SyncError("Unstable repeated word")
        patch.append([*a[:3], min(a[3], b[3])])
    patch[0][1], patch[-1][2] = start_ms, end_ms
    retry = [[*b[:3], min(a[3], b[3])] for a, b in zip(first, second, strict=True)]
    corrected = original[:left] + patch + original[right:]
    for row, a, b in zip(corrected, first, second, strict=True):
        onsets = (row[1], a[1], b[1])
        if max(onsets) - min(onsets) > 160:
            raise SyncError("Unstable onset outside reviewed phrase")
    return corrected, retry


def catalog_timeline(ayah: RenderAyah, record: dict) -> list[Cue]:
    """Compile a catalog record after the caller verifies recording bytes and translations."""
    if not isinstance(record, dict) or not isinstance(record.get("source"), dict):
        raise SyncError("Missing word timing source")
    identity = source_identity(ayah)
    if any(record["source"].get(k) != identity[k] for k in ("verse", "start", "end", "ar")):
        raise SyncError("Word alignment source mismatch")
    digest = record.get("audio_sha256")
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise SyncError("Missing recording digest")
    if "repetition" in record:
        events, retry = reviewed_repeat(record["events"], record["repetition"])
        record = dict(record, events=events, retry=retry, order_conflict=False, adaptive_pages=True)
    if "confirmation" in record:
        proof = record["confirmation"]
        contexts = proof["contexts"]
        matching, attempts = proof["matching"], proof["attempts"]
        if not (len(contexts) == 2 and 2 <= matching <= attempts and matching * 2 > attempts):
            raise SyncError("Insufficient acoustic corroboration")
        # Validate both rechecks independently, including any page changes.
        reference = record["events"]
        verified = []
        candidate = {k: v for k, v in record.items() if k != "confirmation"}
        for rows in contexts.values():
            _check_rows(rows)
            if (len(rows) != len(reference)
                    or any(a[0] != b[0] or abs(a[1]-b[1]) > 160 for a, b in zip(rows, reference))):
                raise SyncError("Acoustic order or onset changed")
            verified.append(catalog_timeline(ayah, dict(candidate, retry=rows, order_conflict=False)))
            reference = rows
        if any(abs(a[1]-b[1]) > 160 for a, b in zip(reference, record["events"])):
            raise SyncError("Acoustic onset drift")
        # Do not highlight where either recheck would mute a word.
        return [a if b.word is not None else replace(a, word=None)
                for a, b in zip(*verified, strict=True)]
    if record.get("order_conflict"):
        raise TimingRefusal(identity["verse"], "weak", "Acoustic recheck changed word order")
    _check_rows(record.get("events"))
    if record.get("retry") is not None:
        _check_rows(record["retry"])

    if ayah.surah_number == 2 and ayah.ayah_number in (35, 125, 177, 182, 192):
        pilot = sample(ayah.ayah_number)
        if digest != AUDIO_SHA256 or record["events"] != pilot["events"]:
            raise SyncError("Recording or word timings differ from the pilot")
        if ayah.ayah_number == 177:
            return timeline(ayah, pilot)
        # Reuse acoustic evidence only. Other proposed phrase maps remain in preview.
        record = {**record, "retry": pilot.get("retry")}

    # Each source-bound translation advances independently at its own Arabic anchor.
    starts = _page_starts(len(spoken_units(ayah.arabic_text)), record)
    phrases = record.get("phrases", {})
    translations = {t.language: phrases.get(t.language, [[1, len(t.text.split())]])
                    for t in ayah.ordered_translations}
    return timeline(ayah, {"source": identity, "events": record["events"],
                           "retry": record.get("retry"), "ar": starts, **translations})
