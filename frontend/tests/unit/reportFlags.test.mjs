// Run with `npm run test:unit`. lib/reportFlags.ts is transpiled with the
// typescript package and imported from a data: URL, as chipAsk.test.mjs
// does (it imports nothing).
//
// The rules of /admin/news-flags-reports: which tab and section a pending
// report flag is drawn in, which shortlist entry is the pick Approve acts
// on, and what the page says an action did. Getting the first wrong hides a
// flag from the list it is decided on; getting the second wrong puts
// Approve on a document nobody held.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(
  new URL("../../lib/reportFlags.ts", import.meta.url),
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
  "lib/reportFlags.ts now imports something; stub it in this test",
);
const {
  approvalNotice,
  canReopen,
  capacityLine,
  fetchLine,
  fileName,
  flagWho,
  groupFlags,
  groupOf,
  heldPick,
  huntLine,
  isOlderThanRelease,
  isRetired,
  offered,
  onFileLine,
  rowDoubt,
  shortlistNote,
  siblingNote,
  splitVerdict,
  standing,
  submitNotice,
  tabFrom,
  waitingJobs,
} = await import(
  `data:text/javascript;base64,${Buffer.from(transpiled).toString("base64")}`
);

const flag = (over = {}) => ({
  id: 1,
  company_name: "Acme Gold",
  news_title: "Acme Files NI 43-101 Technical Report",
  hunt_status: "found",
  hunt_attempts: 2,
  document_category: "filed",
  project_name: "",
  next_hunt_at: null,
  expected_filing_by: null,
  report_url: "",
  candidates: [],
  ...over,
});

const REPORT = { url: "https://acme.com/files/report.pdf", score: 82 };
const DECK = { url: "https://acme.com/files/deck.pdf", score: 31 };

test("the tab is the address's, and anything else is To do", () => {
  assert.equal(tabFrom("queue"), "queue");
  assert.equal(tabFrom("none"), "none");
  assert.equal(tabFrom("done"), "done");
  assert.equal(tabFrom(null), "todo");
  assert.equal(tabFrom("flags"), "todo");
});

test("a flag the hunt does not search has its own tab, shortlist or not", () => {
  assert.equal(groupOf(flag({ hunt_status: "not_expected" })), "none");
  assert.equal(
    groupOf(flag({ hunt_status: "not_expected", candidates: [REPORT] })),
    "none",
  );
});

test("a flag with a shortlist is suggested; one without is unfound", () => {
  assert.equal(groupOf(flag({ candidates: [REPORT, DECK] })), "suggested");
  assert.equal(groupOf(flag({ hunt_status: "exhausted" })), "unfound");
  assert.equal(groupOf(flag({ hunt_status: "not_found" })), "unfound");
  assert.equal(groupOf(flag({ hunt_status: "pending" })), "unfound");
  // An exhausted flag keeps its shortlist.
  assert.equal(
    groupOf(flag({ hunt_status: "exhausted", candidates: [REPORT] })),
    "suggested",
  );
});

test("only a pick the hunt held is approved from the page", () => {
  const pick = {
    ...REPORT,
    jev_pick: true,
    jev_verdict: "awaiting approval",
  };
  const held = flag({
    hunt_status: "awaiting_approval",
    candidates: [DECK, pick],
  });
  assert.equal(heldPick(held), pick);
  assert.equal(groupOf(held), "approve");

  // The same shortlist on a flag the hunt left 'found': Jev chose it, a
  // gate blocked it. It is a suggestion, not an approval.
  const blocked = flag({
    candidates: [{ ...pick, jev_verdict: "blocked: dated 2025-08" }],
  });
  assert.equal(heldPick(blocked), null);
  assert.equal(groupOf(blocked), "suggested");

  // Held, but the marked entry is gone: nothing to approve.
  assert.equal(
    groupOf(flag({ hunt_status: "awaiting_approval", candidates: [DECK] })),
    "suggested",
  );
});

test("an approved flag stays held, on its report_url if the mark is lost", () => {
  const pick = { ...REPORT, jev_pick: true, jev_verdict: "approved" };
  const approved = flag({ hunt_status: "approved", candidates: [pick] });
  assert.equal(heldPick(approved), pick);
  const bare = flag({
    hunt_status: "approved",
    candidates: [DECK],
    report_url: REPORT.url,
  });
  assert.deepEqual(heldPick(bare), { url: REPORT.url });
  assert.equal(groupOf(bare), "approve");
  // An awaiting pick is not an approved flag's pick.
  assert.equal(
    heldPick(
      flag({
        hunt_status: "approved",
        candidates: [{ ...pick, jev_verdict: "awaiting approval" }],
      }),
    ),
    null,
  );
});

