"use client";

import { AuthProvider } from "@/contexts/AuthContext";
import { CartProvider } from "@/contexts/CartContext";
import { IdleTimeoutProvider } from "@/contexts/IdleTimeoutContext";
import { CartSidebar } from "@/components/store";
import IdleWarningModal from "@/components/auth/IdleWarningModal";
import { AssistantProvider } from "@/contexts/AssistantContext";
import BetaBanner from "@/components/BetaBanner";

export default function ClientLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <AuthProvider>
      <IdleTimeoutProvider>
        <CartProvider>
          <AssistantProvider>
            {/* A flex column at least the viewport tall: a page that wants
                exactly the space under the banner and header (/ask-socrates
                from lg) takes it with flex-1 min-h-0, with no measuring. */}
            <div className="flex min-h-dvh flex-col">
              <BetaBanner />
              {children}
            </div>
            <CartSidebar />
            <IdleWarningModal />
          </AssistantProvider>
        </CartProvider>
      </IdleTimeoutProvider>
    </AuthProvider>
  );
}
