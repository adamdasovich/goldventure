# Management Data (company profile: Management tab)

Who runs each company and who sits on its board, read from the company's own
website. Built 2026-09-30; reworked 2026-10-01 after three code reviews.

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
nightly 1:30 AM ET (scrape queue)                  onboarding (+60 s, interactive)
  refresh_management_task                            scrape_company_management_task
    plan_run: sweep_management_news (§2a)                     |
              + select_companies (news triggers first)        |
    one shared Chromium for the run                           |
              \                                               /
               refresh_company(company)          (per-company lock; enabled only)
                 1. gather_team_pages(website, override, last time's team_urls)
                 2. digest == content_hash and last outcome settled? -> no Claude call
                 3. call_claude(pages)              Sonnet 5.5, JSON schema
                 4. clean_people(raw, pages)        checks against the page text
                 5. apply_people(..., pages_read)   retire only on evidence
                 6. finish(): ManagementScrapeState, merged with a sweep that ran meanwhile
```

### 2a. News trigger (`sweep_management_news`)

Before choosing companies, every nightly run sweeps the last 14 days of
`NewsRelease` for management changes, by `is_management_news(title,
release_type, release_type_source)`:

- `release_type == 'management'` counts **only when Jev or a person set it**
  (`release_type_source` in `jev` / `manual`). The keyword fallback types
  "Appoints Market Maker", "Appoints Auditor" and every ASX director's-interest
  notice as `management`; those face the title test.
- The title test: an action NEAR a role, in one clause (clauses split on `; :
|`, spaced dashes and ", says"). One role vocabulary (`_ROLE_ALT`, English
  and French: CEO, COO, Chief Executive Officer, VP, Chair, Board,
  Président, chef de la direction, administrateur ...) feeds every rule. Strong
  actions (appoints, resigns, steps down, retires, succession, nomme,
  démission) take the role within 8 words before or 10 after; weak ones
  (names, elects, welcomes, hires, promotes) only after, within 9, not across a
  comma; joins / strengthens / adds / expands only within 3. Phrases count
  ("Board of Directors Changes", "COO Transition", "Change of Vice
  President"). An AGM's "Election of Directors" counts only when the title
  says something is new; a retired security ("Retirement of Convertible
  Debentures Held by Directors") is struck first; a director's-interest notice
  never counts, whoever typed it.
- `CHANGE_STEMS_SQL` beside the matcher is a Postgres pre-filter superset
  (plain stems; PostgreSQL reads `\b` as a backspace); a test checks it covers
  every fixture.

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
2. Last time's `team_urls`, with their sibling team links. When all load, that
   is the read (a routine recheck costs those pages, not a site sweep).
3. Homepage team links, then About / Corporate pages, then conventional paths
   (only when the site answered at all; on a dead host each is a 25 s timeout),
   then the homepage itself. **Every** team page found has its own team links
   followed, so Management leads to Board wherever it was first reached.

A page loads only on HTTP 2xx/3xx that is neither a bot challenge nor a soft
404 (`financing_extraction.looks_like_challenge / looks_like_not_found`);
crawl4ai reports success for any HTML. Links and images resolve against the
URL actually served (after redirects) or the page's `<base href>`, and the
served URL passes the SSRF gate too. A page counts as a team page at 4 role
words, English or French. Team links include `équipe`, `direction`,
`conseil`; about links `à propos`, `entreprise`, `corporatif`.

### Rendering (`render_page`)

Plain lines with markers Claude can cite and the checks can verify: `##
Heading`, `[image <url> alt="..."]`, `[linkedin <url>]`. Removed: scripts,
navigation, the site header (`body > header`, `[role=banner]`), footers,
sidebars (`aside`), form controls. **Forms and buttons are unwrapped, not
removed** (an ASP.NET WebForms page is one `<form>`; accordion team cards keep
the name inside a `<button>`). From a srcset the smallest image at least 160px
wide is taken (URLs may contain commas: Cloudinary, Wix). Filenames are
rejected as non-photos by whole word only (`logo`, `icon`, `arrow` ... but not
"barrow", "bannerman", "closeup").

### The page hash

`content_hash` covers each page's key and the **letters** of its text (digits,
punctuation and URL query strings dropped). Half the team pages measured carry
a live share price in a header widget; with digits hashed, nothing was ever
"unchanged". It is stored on every read that reached a settled answer: a team,
nobody (`no_people`), or a repeatable failure (cut off, declined, unreadable).
An equal digest then costs no call: `ok` marks the team seen, `no_people`
stays as it is, a repeatable failure stays failed. A `held` read is always
re-read (that read is the confirmation).

### Extraction (`call_claude`)

`claude-sonnet-5-5`, `effort: low`, structured output, server-side refusal
fallback (`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`),
through `extra_body` because the installed SDK predates both. The SDK's own
retries are off (`max_retries=0`): they catch `Exception`, which swallowed
Celery's `SoftTimeLimitExceeded`; `call_claude` retries rate limits, 5xx and
connection errors itself and re-raises the time limit. A failed call reports
the tokens it was billed for.

### Checks (`clean_people`)

| Field       | Kept only when                                                                                                                                                                                                                                        |
| ----------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| name        | on the page as written or surname-first ("SMITH, John"); 2-8 words; no digits; not only title words ("Senior Vice"); not a UI phrase ("Read More"); none of `_NOT_NAME_WORDS` (headline words, never surnames such as Read, More, Senior); any script |
| biography   | its first 80 folded characters are on the page (else dropped, person kept); capped at 1,500 chars                                                                                                                                                     |
| photo       | one of the page's own images (exact URL, or the only one with that file name)                                                                                                                                                                         |
| LinkedIn    | one of the page's own profile links                                                                                                                                                                                                                   |
| title       | always; all-caps re-cased with acronyms kept                                                                                                                                                                                                          |
| credentials | honorifics removed ('Dr.'); 'Hon' with no period is a name, not an honorific                                                                                                                                                                          |

A person listed twice is merged: management wins the group, `is_director` is
OR-ed, an officer's title wins over a longer board or technical-page title
(else the longer), the longer bio wins.

### Saving (`apply_people`)

- Matched to existing rows by folded name; verified rows win a clash with a
  legacy row of the same name.
- A verified person not found is retired (`is_current=False`, never deleted)
  **only on evidence**: the page they were listed on (`source_url`) was read
  this time, or no read has seen them for `STALE_DAYS` (75). A page that
  failed to load retires nobody.
- **Held drop:** when a read page lost more than half of the (at least 4)
  people listed on it, nobody is retired from it and the status is `held`
  (re-read in 3 days). The next read that still shows the drop confirms it.
- Legacy rows not matched are always retired (they were never shown).

## 3. Schema

### `company_people` (`CompanyPerson`), migration 0098

| Field          | Meaning                                                                             |
| -------------- | ----------------------------------------------------------------------------------- |
| `last_seen_at` | When the extractor last found this person. **NULL = never verified = never shown.** |
| `is_current`   | On the site by the last evidence. Cleared, not deleted, when they leave.            |
| `is_director`  | Sits on the board, executive directors included.                                    |
| `credentials`  | Designations kept out of the name.                                                  |

### `management_scrape_states` (`ManagementScrapeState`), one per company

| Field                                    | Meaning                                                                                       |
| ---------------------------------------- | --------------------------------------------------------------------------------------------- |
| `enabled` (0100)                         | **Admin's switch.** Off: never read by anything. No read writes it.                           |
| `status`                                 | Last read's outcome: `pending`, `ok`, `held`, `no_page`, `no_people`, `unreachable`, `failed` |
| `team_url_override`                      | Admin-set page read instead of discovering one                                                |
| `team_urls`                              | Pages the last read used; tried first next time                                               |
| `content_hash`                           | Letters-only digest of the text last read to a settled answer                                 |
| `next_crawl_at`                          | When the nightly run picks it up; NULL = due                                                  |
| `trigger_release`, `watch_until` (0099)  | News trigger (§2a)                                                                            |
| `last_result`, `consecutive_failures`    | What happened; failure backoff                                                                |
| `model`, `input_tokens`, `output_tokens` | The last Claude call                                                                          |

Writers: a read saves only `READ_FIELDS` (never `enabled`, the override,
notes or `trigger_release`) and, if the sweep set a new trigger while it ran,
keeps the sweep's `watch_until` and the earlier `next_crawl_at`. The sweep
writes its three columns with `.update()`, one company at a time. The admin
form edits only `enabled`, the override and notes, and saves only changed
fields. A per-company cache lock (`mgmt-read-lock:<id>`, 20 min) stops two
reads of one company at once (nightly vs onboarding vs the command).

## 4. Schedule and cost

`MANAGEMENT_PIPELINE` in settings (env `MANAGEMENT_PIPELINE_ENABLED`,
`MANAGEMENT_MAX_COMPANIES_PER_RUN`, default 40); the rest is `DEFAULT_CONFIG`
in `core/tasks_management.py`. Next visits count from the **run's start**,
minus 10 minutes, so "in 2 days" is the run two nights later (counting from
each company's own read time slipped every interval by a night).

| Outcome                                   | Next visit                             |
| ----------------------------------------- | -------------------------------------- |
| team read, or unchanged                   | 30 days + 0-6 days jitter              |
| held drop                                 | 3 days                                 |
| nobody read, people shown, first time     | 3 days; then 30 (free while unchanged) |
| no team page / nobody, nobody shown       | 30 days                                |
| unreachable / API error / repeatable fail | 1, 3, 7, 14, 30 days                   |
| any of the above while watched after news | no later than 2 days                   |

Eligible companies: active, not deleted, **approved**, with a website (the
companies the profile shows). The nightly run stops 7 minutes before its
5,280 s soft limit, and before each company waits for memory/load headroom
(`core/resource_guard.py`); what it leaves stays due.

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
  nothing. `last_checked_date` is its Eastern date, which the panel compares
  with release dates (also Eastern) for the "may not show this change yet" note.
- **Gate:** Prospector, free for every signed-in user while `BETA_FREE_ACCESS`
  is on. Below it everyone keeps name, title and group; past the first three,
  credentials, bio, photo and LinkedIn are null.
- `recent_changes`: up to three matches from 180 days, the French twin of an
  English release within a day dropped; cached an hour per newest release.

The company detail payload carries `has_management` (and
`has_financial_filings`); false hides the tab. The panel shows Management,
Board of Directors (every director, whatever their group; the board chair
first, committee chairs not counted as chair; directors with a card elsewhere
compact), Technical team and Advisors. It refetches only when the user signs
in or out (not on AuthContext's 50-minute token refresh) and keeps its content
on screen while it does.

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

| Symptom                                  | Do                                                                                   |
| ---------------------------------------- | ------------------------------------------------------------------------------------ |
| Company has no Management tab            | `--status`, then `--company X`. `no_page`: set `team_url_override` in admin          |
| Wrong page read (news, a project page)   | Set `team_url_override`, then the admin action "Read on the next run"                |
| Someone missing / departed still shown   | `--company X --apply --force`; a `held` status means a big drop awaits one more read |
| Every company `failed: Claude API error` | Check `ANTHROPIC_API_KEY` in `.env` (rotated keys) and the model id                  |
| Stop the nightly run                     | `MANAGEMENT_PIPELINE_ENABLED=false` in `.env`, restart celery                        |
| Stop one company                         | Admin, Management scrape states: untick `enabled`                                    |

Local runs on Windows: crawl4ai's logger crashes on the cp1252 console; set
`PYTHONIOENCODING=utf-8 PYTHONUTF8=1`.

## 7. Limits

- Bios that live only on a per-person page ("Read bio" to `/team/jane-doe`)
  are not followed; those people show with name and title.
- A team rendered in an iframe or a PDF yields `no_page`.
- `group` is the model's reading of the page.
- Headshots are hotlinked from the company's server at the size the site
  serves (the smallest srcset entry at least 160px wide when there is one).