test("a rejected document is off the shortlist the page shows", () => {
  const rejected = {
    ...REPORT,
    jev_pick: true,
    approval_rejected: true,
    jev_verdict: "rejected by owner: the older report",
  };
  assert.equal(isRetired(rejected), true);
  assert.equal(
    isRetired({ url: "x", jev_verdict: "superseded by dismissal" }),
    true,
  );
  assert.equal(
    isRetired({ url: "x", jev_verdict: "expired: no decision in 21 days" }),
    true,
  );
  assert.equal(
    isRetired({ url: "x", jev_verdict: "blocked: too small" }),
    false,
  );
  const f = flag({ candidates: [rejected, DECK] });
  assert.deepEqual(offered(f), [DECK]);
  // Rejected and nothing else: the flag has nothing to suggest.
  assert.equal(groupOf(flag({ candidates: [rejected] })), "unfound");
});

test("groupFlags puts every flag in exactly one list", () => {
  const flags = [
    flag({ id: 1, hunt_status: "not_expected" }),
    flag({ id: 2, candidates: [REPORT] }),
    flag({ id: 3, hunt_status: "exhausted" }),
    flag({
      id: 4,
      hunt_status: "awaiting_approval",
      candidates: [
        { ...REPORT, jev_pick: true, jev_verdict: "awaiting approval" },
      ],
    }),
  ];
  const groups = groupFlags(flags);
  assert.deepEqual(
    groups.none.map((f) => f.id),
    [1],
  );
  assert.deepEqual(
    groups.suggested.map((f) => f.id),
    [2],
  );
  assert.deepEqual(
    groups.unfound.map((f) => f.id),
    [3],
  );
  assert.deepEqual(
    groups.approve.map((f) => f.id),
    [4],
  );
});

test("a verdict splits into what happened and why", () => {
  assert.deepEqual(splitVerdict("blocked: dated 2025-08, too old"), {
    kind: "blocked",
    reason: "dated 2025-08, too old",
  });
  assert.deepEqual(splitVerdict("low confidence: confidence 0.55 < 0.70"), {
    kind: "low confidence",
    reason: "confidence 0.55 < 0.70",
  });
  assert.equal(splitVerdict("queued").kind, "queued before");
  assert.deepEqual(splitVerdict(undefined), { kind: "", reason: "" });
});

test("a file is named by the last part of its address", () => {
  assert.equal(
    fileName(
      "https://acme.com/wp-content/uploads/2026/10/Technical%20Report.pdf?v=3",
    ),
    "Technical Report.pdf",
  );
  assert.equal(fileName("not an address"), "not an address");
});

test("the hunt line states stored fields only", () => {
  assert.deepEqual(
    huntLine(
      flag({
        document_category: "results",
        expected_filing_by: "2027-01-15",
        project_name: "AurMac",
      }),
    ),
    ["Announces results", "Project: AurMac", "2 searches"],
  );
  assert.deepEqual(
    huntLine(flag({ hunt_status: "exhausted", hunt_attempts: 1 })),
    ["Says the report is filed", "1 search"],
  );
  // Never searched, nothing read in the headline: nothing to state.
  assert.deepEqual(
    huntLine(
      flag({ hunt_status: "pending", document_category: "", hunt_attempts: 0 }),
    ),
    [],
  );
});

// 2026-12-07, 06:00 Toronto time, for every "now" below.
const NOW = new Date(2026, 11, 7, 6, 0, 0);

test("a card says outright whether the flag needs a person", () => {
  // Results announced, the hunt still looking: nothing to do yet.
  const waiting = standing(
    flag({
      document_category: "results",
      expected_filing_by: "2027-02-15",
      next_hunt_at: "2026-12-09T09:00:00Z",
    }),
    NOW,
  );
  assert.equal(waiting.kind, "wait");
  assert.equal(waiting.lead, "Nothing to do yet.");
  assert.match(
    waiting.text,
    /^A report follows its results by up to 45 days\. The hunt looks again on .+ and keeps looking until .+\.$/,
  );

  // The release says the report is filed: still looking, and the reader may
  // have the report already.
  const filed = standing(
    flag({
      document_category: "filed",
      expected_filing_by: "2027-02-15",
      next_hunt_at: "2026-12-09T09:00:00Z",
    }),
    NOW,
  );
  assert.equal(filed.kind, "wait");
  assert.equal(filed.lead, "The hunt is still looking.");
  assert.match(
    filed.text,
    /Leave it, or queue the report yourself if you have it\.$/,
  );

  // The hunt gave up, or never searches: the flag waits on a person.
  for (const hunt_status of ["exhausted", "not_expected"]) {
    const s = standing(flag({ hunt_status, next_hunt_at: null }), NOW);
    assert.equal(s.kind, "act", hunt_status);
    assert.equal(s.lead, "Needs you.", hunt_status);
  }
  assert.match(
    standing(flag({ hunt_status: "exhausted" }), NOW).text,
    /^The hunt has stopped looking\./,
  );
});

