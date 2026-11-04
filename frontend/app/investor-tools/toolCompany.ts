import { useEffect, useRef } from "react";

/*
 * The company a single-company tool has picked, for the page's Ask Socrates
 * chip (ToolAskSocrates). The chip sits in the server-rendered layout, above
 * the tool's own client tree, and used to read only ?company_id= at load, so
 * picking another company in the tool left it asking about the first one.
 *
 * `undefined`: the tool has not changed its pick since it opened (the chip
 * keeps reading ?company_id=). `null`: the reader cleared the picker.
 */
export type ToolCompany = { id: number; name: string } | null | undefined;

let current: ToolCompany = undefined;
const listeners = new Set<() => void>();

function publish(next: ToolCompany) {
  current = next;
  listeners.forEach((l) => l());
}

export function subscribeToolCompany(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getToolCompany(): ToolCompany {
  return current;
}

/**
 * Publish a tool's picked company. The value the tool opened with is not
 * published (it is either nothing yet or the adopted ?company_id=, which the
 * chip already reads), so the chip does not flash the sector question while
 * the tool's company list loads. Cleared when the tool unmounts, so the next
 * tool page does not inherit it.
 */
export function usePublishToolCompany(
  company: { id: number; name: string } | null,
) {
  const id = company?.id ?? null;
  const name = company?.name ?? "";
  const initialId = useRef(id);
  const moved = useRef(false);

  useEffect(() => {
    if (!moved.current && id === initialId.current) return;
    moved.current = true;
    publish(id === null ? null : { id, name });
  }, [id, name]);

  useEffect(() => () => publish(undefined), []);
}
