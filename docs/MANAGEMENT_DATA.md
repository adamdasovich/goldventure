# Management Data (company profile: Management tab)

Who runs each company and who sits on its board, read from the company's own
website. Built 2026-09-30; reworked 2026-10-01 after four code reviews.

| Piece                     | Where                                                                |
| ------------------------- | -------------------------------------------------------------------- |
| Page discovery, rendering | `backend/mcp_servers/management_scraper.py`                          |
| Claude call, checks, save | `backend/core/management_extraction.py`                              |
| Tasks, schedule, news     | `backend/core/tasks_management.py` (`core.tasks_management.*`)       |
| People                    | `CompanyPerson` (`core/models/news.py`, table `company_people`)      |
| Per-company state         | `ManagementScrapeState` (`core/models/management.py`)                |
| API                       | `GET /api/companies/<id>/management/` (`core/views/company_tabs.py`) |
| Frontend                  | `frontend/components/company/ManagementPanel.tsx`                    |
| Command                   | `manage.py scrape_management`                                        |
| Tests                     | `backend/core/tests_management.py`                                   |

---

## 1. Why a new extractor

`CompanyPerson` was filled by the onboarding heuristic
(`company_scraper._scrape_team_page`) and never displayed: on 2026-09-30, 12 of
a random 25 rows were headlines, nav labels or broken names ("Yukon Metals
Announces", "Senior Vice"). The heuristic still runs (its names feed the
project guard in `claude_validator`), but **only rows the new extractor
verified are shown**: `CompanyPerson.displayed()` = `is_current AND
last_seen_at IS NOT NULL`.

## 2. Data flow

```
nightly 1:30 AM ET (scrape queue)                  onboarding (+60 s, scrape queue)
  refresh_management_task (one run at a time)        scrape_company_management_task
    plan_run: sweep_management_news (§2a)                     |
              + select_companies (news triggers first)        |
    one shared Chromium for the run                           |
              \                                               /
               refresh_company(company)          (per-company lock; enabled only)
                 1. gather_team_pages(website, override, last time's team_urls,
                                      exclude=the company's own release URLs)
                 2. a known page did not load, or (a discovery read) a team link the
                    site labels did not load or answered a bot challenge?
                    once -> 'partial', read again tomorrow
                 3. digest == content_hash, content_outcome settled, and no pending
                    name 12 h old?                  -> no Claude call
                 4. call_claude(pages)              Sonnet 5.5, JSON schema
                 5. clean_people(raw, pages)        checks against the page text
                 6. apply_people(..., pages_read, pending)
                                                    a change applies when two reads agree
                 7. finish(): ManagementScrapeState, merged with whatever brought the
                    company due meanwhile (the sweep, the admin's "Read on the next run")
```

### 2a. News trigger (`sweep_management_news`)

Before choosing companies, every nightly run sweeps the last 14 days of
`NewsRelease` for management changes, by `is_management_news(title,
release_type, release_type_source, jev_management_change)`. The same test
feeds the tab's "Recent management news" (180 days, 3 newest).

**Jev answers the question.** Every release Jev reads is asked, on the one
call that types it (`core/release_type_decisions.py`,
`MANAGEMENT_CHANGE_INSTRUCTIONS`, a `Noul` beside `release_type` and
`reports_result`; no extra call, no extra cost), whether the headline
announces a specific person joining, leaving or changing role on the
company's own team, board, advisory board or technical team, also when it is
one of several events in the headline. The rubric names what is not: the
routine re-election of directors or appointment of auditors at an AGM, a firm
engaged for services, a person engaged as an outside consultant, option
grants, an officer presenting or travelling, an officer's role elsewhere, a
director's-interest notice. The answer is stored as
`NewsRelease.jev_management_change` (0-1, migration 0104) and decides at
`JEV['MANAGEMENT_CHANGE_THRESHOLD']` (0.50) whenever it exists; a
`management` type Jev set at the confidence gate counts too, and a type a
person set (`manual`) always does. The nightly catch-up and
`jev_release_type_backfill` write the field like the others (`FIELDS`).
Rows stored before 2026-10-03 were asked on that day (every candidate of
the last year: `c:/tmp/decisions/jev_relabel_r16.py` plus the backfill on
the 43 duplicates), so the fallback now serves only a release Jev was down
for until the 05:30 catch-up re-asks it. The sweep and the tab select
`jev_management_change >= threshold` (or a `management` type, or a title
stem): exactly the rows the function can say yes to.

Why: fourteen review rounds each found title shapes the regex got wrong,
several introduced by the previous round's fix (firms beside officers, AGM
boilerplate, elections, engagements). Measured on the year to 2026-10-03,
Jev's `management` type alone was right on 425 of 433 titles it set, and 67
of the year's 468 real changes were reachable only through it (titles Jev
types by their lead event, "Upsizes Private Placement ... and Announces
Appointment of Chief Financial Officer", are the ones the question is for).
A regex over a headline cannot tell an auditor's appointment from an
officer's; it is not asked to any more.

**The fallback title test** (a release neither Jev nor a person has answered)
is the a1d391e matcher, an action NEAR a role in one clause (clauses split on
`; : |`, spaced dashes and ", says"), plus a few exclusions. It errs to a read
(~$0.03) rather than a miss:

