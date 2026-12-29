"""Reproduce the Read 92 window deltas using the same pinned inputs as verify_word_catalog."""
import argparse
import csv
import hashlib
import json
import struct
import subprocess
from pathlib import Path

from engine.audio import parse_surah_timing_payload
from engine.word_sync import MIN_CONFIDENCE, _check_rows
from engine.catalog_sync import EXTRA_HASH
from scripts.verify_word_catalog import BUNDLE, checked, reconstruct

# These windows have a separate exact recording review or an existing pilot.
FIXED = {"1:1", "2:35", "2:125", "2:177", "2:182", "2:192"}


def verified_edge(rows, retry, index):
    """Keep the original interval. Only corroborate confidence on the same word."""
    edge = rows[index]
    if edge[3] >= MIN_CONFIDENCE or not isinstance(retry, list):
        return edge
    _check_rows(retry)
    if [r[0] for r in rows] != [r[0] for r in retry]:
        return edge
    other = retry[index]
    if (other[3] < MIN_CONFIDENCE or abs(edge[1] - other[1]) > 160
            or abs(edge[2] - other[2]) > 160):
        return edge
    return [*edge[:3], other[3]]


def corroborated_edge(rows, retry, contexts, index):
    """Preserve original intervals. Both additional neighboring decodes must agree."""
    original = verified_edge(rows, retry, index)
    if original[3] >= MIN_CONFIDENCE or retry == "order" or len(contexts) != 2:
        return original
    confidence = min(verified_edge(rows, sample, index)[3] for sample in contexts)
    if confidence < MIN_CONFIDENCE:
        return original
    first, second = (sample[index] for sample in contexts)
    if any(abs(first[i] - second[i]) > 160 for i in (1, 2)):
        return original
    return [*original[:3], confidence]


def opening_samples(path, digest):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"Wrong recording for {path.name}")
    pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-xerror", "-i", str(path),
                                   "-map", "0:a:0", "-ar", "16000", "-ac", "1",
                                   "-t", "1", "-f", "s16le", "-"])
    return struct.unpack(f"<{len(pcm)//2}h", pcm)


def direct_opening(events, retry, path, digest):
    """Verify a file that starts immediately with word 1 and has no voice-start field."""
    first = events[0]
    if (first[0] != 1 or first[1] not in (0, 40) or first[3] < MIN_CONFIDENCE
            or not isinstance(retry, list)
            or [e[0] for e in events] != [e[0] for e in retry]
            or retry[0][3] < MIN_CONFIDENCE or abs(retry[0][1] - first[1]) > 40
            or abs(retry[0][2] - first[2]) > 40):
        return False
    _check_rows(retry)
    samples = opening_samples(path, digest)
    edge = first[1] * 16
    # Require at most one frame of silence below -60 dBFS and actual signal
    # above -30 dBFS within the first word. Never remove an audible introduction.
    return (max(map(abs, samples[:edge]), default=0) <= 32
            and max(map(abs, samples[edge:first[2]*16]), default=0) >= 1037)


def boundary(left, right):
    """Touching half-open intervals are disjoint. Never split an overlap."""
    if (right[0] != 1 or min(left[3], right[3]) < MIN_CONFIDENCE
            or not left[1] < left[2] <= right[1] < right[2]):
        return None
    return left[2], right[1]


# First consonant of the next verse from an independent Quran Wav2Vec2
# greedy decode (q4 SHA-256 9b17e04fdc2aef54720e62216a7c7ae7f55d27911ee7cd55253baa231845a587,
# 16 kHz, 20 ms frames, 4 s margins on the original 8:53 and 10:109 windows).
# Only these transitions were reviewed. Never infer a new word score from energy.
REVIEWED_ONSETS = {"8:53": 927380, "8:54": 951860, "10:109": 2162360}


def reviewed_onset(last, first, onset, samples):
    """Check a shared boundary against a quiet interval and a strong next word."""
    edge = last[2]
    if (first[0] != 1 or first[3] < MIN_CONFIDENCE or not last[1] < edge == first[1] < first[2]
            or not edge <= onset <= edge + 40 or len(samples) != 4480):
        return False
    # In 20 ms frames, require low energy from -160 to +20 ms (<= -27 dBFS)
    # and a sustained rise of at least 10 dB to -22 dBFS or more from +60 to +120 ms.
    power = [sum(x*x for x in samples[i:i+320]) / 320 for i in range(0, 4480, 320)]
    floor = max(power[:9])
    return floor <= 32768**2 * 10**(-2.7) and min(power[11:]) >= max(32768**2 * 10**(-2.2), floor * 10)


