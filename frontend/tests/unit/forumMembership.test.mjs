// Run with `npm run test:unit`. lib/forumMembership.ts is transpiled with the
// typescript package and imported from a data: URL, as chipAsk.test.mjs
// does (it imports nothing).
//
// Join / Leave on /forums: the button moves at once (optimistic), the
// server's answer sets the count, and a failure puts the row back. Getting
// it wrong shows a member a forum they did not join, or a count that drifts
// by one each time a request fails.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(
  new URL("../../lib/forumMembership.ts", import.meta.url),
  "utf8",
);
const transpiled = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2022,
    removeComments: true,
  },
}).outputText;
assert.equal(
  [...transpiled.matchAll(/\bfrom\s+["']([^"']+)["']/g)].length,
  0,
  "lib/forumMembership.ts now imports something; stub it in this test",
);
const { withMembership } = await import(
  `data:text/javascript;base64,${Buffer.from(transpiled).toString("base64")}`
);

const rows = () => [
  { company_id: 1, name: "Alpha", joined: false, members: 3 },
  { company_id: 2, name: "Beta", joined: true, members: 1 },
];

test("a join counts one more member at once", () => {
  const next = withMembership(rows(), 1, true);
  assert.deepEqual(
    next.map((r) => [r.joined, r.members]),
    [
      [true, 4],
      [true, 1],
    ],
  );
});

test("a leave counts one fewer, never below zero", () => {
  assert.equal(withMembership(rows(), 2, false)[1].members, 0);
  const empty = [{ company_id: 9, joined: true, members: 0 }];
  assert.equal(withMembership(empty, 9, false)[0].members, 0);
});

test("the server's count replaces the guess", () => {
  const guessed = withMembership(rows(), 1, true);
  const answered = withMembership(guessed, 1, true, 7);
  assert.deepEqual([answered[0].joined, answered[0].members], [true, 7]);
});

test("a failure restores the row as it was", () => {
  const before = rows();
  const guessed = withMembership(before, 1, true);
  const restored = withMembership(guessed, 1, false, before[0].members);
  assert.deepEqual(restored[0], before[0]);
});

test("pressing Join on a forum already joined changes nothing", () => {
  const start = rows();
  assert.equal(withMembership(start, 2, true), start);
});

test("other rows are the same objects, and a missing id is a no-op", () => {
  const start = rows();
  const next = withMembership(start, 1, true);
  assert.equal(next[1], start[1]);
  assert.equal(withMembership(start, 99, true), start);
});