- One role vocabulary (`_PERSON_ROLE_ALT`: the roles that are people, English
  and French, CEO, Chair, Board Member, trésorier, géologue en chef,
  administrateur ...; `_ROLE_ALT` adds the collectives board, management,
  team, conseil) feeds every rule. "Board Lot" is not the board;
  "Technical Advisor" is not a role; "direction" (French for management)
  counts only in "changements à la direction", being the English word too
  ("Strategic Direction Change").
- Strong actions (appoint-, resign-, steps down, retire / retirement /
  retraite (spelt out: `retir\w*` matched Fitzroy's Buen Retiro project),
  succession, departs / départ, leaves, passing of, nomm-, démission-, décès,
  "not re-elected" / "not stand for re-election"): the role within 8 words
  before or 10 after. A re-appointment keeps whoever held the seat.
- Weak actions (names, welcomes, hires, promotes, joins) only with the role
  within 9 words after, not across a comma, "with" or "at". Elections count
  only in the shapes that name someone new or a seat taken (`_ELECTION`:
  "Election of Two New Directors", "Elected to the Board", "Shareholders
  Elect Jane Doe as Chair", "Elected to US Gold Corp. Board"), never the bare
  "Election of Directors" every AGM release carries, nor "Elects to
  Accelerate Warrants". Strengthens / adds / expands / bolsters count with the
  role as their object (not "Expands Exploration Team"). Phrases count
  ("Board of Directors Changes", "COO Transition", "Changements au sein de la
  direction", "Transition of Aaron Schutt to CEO", "Announces New CEO").
- Struck first: a retired security ("Retirement of Convertible Debentures
  Held by Directors") and a trip ("CEO Leaves for Site Visit", "Departs to
  Attend PDAC"; only "for" or "to attend" plus a trip word, so "Leaves for
  Summit Royalties" and "Leaves to Attend to Family Matters" are departures).
  A director's-interest notice never counts, whoever typed it.
- A `management` type Jev set before the question existed is trusted as the
  rubric defines it (an advisor or key technical staff included: "Engages Jane
  Doe as Interim CFO", "Engages Klaus Heppe as Strategic Advisor" and "Engages
  Dino Ghoussias ... as Project Financing Advisor" all count); from
  2026-10-03 the question decides those.
- **Known limits of the fallback** (the fixture's `limit` group, pinned at
  today's answer so a change is seen): it counts the appointment of auditors,
  a scrutineer, transfer agent or market maker, "Re-Election of Directors",
  "Names of Director Nominees for the AGM", options granted "to Directors"
  and an officer's seat elsewhere ("Elected Chair of PDAC") whenever a role
  word is within reach (a read, not a miss); it misses a named person with no
  role word ("Announces the Resignation of Jane Doe"), a role outside its
  list ("Appoints General Counsel"), the bare "Election of Directors", and a
  role more than ten words after its verb. Jev's answer covers all of these
  for every release it reads.
- **The fixture file** `backend/core/test_data/management_news_cases.json`
  (2,581 cases, one per line, each with its group and why) is what the
  function is judged by. Groups: `change` / `not_change` (every title a
  review has named, judged by hand), `typed` (a stored type and source),
  `jev` (Jev's answer overriding the title), `limit` (above), `real`:
  last year's 2,357 distinct candidate titles from prod, each asked of Jev
  on 2026-10-03 (2,352 calls, $0.20; `c:/tmp/decisions/jev_relabel_r16.py`);
  the 2,343 on which the fallback decides as Jev's answer would stay `real`,
  and the 14 on which they differ are `fallback_differs`, pinned at the
  fallback's answer with `jev_said` (3 the fallback finds and Jev does not,
  11 the other way: AGM director elections Jev puts at 0.53-0.56, a
  principal geoscientist, a QP, an IR representative, a "SEDAR Interim
  MD & A" Jev wrongly puts at 0.83). `ManagementNewsMatcherTests` asserts every case,
  checks the group counts and that every case has a why, and that the SQL
  pre-filter covers every untyped change. A change to the fallback must keep
  the file green; a title a review finds goes in the file first, with the
  reason it is right.
- `CHANGE_STEMS_SQL` beside the matcher is a Postgres pre-filter superset
  (plain stems; PostgreSQL reads `\b` as a backspace); the sweep and the tab
  also select every row with a stored Jev answer.

Releases dated after tomorrow are ignored: a date parsed into the future
would hold a watch open for months and outrank every real later release.
A company whose newest match is newer than `trigger_release` gets
`next_crawl_at = now` and `watch_until = release date + 14 days`; it is read
first that night. While watched, **every** outcome (a team read, nobody read,
no page, a failure) schedules the next read no later than 2 days out. The watch
ends when a read shows someone joining or leaving against a team already on
record (a first read counts everyone as new and ends nothing), or at
`watch_until`.

### Discovery (`gather_team_pages`)

Up to 8 page loads and 4 team pages per company, in this order:

1. `team_url_override` (admin): kept whatever its role-word count, its team
   links followed; discovery runs only if it does not load.
2. Last time's `team_urls` (unless `Company.website` changed since they were
   found: `team_urls_website`), every one first, then their sibling team
   links. When all load as team pages, that is the read (a routine recheck
   costs those pages, not a site sweep). A page loads once per read: one that
   two URLs reach (a sibling that is also a known page, an old URL that now
   redirects to the homepage) answers both.
3. Homepage team links, then About / Corporate pages, then conventional paths
   (only when the site answered at all; on a dead host each is a 25 s timeout),
   then the homepage itself. **Every** team page found has its own team links
   followed, so Management leads to Board wherever it was first reached.

**One language per read.** On a bilingual site the team pages exist twice
(`/en/our-team` and `/fr/notre-equipe`). The language of the first team page
kept (a path's first segment: `en`, `fr`, `fr-ca` ...; `''` when it has
none) is the read's; a team page under another language code is a
translation, not more of the team (`RenderedPage.other_language`), so it does
not take a page slot, Claude's input or the page hash. A stored team URL in
the other language is skipped, neither read nor missing.

**Team links are labels, not words.** A link counts when its text or its last
path segment names a team page and is either made only of team words ("Board
of Directors", "Notre équipe", `/management-team/`) or at most three words
long ("XYZ Leadership"). A release slug or headline carries a company name, a
verb or a person (`/military-metals-announces-thomas-huser-appointed-as-executive-chairman/`,
the live case that put a release into `team_urls` on 2026-10-01), and so do
ESG and event pages ("Our People and Communities", "Meet Management at
PDAC"). Release sections are excluded as whole words, English and French
(`news…`, `press`, `presse`, `pressroom`, `communiqu…`, `nouvelles`,
`actualit…`, `blog…`), so `/fr/communiques-de-presse/nomination-au-conseil/`
is not a team link and `/wordpress/about/management/` still is.

**A release is never a team page**, however many titles it names (an
appointment release names as many as a small team page):

- the company's own `NewsRelease` / `CompanyNews` URLs are passed as
  `exclude` and never loaded (`release_keys`, compared without the scheme: a
  release stored as `http://` is the page served over `https://`). Not
  excluded, because they are not releases: a stored "release" whose path is a
  bare team or About-style label such as `/management/` or `/about-us/` (a
  page a nav link points at), the website itself (`/en/` on a website at
  `/en/`), and a WordPress page by id (`?page_id=12`). A URL whose query
  names an item by number (`?p=45`, `index.php?content_id=1141`, `&id=123`,
  Joomla's `id=1141:alias`, `NewsID=55`, `articleid=77`)
  is a release whatever its path says; a nav link's language or version
  switch (`?hsLang=en`, `?ver=2`) does not make one;
- a page whose own markup dates it as a post is not a team page
  (`looks_like_post`: WordPress body class `single-post` or
  `single-<news|press|release…>`, schema.org `NewsArticle` / `BlogPosting`;
  not `Article`, which some SEO plugins put on ordinary pages).

A stored team URL that turns out to be a release is dropped (`refused`), not
failed: no `partial` wait, and discovery runs only when no known team page is
left (Rackla, Niobay and Premier American each had a release stored beside
their real pages on 2026-10-02). Nobody is listed on it any more, so anyone an
earlier read took from it counts as gone (the two-read rule still applies),
also on a night that finds no team page at all.

A page loads only on HTTP 2xx/3xx that is neither a bot challenge nor a soft
404 (`financing_extraction.looks_like_challenge / looks_like_not_found`);
crawl4ai reports success for any HTML. Links and images resolve against the
URL actually served (after redirects) or the page's `<base href>`, and the
served URL passes the SSRF gate too. The homepage's served host is on-site: a
website that redirects to a new domain (`g2goldfields.com` to `gmin.gold`) is
read on that domain, conventional paths included. A page counts as a team page
at 4 role words, English or French. Team links include `équipe`, `direction`,
`conseil`; about links `à propos`, `entreprise`, `corporatif`.

### Rendering (`render_page`)

Plain lines with markers Claude can cite and the checks can verify: `##
Heading`, `[image <url> alt="..."]`, `[linkedin <url>]`. Removed: scripts,
navigation, the site header (`body > header`, `[role=banner]`, and the
headers themes wrap in a `<div>`: `.site-header`, `#masthead`, `#header`,
Elementor / Divi header templates, Wix `#SITE_HEADER`), footers, sidebars
(`aside`), form controls. A page is cut at 40,000 characters; the rest is
kept aside (`cut_text`) so that nobody listed past the cut counts as gone. **Forms and buttons are unwrapped, not
removed** (an ASP.NET WebForms page is one `<form>`; accordion team cards keep
the name inside a `<button>`). From a srcset the smallest image at least 160px
wide is taken (URLs may contain commas: Cloudinary, Wix). Filenames are
rejected as non-photos by whole word only (`logo`, `icon`, `arrow` ... but not
"barrow", "bannerman", "closeup").

### The page hash

`content_hash` covers each page's key and the **letters** of its text (digits,
punctuation and URL query strings dropped, and the words date and quote
widgets change: month and weekday names in English and French, AM/PM, time
zones, Up/Down/Unchanged, Open/Closed), salted with `EXTRACTION_VERSION` (the
model plus a date to change with the prompt or the checks, so a new extraction
reaches unchanged pages too; 2026-10-03.2 for the round-10 to round-14
checks, which costs each company one call on its next visit. Change it with
any change to what `clean_people` keeps: a name or bio kept or dropped before
is not judged again for an unchanged page). Half the team pages measured carry
a live share price in a header widget; with digits hashed, nothing was ever
"unchanged".

It is stored with **`content_outcome`**, what Claude answered for that text: a
team (`ok`), nobody (`no_people`), or a failure the same text would repeat
(`repeatable`: cut off, declined, unreadable). An equal digest then costs no
call: `ok` confirms the people on the pages read (`mark_seen`), `no_people`
stays as it is, `repeatable` stays failed. Because the outcome has its own
column, a night the site did not load (`unreachable`, `no_page`, `partial`)
does not erase it, and the next good read of the same text is free. A pending
change gets a call even on unchanged text when the last answer was a team
(that read is the confirmation), once it is 12 hours old. If that call is
defeated by the text (cut off, declined, unreadable) or the page now names
nobody, it is tried once more and then the change is dropped (see Saving). An
API failure (overloaded, a rate limit, a rotated key, a retired model id, a
stall) is not the text's: it backs off like any failure and the change waits.

### Extraction (`call_claude`)

`claude-sonnet-5-5`, `effort: low`, structured output, server-side refusal
fallback (`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`),
through `extra_body` because the installed SDK predates both. The SDK's own
retries are off (`max_retries=0`): they catch `Exception`, which swallowed
Celery's `SoftTimeLimitExceeded`; `call_claude` retries what the SDK's policy
retries (connection errors and timeouts, 408, 409, 429, every 5xx including
529 overloaded, unless the API answers `x-should-retry: false`), three
attempts in all, and re-raises the time limit. A failed call reports the
tokens it was billed for.

A full answer that does not come back whole is asked once more with every
biography left empty (`BRIEF_NOTE`): one cut off at `max_tokens` (16,000), or
a full-length attempt (`API_TIMEOUT_S`, 360 s; the answer's ~70 tokens a
second would take ~230 s) that timed out, which is a long answer still being
written (a short-window attempt that times out is a plain retry). Bios are most of the output:
OceanaGold used 8,249 output tokens for 14 people. The result's usage covers
both calls and has `brief: True` and `brief_reason` (`max_tokens` or
`timeout`). Then `apply_people(keep_bios=True)` keeps a verified person's bio
on record instead of emptying it. An onboarding row's bio was never checked
against the page, so it is still emptied.

- After a cut-off or a full-length timeout the state's `read_without_bios`
  is set, even when the brief retry then fails (its error has `cut_off`) and
  even when that failure is the nightly deadline (the flag is saved on its
  own, as a deferral saves nothing else). The next reads ask without bios at
  once, with no doomed full call (~$0.22, and a timed-out request is charged
  by Anthropic although it is in no usage here) first. A full-length
  timeout on a team under 20 people is a stall, not a long answer: the flag
  is set but the answer is not memoised, so the next visit's brief read
  happens and takes the flag off (the recheck below). A read under the flag
  that names fewer than `BRIEF_RECHECK_PEOPLE` (20) people clears it, is not
  memoised, and is revisited in `CONFIRM_RECHECK_DAYS` (2) with bios, once:
  that call is memoised whether it fits or is cut off (then the flag is set
  again). A confirming read keeps its memo. No path revisits in 2 days
  without that cap (the 2-day loop of ac030a5 is gone).
- Only a brief answer that is also cut off is `repeatable`.
- Every attempt of one read, full and brief, ends within `CALL_BUDGET_S`
  (720 s) of its start, which with the crawl keeps a read inside the 30-minute
  read and run locks. A read that spends that budget is a failure (`failed`,
  with its backoff). A read that runs into the nightly deadline is
  `out_of_time`: deferred, nothing recorded, still due.

### Checks (`clean_people`)

| Field       | Kept only when                                                                                                                                                                                                                                        |
| ----------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| name        | on the page (`names_text`: both sides folded the same way (`_fold`), digits out, so "Smith¹" is Smith; list items split at \| • ; and at a slash or middle dot with a space beside it, so "John Smith / Mary Jones" holds neither "John Jones" nor "Smith Mary", while "A/L" stays in a name) as whole words: as written or surname-first ("SMITH, John"); with or without a bracketed or quoted nickname and one-letter words (initials) on either side ("John (Jack) A. Smith" for "John Smith", "John A Smith" and "O'BRIEN, Patrick" for "Patrick O'Brien"); and with one word of two letters or more between first and last name that the model left out ("Mark Smith" for "Mark Timothy Smith"). A name in a script written without spaces (Han, kana, Hangul, Thai) is found inside a run ("王建国先生"), recomposed so Hangul matches whole syllables ("김철수" is not on a page that lists "김철숙"); one written in both ("Ming Li (李明)") by either part. 1-8 words: a single word only in such a script, and then no label: in Han and kana none of 董事, 经理, 总裁 ... anywhere in it ("董事长", "总经理", "副总裁"); in Hangul exactly 이사, 경영, 대표 ... or ending in 이사회, 대표이사, 위원회 ... ("이사랑", "이경영", "임원식" are people). A one-word Latin name is dropped: it is a heading, a placeholder or a firm ("Vacancy", "Treasurer", "KPMG") far more often than a mononym. Known limits: on a page of names one per line, a surname-first reading ("Smith Mary" for the neighbours "Peter Smith" and "Mary Jones") can still stitch two people, and the fold drops a Japanese dakuten and a Thai tone mark ("スミズ" reads as "スミス"). No digits, and none of the full-width marks ：；，、。 (nor @, a URL or brackets); not only title words ("Senior Vice"); not a UI phrase ("Read More"); none of `_NOT_NAME_WORDS` (headline words, never surnames such as Read, More, Senior) |
| biography   | its first 80 folded characters are on the page (`bio_fold`: digits kept, so a bio that changes a number, 35 years to 30, is dropped, the person kept; a footnote mark glued to a word, 'Smith¹' or '(1)', is not text). The rest is not checked. Capped at 1,500 chars, cut at the last real sentence end. Never after a title before a name ("Mr.", "Mt.") or a word that always goes on ("No.", "Jan."), nor after initials ("John A.", "U.S."). After "Ltd.", "Inc.", "MBA." or "P.Geo." a capital starts the next sentence; a lower-case word never does. The closing quote is kept, a French one after a space too ("mines. »") |
| photo       | one of the page's own images (exact URL, or the only one with that file name). Not a file named logo, icon, sprite, placeholder, a social network, banner, background, map, flag, arrow, menu or search ("team-banner.jpg", "canada-flag.png"; a surname Banner costs that person their photo, a banner taken for a headshot would cost more). "close" disqualifies only a name made of nothing else ("close-btn-white.png", not "close-up-portrait.jpg") |
| LinkedIn    | one of the page's own profile links (www., a country prefix, or m.linkedin.com)                                                                                                                                                                       |
| title       | always; all-caps re-cased one run of letters at a time, acronyms kept ('PRESIDENT/CEO' to 'President/CEO')                                                                                                                                            |
| credentials | honorifics removed ('Dr.'); 'Hon' with no period is a name, not an honorific                                                                                                                                                                          |

An all-caps name is re-cased the same way ('JOHN (JACK) O'NEIL' becomes "John
(Jack) O'Neil"; initials stay: 'J.R.'). A person listed twice is merged:
management wins the group, `is_director` is OR-ed, an officer's title (English
or French: chef des finances, directeur général, trésorière ...) wins over a
longer board or technical-page title (else the longer), the longer bio wins.

### Saving (`apply_people`)

- Matched to existing rows by folded name as the site last spelled it
  (`read_name_key`, folded again on read, so a key stored with a footnote digit
  before digits left the fold still matches); verified rows win a clash with a
  legacy row.
- A page served at another URL than its people were read from (a redirect,
  http to https, a moved path, two pages merged into one) re-points their
  `source_url` to the URL it is served at (`_repoint_sources`, before the
  read is saved; every URL a page answered to is among its keys, the second
  known URL served as an already-loaded page included). And whatever URL a
  row points at, a person is listed when their name is on an unchanged page
  read this time (`read_text` in `mark_seen`: a redirect that reverts
  retires nobody) or, on a read Claude answered, on text it was not sent
  (past a cut or a page over the size budget). Not on text Claude read and
  answered without them: a bio naming a predecessor is not a seat.
- A shown person missing from the answer is **gone only on evidence**: the
  page they were listed on (`source_url`, or the URL it redirected from) was
  read this time and their name is not past the point the page was cut, or no
  read has seen them for `STALE_DAYS` (75). The 75-day rule also runs on a
  night that loads the site but reads no team from it (no team page, or pages
  naming nobody), so a team page that disappears for good does not keep its
  last team on the tab. A page that failed to load, or a site that did not
  answer, is evidence of nothing.
- **A change applies when two reads agree.** Someone new and someone gone are
  recorded in `pending_change` (status `held`) and applied by the next read,
  2 days later and with a Claude call even when the text is unchanged, for
  whatever part of the change it shows again. The rest of a held read (titles,
  bios, photos of people already shown) applies at once. A model that skips a
  director once, a partial render, or a site that suddenly serves another
  company's team then costs one more look instead of a wrong tab; a real change
  shows a couple of days after the site has it, for one extra call (~$0.03). A
  first read (no team a read has put on the tab yet; people an admin added do
  not count) applies at once. Each pending name carries the time a read first
  saw it change (`pending_change`), and a read confirms it only at least 12
  hours later (`MIN_CONFIRM_GAP`): a read sooner (an overlapping run, a
  re-onboard, the command) is the same look. A read that looks at the team (a
  team read, or a night with no team page or a page naming nobody) and does
  not see a pending name change again drops it, whatever the reason (back on
  the page, its page not loaded, no team found): the safe direction, since
  nobody is shown or retired on one sighting. A new one starts its own clock.
  A read that looks at nothing (site unreachable, a `partial` night's wait, a
  failed or deferred call) leaves the pending change as it was. A night with
  no team read is `held` only for a change it saw itself (75-day-unseen people,
  or people read from a dropped release), so a pending name can never keep a
  company on a 2-day loop. A confirming call on text already answered (the
  page unchanged) never replaces that answer. One the text defeats (cut off,
  declined, unreadable: `deterministic`) or that names nobody is tried once
  more on the failure backoff, then the change is dropped and the cards are
  confirmed as they are (the same text would only fail again, a billed call
  per visit). An API failure (overloaded, rate limited, a rotated key, a
  retired model id, a stall) is not the text's: it backs off like any failure
  and the change waits.
- An unchanged read (`mark_seen`) confirms only the people whose page it read,
  never one whose leaving is pending. Someone whose page is no longer read
  ages, and is retired at `STALE_DAYS` (the last answer for that unchanged
  text lacked them too).
- **Pages over the size budget.** Team pages that loaded but do not fit in the
  ~120,000 characters Claude is sent (three cut pages with their markers fit;
  `TeamPages.overflow`) stay in `team_urls`, and their text decides who on
  them is still listed: such a person is never counted gone, and an unchanged
  read stamps them seen. Nobody new is read from them.
- **Admin edits stick.** Editing a person's name, title, bio, photo, group or
  visibility in admin sets `admin_locked`: reads then only confirm the row,
  never retire it, and a hidden one stays hidden. A rename keeps the site's
  spelling in `read_name_key`, so the next read still matches the row; the
  row also answers to the admin's spelling, so when the site later fixes the
  same name the person is not new.
  Editing an onboarding row the extractor never verified locks it but does not
  publish it; its **Show on the tab** box does, making it current too (and a
  re-onboard never rewrites a locked row). A person added in admin is shown at
  once. Either way the row is locked and dated like the company's other cards,
  so the tab's "confirmed" date stays a read's (and until a read has answered
  for the company, the tab shows no "confirmed" date). The form refuses a second row for a
  person who already has one (pointing at Show on the tab when that row is
  unverified), and an edit a read overtook while the form was open: it
  compares `updated_at` (which a retirement bumps) under a row lock held
  until the save commits. Clear `admin_locked` to hand a row back. A row an
  admin hid also leaves the insider conviction score's executives.
- Legacy rows not matched are retired by a read that names a team (they were
  never shown). A night that reads nobody (no team page, or pages naming
  nobody) leaves them: until a team is read they are the insider conviction
  score's fallback executives (Fury Gold Mines, Silver47, Hi-View and Green
  Bridge on 2026-10-02). People an admin adds do not end the fallback: only
  an unlocked verified row (a read's) does.
- A person added in admin goes after everyone already on the tab when the
  add form's `display_order` is left blank (its default); any number typed,
  0 included, is the admin's place for them. Reads reorder only the people
  they find, so 0 would otherwise put a hand-added VP ahead of the CEO for
  good.

## 3. Schema

### `company_people` (`CompanyPerson`), migration 0098

| Field                  | Meaning                                                                                                            |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------ |
| `last_seen_at`         | When the extractor last found this person. **NULL = never verified = never shown.**                                |
| `is_current`           | On the site by the last evidence. Cleared, not deleted, when they leave.                                           |
| `is_director`          | Sits on the board, executive directors included.                                                                   |
| `credentials`          | Designations kept out of the name.                                                                                 |
| `read_name_key` (0101) | The name as the site last spelled it, folded: what reads match the row by (0102 filled it for every verified row). |
| `admin_locked` (0101)  | Set by an admin edit: reads keep the row's name, title, bio and visibility.                                        |

### `management_scrape_states` (`ManagementScrapeState`), one per company

| Field                                    | Meaning                                                                                                  |
| ---------------------------------------- | -------------------------------------------------------------------------------------------------------- |
| `enabled` (0100)                         | **Admin's switch.** Off: never read by anything. No read writes it.                                      |
| `status`                                 | Last read's outcome: `pending`, `ok`, `held`, `partial`, `no_page`, `no_people`, `unreachable`, `failed` |
| `team_url_override`                      | Admin-set page read instead of discovering one                                                           |
| `team_urls`, `team_urls_website` (0101)  | Pages the last read used, tried first next time; the website they were found from                        |
| `content_hash`, `content_outcome` (0101) | Letters-only digest of the text last read to a settled answer, and that answer                           |
| `pending_change` (0101)                  | `{"add": {key: first seen}, "remove": {...}}`: names awaiting their confirming read (`held`)             |
| `next_crawl_at`                          | When the nightly run picks it up; NULL = due. "Read on the next run" sets a date a century back          |
| `trigger_release`, `watch_until` (0099)  | News trigger (§2a)                                                                                       |
| `last_result`, `consecutive_failures`    | What happened; failure backoff                                                                           |
| `model`, `input_tokens`, `output_tokens` | The last Claude call                                                                                     |
| `read_without_bios` (0103)               | The last full answer was cut off at max_tokens: reads ask without bios at once, until one names fewer than 20 people |

Writers: a read saves only `READ_FIELDS` (never `enabled`, the override,
notes or `trigger_release`). If the sweep set a new trigger while it ran, the
read keeps the sweep's `watch_until`; if anything moved `next_crawl_at`
earlier while it ran (the sweep, or the admin action "Read on the next run"),
that stands. The action sets `read_now_mark()`: the time of the press a
century back, so it sorts before every company merely overdue, and two
presses differ, so a press made while a read is in flight is seen (NULL was
not, when the read had itself loaded NULL). The sweep
writes its three columns with `.update()`, one company at a time. The admin
form edits only `enabled`, the override and notes (the company is read-only
once the state exists), and saves only changed fields. A per-company lock
(`mgmt-read-lock:<id>`, 30 min, longer than the longest read) stops two reads
of one company at once (nightly vs onboarding vs the command); a read loads
the state only once it holds the lock, so it starts from what the previous
read saved. Both it and the run lock are `CacheLock`s: on Redis,
django-redis's lock (redis-py `Lock`, whose extend and release compare the
holder's token atomically), so only a lock's holder can renew or release it.

## 4. Schedule and cost

`MANAGEMENT_PIPELINE` in settings (env `MANAGEMENT_PIPELINE_ENABLED`,
`MANAGEMENT_MAX_COMPANIES_PER_RUN`, default 40); the rest is `DEFAULT_CONFIG`
in `core/tasks_management.py`. A next visit falls due at **midnight Eastern**
of its day, counted from the run's start (`night_after`): "in 2 days" is the
run two nights later whatever minute the read took, however late the run
started, and across a DST change (a UTC "+48 h" set by an EST run was missed by
the EDT run two nights later).

| Outcome                                                        | Next visit                                                     |
| -------------------------------------------------------------- | -------------------------------------------------------------- |
| team read, or unchanged                                        | 30 days + 0-6 days jitter (2 days, once, after a small team was read without bios) |
| a change to confirm (`held`)                                   | 2 days                                                         |
| a known page did not load, or on discovery a labelled team link (`partial`) | 1 day, also when none did; then the next read takes what loads |
| nobody read, people shown, first time                          | 2 days; then 30 (free while unchanged)                         |
| no team page / nobody, nobody shown                            | 30 days                                                        |
| unreachable / API error / repeatable fail / a read that raised | 1, 3, 7, 14, 30 days (a raise: `failed`, or `partial` stays)   |
| any of the above while watched after news                      | no later than 2 days                                           |

Eligible companies: active, not deleted, **approved**, with a website (the
companies the profile shows). The nightly run starts no company within 7
minutes of its 5,280 s soft limit, and no page load or Claude call within 5:
crawl4ai catches `Exception`, so a limit that lands inside a page load is
swallowed. A Claude attempt is given only the time left before 20 s short of
the soft limit (up to 360 s), and none starts with under 60 s, so an
attempt that cannot finish in its window is not started. A read cut short
either way writes nothing (`deferred`) and stays due, except
`read_without_bios` after a cut-off, which is saved on its own. Before each company the run waits for
memory/load headroom (`core/resource_guard.py`); what it leaves stays due.
A read that raises, from any caller, is recorded inside `refresh_company`
like any failure, with its memo and pending change put back as stored.
One run at a time: the nightly task and `scrape_management --due/--all
--apply` share a lock (`mgmt-run-lock`, `RunLock`, a `CacheLock` held 30
min at a time). Only its holder renews or releases it; the run renews it
before each company, so a run of any length keeps it, and a run that finds it
gone stops. The command takes it before the news sweep writes anything.

One Chromium serves the whole run (`SharedCrawler`). It is replaced before a
company once it is 5 minutes old, because `core.tasks.cleanup_browser_processes_task`
kills every Chromium older than 10 minutes each quarter-hour and one company's
read browses for up to ~4. A browser that has died is replaced, and a read that
reached nothing because of it is done once more. The command uses one too when
it reads more than one company.

**Measured:** 12 companies on 2026-09-30, $0.013-0.058 a company ($0.032
mean). First pass 2026-10-01: 390 companies, 350 teams read (3,425 people), 31
no team page, 8 nobody on it, 1 unreachable, $11.35, 258 min (it paused ~1.5 h
for the 7 AM news crawl's load).

## 5. API and frontend

`GET /api/companies/<id>/management/` serves the companies the profile does
(active, not deleted, approved unless superuser):

```json
{
  "company": { "name": "Heliostar Metals", "website": "https://..." },
  "people": [
    {
      "id": 1,
      "name": "Charles Funk",
      "title": "CEO, President and Director",
      "credentials": "BSS, BSc(Hons)",
      "group": "management",
      "is_director": true,
      "biography": "...",
      "photo_url": "https://...",
      "linkedin_url": "",
      "is_locked": false
    }
  ],
  "last_checked": "2026-10-01T05:31:00Z",
  "last_checked_date": "2026-10-01",
  "change_pending": false,
  "checks_enabled": true,
  "news_watch": false,
  "last_read_outcome": "ok",
  "last_read_date": "2026-10-01",
  "source_urls": ["https://.../about-us/management/"],
  "recent_changes": [
    {
      "id": 18234,
      "title": "...",
      "release_date": "2026-09-14",
      "url": "https://..."
    }
  ],
  "is_locked": false,
  "locked_count": 0
}
```

- `last_checked` is the newest `last_seen_at` among the displayed people:
  when the cards were last **confirmed**. A failed or empty read confirms
  nothing, and it is null until a read has answered for the company at all
  (`last_extracted_at`; before that every card is an admin's).
  `last_checked_date` is its Eastern date, which the panel compares with
  release dates (also Eastern) for the "may not show this change yet" note.
- `last_read_outcome` / `last_read_date`: the state's `status` and the Eastern
  date of its `last_crawl_at`, null before any read. A tab with nobody on it
  says what the last read found ("did not find one" for `no_page`, "names
  nobody we could list" for `no_people`, "could not read" after a failure)
  instead of "not read yet", and still lists recent management news.
- `checks_enabled`: false once the company is switched off in admin; the
  panel then drops "Rechecked monthly". `news_watch`: the 2-day re-reads after
  management news are running (`watch_until` ahead); the "re-checked every two
  days for two weeks" wording shows only then.
- `change_pending`: a read saw someone possibly join or leave, and the
  recheck that would confirm it is days away (status `held`, company switched
  on). Not after any other outcome: a failed or empty recheck can put the next
  look weeks out. A held read stamps the people it matched, so `last_checked`
  alone would hide the note just as the change reaches the site; the panel
  says "a possible change … checked again within a few days" whenever this is
  true, with or without recent news. `last_checked` counts every card: reads
  stamp locked rows too, and a row an admin adds or shows is dated like the
  others, so no card's date is an admin's save.
- **Gate:** Prospector, free for every signed-in user while `BETA_FREE_ACCESS`
  is on; anonymous visitors still get the teaser. Below it everyone keeps
  name, title and group; past the first three, credentials, bio, photo and
  LinkedIn are null.
- `recent_changes`: up to three matches from 180 days (none dated after
  tomorrow), the French twin of an English release within a day dropped;
  cached an hour per newest release.

The company detail payload carries `has_management` (and
`has_financial_filings`); false hides the tab. The panel shows Management,
Board of Directors (every director, whatever their group; the board chair
first: `frontend/lib/boardChair.ts`, whose rules are in its header and whose
4,620 distinct generated titles and 96 hand-written ones are in
`frontend/tests/unit/boardChair.test.mjs`, run by `npm run test:unit`, which
transpiles the module with the typescript package (no Node flag, any Node 18
or newer; nothing on the server runs it); a chair of an advisory board or of a
committee however the title links them, and a deputy, honorary or emeritus
chair, are not the board's; directors with a card elsewhere are compact), Technical team and Advisors. The
tab bar is one Tab stop. Left/Right/Home/End move between tabs (not with
Alt, Cmd, Ctrl or Shift, so the browser's back and forward still work), and
Enter or Space opens one. Both panels fetch through
`frontend/hooks/useCompanyTab.ts`: refetched only when the user signs in or
out (not on AuthContext's 50-minute token refresh), keeping their content on
screen while it does. A refetch that fails shows the error, keeps the old
content only when it is no more than the user may now see (the teaser after
signing in), and drops what was fetched signed in once the user has signed
out. Another company starts empty, and a superseded request's error is
ignored.

## 6. Operations

```bash
cd /var/www/goldventure/backend && source venv/bin/activate

python manage.py scrape_management --status                  # where every company stands
python manage.py scrape_management --company 42              # free: pages + cost estimate
python manage.py scrape_management --company 42 --preview    # billed: what Claude reads; writes nothing
python manage.py scrape_management --company 42 --apply      # write it
python manage.py scrape_management --due                     # tonight's plan (free); --apply runs it
python manage.py scrape_management --all --apply             # a whole pass (~$13)
```

| Symptom                                  | Do                                                                                                                                                                                                                      |
| ---------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Company has no Management tab            | `--status`, then `--company X`. `no_page`: set `team_url_override` in admin                                                                                                                                             |
| Wrong page read (news, a project page)   | Set `team_url_override`, then the admin action "Read on the next run"                                                                                                                                                   |
| Someone missing / departed still shown   | `held`: the change applies on a read 12 h+ after the first; `--company X --apply --force` then (sooner confirms nothing). Or in admin: untick `is_current`, or add the person (an unverified row: tick Show on the tab) |
| One person wrong (a consultant, a typo)  | Edit the row or untick `is_current` in Company People; the row is then `admin_locked`                                                                                                                                   |
| Every company `failed: Claude API error` | Check `ANTHROPIC_API_KEY` in `.env` (rotated keys) and the model id                                                                                                                                                     |
| Stop the nightly run                     | `MANAGEMENT_PIPELINE_ENABLED=false` in `.env`, restart celery                                                                                                                                                           |
| Stop one company                         | Admin, Management scrape states: untick `enabled`                                                                                                                                                                       |

Local runs on Windows: crawl4ai's logger crashes on the cp1252 console; set
`PYTHONIOENCODING=utf-8 PYTHONUTF8=1`.

### Egress proxy

A few sites refuse the droplet's datacenter IP outright, and no parser can
help: SiteGround-hosted sites (Golden Cariboo, Gold X2, Lafleur, Liberty
Gold) answer every request with a 170-byte `sg-captcha: challenge` 202 stub
keyed to the IP, and Solitario Resources' host (pair Networks) never opens
TCP 443 to the server. The owner approved paying for a residential / ISP
proxy on 2026-10-10; the hook for it is `mcp_servers/egress_proxy.py`:

- `SCRAPER_EGRESS_PROXY_URL` in `.env` (`http://user:pass@host:port`,
  empty until one is bought; read by `config/settings.py`), and
- `Company.use_egress_proxy`, ticked in the Django admin (Companies, also a
  list filter) for those companies only.

`proxy_url_for(company)` answers the URL only when both are set; every
other company keeps the direct route and nothing else changes for them.
Proxied: the management read (every page load of `gather_team_pages` and
the plain-request fallback `_fetch_plain`) and the company news crawl
(`crawl_news_releases`: the browser and the aiohttp API requests). Each
proxied fetch logs one INFO line `[EGRESS] <company>: <what> through the
egress proxy <host:port>`; the credentials are never logged. On the nightly
run's shared browser the proxy goes on the read's `CrawlerRunConfig`, not
the browser: crawl4ai keeps one Playwright context per distinct
`proxy_config`, so a proxied company browses in a context of its own and
the next company is back on the direct one. The outcome shows where it
always did (`status`, `content_outcome`, `last_result`); nothing new is
recorded. Restart celery after setting the URL.

## 7. Limits

- Bios that live only on a per-person page ("Read bio" to `/team/jane-doe`)
  are not followed; those people show with name and title.
- A team rendered in an iframe or a PDF yields `no_page`.
- People past a page's 40,000-character cut, or on a team page over the size
  budget, are never added by a read; their text only keeps people already
  shown from counting as gone.
- `group` is the model's reading of the page.
- Headshots are hotlinked from the company's server at the size the site
  serves (the smallest srcset entry at least 160px wide when there is one).