test("a search date that has passed reads as the next run, and a closed window is not promised", () => {
  const overdue = standing(
    flag({
      document_category: "results",
      expected_filing_by: "2027-02-15",
      next_hunt_at: "2026-12-07T09:00:00Z", // 04:00 that morning: already past
    }),
    NOW,
  );
  assert.match(
    overdue.text,
    /looks again at its next run \(04:00 ET\) and keeps looking until /,
  );
  assert.match(
    standing(
      flag({ next_hunt_at: null, expected_filing_by: "2027-02-15" }),
      NOW,
    ).text,
    /^It searches again at its next run \(04:00 ET\) and keeps looking until /,
  );
  // The window closed yesterday: the next run marks it exhausted, so no
  // "keeps looking until", and results are no longer "nothing to do yet".
  const closed = standing(
    flag({
      document_category: "results",
      expected_filing_by: "2026-12-06",
      next_hunt_at: "2026-12-09T09:00:00Z",
    }),
    NOW,
  );
  assert.equal(closed.lead, "The hunt is still looking.");
  assert.doesNotMatch(closed.text, /keeps looking until/);
  // The window's last day still counts.
  assert.match(
    standing(
      flag({ document_category: "results", expected_filing_by: "2026-12-07" }),
      NOW,
    ).text,
    /keeps looking until/,
  );
  // Never searched.
  const fresh = standing(
    flag({ hunt_status: "pending", hunt_attempts: 0, next_hunt_at: null }),
    NOW,
  );
  assert.equal(fresh.kind, "wait");
  assert.match(
    fresh.text,
    /has not searched for this one; it does at its next run/,
  );
});

test("a held pick is the one flag that waits for an approval", () => {
  const pick = { ...REPORT, jev_pick: true, jev_verdict: "awaiting approval" };
  const held = standing(
    flag({ hunt_status: "awaiting_approval", candidates: [pick] }),
    NOW,
  );
  assert.deepEqual(
    [held.kind, held.lead, held.text],
    ["act", "Needs you.", "Approve Jev's pick, or say it is not the one."],
  );
  const approved = standing(
    flag({
      hunt_status: "approved",
      candidates: [{ ...pick, jev_verdict: "approved" }],
    }),
    NOW,
  );
  assert.deepEqual([approved.kind, approved.lead], ["wait", "Approved."]);
});

test("only a row the hunt dated before the release is greyed", () => {
  assert.equal(
    isOlderThanRelease({
      url: "x",
      vintage_blocked: true,
      newest_date: "2026-02-28",
    }),
    true,
  );
  // Undated behind a release that files nothing: blocked, but not known to
  // be older.
  assert.equal(
    isOlderThanRelease({ url: "x", vintage_blocked: true, newest_date: null }),
    false,
  );
  assert.equal(isOlderThanRelease({ url: "x", vintage_blocked: true }), false);
  assert.equal(
    isOlderThanRelease({
      url: "x",
      vintage_blocked: false,
      newest_date: "2026-12-03",
    }),
    false,
  );
  assert.equal(isOlderThanRelease({ url: "x" }), false);
});

test("a row the hunt doubts is greyed under the hunt's own reason", () => {
  assert.deepEqual(rowDoubt({ url: "x", doubt: "news" }), {
    key: "news",
    label: "a release, deck or financials",
  });
  assert.equal(
    rowDoubt({ url: "x", doubt: "small" }).label,
    "too small for a report",
  );
  assert.equal(
    rowDoubt({ url: "x", doubt: "unnamed" }).label,
    "not named as a report",
  );
  assert.equal(
    rowDoubt({ url: "x", doubt: "older" }).label,
    "older than the release",
  );
  // No doubt, or one this page does not know: a plain choice.
  assert.equal(rowDoubt({ url: "x" }), null);
  assert.equal(rowDoubt({ url: "x", doubt: "" }), null);
  assert.equal(rowDoubt({ url: "x", doubt: "something new" }), null);
});

