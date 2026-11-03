import { Metadata } from "next";

// A per-account settings page: kept out of search like the dashboard.
export const metadata: Metadata = {
  robots: {
    index: false,
    follow: false,
  },
  title: "Notification settings",
};

export default function NotificationsLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
