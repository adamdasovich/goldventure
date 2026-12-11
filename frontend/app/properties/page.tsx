import PropertiesClient from "./PropertiesClient";
import PropertyExchangeContent from "./PropertyExchangeContent";
import RouteScrollTarget from "@/components/RouteScrollTarget";
import type {
  PropertyChoices,
  PropertyListingListItem,
} from "@/types/property";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

// Listings change when prospectors edit them, not on a schedule; 15 minutes
// keeps the index close to live without a fetch per visit.
export const revalidate = 900;

async function fetchJson<T>(path: string): Promise<T | null> {
  try {
    const res = await fetch(`${API_BASE_URL}${path}`, { next: { revalidate } });
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

/*
 * The exchange used to be a client component that fetched everything after
 * mount, so a crawler (and every visitor's first paint) got the hero, a
 * sign-in prompt and nothing else: 186 words for a page the sitemap rated
 * 0.8. The listings and filter choices are fetched here on the server and
 * handed to the interactive component, and the explanatory content below it
 * is server-rendered regardless of sign-in state.
 */
export default async function PropertiesPage() {
  const [listingsPayload, choices] = await Promise.all([
    fetchJson<
      { results?: PropertyListingListItem[] } | PropertyListingListItem[]
    >("/properties/listings/?status=active&sort=-created_at&page_size=24"),
    fetchJson<PropertyChoices>("/properties/listings/choices/"),
  ]);
  const initialListings: PropertyListingListItem[] = Array.isArray(
    listingsPayload,
  )
    ? listingsPayload
    : listingsPayload?.results || [];

  return (
    <>
      <RouteScrollTarget />
      <PropertiesClient
        initialListings={initialListings}
        initialChoices={choices}
      />
      <PropertyExchangeContent
        choices={choices}
        listingCount={initialListings.length}
      />
      <footer className="py-8 px-4 border-t border-slate-800">
        <div className="max-w-7xl mx-auto text-center text-slate-400 text-sm">
          <p>
            &copy; {new Date().getFullYear()} Junior Mining Intelligence. All
            rights reserved.
          </p>
        </div>
      </footer>
    </>
  );
}
