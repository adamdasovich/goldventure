"use client";

/**
 * Management tab on the company profile: the management team, the board and
 * any advisors, read off the company's own website by
 * core/tasks_management.py and checked against the page text.
 *
 * Fetches /api/companies/<id>/management/ with the signed-in token so the
 * Prospector gate applies (free during the beta). Below that tier everyone's
 * name and title still show; bios, photos and LinkedIn links survive for the
 * first few people only.
 */

import { useMemo, useState } from "react";
import InsiderUnlockBanner from "@/components/insiders/InsiderUnlockBanner";
import { useCompanyTab } from "@/hooks/useCompanyTab";
import {
  formatDate,
  initials,
  type CompanyManagement,
  type CompanyPerson,
  type ManagementNews,
} from "@/lib/companyTabs";
import { releaseHref } from "@/lib/newsReleases";

interface Props {
  companyId: string | number;
  companyName: string;
}

// The chair of the board: not a vice-chair, and not the chair of a committee,
// which the title says by linking the chair to it: "Chair of the Audit & Risk
// Committee", "Audit Committee Chair", "Director (Chair, Audit Committee)",
// "Chair - Audit Committee". A committee further on is a seat the chair also
// holds ("Chairman and Audit Committee Member", "Chair, Director and Member of
// the Audit Committee"), so the chair is the board's.
const CHAIR = /\b(?:chair(?:man|woman|person)?|pr[ée]sidente? du conseil)\b/gi;
// One word may sit between ("Vice Executive Chairman", "Audit Committee
// Executive Chairman"), but not a conjunction ("Audit Committee and Chairman").
const VICE_BEFORE = /\bvice[\s-]+(?:\S+\s+)?$/i;
const COMMITTEE_BEFORE =
  /\b(?:commit|comit)\S*\s+(?:(?!(?:and|et)\b)[^\s&,]+\s+)?$/i;