test("Jev's pick is not greyed for its name, but is for its date or kind", () => {
  // 'FLV-REPORT-June-16-2023-FINAL.pdf' behind a link reading "here".
  assert.equal(rowDoubt({ url: "x", doubt: "unnamed", jev_pick: true }), null);
  assert.equal(
    rowDoubt({ url: "x", doubt: "older", jev_pick: true }).key,
    "older",
  );
  assert.equal(
    rowDoubt({ url: "x", doubt: "news", jev_pick: true }).key,
    "news",
  );
});

test("an answer from before the endpoint sent doubts still greys older rows", () => {
  assert.equal(
    rowDoubt({ url: "x", vintage_blocked: true, newest_date: "2026-02-28" })
      .key,
    "older",
  );
  assert.equal(
    rowDoubt({ url: "x", vintage_blocked: true, newest_date: null }),
    null,
  );
});

test("a row the GPU would refuse says so, and what to do in its place", () => {
  assert.equal(fetchLine({ url: "https://acme.com/report.pdf" }), null);
  assert.equal(fetchLine({ url: "x", unfetchable: false }), null);
  const drive = fetchLine({
    url: "https://drive.google.com/file/d/abc/view?usp=sharing",
    unfetchable: true,
    jev_pick: true,
  });
  assert.equal(drive.label, "the GPU cannot fetch this");
  assert.match(drive.text, /^Not a direct PDF link/);
  assert.match(
    drive.text,
    /download the PDF, and upload it with Submit a URL or PDF\.$/,
  );
});

test("the note of a shortlist pick names the file and its place", () => {
  assert.equal(
    shortlistNote(REPORT, 2, 5),
    "Taken from the hunt's shortlist: report.pdf (candidate 2 of 5)",
  );
  assert.equal(
    shortlistNote(
      { ...REPORT, jev_pick: true, jev_verdict: "blocked: held for size" },
      1,
      3,
    ),
    "Taken from the hunt's shortlist: report.pdf (candidate 1 of 3, Jev's pick (blocked: held for size))",
  );
});

const ADYTON = { id: 415, company_id: 9, company_name: "Adyton Resources" };

test("a message names the company first, then the flag", () => {
  assert.equal(flagWho(ADYTON), "Adyton Resources, flag #415");
});

test("the page says what the server did, not what the button meant", () => {
  const who = flagWho(ADYTON);
  assert.equal(
    submitNotice(who, {
      processing_job_id: 90,
      job_status: "pending",
      job_created: true,
    }),
    "Adyton Resources, flag #415: queued for the GPU as job #90. The card moved to Done.",
  );
  // The 2026-12-07 case: the PDF had been processed ten days before, so the
  // flag closed on that copy. Said in so many words, with where the card went.
  assert.equal(
    submitNotice(who, {
      processing_job_id: 9121,
      job_status: "completed",
      job_created: false,
    }),
    "Adyton Resources, flag #415: closed. This PDF was already processed (job #9121), so nothing new was queued. The card moved to Done.",
  );
  assert.equal(
    submitNotice(who, {
      processing_job_id: 90,
      job_status: "pending",
      job_created: false,
    }),
    "Adyton Resources, flag #415: closed on job #90 (pending), which holds this PDF. The card moved to Done.",
  );
  assert.match(
    approvalNotice(who, false, {
      processing_job_id: 91,
      job_status: "pending",
      job_created: true,
    }),
    /^Adyton Resources, flag #415: approved and queued for the GPU as job #91 \(pending\)\. The card moved to Done\.$/,
  );
  assert.match(
    approvalNotice(who, false, {
      processing_job_id: 91,
      job_status: "completed",
      job_created: false,
    }),
    /Nothing new was queued\. The card moved to Done\.$/,
  );
  assert.match(
    approvalNotice(who, false, { hunt_status: "approved" }),
    /04:00 ET hunt queues it/,
  );
  assert.match(
    approvalNotice(who, true, {}),
    /^Adyton Resources, flag #415: pick rejected\. The card stays in To do/,
  );
});

test("a company's other cards are named when one of them leaves", () => {
  const pending = [
    { id: 415, company_id: 9, hunt_status: "exhausted" },
    { id: 414, company_id: 9, hunt_status: "exhausted" },
    { id: 430, company_id: 262, hunt_status: "found" },
  ];
  // The Adyton case: flag 414 lists the same PDFs and slides into 415's place.
  assert.equal(
    siblingNote(ADYTON, pending),
    " Adyton Resources has one more card in To do (flag #414), for another release: it needs its own answer.",
  );
  assert.equal(
    siblingNote(ADYTON, [
      ...pending,
      { id: 413, company_id: 9, hunt_status: "found" },
    ]),
    " Adyton Resources has 2 more cards in To do (flags #414, #413), each for another release: each needs its own answer.",
  );
  // No other card, or only one on the "No report expected" tab: nothing said.
  assert.equal(siblingNote(ADYTON, [pending[0], pending[2]]), "");
  assert.equal(
    siblingNote(ADYTON, [
      pending[0],
      { id: 416, company_id: 9, hunt_status: "not_expected" },
    ]),
    "",
  );
});

