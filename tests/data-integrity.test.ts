import { describe, expect, it } from "vitest";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { validateManifest, validateShard, type ProjectManifest, type ZoneShard } from "../src/data/schema";

const dataRoot = join(process.cwd(), "public", "data");

function loadScale(scale: "base" | "triple") {
  const dir = join(dataRoot, scale);
  const manifest = JSON.parse(readFileSync(join(dir, "project.json"), "utf8")) as ProjectManifest;
  const shards = new Map<string, ZoneShard>();
  for (const file of readdirSync(join(dir, "zones"))) {
    if (!file.endsWith(".json")) continue;
    const shard = JSON.parse(readFileSync(join(dir, "zones", file), "utf8")) as ZoneShard;
    shards.set(shard.zone.id, shard);
  }
  return { manifest, shards };
}

const base = loadScale("base");
const triple = loadScale("triple");

describe("数据集结构校验", () => {
  it("基准与三倍 manifest/shard 全部通过 schema 校验", () => {
    for (const { manifest, shards } of [base, triple]) {
      expect(validateManifest(manifest)).toEqual([]);
      for (const [zoneId, shard] of shards) {
        expect(validateShard(shard, zoneId)).toEqual([]);
      }
    }
  });

  it("覆盖题面要求的全部边界形态", () => {
    const zones = base.manifest.zones;
    expect(zones.length).toBeGreaterThanOrEqual(8);
    expect(zones.filter((zone) => zone.annotationCount === 0).length).toBeGreaterThanOrEqual(1);
    expect(zones.filter((zone) => zone.annotationCount === 1).length).toBeGreaterThanOrEqual(1);
    expect(zones.filter((zone) => zone.annotationCount >= 200).length).toBeGreaterThanOrEqual(1);
    expect(zones.filter((zone) => zone.failure !== null).length).toBeGreaterThanOrEqual(1);
    const failureZone = zones.find((zone) => zone.failure !== null)!;
    expect(failureZone.failure?.refs.length).toBeGreaterThanOrEqual(2);

    let hasMultibyteLong = false;
    for (const shard of base.shards.values()) {
      for (const note of shard.annotations) {
        if (/[\u4e00-\u9fff]/.test(note.text) && note.text.length >= 120) hasMultibyteLong = true;
      }
      for (const component of shard.components) {
        expect(component.spec.length).toBeGreaterThan(0);
      }
    }
    expect(hasMultibyteLong).toBe(true);
    expect(base.manifest.nurseryList.length).toBe(48);
  });

  it("三倍规模的分区、注记、构件、清单均为基准的 3 倍", () => {
    const baseNotes = [...base.shards.values()].reduce((sum, s) => sum + s.annotations.length, 0);
    const tripleNotes = [...triple.shards.values()].reduce((sum, s) => sum + s.annotations.length, 0);
    const baseComponents = [...base.shards.values()].reduce((sum, s) => sum + s.components.length, 0);
    const tripleComponents = [...triple.shards.values()].reduce((sum, s) => sum + s.components.length, 0);
    expect(triple.manifest.zones.length).toBe(base.manifest.zones.length * 3);
    expect(tripleNotes).toBe(baseNotes * 3);
    expect(tripleComponents).toBe(baseComponents * 3);
    expect(triple.manifest.nurseryList.length).toBe(base.manifest.nurseryList.length * 3);
  });

  it("每条注记与构件都能在分区 shard 中按 id 逐条回查", () => {
    for (const { manifest, shards } of [base, triple]) {
      for (const zone of manifest.zones) {
        const shard = shards.get(zone.id)!;
        expect(shard.annotations).toHaveLength(zone.annotationCount);
        expect(shard.components).toHaveLength(zone.componentCount);
        for (const note of shard.annotations) {
          expect(note.zoneId).toBe(zone.id);
          expect(note.text.length).toBeGreaterThan(0);
        }
      }
    }
  });
});
