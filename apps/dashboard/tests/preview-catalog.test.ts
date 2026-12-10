import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { describe, expect, it, vi } from "vitest";
import shortlist from "../../../data/editorial/calm_reels_shortlist_v1.json";
import { StoredConfigSchema } from "../lib/schema";
import {
  PREVIEW_CASES, DEFAULT_PREVIEW_CASE, DEFAULT_PREVIEW_STYLE, PREVIEW_ARABIC_GAPS,
  PREVIEW_LAYOUT_COUNT, PREVIEW_CATALOG_MANIFEST_URL, selectPreview,
  loadPreviewCatalog, validatePreviewManifest,
} from "../lib/preview-catalog";

const directory = path.join(process.cwd(), "public/previews/v3");
const manifest = validatePreviewManifest(JSON.parse(fs.readFileSync(path.join(directory, "workspace.json"), "utf8")));
const defaults = StoredConfigSchema.parse({});

describe("static renderer workspace", () => {
  it("shows complete, source-matching ayahs from the frozen catalog in every case", () => {
    const frozen = new Map(shortlist.ayahs.map(({ key, arabic_sha256 }) => [key, arabic_sha256]));
    for (const previewCase of [...PREVIEW_CASES, "2-line-comparison"] as const) {
      const { sample } = selectPreview(manifest, defaults, previewCase);
      expect(frozen.get(sample.verse)).toBe(
        crypto.createHash("sha256").update(sample.arabic).digest("hex"),
      );
    }
  });

  it("ships all native glyph assets and 19,620 layouts with integrity hashes", () => {
    expect(Object.keys(manifest.layouts)).toHaveLength(PREVIEW_LAYOUT_COUNT);
    for (const [name, hash] of Object.entries(manifest.files)) {
      expect(crypto.createHash("sha256").update(fs.readFileSync(path.join(directory, name))).digest("hex")).toBe(hash);
    }
    expect(manifest.canvas).toEqual([1080, 1920]);
    expect(manifest.header_top).toBe(130);
  });

  it("defaults to 2 Lines and provides genuine natural 1/2/3-line glyphs", () => {
    expect(DEFAULT_PREVIEW_CASE).toBe("2-line");
    expect(PREVIEW_CASES).toEqual(["1-line", "2-line", "3-line"]);
    PREVIEW_CASES.forEach((previewCase, index) => {
      const preview = selectPreview(manifest, defaults, previewCase);
      expect(preview.glyphs[0].visual_line_ranges.length).toBe(index + 1);
      expect(preview.sample.arabic).not.toMatch(/[\r\n]/);
      if (index > 0) expect(preview.glyphs[1].visual_line_ranges.length).toBeGreaterThan(1);
    });
  });

  it("changes actual layout immediately for each 80/100/120 pixel setting", () => {
    expect(PREVIEW_ARABIC_GAPS).toEqual([80, 100, 120]);
    const previews = PREVIEW_ARABIC_GAPS.map(gap => selectPreview(manifest, { ...defaults, arabic_translation_gap_px: gap }, "2-line"));
    previews.forEach((preview, i) => {
      const ar = preview.glyphs[0];
      expect(preview.layout.tops[1] - preview.layout.tops[0] - (ar.bottom_offset - ar.top_offset)).toBe(PREVIEW_ARABIC_GAPS[i]);
    });
    expect(new Set(previews.map(p => p.layout.tops[0])).size).toBe(3);
    expect(new Set(previews.map(p => p.layout.tops[1])).size).toBe(3);
  });

  it("uses the selected English–German pixel gap only for bilingual layouts", () => {
    for (const gap of [80, 100, 120] as const) {
      const config = { ...defaults, translation_stack_gap_px: gap };
      const dual = selectPreview(manifest, { ...config, translation_languages: ["en", "de"] }, "2-line");
      const english = dual.glyphs[1];
      const englishBottom = dual.layout.tops[1] + english.bottom_offset - english.top_offset;
      expect(dual.layout.tops[2] - englishBottom).toBe(gap);
      expect(selectPreview(manifest, { ...config, translation_languages: ["en"] }, "2-line").key).toMatch(/\/en\/0$/);
    }
  });

  it("previews every supported font size and language combination without changing settings", () => {
    const config = structuredClone(defaults);
    const before = JSON.stringify(config);
    for (const previewCase of PREVIEW_CASES) selectPreview(manifest, config, previewCase);
    const comparison = selectPreview(manifest, config, "2-line-comparison");
    expect(comparison.sample.verse).toBe("2:169");
    expect(comparison.glyphs[0].visual_line_ranges.length).toBe(2);
    expect(JSON.stringify(config)).toBe(before);
    expect(StoredConfigSchema.parse(JSON.parse(before))).toEqual(config);
    for (let size = 72; size <= 180; size++) {
      const preview = selectPreview(manifest, { ...defaults, arabic_font_size: size, translation_languages: ["en", "de"] }, "3-line");
      expect(preview.glyphs).toHaveLength(3);
    }
  });

  it.each([
    { languages: ["de"], lines: [4], englishLimit: 1, overflow: false },
    { languages: ["de"], lines: [5], englishLimit: 3, overflow: false },
    { languages: ["en"], lines: [4], englishLimit: 3, overflow: false },
    { languages: ["en"], lines: [5], englishLimit: 3, overflow: false },
    { languages: ["en", "de"], lines: [3, 4], englishLimit: 3, overflow: false },
    { languages: ["en", "de"], lines: [3, 5], englishLimit: 3, overflow: false },
    { languages: ["en", "de"], lines: [4, 4], englishLimit: 3, overflow: false },
    { languages: ["en", "de"], lines: [6, 5], englishLimit: 3, overflow: false },
    { languages: ["en", "de"], lines: [5, 6], englishLimit: 3, overflow: false },
    { languages: ["en", "de"], lines: [2, 6], englishLimit: 2, overflow: false },
    { languages: ["en", "de"], lines: [3, 4], englishLimit: 2, overflow: true },
  ])("checks $languages with $lines measured lines and an English limit of $englishLimit", ({ languages, lines, englishLimit, overflow }) => {
    const config = StoredConfigSchema.parse({ translation_languages: languages, translation_max_lines: englishLimit });
    const { layout } = selectPreview(manifest, config, "1-line");
    const glyphs = { ...manifest.glyphs };
    lines.forEach((count, index) => {
      const key = layout.glyphs[index + 1];
      glyphs[key] = {
        ...glyphs[key],
        line_count: count,
        visual_line_ranges: Array.from({ length: count }, (_, n) => [n, n]),
      };
    });
    expect(selectPreview({ ...manifest, glyphs }, config, "1-line").exceedsLines).toBe(overflow);
  });

  it("uses the renderer's measured line count for explicit limits", () => {
    const config = StoredConfigSchema.parse({ translation_max_lines: 1 });
    const { layout } = selectPreview(manifest, config, "1-line");
    const key = layout.glyphs[1];
    const glyphs = {
      ...manifest.glyphs,
      [key]: { ...manifest.glyphs[key], line_count: 2, visual_line_ranges: [[0, 10] as [number, number]] },
    };
    expect(selectPreview({ ...manifest, glyphs }, config, "1-line").exceedsLines).toBe(true);
  });

  it("checks measured translation geometry against the sample Safe Zone", () => {
    const config = StoredConfigSchema.parse({ translation_languages: ["en", "de"], translation_font_size: 30 });
    const { key, layout, glyphs } = selectPreview(manifest, config, "1-line");
    const measured = {
      ...manifest.glyphs,
      [layout.glyphs[2]]: { ...glyphs[2], line_count: 6 },
    };
    const preview = { ...manifest, glyphs: measured };
    expect(selectPreview(preview, config, "1-line").exceedsSafeZone).toBe(false);
    const layouts = { ...manifest.layouts, [key]: { ...layout, bottom: 1801 } };
    expect(selectPreview({ ...preview, layouts }, config, "1-line").exceedsSafeZone).toBe(true);
    const horizontalLayouts = { ...manifest.layouts, [key]: { ...layout, anchor_x: 0 } };
    expect(selectPreview({ ...preview, layouts: horizontalLayouts }, config, "1-line").exceedsSafeZone).toBe(true);
  });

  it("checks the painted header bottom after applying the selected offset", () => {
    const config = StoredConfigSchema.parse({ header_style: "minimal_capsule", sura_header_top_offset: 60 });
    const hiddenConfig = { ...config, header_style: "hidden" as const };
    const { key, layout, header } = selectPreview(manifest, config, "1-line");
    const { header: hiddenHeader } = selectPreview(manifest, hiddenConfig, "1-line");
    const atTop = (top: number) => ({
      ...manifest,
      header_bottoms: { ...manifest.header_bottoms, [header]: 205, [hiddenHeader]: 0 },
      layouts: { ...manifest.layouts, [key]: { ...layout, tops: [top, ...layout.tops.slice(1)] } },
    });

    expect(selectPreview(atTop(215), config, "1-line").entersHeaderArea).toBe(false);
    expect(selectPreview(atTop(214), config, "1-line").entersHeaderArea).toBe(true);
    expect(selectPreview(atTop(214), hiddenConfig, "1-line").entersHeaderArea).toBe(false);
  });

  it("reports overflow without truncating or changing production max lines", () => {
    const preview = selectPreview(manifest, defaults, "3-line");
    expect(preview.exceedsLines).toBe(true);
    expect(preview.glyphs[0].visual_line_ranges.length).toBe(3);
    expect(defaults.arabic_max_lines).toBe(2);
  });

  it("fetches only the static catalog; missing data fails visibly", async () => {
    const fetcher = vi.fn(async () => new Response(JSON.stringify(manifest))) as typeof fetch;
    expect((await loadPreviewCatalog(fetcher)).version).toBe(3);
    expect(fetcher).toHaveBeenCalledWith(PREVIEW_CATALOG_MANIFEST_URL, { cache: "no-cache" });
    await expect(loadPreviewCatalog(vi.fn(async () => new Response("{}")) as typeof fetch)).rejects.toThrow("incomplete");
    expect(() => validatePreviewManifest({ ...manifest, sample_catalog: undefined })).toThrow("incomplete");
    expect(() => validatePreviewManifest({ ...manifest, header_bottoms: {} })).toThrow("incomplete");
    expect(() => selectPreview({ ...manifest, headers: {} }, defaults, "2-line")).toThrow("missing");
  });

  it("migrates historical values once and preserves new settings through serialization", () => {
    for (const [old, current] of [[6, 80], [8, 100], [10, 80], [15, 100], [20, 120]]) {
      const config = StoredConfigSchema.parse({ arabic_translation_gap_px: old });
      expect(config.arabic_translation_gap_px).toBe(current);
      expect(config.arabic_translation_gap_version).toBe(3);
      expect(StoredConfigSchema.parse(JSON.parse(JSON.stringify(config)))).toEqual(config);
    }
    for (const version of [0, 4, "2", true, null]) expect(() => StoredConfigSchema.parse({ arabic_translation_gap_version: version })).toThrow();
    expect(DEFAULT_PREVIEW_STYLE.arabic_translation_gap_px).toBe(80);
    expect(DEFAULT_PREVIEW_STYLE.arabic_translation_gap_version).toBe(3);
  });
  it("shares hard safe margins and normalizes persisted header offsets", () => {
    expect(manifest.safe_zone).toEqual({ x: 80, y: 80, right: 1000, bottom: 1800, width: 920, height: 1720 });
    expect(defaults.sura_header_top_offset).toBe(50);
    for (const [value, expected] of [[-10, 0], [0, 0], [13, 15], [40, 40], [50, 50], [65, 60]]) {
      const config = StoredConfigSchema.parse({ sura_header_top_offset: value });
      expect(config.sura_header_top_offset).toBe(expected);
      expect(StoredConfigSchema.parse(JSON.parse(JSON.stringify(config)))).toEqual(config);
    }
    for (const value of [null, true, "10", NaN]) {
      expect(() => StoredConfigSchema.parse({ sura_header_top_offset: value })).toThrow();
    }
  });

});
