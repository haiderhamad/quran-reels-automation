"""Checked-in timing evidence for the frozen selection, independent of host caches."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path

from engine import word_sync

SOURCE_HASH = "31816391b193aa256c0a44ca142c90a286994f14e90d4d558b95948407601d72"
RECHECK_HASH = "c725b8abb4620b64be7e1e6120dae3e30d7fa933f0c7f1721de478947671b8b3"
TIMING_HASH = hashlib.sha256((SOURCE_HASH + RECHECK_HASH).encode("ascii")).hexdigest()
TEXT_HASH = "02e55124c356c42344c4d39f477677ac3027308ecc4fb2cfbf2020bdd7da5e92"
EDITIONS = {"en": (0, "english_rwwad", "1.0.19"), "de": (1, "german_rwwad", "1.0.15")}


@lru_cache(maxsize=3)
def _load(filename, expected):
    raw = Path(__file__).with_name(filename).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise word_sync.SyncError("Word evidence changed")
    return json.loads(raw)


def record(key):
    item = _load("word_catalog.json", SOURCE_HASH).get(key)
    if not item:
        raise word_sync.SyncError(f"Timing unavailable for {key}")
    retry = _load("word_rechecks.json", RECHECK_HASH).get(key)
    return {**item, "retry": retry} if retry else item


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
