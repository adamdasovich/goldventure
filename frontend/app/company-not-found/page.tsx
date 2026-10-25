import { notFound } from "next/navigation";

// The rewrite target proxy.ts uses for /companies/<id> when the API does
// not know the id. A static page that only calls notFound() is prerendered
// as the not-found response, so the rewrite answers app/not-found.tsx with
// a real 404 status instead of the company route's ISR shell with 200.
export const dynamic = "force-static";

export default function CompanyNotFoundPage() {
  notFound();
}
