"use client";

import { useRouter } from "next/navigation";
import { Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import type { PropertyListingListItem } from "@/types/property";

export interface PropertyStats {
  totalListings: number;
  activeListings: number;
  totalViews: number;
  totalInquiries: number;
  pendingInquiries: number;
  /** PropertyWatchlist rows: properties saved, not companies watched. */
  savedProperties: number;
}

export interface RecentInquiry {
  id: number;
  listing_title: string;
  listing_slug: string;
  inquiry_type_display: string;
  status: string;
  status_display: string;
  subject: string;
  created_at: string;
  is_received: boolean;
}

/** Prospectors and companies list ground; everyone else sees the block
 *  once they have a listing, an inquiry or a saved property of their own.
 *  Saved properties count: the block holds the only link to them, and an
 *  investor who saved a few lost it when it went role-only. */
const PROPERTY_ROLES = new Set(["prospector", "mining_company", "company"]);

export function showPropertyBlock(
  userType: string | undefined,
  stats: PropertyStats,
): boolean {
  return (
    PROPERTY_ROLES.has(userType ?? "") ||
    stats.totalListings > 0 ||
    stats.totalInquiries > 0 ||
    stats.savedProperties > 0
  );
}

function formatPrice(price: number | null, currency: string) {
  if (!price) return "Contact for Price";
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: currency || "CAD",
    maximumFractionDigits: 0,
  }).format(price);
}

/**
 * The Prospectors Exchange part of the dashboard: listing and inquiry
 * counts, quick actions, the latest listings and inquiries.
 */
