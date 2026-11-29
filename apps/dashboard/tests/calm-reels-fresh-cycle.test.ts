import { describe, expect, it } from "vitest";
import { calculateCalmReelsCycleProgress } from "../lib/calm-reels-fresh-cycle";
import { getCalmReelsShortlistKeys } from "../lib/calm-reels-shortlist";

const state = {
  catalog_id: "calm-reels-editorial-shortlist-v1",
  catalog_sha256: "2a6a2c2d8e1b61ddf30af5eab74b64cd2091e9219a344f1361892d5d44200fae",
  total_ayahs: 2209,
  cycle_number: 1,
  started_at: "2026-10-28T21:16:47Z",
};

describe("fresh active Supabase publication counter", () => {
  it("starts at zero and selects 1:1 first; never imports old coverage", () => {
    const output = calculateCalmReelsCycleProgress(state, [], getCalmReelsShortlistKeys());
    expect(output).toEqual({
      cycleNumber: 1, totalAyahs: 2209, confirmedAyahs: 0, retiredConfirmedAyahKeys: [],
      nextAyahKey: "1:1", startedAt: state.started_at,
    });
  });
  it("advances only after recording a confirmed current-cycle ayah", () => {
    expect(calculateCalmReelsCycleProgress(state, ["1:1"], getCalmReelsShortlistKeys()))
      .toMatchObject({ confirmedAyahs: 1, nextAyahKey: "1:3" });
  });
  it("counts a confirmed adjacent pair as two ayahs, not two social posts", () => {
    const progress = calculateCalmReelsCycleProgress(state, ["1:1", "1:3", "1:4"], getCalmReelsShortlistKeys());
    expect(progress).toMatchObject({ confirmedAyahs: 3, nextAyahKey: "1:5" });
    expect((100 * progress.confirmedAyahs / progress.totalAyahs).toFixed(2)).toBe("0.14");
  });
  it("counts one verified five-ayah Fatiha Reel as five ayahs (six including previously posted 1:1)", () => {
    const progress = calculateCalmReelsCycleProgress(state,
      ["1:1", "1:3", "1:4", "1:5", "1:6", "1:7"], getCalmReelsShortlistKeys());
    expect(progress).toMatchObject({ confirmedAyahs: 6, nextAyahKey: "2:2" });
    expect((100 * progress.confirmedAyahs / progress.totalAyahs).toFixed(2)).toBe("0.27");
  });
  it("skips both retired ayahs when finding the next active ayah", () => {
    const active = getCalmReelsShortlistKeys();
    const first25 = [...active].slice(0, 25);
    expect(calculateCalmReelsCycleProgress(state, first25, active))
      .toMatchObject({ confirmedAyahs: 25, nextAyahKey: "2:74" });
  });
  it("preserves both verified retired receipts as history outside active progress", () => {
    const active = getCalmReelsShortlistKeys();
    const first27 = [...active].slice(0, 25).concat(["2:70", "2:73"]);
    expect(calculateCalmReelsCycleProgress(state, first27, active)).toMatchObject({
      confirmedAyahs: 25, totalAyahs: 2209, retiredConfirmedAyahKeys: ["2:70", "2:73"], nextAyahKey: "2:74",
    });
  });
  it("marks the cycle complete once all active ayahs are confirmed", () => {
    const active = getCalmReelsShortlistKeys();
    expect(calculateCalmReelsCycleProgress(state, [...active], active))
      .toMatchObject({ confirmedAyahs: 2209, retiredConfirmedAyahKeys: [], nextAyahKey: null });
  });
  it("rejects fake, duplicate and stale prior catalog data", () => {
    const keys = getCalmReelsShortlistKeys();
    expect(() => calculateCalmReelsCycleProgress(state, ["1:1","1:1"], keys)).toThrow("Malformed");
    expect(() => calculateCalmReelsCycleProgress(state, ["2:70", "2:70"], keys)).toThrow("Malformed");
    expect(() => calculateCalmReelsCycleProgress(state, ["4:138"], keys)).toThrow("Malformed");
    expect(() => calculateCalmReelsCycleProgress({ ...state, catalog_sha256: "bad" }, [], keys)).toThrow("catalog");
    expect(() => calculateCalmReelsCycleProgress({ ...state, cycle_number: 0 }, [], keys)).toThrow("catalog");
    expect(() => calculateCalmReelsCycleProgress({ ...state, total_ayahs: 6236 }, [], keys)).toThrow("catalog");
  });
  it("fails closed on the prior catalog hash or count", () => {
    const keys = getCalmReelsShortlistKeys();
    expect(() => calculateCalmReelsCycleProgress({
      ...state, catalog_sha256: "df3eea4aefd469c838e3c9c31c58603122b8c8eaab50f0d36ef10d90a181666d",
    }, [], keys)).toThrow("catalog");
    expect(() => calculateCalmReelsCycleProgress({ ...state, total_ayahs: 2211 }, [], keys)).toThrow("catalog");
  });
});
