// Run with `npm run test:unit` (node's own runner; the .ts is type-stripped).
import { test } from "node:test";
import assert from "node:assert/strict";
import { chairsTheBoard } from "../../lib/boardChair.ts";

const T = true;
const F = false;

// [title, is it the chair of the board]
const HAND = [
  ["Chairman of the Board and Member of the Audit Committee", T],
  ["Chair of the Audit Committee", F],
  ["Audit Committee Chair", F],
  ["Chair, Audit and Risk Committee", F],
  ["Vice Chair", F],
  ["Vice-Chairman of the Board", F],
  ["Vice Executive Chairman and Member of the Audit Committee", F],
  ["Executive Chairman", T],
  [
    "Independent Director, Chair of the Compensation and Nominating Committee",
    F,
  ],
  ["Chair, Director and Member of the Audit Committee", T],
  ["Board Chair", T],
  ["Président du conseil", T],
  ["Président du comité d’audit", F],
  ["Co-Chair", T],
  ["Lead Director", F],
  ["Chair of the Audit & Risk Committee", F],
  ["Chair of the Compensation, Nominating and Governance Committee", F],
  ["Director (Chair, Audit & Risk Committee)", F],
  ["Chairman (Audit Committee)", F],
  ["Chair of the Board’s Audit Committee", F],
  ["Audit & Risk Committee Chair", F],
  ["Audit Committee Executive Chairman", F],
  ["Independent Director and Chair of the Audit Committee", F],
  ["Chair of the Audit Committee and Director", F],
  ["Chairman, President and CEO", T],
  ["Chair of the Board, Member of Audit Committee", T],
  ["Présidente du conseil et membre du comité d’audit", T],
  ["Présidente du conseil et du comité de direction", T],
  ["Chairperson of the Nominating, Corporate Governance Committee", F],
  ["Chairman and CEO", T],
  ["Chair of the Board of Directors", T],
  ["Director; Chair, Technical Committee", F],
  ["Non-Executive Chairman", T],
  ["Chairman of the Board (Independent)", T],
  ["Chair, Health, Safety & Environment Committee", F],
  ["Chair - Audit Committee", F],
  ["Chair of HSE Committee; Director", F],
  ["Interim Chair", T],
  ["Chairman and Audit Committee Member", T],
  ["Board Chair and Compensation Committee Member", T],
  ["Non-Executive Chairman and Technical Committee Member", T],
  ["Chairman (Audit Committee Member)", T],
  ["Chairman and Chair of the Audit Committee", T],
  ["Chair of the Compensation and Leadership Development Committee", F],
  ["Chair, Independent Directors Committee", F],
  ["Chair of the Sustainability (ESG) Committee", F],
  ["Chair of the Audit (Finance) Committee", F],
  // the chair listed after another role, a seat, or a committee
  ["Vice President, Chairman of the Board", T],
  ["Executive Vice President, Chairman", T],
  ["Vice-President; Chairman", T],
  ["Audit Committee Member; Chairman of the Board", T],
  ["Member of the Audit Committee, Executive Chairman", T],
  ["Member of the Audit Committee | Chairman of the Board", T],
  ["Founder, Vice-Chairman, Chair of the Board", T],
  // a committee chair written without "of" or a comma
  ["Chair Audit Committee", F],
  ["Chairman Compensation Committee", F],
  ["Chair — Audit Committee", F],
  ["Chair | Audit Committee", F],
  ["Chair / Audit Committee", F],
  ["Présidente du conseil, administratrice et présidente du comité d’audit", T],
];

test("hand-written titles", () => {
  for (const [title, want] of HAND) {
    assert.equal(chairsTheBoard(title), want, title);
  }
});

// A generated grid: every head, committee and extra role, in each way a title
// links, or does not link, them.
const HEADS = [
  "Chair",
  "Chairman",
  "Chairwoman",
  "Chairperson",
  "Executive Chairman",
  "Non-Executive Chair",
  "Interim Chair",
];
const COMMITTEES = [
  "Audit Committee",
  "Audit & Risk Committee",
  "Compensation Committee",
  "Compensation, Nominating and Governance Committee",
  "Technical Committee",
  "Sustainability (ESG) Committee",
  "Health, Safety and Environment Committee",
  "Leadership Development Committee",
  "Independent Directors Committee",
  "Audit (Finance) Committee",
];
const EXTRAS = [
  "",
  "Director",
  "President and CEO",
  "Independent Director",
  "Lead Director",
];

test("generated grid", () => {
  let n = 0;
  for (const h of HEADS)
    for (const c of COMMITTEES)
      for (const e of EXTRAS) {
        const pre = e ? `${e}, ` : "";
        const grid = [
          [`${pre}${h} of the ${c}`, F],
          [`${pre}${h}, ${c}`, F],
          [`${c} ${h}`, F],
          [`${pre}${h} (${c})`, F],
          [`${h} - ${c}`, F],
          [`${h} and Member of the ${c}`, T],
          [`${h} of the Board and Member of the ${c}`, T],
          [`${h} and ${c} Member`, T],
          [`${h}, Director and Member of the ${c}`, T],
          [`Vice ${h} and Member of the ${c}`, F],
        ];
        for (const [title, want] of grid) {
          n += 1;
          assert.equal(chairsTheBoard(title), want, title);
        }
      }
  assert.equal(n, 3500);
});
