"""Checked-in timing evidence for the frozen selection, independent of host caches."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path

from engine import word_sync, word_windows

SOURCE_HASH = "31816391b193aa256c0a44ca142c90a286994f14e90d4d558b95948407601d72"
RECHECK_HASH = "c725b8abb4620b64be7e1e6120dae3e30d7fa933f0c7f1721de478947671b8b3"
EXTRA_HASH = "e2cba8144cce33558f610147d33dcf82819929c7ae88c20ae942211499e53ed0"
MEANING_HASH = "4d30a63c90340c3afcb6b40cd84ede80ca3c71156cba750ceb4425f346e79228"
CONFIRMATION_HASH = "5d5c000624b8a45de49341c2e98bf392c0b181421c9361b348cc7d83050b7fd0"
REPETITION_HASH = "b6ccbd68c0764093b6e76190aa236ecee77497bdbd1ae4e180cf6f9a64782776"
CTC_HASH = "92eb9c6648c3f05cd61dbcfd00b1a69168d941aae3e9cdd2452b700f0aabb984"
SEGMENT_HASH = "77bfd9f361a206b92134f2044f5ecf92d5147031e5cba82fb4fde6bce6d78183"
TIMING_HASH = hashlib.sha256("".join((
    SOURCE_HASH, RECHECK_HASH, EXTRA_HASH, word_windows.WINDOW_HASH, MEANING_HASH, CONFIRMATION_HASH, REPETITION_HASH, CTC_HASH, SEGMENT_HASH,
)).encode("ascii")).hexdigest()
TEXT_HASH = "02e55124c356c42344c4d39f477677ac3027308ecc4fb2cfbf2020bdd7da5e92"
EDITIONS = {"en": (0, "english_rwwad", "1.0.19"), "de": (1, "german_rwwad", "1.0.15")}


@lru_cache(maxsize=9)
def _load(filename, expected):
    raw = Path(__file__).with_name(filename).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise word_sync.SyncError("Word evidence changed")
    return json.loads(raw)


def _ctc_events(item, proof):
    """Use paired, reviewed CTC anchors only on linear, source-bound clocks."""
    events = item["events"].copy()
    start, end = item["source"]["start"], item["source"]["end"]
    if [row[0] for row in events] != list(range(1, len(events) + 1)):
        raise word_sync.SyncError("CTC cannot resolve repetitions")
    previous = 0
    for first, second in proof:
        pos, left, right, score = first
        if not previous < pos <= len(events) or second[0] != pos:
            raise word_sync.SyncError("CTC position mismatch")
        previous = pos
        _, old_left, old_right, old_score = events[pos - 1]
        opening = pos == 1 and (old_left < start or old_score < word_sync.MIN_CONFIDENCE)
        closing = pos == len(events) and old_right > end + 500
        if not (opening or closing or old_score < word_sync.MIN_CONFIDENCE):
            raise word_sync.SyncError("Unexpected CTC override")
        for _, onset, stop, confidence in (first, second):
            if not (start <= onset < end and onset < stop <= end + 500
                    and .8 <= confidence <= 1 and abs(onset - left) <= 40 and abs(stop - right) <= 40
                    and (160 <= onset - start <= 500 if opening else abs(onset - old_left) <= 160)
                    and (stop >= end if closing else abs(stop - old_right) <= 160)):
                raise word_sync.SyncError("Unconfirmed CTC boundary")
        events[pos - 1] = [pos, left if opening else old_left, right if closing else old_right,
                           min(score, second[3])]
    word_sync._check_rows(events)
    return events


def record(key):
    item = _load("word_catalog.json", SOURCE_HASH).get(key)
    if not item:
        raise word_sync.SyncError(f"Timing unavailable for {key}")
    retry = _load("word_rechecks.json", RECHECK_HASH).get(key)
    item = word_windows.adjust_record(key, item)
    if retry is None:
        retry = _load("word_acoustics.json", EXTRA_HASH).get(key)
    confirmation = _load("word_confirmations.json", CONFIRMATION_HASH).get(key)
    if confirmation:
        item = {**item, "confirmation": confirmation}
    repetition = _load("word_repetitions.json", REPETITION_HASH).get(key)
    if repetition:
        item = {**item, "repetition": repetition}
    proof = _load("word_ctc.json", CTC_HASH).get(key)
    if proof:
        if retry == "order" or repetition or confirmation:
            raise word_sync.SyncError("Conflicting CTC evidence")
        item = {**item, "events": _ctc_events(item, proof)}
    segments = _load("word_segments.json", SEGMENT_HASH).get(key)
    if segments is not None:
        if proof or repetition or confirmation:
            raise word_sync.SyncError("Conflicting segment evidence")
        item = {**item, "segments": segments}
    adaptive = retry is not None and segments is None
    phrases = _load("word_phrases.json", MEANING_HASH).get(key, {})
    return {**item, "phrases": phrases, "adaptive_pages": adaptive,
            **({"order_conflict": True} if retry == "order" else {"retry": retry} if retry else {})}


def scope(ayah):
    key = f"{ayah.surah_number}:{ayah.ayah_number}"
    if key == "2:177":
        return "phrase"
    mapping = record(key)["phrases"]
    flags = [t.language in mapping for t in ayah.ordered_translations]
    return "phrase" if all(flags) else "mixed" if any(flags) else "ayah"


def cues(ayah):
    identity = word_sync.source_identity(ayah)
    key = identity["verse"]
    hashes = _load("word_translation_hashes.json", TEXT_HASH).get(key)
    for translation in ayah.ordered_translations:
        lang = translation.language
        index, name, edition = EDITIONS[lang]
        if not hashes or identity[lang] != [name, edition, *hashes[index]]:
            raise word_sync.SyncError(f"Unverified translation for {key}")
    return word_sync.catalog_timeline(ayah, record(key))


def verify_recording(request):
    expected = {record(f"{a.surah_number}:{a.ayah_number}")["audio_sha256"] for a in request.ayahs}
    with Path(request.surah_audio_path).open("rb") as stream:
        if expected != {hashlib.file_digest(stream, "sha256").hexdigest()}:
            raise word_sync.SyncError("Wrong Read-92 recording")