export default function PropertyExchangeBlock({
  stats,
  recentListings,
  recentInquiries,
}: {
  stats: PropertyStats;
  recentListings: PropertyListingListItem[];
  recentInquiries: RecentInquiry[];
}) {
  const router = useRouter();
  return (
    <>
      {/* Stats Grid */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4 mb-8">
        <Card
          className="p-4 text-center hover:border-gold-500/50 transition-colors cursor-pointer"
          onClick={() => router.push("/properties/my-listings")}
        >
          <div className="text-3xl font-bold text-gold-400">
            {stats.totalListings}
          </div>
          <div className="text-sm text-slate-400">Total Listings</div>
        </Card>
        <Card
          className="p-4 text-center hover:border-green-500/50 transition-colors cursor-pointer"
          onClick={() => router.push("/properties/my-listings")}
        >
          <div className="text-3xl font-bold text-green-400">
            {stats.activeListings}
          </div>
          <div className="text-sm text-slate-400">Active Listings</div>
        </Card>
        <Card className="p-4 text-center">
          <div className="text-3xl font-bold text-blue-400">
            {stats.totalViews}
          </div>
          <div className="text-sm text-slate-400">Total Views</div>
        </Card>
        <Card
          className="p-4 text-center hover:border-purple-500/50 transition-colors cursor-pointer"
          onClick={() => router.push("/properties/inbox")}
        >
          <div className="text-3xl font-bold text-purple-400">
            {stats.totalInquiries}
          </div>
          <div className="text-sm text-slate-400">Inquiries</div>
        </Card>
        <Card
          className="p-4 text-center hover:border-orange-500/50 transition-colors cursor-pointer"
          onClick={() => router.push("/properties/inbox")}
        >
          <div className="text-3xl font-bold text-orange-400">
            {stats.pendingInquiries}
          </div>
          <div className="text-sm text-slate-400">Pending</div>
        </Card>
        <Card
          className="p-4 text-center hover:border-pink-500/50 transition-colors cursor-pointer"
          onClick={() => router.push("/properties/watchlist")}
        >
          <div className="text-3xl font-bold text-pink-400">
            {stats.savedProperties}
          </div>
          <div className="text-sm text-slate-400">Saved properties</div>
        </Card>
      </div>

      {/* Quick Actions */}
      <Card className="p-6 mb-8">
        <h2 className="text-xl font-semibold text-white mb-4">Quick Actions</h2>
        <div className="flex flex-wrap gap-3">
          <Button
            variant="primary"
            onClick={() => router.push("/properties/new")}
          >
            + Create New Listing
          </Button>
          <Button
            variant="secondary"
            onClick={() => router.push("/properties/my-listings")}
          >
            Manage My Listings
          </Button>
          <Button
            variant="secondary"
            onClick={() => router.push("/properties/inbox")}
          >
            View Inbox
          </Button>
          <Button
            variant="secondary"
            onClick={() => router.push("/properties/watchlist")}
          >
            Saved properties
          </Button>
          <Button variant="ghost" onClick={() => router.push("/properties")}>
            Browse Properties
          </Button>
        </div>
      </Card>

      {/* Two Column Layout */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-8 mb-8">
        {/* Recent Listings */}
        <Card className="p-6">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-xl font-semibold text-white">
              My Recent Listings
            </h2>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => router.push("/properties/my-listings")}
            >
              View All
            </Button>
          </div>

          {recentListings.length === 0 ? (
            <div className="text-center py-8">
              <p className="text-slate-400 mb-4">
                You haven&apos;t created any listings yet.
              </p>
              <Button
                variant="primary"
                size="sm"
                onClick={() => router.push("/properties/new")}
              >
                Create Your First Listing
              </Button>
            </div>
          ) : (
            <div className="space-y-3">
              {recentListings.map((listing) => (
                <div
                  key={listing.id}
                  className="flex items-center gap-4 p-3 rounded-lg bg-slate-800/50 hover:bg-slate-800 cursor-pointer transition-colors"
                  onClick={() => router.push(`/properties/${listing.slug}`)}
                >
                  <div className="w-16 h-16 rounded-lg bg-slate-700 overflow-hidden flex-shrink-0">
                    {listing.hero_image ? (
                      // eslint-disable-next-line @next/next/no-img-element -- external/dynamic host, not in remotePatterns
                      <img
                        src={listing.hero_image}
                        alt={listing.title}
                        className="w-full h-full object-cover"
                      />
                    ) : (
                      <div className="w-full h-full flex items-center justify-center text-slate-500">
                        <svg
                          className="w-8 h-8"
                          fill="none"
                          viewBox="0 0 24 24"
                          stroke="currentColor"
                        >
                          <path
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            strokeWidth={1}
                            d="M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z"
                          />
                        </svg>
                      </div>
                    )}
                  </div>
                  <div className="flex-1 min-w-0">
                    <h3 className="text-white font-medium truncate">
                      {listing.title}
                    </h3>
                    <p className="text-sm text-slate-400">
                      {listing.province_state}, {listing.country_display}
                    </p>
                    <div className="flex items-center gap-2 mt-1">
                      <Badge
                        variant={listing.status === "active" ? "gold" : "slate"}
                        className="text-xs"
                      >
                        {listing.status}
                      </Badge>
                      <span className="text-xs text-slate-500">
                        {listing.views_count || 0} views
                      </span>
                    </div>
                  </div>
                  <div className="text-right">
                    <div className="text-gold-400 font-semibold text-sm">
                      {formatPrice(
                        listing.asking_price,
                        listing.price_currency,
                      )}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        {/* Recent Inquiries */}
        <Card className="p-6">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-xl font-semibold text-white">
              Recent Inquiries
            </h2>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => router.push("/properties/inbox")}
            >
              View All
            </Button>
          </div>

          {recentInquiries.length === 0 ? (
            <div className="text-center py-8">
              <p className="text-slate-400">No inquiries yet.</p>
            </div>
          ) : (
            <div className="space-y-3">
              {recentInquiries.map((inquiry) => (
                <div
                  key={inquiry.id}
                  className="p-3 rounded-lg bg-slate-800/50 hover:bg-slate-800 cursor-pointer transition-colors"
                  onClick={() => router.push("/properties/inbox")}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex-1 min-w-0">
                      <h3 className="text-white font-medium truncate">
                        {inquiry.subject}
                      </h3>
                      <p className="text-sm text-slate-400 truncate">
                        Re: {inquiry.listing_title}
                      </p>
                    </div>
                    <Badge
                      variant={
                        inquiry.status === "new"
                          ? "gold"
                          : inquiry.status === "responded"
                            ? "slate"
                            : "copper"
                      }
                      className="text-xs flex-shrink-0"
                    >
                      {inquiry.status_display}
                    </Badge>
                  </div>
                  <div className="flex items-center gap-2 mt-2 text-xs text-slate-500">
                    <span>{inquiry.inquiry_type_display}</span>
                    <span>•</span>
                    <span>
                      {new Date(inquiry.created_at).toLocaleDateString()}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>
    </>
  );
}