def onset_samples(path, digest, edge, duration=280):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"Wrong recording for {path.name}")
    pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-xerror", "-i", str(path),
                                   "-map", "0:a:0", "-ar", "16000", "-ac", "1",
                                   "-ss", f"{edge-160}ms", "-t", f"{duration}ms", "-f", "s16le", "-"])
    return struct.unpack(f"<{len(pcm)//2}h", pcm)


# Reviewed first words of the following verse. Two independent-model
# contexts in milliseconds, keyed by the verse that follows the pause.
PAUSE_ONSETS = {
    "4:134": (3417640, 3417640), "4:149": (3767400, 3767400),
    "4:150": (3785840, 3785840), "20:108": (1063400, 1063400),
    "20:109": (1088180, 1088180), "27:18": (230900, 230900),
    "27:19": (266620, 266620), "33:22": (406560, 406560),
    "2:164": (3495220, 3495220),
    "4:18": (538140, 538140), "4:33": (979360, 979360),
    "4:106": (2836900, 2836900), "4:107": (2843560, 2843560),
    "4:108": (2856480, 2856480), "4:113": (2949520, 2949520),
    "4:130": (3360780, 3360780), "4:131": (3371280, 3371280),
    "4:152": (3820160, 3820160), "4:153": (3837320, 3837320),
    "4:162": (4019360, 4019360), "4:163": (4064280, 4064280),
    "16:97": (1610160, 1610160), "25:21": (315980, 315980),
    "27:27": (411120, 411120),
    "45:23": (331780, 331780), "80:27": (104240, 104240),
    "87:4": (7740, 7740),
    "64:2": (16120, 16120), "94:5": (13040, 13032),
    "94:6": (16120, 16132), "94:7": (19772, 19760),
    "100:2": (2800, 2800), "106:3": (8661, 8661),
}


def pause_boundary(edge, last_end, onsets, samples):
    """Split only the reviewed quiet lead-in, never the voiced transition."""
    if (len(samples) != 5120 or len(onsets) != 2 or max(onsets) - min(onsets) > 40
            or any(abs(t - edge) > 40 for t in onsets) or last_end - edge not in (0, 40, 80, 160, 200, 240)):
        raise ValueError("Unverified adjacent word times")
    power = [sum(x*x for x in samples[i:i+320]) / 320 for i in range(0, 5120, 320)]
    # Six quiet frames span the cut (-200 to -80 ms). Require a sustained
    # rise near the independently decoded onset before moving either side.
    rise = max(min(power[i:i+2]) for i in range(8, 15))
    for offset in (0, 1):
        floor = max(power[offset:offset+6])
        if floor <= 32768**2 * 10**(-2.6) and rise >= max(32768**2 * 10**(-2.2), floor * 7.94):
            return edge - 140 + 20 * offset
    raise ValueError(f"No verified pause before onset at {edge}")


# Two greedy contexts [-3900, +6000] and [-5300, +4200] ms around
# the original shared label. Three labels lie inside speech.
REVIEWED_TRANSITIONS = {
    # original shared label, paired onsets, midpoint of 120 ms pause
    "3:18": (382800, (382800, 382800), 382725),
    "33:36": (723480, (723480, 723480), 723370),
    "3:102": (2175600, (2176320, 2176300), 2176160),
    "3:103": (2194600, (2194600, 2194600), 2194500),
    "4:135": (3432080, (3431800, 3431800), 3431660),
    "7:49": (1039720, (1039700, 1039700), 1039600),
    "9:129": (3095760, (3095760, 3095760), 3095700),
    "33:21": (387600, (388400, 388400), 388260),
}


def reviewed_transition(first, last, label, onsets, split, samples):
    if (len(samples) != 5120 or len(onsets) != 2 or max(onsets) - min(onsets) > 40
            or first[0] != 1 or last[2] != label or first[1] != label
            or not last[1] < split < min(onsets) <= max(onsets) < first[2]
            or not 60 <= min(onsets) - split <= 160):
        raise ValueError("Unexpected shared transition")
    # Require six quiet 20 ms frames around the split and a sustained
    # 40 ms rise during the 100 ms following the earlier decoded onset.
    power = [sum(x*x for x in samples[i:i+320]) / 320 for i in range(0, 5120, 320)]
    floor = max(power[:6])
    start = (min(onsets) - split + 60) // 20
    rise = max(min(power[i:i+2]) for i in range(start, start+4))
    if floor > 32768**2 * 10**(-2.6) or rise < max(32768**2 * 10**(-2.2), floor * 7.94):
        raise ValueError("Missing quiet transition")
    return split