const OF_THE_BOARD_AFTER = /^\s+of\s+(?:the\s+)?board(?!['’]s)\b/i;
// How a chair is linked to the committee that follows: "of", a comma, a dash,
// a colon or a bracket.
const LINKED_AFTER = /^(?:\s+(?:of|du|de)\b|\s*[,:(–-])/i;
// Where the chair's own phrase ends: a semicolon, or the next role ("…,
// Director", "… and Member of …", "… et membre du …"). A comma or "and" inside
// a committee's name ("Compensation, Nominating and Governance Committee")
// does not end it.
const PHRASE_END =
  /;|(?:,|\s(?:and|&|et))\s+(?=(?:member|director|chief|ceo|cfo|coo|president|officer|founder|interim|lead\s+director|independent\s+director|secretary|treasurer|membre|administrat|chef|pr[ée]sident|directeu?r|directrice)\b)/i;
const COMMITTEE = /commit|comit/i;

function chairsTheBoard(title: string): boolean {
  for (const m of title.matchAll(CHAIR)) {
    const at = m.index ?? 0;
    const before = title.slice(0, at);
    const after = title.slice(at + m[0].length);
    if (VICE_BEFORE.test(before) || COMMITTEE_BEFORE.test(before)) continue;
    if (OF_THE_BOARD_AFTER.test(after)) return true;
    if (!LINKED_AFTER.test(after)) return true;
    const end = after.search(PHRASE_END);
    const phrase = end < 0 ? after : after.slice(0, end);
    // "(Audit Committee Member)" sits on the committee; it does not chair it.
    if (COMMITTEE.test(phrase) && !/\b(?:members?|membre)\b/i.test(phrase))
      continue;
    return true;
  }
  return false;
}

// The empty tab, by what the last read found.
function emptyText(data: CompanyManagement, companyName: string): string {
  const on = data.last_read_date
    ? ` on ${formatDate(data.last_read_date)}`
    : "";
  switch (data.last_read_outcome) {
    case null:
    case undefined:
    case "pending":
      return `We have not read ${companyName}'s team page yet.`;
    case "no_page":
      return `We looked for ${companyName}'s team page${on} and did not find one.`;
    case "no_people":
      return `We read ${companyName}'s team page${on}, but it names nobody we could list.`;
    case "unreachable":
    case "failed":
    case "partial":
      return `We could not read ${companyName}'s team page on our last try${on}.`;
    default:
      return `Nobody is listed for ${companyName} yet.`;
  }
}

export default function ManagementPanel({ companyId, companyName }: Props) {
  // Auth from context (inside the hook), not props: a request sent before
  // AuthContext restores the token would draw the anonymous teaser for a
  // signed-in user.
  const { data, loading, error } = useCompanyTab<CompanyManagement>(
    `/companies/${companyId}/management/`,
    "The management team could not be loaded right now.",
  );

  const sections = useMemo(() => {
    const people = data?.people ?? [];
    // The board as a circular lists it: the chair, then the other directors
    // in the site's order. Every director is here, whatever group the site
    // lists them under; those with their own card elsewhere are compact.
    const board = people
      .map((p, i) => ({ p, i }))
      .filter(({ p }) => p.group === "board" || p.is_director)
      .sort((a, b) => {
        const ca = chairsTheBoard(a.p.title) ? 0 : 1;
        const cb = chairsTheBoard(b.p.title) ? 0 : 1;
        return ca - cb || a.i - b.i;
      })
      .map(({ p }) => p);
    return [
      {
        key: "management",
        title: "Management team",
        people: people.filter((p) => p.group === "management"),
      },
      { key: "board", title: "Board of Directors", people: board },
      {
        key: "technical",
        title: "Technical team",
        people: people.filter((p) => p.group === "technical"),
      },
      {
        key: "advisor",
        title: "Advisors",
        people: people.filter((p) => p.group === "advisor"),
      },
    ].filter((s) => s.people.length > 0);
  }, [data]);

  return (
    <div
      id="tab-panel-management"
      role="tabpanel"
      aria-labelledby="tab-management"
      className="mb-12"
    >
      <div className="mb-6">
        <h2 className="text-3xl font-bold text-gold-400 mb-2">Management</h2>
        <p className="text-slate-400">
          The people running {companyName} and the board overseeing them, as the
          company lists them on its website.
        </p>
      </div>

      {loading && (
        <div
          className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4"
          aria-hidden="true"
        >
          {Array.from({ length: 6 }).map((_, i) => (
            <div
              key={i}
              className="h-32 rounded-xl border border-slate-800 bg-slate-900/50 motion-safe:animate-pulse"
            />
          ))}
        </div>
      )}
      {error && !loading && (
        <p className="text-red-300 py-8 text-center">{error}</p>
      )}

      {data && !loading && data.people.length === 0 && (
        <>
          {data.recent_changes?.length > 0 && (
            <RecentChanges
              news={data.recent_changes}
              lastCheckedDate={null}
              changePending={false}
              watched={false}
              website={data.company.website}
              noTeam
            />
          )}
          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-8 text-center text-slate-400">
            {emptyText(data, companyName)}
            {data.company.website && (
              <>
                {" "}
                It is usually under About or Corporate on{" "}
                <a
                  href={data.company.website}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-gold-300 hover:text-gold-200 underline underline-offset-2"
                >
                  the company&apos;s website
                </a>
                .
              </>
            )}
          </div>
        </>
      )}

      {data && !loading && data.people.length > 0 && (
        <>
          {data.recent_changes?.length > 0 ? (
            <RecentChanges
              news={data.recent_changes}
              lastCheckedDate={data.last_checked_date}
              changePending={Boolean(data.change_pending)}
              watched={Boolean(data.news_watch)}
              website={data.company.website}
            />
          ) : (
            data.change_pending && <ChangePendingNote />
          )}

          {data.is_locked && data.locked_count > 0 && (
            <InsiderUnlockBanner
              heading={`Biographies, photos and LinkedIn profiles for ${data.locked_count} more ${
                data.locked_count === 1 ? "person" : "people"
              }`}
              body="Read the background of every officer and director, for every company on the platform."
            />
          )}

          {sections.map((section) => (
            <section
              key={section.key}
              className="mb-10"
              aria-labelledby={`mgmt-${section.key}`}
            >
              <h3
                id={`mgmt-${section.key}`}
                className="flex items-baseline gap-2 text-xl font-semibold text-white mb-4"
              >
                {section.title}
                <span className="text-sm font-normal text-slate-500">
                  {section.people.length}
                </span>
              </h3>
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                {section.people.map((person) => (
                  <PersonCard
                    key={`${section.key}-${person.id}`}
                    person={person}
                    // A director with a card in their own section has their
                    // bio there; the board card names them only.
                    compact={
                      section.key === "board" && person.group !== "board"
                    }
                    showDirectorBadge={
                      section.key !== "board" && person.is_director
                    }
                  />
                ))}
              </div>
            </section>
          ))}

          <SourceNote data={data} companyName={companyName} />
        </>
      )}
    </div>
  );
}

function Avatar({
  person,
  size,
}: {
  person: CompanyPerson;
  size: "sm" | "lg";
}) {
  const [failed, setFailed] = useState(false);
  const dims = size === "lg" ? "w-16 h-16 text-lg" : "w-11 h-11 text-sm";
  if (person.photo_url && !failed) {
    return (
      // Company-hosted headshots: plain <img>, not next/image, so a site's
      // image server answers directly and a dead link falls back to initials.
      // eslint-disable-next-line @next/next/no-img-element
      <img
        src={person.photo_url}
        alt=""
        loading="lazy"
        decoding="async"
        referrerPolicy="no-referrer"
        onError={() => setFailed(true)}
        className={`${dims} shrink-0 rounded-full object-cover object-top bg-slate-800 ring-1 ring-slate-700`}
      />
    );
  }
  return (
    <div
      aria-hidden="true"
      className={`${dims} shrink-0 rounded-full bg-gradient-to-br from-gold-500/25 to-copper-500/20 ring-1 ring-gold-500/30 flex items-center justify-center font-semibold text-gold-200`}
    >
      {initials(person.name)}
    </div>
  );
}

function PersonCard({
  person,
  compact,
  showDirectorBadge,
}: {
  person: CompanyPerson;
  compact: boolean;
  showDirectorBadge: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const bio = compact ? "" : person.biography || "";
  const long = bio.length > 260;

  return (
    <article className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 flex gap-4 min-w-0">
      <Avatar person={person} size={compact ? "sm" : "lg"} />
      <div className="min-w-0 flex-1">
        <h4 className="font-semibold text-white leading-snug break-words">
          {person.name}
          {person.credentials && (
            <span className="font-normal text-slate-500 text-sm">
              , {person.credentials}
            </span>
          )}
        </h4>
        {person.title && (
          <p className="text-sm text-gold-300 leading-snug mt-0.5 break-words">
            {person.title}
          </p>
        )}
        {showDirectorBadge && (
          <span className="inline-block mt-1.5 rounded-full border border-slate-700 px-2 py-0.5 text-[11px] uppercase tracking-wide text-slate-400">
            Also a director
          </span>
        )}

        {bio && (
          <div className="mt-2">
            <p
              id={`bio-${person.id}`}
              className={`text-sm text-slate-300 leading-relaxed whitespace-pre-line ${
                expanded || !long ? "" : "line-clamp-4"
              }`}
            >
              {bio}
            </p>
            {long && (
              <button
                type="button"
                onClick={() => setExpanded((v) => !v)}
                aria-expanded={expanded}
                aria-controls={`bio-${person.id}`}
                className="mt-1 min-h-11 sm:min-h-0 text-sm text-gold-300 hover:text-gold-200 focus:outline-none focus-visible:underline"
              >
                {expanded ? "Show less" : "Read more"}
              </button>
            )}
          </div>
        )}

        {person.is_locked && (
          <p className="mt-2 text-xs text-slate-500">
            Biography and photo are part of Prospector.
          </p>
        )}

        {person.linkedin_url && (
          <a
            href={person.linkedin_url}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-2 inline-flex min-h-11 sm:min-h-0 items-center gap-1.5 text-sm text-slate-400 hover:text-slate-200"
          >
            <svg
              aria-hidden="true"
              viewBox="0 0 24 24"
              className="w-4 h-4 fill-current"
            >
              <path d="M20.45 20.45h-3.56v-5.57c0-1.33-.02-3.04-1.85-3.04-1.85 0-2.14 1.45-2.14 2.94v5.67H9.35V9h3.41v1.56h.05c.48-.9 1.64-1.85 3.37-1.85 3.6 0 4.27 2.37 4.27 5.46v6.28zM5.34 7.43a2.06 2.06 0 1 1 0-4.13 2.06 2.06 0 0 1 0 4.13zM7.12 20.45H3.56V9h3.56v11.45zM22.22 0H1.77C.79 0 0 .77 0 1.73v20.54C0 23.23.79 24 1.77 24h20.45c.98 0 1.78-.77 1.78-1.73V1.73C24 .77 23.2 0 22.22 0z" />
            </svg>
            LinkedIn
            <span className="sr-only">
              {" "}
              profile of {person.name} (opens in a new tab)
            </span>
          </a>
        )}
      </div>
    </article>
  );
}

/** The site shows a change the next read confirms; the cards do not yet. */
// One unconfirmed read is what the two-read rule distrusts, so the note says
// "possible", and the API sets change_pending only while that recheck is due
// within days (status 'held').
const CHANGE_PENDING_TEXT =
  "The last check of the company's site found a possible change to this team. It is checked again within a few days, and the cards below change only if that check agrees.";

function ChangePendingNote() {
  return (
    <p className="mb-6 rounded-xl border border-gold-500/30 bg-gold-500/5 px-4 py-3 text-xs text-slate-300">
      {CHANGE_PENDING_TEXT}
    </p>
  );
}

/**
 * The company's latest releases announcing a management or board change.
 * Says the cards may not show it yet when the newest is dated on or after the
 * day the cards were last confirmed (both Eastern dates; a release has a date,
 * not a time), or when a read has seen a change still being confirmed (a
 * held read confirms the cards it matched, so the date alone would hide the
 * note just as the change reaches the site).
 */
function RecentChanges({
  news,
  lastCheckedDate,
  changePending,
  watched,
  website,
  noTeam = false,
}: {
  news: ManagementNews[];
  lastCheckedDate: string | null;
  changePending: boolean;
  /** The nightly run is re-reading the team page after management news. */
  watched: boolean;
  website: string;
  /** Nobody is listed: there is no team below for the news to be ahead of. */
  noTeam?: boolean;
}) {
  const newest = news[0];
  const pending =
    !noTeam &&
    (changePending ||
      (!!newest &&
        (!lastCheckedDate || newest.release_date >= lastCheckedDate)));
  return (
    <div className="mb-6 rounded-xl border border-gold-500/30 bg-gold-500/5 px-4 py-3">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-gold-300 mb-1.5">
        Recent management news
      </h3>
      <ul className="space-y-1">
        {news.map((item) => {
          // A scraped release can store a site-relative path.
          const href = releaseHref(item.url, website);
          return (
            <li
              key={item.id}
              className="flex flex-col sm:flex-row sm:gap-3 text-sm"
            >
              <span className="shrink-0 text-slate-500 sm:w-28">
                {formatDate(item.release_date)}
              </span>
              {href ? (
                <a
                  href={href}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="min-h-11 sm:min-h-0 inline-flex items-center text-slate-200 hover:text-gold-200 underline-offset-2 hover:underline"
                >
                  {item.title}
                  <span className="sr-only"> (opens in a new tab)</span>
                </a>
              ) : (
                <span className="text-slate-200">{item.title}</span>
              )}
            </li>
          );
        })}
      </ul>
      {pending && (
        <p className="mt-2 text-xs text-slate-400">
          {changePending
            ? CHANGE_PENDING_TEXT
            : watched
              ? "Announced after the team below was last confirmed on the company's site. The page is re-checked every two days for two weeks after an announcement, so the list may not show this change yet."
              : "Announced after the team below was last confirmed on the company's site, so the list may not show this change yet."}
        </p>
      )}
    </div>
  );
}

function SourceNote({
  data,
  companyName,
}: {
  data: CompanyManagement;
  companyName: string;
}) {
  const pages = data.source_urls.length
    ? data.source_urls
    : [data.company.website].filter(Boolean);
  return (
    <p className="text-xs text-slate-500 border-t border-slate-800 pt-4">
      From {companyName}&apos;s website
      {pages.length > 0 && (
        <>
          {" ("}
          {pages.map((url, i) => (
            <span key={url}>
              {i > 0 && ", "}
              <a
                href={url}
                target="_blank"
                rel="noopener noreferrer"
                className="underline underline-offset-2 hover:text-slate-300 break-all"
              >
                {pageLabel(url)}
              </a>
            </span>
          ))}
          {")"}
        </>
      )}
      {data.last_checked_date && (
        <>, confirmed {formatDate(data.last_checked_date)}</>
      )}
      .{data.checks_enabled && " Rechecked monthly."}
    </p>
  );
}

/** "https://x.com/about-us/board-of-directors/" -> "board of directors". */
function pageLabel(url: string): string {
  try {
    const parts = new URL(url).pathname.split("/").filter(Boolean);
    const last = parts[parts.length - 1] || new URL(url).hostname;
    return decodeURIComponent(last)
      .replace(/[-_]+/g, " ")
      .replace(/\.\w+$/, "");
  } catch {
    return url;
  }
}
