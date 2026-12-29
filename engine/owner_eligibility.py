"""Owner-only editorial checks. Preserve the authoritative translation text."""

EDITORIAL = "OWNER_V1_EDITORIAL_REVIEW"
COVERAGE = "OWNER_V1_BACKGROUND_COVERAGE"

# Hold the whole selected unit until reviewed against the source edition.
_SOURCE_REVIEW = {
    "5:104",  # DE: reference to the Messenger
    "57:18",  # DE: implicit recipient of the loan
    "40:56",  # DE: envy versus pride
    "25:70",  # DE: adjective agreement
    "7:30",   # EN: "go stray"
}


def editorial_issue(keys):
    for key in keys:
        if key in _SOURCE_REVIEW or key == "22:15":
            return {"verse_key": key, "issue": "context" if key == "22:15" else "source"}
    return None


def insufficient_coverage(request, seconds):
    """Only refuse a duration when a usable pool exists for shorter reels."""
    from engine.background_pool import (
        compute_render_config_fingerprint, select_verified_pool_records, verified_montage,
    )

    if request.background_clip_strategy != "auto_prefer_single":
        return False
    if not request.verified_background_records:
        return False
    records = select_verified_pool_records(
        request.verified_background_records, (), required_duration_seconds=0, seed=0,
        render_config_fingerprint=compute_render_config_fingerprint(request.render_config),
    )
    longest = max((r.duration_seconds for r in records), default=0)
    if longest < 5 or longest >= seconds / 2:
        return False
    return not verified_montage(
        records, target_seconds=seconds, crossfade_seconds=request.render_config.crossfade_seconds,
        max_clips=min(request.max_background_clips, request.render_config.max_backgrounds),
    )