# Only these shared edges have shorter measured pauses. Keep all other
# transitions on the full 120 ms test.
SHORT_PAUSES = {(723480, 723370): 50, (382800, 382725): 25}


def short_transition(first, last, label, onsets, split, half, samples):
    if (len(samples) != 5120 or onsets != (label, label)
            or first[0] != 1 or last[2] != label or first[1] != label
            or not last[1] < split < label < first[2]
            or SHORT_PAUSES.get((label, split)) != half):
        raise ValueError("Unexpected short transition")
    # 10 ms quiet frames around the split, then 40 ms of sustained speech.
    floor = max(sum(x*x for x in samples[i:i+160])/160 for i in range(0, half*32, 160))
    start = (label - split + half + 60)*16
    rise = min(sum(x*x for x in samples[i:i+320])/320 for i in (start, start+320))
    if floor > 32768**2 * 10**(-2.6) or rise < max(32768**2 * 10**(-2.2), floor*7.94):
        raise ValueError("Missing quiet transition")
    return split


def apply_pauses(surah, rows, adjusted, records, audio_dir, opening):
    for key, (label, onsets, split) in REVIEWED_TRANSITIONS.items():
        chapter, n = map(int, key.split(":"))
        if chapter != surah:
            continue
        prior = f"{surah}:{n-1}"
        first, last = rows[str(n)][0], rows[str(n-1)][-1]
        if last[0] != max(r[0] for r in rows[str(n-1)]) or {key, prior} & FIXED:
            raise ValueError(f"Unexpected adjacent words at {key}")
        digest = (records.get(key) or records[prior])["audio_sha256"]
        half = SHORT_PAUSES.get((label, split))
        if half:
            pcm = onset_samples(audio_dir / f"{surah:03}.mp3", digest, split + 160 - half, 320)
            adjusted[n-1][1] = adjusted[n][0] = short_transition(first, last, label, onsets, split, half, pcm)
            continue
        pcm = onset_samples(audio_dir / f"{surah:03}.mp3", digest, split + 100, 320)
        adjusted[n-1][1] = adjusted[n][0] = reviewed_transition(first, last, label, onsets, split, pcm)
    for key, onsets in PAUSE_ONSETS.items():
        chapter, n = map(int, key.split(":"))
        if chapter != surah:
            continue
        prior = f"{surah}:{n-1}"
        first, last = rows[str(n)][0], rows[str(n-1)][-1]
        if first[0] != 1 or last[0] != max(r[0] for r in rows[str(n-1)]) or {key, prior} & FIXED:
            raise ValueError(f"Unexpected adjacent words at {key}")
        digest = (records.get(key) or records[prior])["audio_sha256"]
        pcm = onset_samples(audio_dir / f"{surah:03}.mp3", digest, first[1] - 40, 320)
        split = pause_boundary(first[1], last[2], onsets, pcm)
        if split <= last[1]:
            raise ValueError(f"Missing final word at {prior}")
        adjusted[n-1][1] = adjusted[n][0] = split
    if surah == 17:
        # The final word extends past the provider cut. Use the complete
        # verified file, including its trailing pause, with no adjacent verse.
        end = decoded_milliseconds(audio_dir / "017.mp3", records["17:111"]["audio_sha256"])
        if recording_end(rows["111"][-1][2], end) != end or adjusted[111][1] > end:
            raise ValueError("Unexpected final word at 17:111")
        adjusted[111][1] = end
    if surah in (64, 100):
        first = rows["1"][0]
        if (opening["surah_own_voice"] != "1" or int(opening["first_word_ms"]) != first[1]
                or first[0] != 1 or first[3] < MIN_CONFIDENCE or adjusted[1][0] != first[1] + 20):
            raise ValueError("Unexpected opening")
        adjusted[1][0] = first[1]


def recording_end(last_word, decoded_ms):
    # The model places its last boundary on a 40 ms grid. A file may actually
    # end up to half a frame earlier. Never clip recorded speech or add padding.
    if last_word > decoded_ms + 20:
        return None
    return min(last_word, decoded_ms)


def decoded_milliseconds(path, digest):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"Wrong recording for {path.name}")
    pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-xerror", "-i", str(path),
                                   "-map", "0:a:0", "-ar", "1000", "-ac", "1",
                                   "-f", "s16le", "-"])
    return len(pcm) // 2