test("a row says what Use this will do when a job already holds its PDF", () => {
  assert.equal(onFileLine({ url: "x" }), null);
  const done = onFileLine({
    url: "x",
    on_file: { job_id: 9121, status: "completed" },
  });
  assert.deepEqual(
    [done.label, done.tone, done.text],
    [
      "already on file",
      "done",
      "Processed as job #9121. Use this closes the flag on that copy; nothing new is queued.",
    ],
  );
  for (const status of ["pending", "processing"]) {
    const busy = onFileLine({ url: "x", on_file: { job_id: 7, status } });
    assert.equal(busy.label, "in the queue", status);
    assert.match(busy.text, /closes the flag on it; nothing new is queued\.$/);
  }
  // A dead job is the one case where a click does queue something.
  const failed = onFileLine({
    url: "x",
    on_file: { job_id: 8481, status: "failed" },
  });
  assert.deepEqual(
    [failed.label, failed.tone, failed.text],
    [
      "its job failed",
      "dead",
      "Job #8481 for this address failed. Use this queues it again.",
    ],
  );
  const cancelled = onFileLine({
    url: "x",
    on_file: { job_id: 5, status: "cancelled" },
  });
  assert.equal(cancelled.label, "its job was cancelled");
  assert.match(cancelled.text, /was cancelled\. Use this queues it again\.$/);
});

test("only a flag closed on a job that will never deliver is reopened", () => {
  const closed = (job) =>
    flag({ status: "reviewed_processed", processing_job: job });
  assert.equal(canReopen(closed({ id: 1, status: "failed" })), true);
  assert.equal(canReopen(closed({ id: 1, status: "cancelled" })), true);
  // The job row is gone: nothing will ever arrive.
  assert.equal(canReopen(closed(null)), true);
  // Still to run, running, or done: not a dead end.
  assert.equal(canReopen(closed({ id: 1, status: "pending" })), false);
  assert.equal(canReopen(closed({ id: 1, status: "processing" })), false);
  assert.equal(canReopen(closed({ id: 1, status: "completed" })), false);
  // A pending or dismissed flag has no job to have failed.
  assert.equal(
    canReopen(flag({ status: "pending", processing_job: null })),
    false,
  );
  assert.equal(
    canReopen(
      flag({ status: "reviewed_false_positive", processing_job: null }),
    ),
    false,
  );
});

test("the Queue tab says when the GPU provider has no machines, and since when", () => {
  const now = new Date(2026, 11, 7, 8, 2, 0);
  const line = capacityLine(
    {
      since: new Date(2026, 11, 7, 7, 51, 31).toISOString(),
      last_attempt: new Date(2026, 11, 7, 8, 1, 50).toISOString(),
      attempts: 11,
    },
    now,
  );
  // Today: the time alone, on the reader's clock.
  assert.match(
    line,
    /^DigitalOcean has refused every request for a GPU machine since 7[:.]51\D* \(11 tries, the last at 8[:.]01\D*\)\. The system asks about once a minute; after a new job is queued it waits 15 minutes first\. Jobs stay pending until a machine starts, and nothing is billed meanwhile\.$/,
  );
  assert.doesNotMatch(line, / at 7[:.]51/);
  // Begun on another day: the day is named.
  const older = capacityLine(
    {
      since: new Date(2026, 11, 5, 22, 15, 0).toISOString(),
      last_attempt: new Date(2026, 11, 7, 8, 1, 50).toISOString(),
      attempts: 1,
    },
    now,
  );
  assert.match(
    older,
    /since .*5.* at 10[:.]15\D* \(1 try, the last at 8[:.]01/,
  );
  // Nothing on record, or a record that cannot be read: no line.
  assert.equal(capacityLine(null, now), null);
  assert.equal(capacityLine(undefined, now), null);
  assert.equal(
    capacityLine({ since: "soon", last_attempt: "later", attempts: 2 }, now),
    null,
  );
});

test("the Queue badge counts jobs the GPU has not finished", () => {
  assert.equal(
    waitingJobs({ pending: 2, processing: 1, completed: 491, total: 494 }),
    3,
  );
  assert.equal(waitingJobs({ completed: 10, source: "technical" }), 0);
  assert.equal(waitingJobs({}), 0);
});
