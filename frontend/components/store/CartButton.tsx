"use client";

import React, { useEffect } from "react";
import { useCart } from "@/contexts/CartContext";

interface CartButtonProps {
  className?: string;
}

export function CartButton({ className = "" }: CartButtonProps) {
  const { itemCount, toggleCart, ensureCart } = useCart();

  // Rendered by StoreHeader, i.e. only on store routes: this is the "a store
  // route mounted" trigger for the lazy cart fetch, so the badge is right.
  useEffect(() => {
    ensureCart();
  }, [ensureCart]);

  return (
    <button
      onClick={toggleCart}
      className={`relative p-2 min-h-11 min-w-11 lg:min-h-0 lg:min-w-0 inline-flex items-center justify-center text-slate-300 hover:text-gold-400 transition-colors ${className}`}
      aria-label={`Shopping cart with ${itemCount} items`}
    >
      <svg
        className="w-6 h-6"
        fill="none"
        stroke="currentColor"
        viewBox="0 0 24 24"
      >
        <path
          strokeLinecap="round"
          strokeLinejoin="round"
          strokeWidth={2}
          d="M3 3h2l.4 2M7 13h10l4-8H5.4M7 13L5.4 5M7 13l-2.293 2.293c-.63.63-.184 1.707.707 1.707H17m0 0a2 2 0 100 4 2 2 0 000-4zm-8 2a2 2 0 11-4 0 2 2 0 014 0z"
        />
      </svg>

      {/* Item Count Badge */}
      {itemCount > 0 && (
        <span className="absolute -top-1 -right-1 min-w-5 h-5 flex items-center justify-center text-xs font-bold text-white bg-gold-500 rounded-full px-1">
          {itemCount > 99 ? "99+" : itemCount}
        </span>
      )}
    </button>
  );
}
