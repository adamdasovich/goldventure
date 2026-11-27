// Run with `npm run test:unit`.
//
// The list of preset questions the server tests
// (backend/core/test_data/socrates_presets.json) is generated from the
// sources that hold each chip (tools/socrates-presets.mjs). This fails
// when a chip was added, removed or reworded and the list was not
// regenerated, so no preset reaches a visitor without being on the list that
// `manage.py check_socrates_presets` asks. To fix: `npm run presets`, then
// ask the new ones on the server (`check_socrates_presets --new --ask`).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  buildManifest,
  MANIFEST_PATH,
} from "../../tools/socrates-presets.mjs";

const built = await buildManifest();
const onFile = JSON.parse(readFileSync(MANIFEST_PATH, "utf8"));

test("the list on file is what the sources say today", () => {
  assert.deepEqual(
    onFile,
    built,
    "socrates_presets.json is out of date: run `npm run presets` in frontend/",
  );
});

test("every surface that offers a question is on the list", () => {
  const surfaces = new Set(built.presets.map((p) => p.surface));
  for (const s of [
    "full page",
    "home",
    "companies",
    "platform",
    "guide",
    "tool page",
    "analyzer",
    "company panel",
    "first question",
    "row chip",
  ]) {
    assert.ok(surfaces.has(s), `no preset from: ${s}`);
  }
});

test("ids are unique and every question is written out", () => {
  const ids = built.presets.map((p) => p.id);
  assert.equal(new Set(ids).size, ids.length);
  for (const p of built.presets) {
    assert.ok(p.question.length > 15, `${p.id}: ${p.question}`);
    assert.match(p.kind, /^(fixed|company|row)$/, p.id);
  }
});

test("a fixed question has no blank left in it; a company wording has its {company}", () => {
  for (const p of built.presets) {
    if (p.kind === "fixed") {
      assert.doesNotMatch(p.question, /\{[a-z_]+\}/, p.id);
    }
    if (p.kind === "company") {
      assert.match(p.question, /\{company\}/, p.id);
      assert.equal(p.scope, "company", p.id);
    }
  }
});

test("every guide with a Socrates block gives three questions", () => {
  const perGuide = {};
  for (const p of built.presets.filter((x) => x.surface === "guide")) {
    const slug = p.id.split(".")[1];
    perGuide[slug] = (perGuide[slug] ?? 0) + 1;
  }
  assert.ok(Object.keys(perGuide).length >= 15);
  for (const [slug, n] of Object.entries(perGuide)) {
    assert.equal(n, 3, slug);
  }
});
