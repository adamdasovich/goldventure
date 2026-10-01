# Management Data (company profile: Management tab)

Who runs each company and who sits on its board, read from the company's own
website. Built 2026-09-30.

| Piece                     | Where                                                                |
| ------------------------- | -------------------------------------------------------------------- |
| Page discovery, rendering | `backend/mcp_servers/management_scraper.py`                          |
| Claude call, checks, save | `backend/core/management_extraction.py`                              |
| Tasks, schedule           | `backend/core/tasks_management.py` (`core.tasks_management.*`)       |
| People                    | `CompanyPerson` (`core/models/news.py`, table `company_people`)      |
| Per-company state         | `ManagementScrapeState` (`core/models/management.py`)                |
| API                       | `GET /api/companies/<id>/management/` (`core/views/company_tabs.py`) |
| Frontend                  | `frontend/components/company/ManagementPanel.tsx`                    |
| Command                   | `manage.py scrape_management`                                        |

---

## 1. Why a new extractor

`CompanyPerson` has existed since onboarding was built, filled by
`company_scraper._scrape_team_page` (CSS selectors, then h3/h4 pairs, then text
patterns). It was never displayed, and for good reason: on 2026-09-30 it held
1,536 rows for 296 companies, and 12 of a random 25 were headlines, nav labels
or broken names ("Yukon Metals Announces", "Senior Vice", "High Potential
Assets", "Read Bio\n\n…Manish Grigo"). `role_type` carried eight values, four
of them not in `ROLE_TYPES`.

The heuristic is left running. Its names still feed the project guard in
`claude_validator` (a person is not a project), but **none of its rows is ever
shown**: the tab reads only rows the new extractor verified.

## 2. Data flow

```
nightly 1:30 AM ET (scrape queue)        onboarding (+60 s, interactive queue)
  refresh_management_task                  scrape_company_management_task
    0. sweep_management_news()  (§2a)                 |
              \                                   /
               refresh_company(company)
                 1. gather_team_pages(website, override)   crawl4ai
                 2. content_hash(pages) == last?  -> mark seen, no Claude call
                 3. call_claude(pages)            Sonnet 5.5, JSON schema
                 4. clean_people(raw, pages)      checks against the page text
                 5. apply_people(company, people) CompanyPerson rows
                 6. ManagementScrapeState         status, hash, next visit
```

### 2a. News trigger (`sweep_management_news`, added 2026-10-01)

The monthly recheck alone could leave a new CEO off the tab for a month. So
before choosing companies, every nightly run sweeps the last 14 days of
`NewsRelease` rows for management changes:

- `release_type == 'management'` (the news classifier's "Management Change";
  100 releases across 79 companies in the 90 days to 2026-10-01), or
- a title with an action NEAR a role (`CEO`, `CFO`, `President`, `Chair`,
  `Director`, `Board`, `VP` ...) in one clause; clauses split on `;` `:` `|`,
  spaced dashes and ", says". Strong actions (`appoints`, `resigns`, `steps
down`, `retires`, `succession`, French `nomme`/`démission`) take the role
  within 8 words before or 10 after; weak ones (`names`, `elects`,
  `welcomes`, `hires`, `promotes`) only after, within 9, and not across a
  comma; `joins`/`strengthens`/`adds`/`expands` only within 3 ("Strengthens
  Board"). Phrases count too ("Board Changes", "Leadership Transition",
  "Change of CEO"). An AGM's "Election of Directors" counts only when the
  title says something is new; ASX "Change of Director's Interest Notice"
  (share dealings) never does. Over those 90 days this added 4 real changes
  the classifier had filed as corporate or drill results ("AGM Results;
  Appoints New CFO and Director") and no false ones; on its own it matches 85
  of the classifier's 100. A code review's false positives ("Board Approves
  Name Change", "Strengthens Balance Sheet; CEO Comments", "Joins Russell
  Microcap Index, says President") are fixtures in `core/tests_management.py`.

`is_management_news()` is the one test, shared with the tab's news line. A
company whose newest matching release is newer than `trigger_release` gets
`next_crawl_at = now` (read first that night: watched companies sort ahead of
the monthly queue) and `watch_until = release date + 14 days`. While watched,
every read schedules the next one 2 days out instead of 30, because a site's
team page usually changes days after the announcement. The watch ends when a
read shows someone joining or leaving against a team already on record (a
company's first verified read counts everyone as new, so it ends nothing), or
at `watch_until`. The sweep writes only its own three columns and a read only
the columns it owns, so neither overwrites the other or an admin's
`team_url_override`. Unchanged reads
cost a page load and no Claude call, so a watch costs one call (~$0.03) for
the read that finds the change.

A sweep instead of a `post_save` signal: the classifier often sets
`release_type` later, through bulk `update()`s that send no signal.

### Discovery (`gather_team_pages`)

Up to 8 page loads and 4 team pages per company:

1. `team_url_override` from the state row, if an admin set one. It replaces
   discovery: the page is kept whatever its role-word count (a small team),
   the team pages it links to are followed, and steps 2-6 run only if it does
   not load.
2. Homepage links whose text or path names a team page (`management`,
   `leadership`, `board`, `directors`, `team`, `executives`, `officers`,
   `people`), minus the false friends (`management's discussion`, MD&A,
   information circular, risk/water/waste management, mandates, charters,
   meetings, careers, news) and links to files (`.pdf` and the like).
3. A team page's own team links (Management links to Board in a sub-menu).
4. If nothing yet: up to three About / Corporate / Governance pages and the
   team links on them.
5. If nothing yet: conventional paths (`/management`, `/about-us/team`,
   `/corporate/board-of-directors`, ... in `_CONVENTIONAL_PATHS`).
6. Last: the homepage itself (one-page sites).

A page is a team page when its text holds at least 4 role words (CEO, CFO,
President, Director, Chair, Chief, VP, Secretary, Geologist, Officer, ...).
Identical page text under two URLs (tabbed widgets) is read once. Every URL
taken from a page passes `is_safe_candidate_url` (SSRF gate) first.

### Rendering (`render_page`)

Plain lines, with markers Claude can cite and the checks can verify:

- `## Heading` for headings;
- `[image <url> alt="..."]` where each image sat, lazy-load attributes and
  CSS `background-image` headshots included; logos, icons, SVGs and images
  under 60px dropped;
- `[linkedin <url>]` after each LinkedIn profile link.

Navigation, footers, scripts, forms and buttons are removed. 40k characters
per page, 120k per company at most.

### Extraction (`call_claude`)

`claude-sonnet-5-5` (`MANAGEMENT_EXTRACTION_MODEL`), `effort: low`, structured
output (`output_config.format`, JSON schema), and the server-side refusal
fallback (`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`). The
installed SDK predates both parameters, so they go through `extra_body`.

Per person: `full_name`, `credentials` (P.Geo., CPA ...), `title` as the site
writes it, `group` (`management` / `board` / `advisor` / `technical`),
`is_director`, `biography` (copied word for word, ~120 words), `photo_url`,
`linkedin_url`, `page`.

### Checks (`clean_people`): nothing is kept that the page does not support

| Field       | Kept only when                                                                                    |
| ----------- | ------------------------------------------------------------------------------------------------- |
| name        | it appears in the rendered text, has 2-6 words, no digits, and none of `_NOT_NAME_WORDS`          |
| biography   | its first 80 folded characters are on the page (else dropped, person kept); capped at 1,500 chars |
| photo       | it is one of the page's own images (exact URL, or the only one with that file name)               |
| LinkedIn    | it is one of the page's own profile links                                                         |
| title       | always; an all-caps title is re-cased with acronyms kept ("CEO & DIRECTOR" -> "CEO & Director")   |
| credentials | honorifics the model filed there ("Dr.") are removed                                              |

A person listed on two pages (management and board) is merged into one:
`management` wins the group, `is_director` is OR-ed, the longer title and bio
win.

### Saving (`apply_people`)

- Matched to existing rows by folded name; verified rows win a clash with a
  legacy row of the same name.
- Every person found: `is_current=True`, `last_seen_at=now`, `display_order`
  = order on the site, `role_type` from the group.
- Everyone not found: `is_current=False`. **Never deleted** —
  `core/insider_conviction.py` reads `CompanyPerson` titles for CEO / CFO.
- **Suspicious drop:** if at least 4 people were shown and the new read finds
  fewer than half as many, no verified person is retired, the hash is stored
  as "held" (`'h'` + 63 hex characters, never equal to a real digest), and the
  company is re-read in 3 days. A redesign that hides half the team from
  discovery looks exactly like mass departures. Held once only: if the
  re-read finds the same page text, the smaller team stands and the others
  are retired, so a team that really halved is not held, and re-read with
  Claude, forever.
- **Disabled companies are never read**, by the nightly run, onboarding or
  the command; a read cannot switch one back on.

## 3. Schema

### `company_people` (`CompanyPerson`), fields added in migration 0098

| Field          | Meaning                                                                                         |
| -------------- | ----------------------------------------------------------------------------------------------- |
| `last_seen_at` | When the extractor last found this person on the site. **NULL = never verified = never shown.** |
| `is_current`   | On the site at the last read. Cleared, not deleted, when they leave.                            |
| `is_director`  | Sits on the board, executive directors included ("CEO & Director" is `executive` + this flag).  |
| `credentials`  | Designations kept out of the name.                                                              |

`photo_url` (1000), `linkedin_url` (500) and `source_url` (1000) were widened:
CDN image URLs run past the old 200, and a truncated one is a broken image.
The migration also folds the legacy `role_type` values (`director`, `board`,
`management`, `technical`) into the four real ones.

Shown on the tab: `CompanyPerson.displayed(company_id)` =
`is_current=True AND last_seen_at IS NOT NULL`.

### `management_scrape_states` (`ManagementScrapeState`), one per company

| Field                                    | Meaning                                                                                                         |
| ---------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| `status`                                 | `pending`, `ok`, `no_page`, `no_people`, `unreachable`, `failed`, `disabled`                                    |
| `team_url_override`                      | Admin-set page to read instead of discovering one                                                               |
| `team_urls`                              | Pages the last successful read used (shown as the source on the tab)                                            |
| `content_hash`                           | sha256 of the rendered text; equal next time = no Claude call                                                   |
| `next_crawl_at`                          | When the nightly run picks it up; NULL = due                                                                    |
| `last_result`, `consecutive_failures`    | What happened, for the admin and the backoff                                                                    |
| `model`, `input_tokens`, `output_tokens` | The last Claude call                                                                                            |
| `trigger_release`, `watch_until`         | News trigger (§2a, migration 0099): the newest release that brought it due, and the end of its two-day rechecks |

## 4. Schedule and cost

`MANAGEMENT_PIPELINE` in settings (env `MANAGEMENT_PIPELINE_ENABLED`,
`MANAGEMENT_MAX_COMPANIES_PER_RUN`, default 40); the rest is `DEFAULT_CONFIG`
in `core/tasks_management.py`.

| Outcome                                        | Next visit                                   |
| ---------------------------------------------- | -------------------------------------------- |
| read, or unchanged                             | 30 days + 0-6 days jitter                    |
| no team page / nobody on it                    | 30 days                                      |
| suspicious drop, `no_people` with people shown | 3 days                                       |
| read or unchanged while watched after news     | 2 days (until the change shows, or 14 days)  |
| unreachable / API error                        | 1, 3, 7, 14, 30 days on consecutive failures |

Never-checked companies fill whatever the due ones leave of the 40, so the
first pass over ~400 companies drains in about ten nights on its own (or run
it at once, §6). Steady state is ~13 companies a night.

**Measured 2026-09-30, 12 companies** (Heliostar, NexGold, RPX, GoldQuest,
Copper Fox, Yukon Metals, Osisko Gold Group, Fitzroy, Volta, Gladiator,
BULGOLD, American Tungsten): team pages found for 12 of 12, 141 people, 0
answers refused by the checks, $0.013-0.058 a company ($0.032 mean; 1.9k-11.6k
input and 0.8k-3.6k output tokens), 5-20 s per call. A full first pass is
about **$13**; a month of rechecks less, since unchanged pages cost no call.

The nightly run checks free memory / load / memory pressure before every
company (`core/resource_guard.py`, the financial pipeline's thresholds) and
leaves the rest due for the next night when the box is busy.

## 5. API and frontend

`GET /api/companies/<id>/management/`:

```json
{
  "company": {
    "id": 39,
    "name": "Heliostar Metals",
    "slug": "...",
    "website": "..."
  },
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
      "source_url": "https://.../about-us/management/",
      "is_locked": false
    }
  ],
  "last_checked": "2026-09-30T05:31:00Z",
  "source_urls": [
    "https://.../about-us/management/",
    "https://.../board-of-directors/"
  ],
  "recent_changes": [
    {
      "id": 18234,
      "title": "Heliostar Appoints ... as Chief Financial Officer",
      "release_date": "2026-09-14",
      "url": "https://..."
    }
  ],
  "is_locked": false,
  "required_tier": "prospector",
  "preview_count": 3,
  "locked_count": 0,
  "user_tier": "prospector"
}
```

People come sorted management, board, technical, advisor, each in the site's
order. **Gate:** a Prospector feature, free for every signed-in user while
`BETA_FREE_ACCESS` is on (`resolve_effective_tier`). Below Prospector everyone
keeps name, title and group; past the first three, `credentials`,
`biography`, `photo_url` and `linkedin_url` are null and `is_locked` true.
Both tab endpoints serve the companies the profile endpoint serves (active,
not deleted, approved unless the caller is a superuser) and 404 the rest.

The company detail payload carries `management_count` (the displayed people);
at 0 the profile does not show the tab. The panel renders a Management team
section, a Board of Directors section (chair first, then executive directors
as compact cards, then the rest) and Technical team / Advisors when present.
Headshots are plain `<img>` from the company's server (CSP allows `https:`),
falling back to initials if one fails to load.

`recent_changes` (outside the gate: it is public news) is up to three
management-change releases from the last 180 days, by `is_management_news`,
one per day (bilingual issuers publish French and English twins; English is
kept). The panel shows them above the cards as "Recent management news",
linking each release, and when the newest is dated after the last read of the
team page it says the cards may not show that change yet.

## 6. Operations

```bash
cd /var/www/goldventure/backend && source venv/bin/activate

python manage.py scrape_management --status                 # where every company stands
python manage.py scrape_management --company 42 --crawl-only # free: which pages, how big
python manage.py scrape_management --company 42             # dry run (one billed call)
python manage.py scrape_management --company 42 --apply     # write it
python manage.py scrape_management --all --apply            # whole first pass now (~$13)
python manage.py scrape_management --due --apply            # what tonight would do
```

| Symptom                                  | Do                                                                                          |
| ---------------------------------------- | ------------------------------------------------------------------------------------------- |
| Company has no Management tab            | `--status`, then `--company X --crawl-only`. `no_page`: set `team_url_override` in admin    |
| Wrong page read (news, a project page)   | Set `team_url_override`, clear `next_crawl_at`, or run `--company X --apply --force`        |
| Someone missing / departed still shown   | `--company X --apply --force` re-reads; a held suspicious drop says so in `last_result`     |
| Every company `failed: Claude API error` | Check `ANTHROPIC_API_KEY` in `.env` (rotated keys) and the model id                         |
| Stop the nightly run                     | `MANAGEMENT_PIPELINE_ENABLED=false` in `.env`, restart celery                               |
| Stop one company                         | Admin, Management scrape states: status `disabled` (no read of any kind until changed back) |

Local runs on Windows: crawl4ai's logger crashes on the cp1252 console;
set `PYTHONIOENCODING=utf-8 PYTHONUTF8=1`.

## 7. Limits

- Bios that live only on a per-person page ("Read bio" links to
  `/team/jane-doe`) are not followed; those people show with name and title.
- A site that renders its team in an iframe or a PDF yields `no_page`.
- `group` is the model's reading of the page: a non-executive chair listed on
  the management page can come back as management with `is_director`.
