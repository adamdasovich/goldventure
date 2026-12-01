/**
 * Join / Leave on the forums' index (/forums, 2026-12-01), as state: the
 * button changes the moment it is pressed (optimistic), the server's answer
 * then sets the count it holds, and a failure puts the row back as it was.
 *
 * Pure and import-free, so tests/unit/forumMembership.test.mjs can load it
 * on its own.
 */

export interface MembershipFields {
  company_id: number;
  joined: boolean;
  members: number;
}

/** A row's membership before a change, kept to put it back on failure. */
export interface MembershipSnapshot {
  joined: boolean;
  members: number;
}

/**
 * The rows with one forum joined or left. Without `members` the count moves
 * by one, the optimistic guess; with it (the server's answer, or a snapshot
 * being restored) the count is set. A row already in the wanted state keeps
 * its count unless one is given. Rows of other forums are returned as they
 * are, the same objects, so a list does not re-render rows nobody touched.
 */
export function withMembership<T extends MembershipFields>(
  rows: T[],
  companyId: number,
  joined: boolean,
  members?: number,
): T[] {
  let changed = false;
  const next = rows.map((row) => {
    if (row.company_id !== companyId) return row;
    const count =
      members !== undefined
        ? Math.max(0, members)
        : row.joined === joined
          ? row.members
          : Math.max(0, row.members + (joined ? 1 : -1));
    if (row.joined === joined && row.members === count) return row;
    changed = true;
    return { ...row, joined, members: count };
  });
  return changed ? next : rows;
}
