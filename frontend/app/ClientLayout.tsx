"use client";

import { AuthProvider } from "@/contexts/AuthContext";
import { AuthModalProvider } from "@/contexts/AuthModalContext";
import { CartProvider } from "@/contexts/CartContext";
import { IdleTimeoutProvider } from "@/contexts/IdleTimeoutContext";
import { CartSidebar } from "@/components/store";
import IdleWarningModal from "@/components/auth/IdleWarningModal";
import { AssistantProvider } from "@/contexts/AssistantContext";
import BetaBanner from "@/components/BetaBanner";
import PendingActions from "@/components/PendingActions";
import FirstQuestionOffer from "@/components/socrates/FirstQuestionOffer";
import WatchlistNudge from "@/components/socrates/WatchlistNudge";

export default function ClientLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <AuthProvider>
      <AuthModalProvider>
        <IdleTimeoutProvider>
          <CartProvider>
            <AssistantProvider>
              <BetaBanner />
              {children}
              <CartSidebar />
              <IdleWarningModal />
              <PendingActions />
              <FirstQuestionOffer />
              <WatchlistNudge />
            </AssistantProvider>
          </CartProvider>
        </IdleTimeoutProvider>
      </AuthModalProvider>
    </AuthProvider>
  );
}