def corrections(root, audio_dir):
    raw = checked(root / "openings.csv",
                  "6d106284f5e993002a077e9fe229b3ca737aeef07bf2ed62144eac7fadb01d1a")
    openings = {int(row["surah"]): row for row in csv.DictReader(raw.decode().splitlines())
                if row["reciter"] == "yasser-dosari"}
    records = reconstruct(root)
    retries = json.loads(checked(BUNDLE.with_name("word_acoustics.json"), EXTRA_HASH))
    # Offline quran-word-align 0.4.0, pinned int8 model, digest-checked
    # 16 kHz mono source. Each pair retains two corroborating decodes.
    # Contexts include one adjacent verse on each side (3.2 or 4.8 s margin)
    # or two (4.02 or 5.61 s), where available. Positions and times stay frozen.
    contexts = json.loads(checked(BUNDLE.with_name("word_edge_checks.json"),
                                  "c181e5127ae67fc530eb478b0358b0ddea050bc96303c220abea57559797090e"))
    if json.loads(BUNDLE.read_bytes()) != records:
        raise ValueError("Unexpected catalog")
    result = {}
    for surah in sorted({int(k.split(":")[0]) for k in records}):
        rows = json.loads((root / f"{surah:03}.json").read_bytes())
        audio = parse_surah_timing_payload((root / f"read92/{surah}.json").read_bytes(),
                                           expected_surah=surah)
        original = {t.ayah_number: (t.start_ms, t.end_ms) for t in audio.timings}
        adjusted = {n: list(pair) for n, pair in original.items()}
        for n, (start, end) in original.items():
            key = f"{surah}:{n}"
            if key not in records or key in FIXED:
                continue
            events = rows[str(n)]
            if events[0][1] >= start and events[-1][2] <= end + 500 and events[-1][1] < end:
                continue
            new_start = new_end = None
            if n == 1 and events[0][1] < start:
                opening = openings[surah]
                if (opening["surah_own_voice"] != "1" or events[0][3] < MIN_CONFIDENCE
                        or opening["first_word_ms"] != str(events[0][1])
                        or (opening["reciter_starts_ms"] == "" and not direct_opening(
                            events, retries.get(key), audio_dir / f"{surah:03}.mp3",
                            records[key]["audio_sha256"]))
                        or int(opening["reciter_starts_ms"] or 0) > events[0][1]):
                    continue
                new_start = events[0][1]
            if n == len(original) and events[-1][2] > end:
                path = audio_dir / f"{surah:03}.mp3"
                if not path.is_file() or events[-1][3] < MIN_CONFIDENCE:
                    continue
                new_end = recording_end(events[-1][2],
                                        decoded_milliseconds(path, records[key]["audio_sha256"]))
                if new_end is None or new_end <= events[-1][1]:
                    continue
            updates = []
            for left in (n - 1, n):
                right = left + 1
                if left not in original or right not in original:
                    continue
                old_end, old_start = original[left][1], original[right][0]
                left_key, right_key = f"{surah}:{left}", f"{surah}:{right}"
                last = corroborated_edge(rows[str(left)], retries.get(left_key), contexts.get(left_key, []), -1)
                first = corroborated_edge(rows[str(right)], retries.get(right_key), contexts.get(right_key, []), 0)
                if last[2] <= old_end <= old_start <= first[1]:
                    continue
                pair = boundary(last, first)
                if right_key in REVIEWED_ONSETS:
                    samples = onset_samples(audio_dir / f"{surah:03}.mp3",
                                            records[key]["audio_sha256"], last[2])
                    if not reviewed_onset(last, first, REVIEWED_ONSETS[right_key], samples):
                        raise ValueError(f"Unverified recording transition at {right_key}")
                    pair = last[2], first[1]
                if (pair is None or f"{surah}:{left}" in FIXED or f"{surah}:{right}" in FIXED
                        or last[0] != max(e[0] for e in rows[str(left)])):
                    break
                updates.append((left, right, pair))
            else:
                if new_start is not None:
                    adjusted[n][0] = new_start
                if new_end is not None:
                    adjusted[n][1] = new_end
                for left, right, (stop, begin) in updates:
                    adjusted[left][1] = stop
                    adjusted[right][0] = begin
        apply_pauses(surah, rows, adjusted, records, audio_dir, openings[surah])
        previous = 0
        for n, (start, end) in adjusted.items():
            if not previous <= start < end:
                raise ValueError(f"Conflicting windows at {surah}:{n}")
            previous = end
            if (start, end) != original[n]:
                result[f"{surah}:{n}"] = [*original[n], start, end]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--audio-dir", type=Path, required=True)
    args = parser.parse_args()
    data = (json.dumps(corrections(args.sources, args.audio_dir), separators=(",", ":")) + "\n").encode()
    with args.output.open("xb") as target:
        target.write(data)
    print(hashlib.sha256(data).hexdigest())
