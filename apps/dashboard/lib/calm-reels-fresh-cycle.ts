// Calm Reels v1: authoritative FRESH posting cycle, never historic generated coverage.
// Import this only into server-side Supabase reads; no client credentials.
import { CALM_REELS_SHORTLIST_SIZE, CALM_REELS_SHORTLIST_VERSION } from "./calm-reels-shortlist";

export const CALM_REELS_FROZEN_SHA256 =
  "2a6a2c2d8e1b61ddf30af5eab74b64cd2091e9219a344f1361892d5d44200fae";

// Keep previously verified receipts readable after their removal from the shortlist.
const LEGACY_CONFIRMED_AYAH_KEYS: readonly string[] = ["2:70", "2:73"];
export const CALM_REELS_MAX_CYCLE_RECEIPTS = CALM_REELS_SHORTLIST_SIZE + LEGACY_CONFIRMED_AYAH_KEYS.length;

export interface CalmReelsCycleProgress {
  cycleNumber: number;
  totalAyahs: number;
  confirmedAyahs: number;
  retiredConfirmedAyahKeys: readonly string[];
  nextAyahKey: string | null;
  startedAt: string;
}

export function calculateCalmReelsCycleProgress(
  state: unknown,
  recordedKeys: readonly string[],
  shortlistedKeys: ReadonlySet<string>,
): CalmReelsCycleProgress {
  if (!state || typeof state !== "object") throw new Error("Missing fresh publication cycle.");
  const row = state as Record<string, unknown>;
  if (row.catalog_id !== CALM_REELS_SHORTLIST_VERSION
    || row.catalog_sha256 !== CALM_REELS_FROZEN_SHA256
    || row.total_ayahs !== CALM_REELS_SHORTLIST_SIZE
    || !Number.isSafeInteger(row.cycle_number)
    || Number(row.cycle_number) < 1
    || typeof row.started_at !== "string"
    || !Number.isFinite(Date.parse(row.started_at))
    || shortlistedKeys.size !== CALM_REELS_SHORTLIST_SIZE) {
    throw new Error("Fresh publication cycle does not match verified catalog.");
  }
  const posted = new Set<string>();
  for (const key of recordedKeys) {
    if (posted.has(key) || (!shortlistedKeys.has(key) && !LEGACY_CONFIRMED_AYAH_KEYS.includes(key))) {
      throw new Error("Malformed fresh publication receipt.");
    }
    posted.add(key);
  }
  const activeKeys = [...shortlistedKeys];
  return {
    cycleNumber: Number(row.cycle_number),
    totalAyahs: activeKeys.length,
    confirmedAyahs: activeKeys.filter((key) => posted.has(key)).length,
    retiredConfirmedAyahKeys: LEGACY_CONFIRMED_AYAH_KEYS.filter((key) => posted.has(key)),
    nextAyahKey: activeKeys.find((key) => !posted.has(key)) ?? null,
    startedAt: row.started_at,
  };
}
