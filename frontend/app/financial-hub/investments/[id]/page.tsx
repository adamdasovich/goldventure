"use client";

import { useState, useEffect } from "react";
import { useRouter, useParams } from "next/navigation";
import {
  ArrowLeft,
  Building2,
  Calendar,
  FileText,
  CheckCircle,
  Clock,
  Activity,
  AlertCircle,
  Hash,
  ExternalLink,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { ApiError, apiFetch } from "@/lib/api";
import { companyHref } from "@/lib/companyUrl";

// Matches InvestmentTransactionSerializer, as the list page does:
// subscription_agreement and financing are PK ints, with flat
// company_id/company_name convenience fields. The page used to read a nested
// `agreement.financing.company` (and a transaction type, date, reference
// number and notes) that the payload never carried, and threw on load.
interface InvestmentTransactionDetail {
  id: number;
  subscription_agreement: number;
  financing: number;
  company_id: number;
  company_name: string;
  amount: string;
  currency: string;
  status: string;
  status_display: string;
  payment_method: string;
  payment_reference: string;
  payment_date: string | null;
  shares_allocated: number | null;
  price_per_share: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

// The slice of /agreements/<id>/ (SubscriptionAgreementDetailSerializer)
// this page shows: the agreement, its company and the round's terms.
interface AgreementDetail {
  id: number;
  company: {
    id: number;
    slug?: string | null;
    name: string;
    ticker_symbol: string;
  };
  num_shares: number;
  price_per_share: string;
  total_investment_amount: string;
  currency: string;
  includes_warrants: boolean;
  warrant_shares: number | null;
  status: string;
  investor_signed_at: string | null;
}

// InvestmentTransaction.TRANSACTION_STATUS
const PENDING_STATUSES = ["initiated", "payment_pending"];

export default function TransactionDetail() {
  const router = useRouter();
  const params = useParams();
  const [transaction, setTransaction] =
    useState<InvestmentTransactionDetail | null>(null);
  const [agreement, setAgreement] = useState<AgreementDetail | null>(null);
  const [loading, setLoading] = useState(true);

  // State is set only in the response handlers, so the effect below can
  // start the request without a synchronous state update.
  const fetchTransaction = (id: string) =>
    // apiFetch sends the stored session token and refreshes it on a 401;
    // a direct fetch here 401'd an hour after sign-in.
    apiFetch<InvestmentTransactionDetail>(`/investments/transactions/${id}/`)
      .then((data) => {
        setTransaction(data);
        // The agreement's details, the company's ticker and slug. The page
        // shows the transaction without them if this request fails.
        apiFetch<AgreementDetail>(`/agreements/${data.subscription_agreement}/`)
          .then((a) => setAgreement(a))
          .catch((error) =>
            console.error("Error fetching the agreement:", error),
          );
      })
      .catch((error) => {
        if (error instanceof ApiError) {
          alert("Failed to load transaction details");
        } else {
          console.error("Error fetching transaction:", error);
          alert("Error loading transaction");
        }
        router.push("/financial-hub/investments");
      })
      .finally(() => setLoading(false));

  useEffect(() => {
    if (params.id) {
      fetchTransaction(params.id as string);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- fetchTransaction is a plain closure recreated every render; listing it would refetch on every render
  }, [params.id]);

  const getStatusBadge = (status: string, label: string) => {
    // Keyed by InvestmentTransaction.TRANSACTION_STATUS; the label is the
    // serializer's status_display.
    const statusConfig: Record<string, { color: string; icon: LucideIcon }> = {
      initiated: {
        color:
          "bg-yellow-100 text-yellow-700 dark:bg-yellow-900/30 dark:text-yellow-300",
        icon: Clock,
      },
      payment_pending: {
        color:
          "bg-yellow-100 text-yellow-700 dark:bg-yellow-900/30 dark:text-yellow-300",
        icon: Clock,
      },
      payment_received: {
        color:
          "bg-blue-100 text-blue-700 dark:bg-blue-900/30 dark:text-blue-300",
        icon: Activity,
      },
      shares_issued: {
        color:
          "bg-blue-100 text-blue-700 dark:bg-blue-900/30 dark:text-blue-300",
        icon: Activity,
      },
      completed: {
        color:
          "bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-300",
        icon: CheckCircle,
      },
      failed: {
        color: "bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-300",
        icon: AlertCircle,
      },
      refunded: {
        color:
          "bg-orange-100 text-orange-700 dark:bg-orange-900/30 dark:text-orange-300",
        icon: AlertCircle,
      },
    };

    const config = statusConfig[status] || statusConfig.initiated;
    const Icon = config.icon;

    return (
      <span
        className={`inline-flex items-center gap-1.5 px-4 py-2 rounded-full text-sm font-medium ${config.color}`}
      >
        <Icon className="w-4 h-4" />
        {label}
      </span>
    );
  };

  if (loading) {
    return (
      <div className="min-h-screen bg-slate-50 dark:bg-slate-900 flex items-center justify-center">
        <div className="text-center">
          <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-blue-600 mx-auto mb-4"></div>
          <p className="text-slate-600 dark:text-slate-300">
            Loading transaction details...
          </p>
        </div>
      </div>
    );
  }

  if (!transaction) {
    return (
      <div className="min-h-screen bg-slate-50 dark:bg-slate-900 flex items-center justify-center">
        <div className="text-center">
          <Activity className="w-16 h-16 text-slate-300 dark:text-slate-600 mx-auto mb-4" />
          <h3 className="text-xl font-semibold text-slate-900 dark:text-white mb-2">
            Transaction Not Found
          </h3>
          <button
            onClick={() => router.push("/financial-hub/investments")}
            className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 transition-colors"
          >
            Back to Investments
          </button>
        </div>
      </div>
    );
  }

  const pricePerShare =
    transaction.price_per_share ?? agreement?.price_per_share;

  return (
    <div className="min-h-screen bg-gradient-to-b from-slate-50 to-slate-100 dark:from-slate-900 dark:to-slate-800">
      <div className="container mx-auto px-4 py-12 max-w-6xl">
        {/* Header */}
        <div className="mb-8">
          <button
            onClick={() => router.push("/financial-hub/investments")}
            className="flex items-center gap-2 text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white mb-4 transition-colors"
          >
            <ArrowLeft className="w-4 h-4" />
            Back to Investments
          </button>

          <div className="flex items-start justify-between">
            <div>
              <h1 className="text-3xl sm:text-4xl font-bold text-slate-900 dark:text-white mb-2">
                Transaction #{transaction.id}
              </h1>
              <p className="text-lg text-slate-600 dark:text-slate-300">
                {transaction.company_name}
              </p>
            </div>
            {getStatusBadge(
              transaction.status,
              transaction.status_display || transaction.status,
            )}
          </div>
        </div>

        {/* Transaction Summary */}
        <div className="bg-white dark:bg-slate-800 rounded-xl shadow-md p-6 mb-6">
          <h2 className="text-2xl font-bold text-slate-900 dark:text-white mb-6 flex items-center gap-2">
            <Activity className="w-6 h-6 text-blue-600 dark:text-blue-400" />
            Transaction Details
          </h2>

          <div className="grid md:grid-cols-2 gap-6">
            <div>
              <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                Amount
              </p>
              <p className="text-2xl font-bold text-slate-900 dark:text-white">
                ${parseFloat(transaction.amount).toLocaleString()}{" "}
                {transaction.currency}
              </p>
            </div>

            <div>
              <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                Payment Date
              </p>
              <p className="text-lg font-semibold text-slate-900 dark:text-white flex items-center gap-2">
                <Calendar className="w-5 h-5" />
                {transaction.payment_date
                  ? new Date(transaction.payment_date).toLocaleString()
                  : "Not yet received"}
              </p>
            </div>

            {transaction.payment_method && (
              <div>
                <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                  Payment Method
                </p>
                <p className="text-lg font-semibold text-slate-900 dark:text-white">
                  {transaction.payment_method}
                </p>
              </div>
            )}

            {transaction.payment_reference && (
              <div>
                <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                  Payment Reference
                </p>
                <p className="text-lg font-mono font-semibold text-slate-900 dark:text-white flex items-center gap-2">
                  <Hash className="w-5 h-5" />
                  {transaction.payment_reference}
                </p>
              </div>
            )}

            {transaction.shares_allocated !== null && (
              <div>
                <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                  Shares Allocated
                </p>
                <p className="text-lg font-semibold text-slate-900 dark:text-white">
                  {transaction.shares_allocated.toLocaleString()}
                </p>
              </div>
            )}
          </div>

          <div className="mt-6 grid md:grid-cols-2 gap-4 text-sm pt-6 border-t border-slate-200 dark:border-slate-700">
            <div className="flex items-center gap-2 text-slate-600 dark:text-slate-300">
              <Clock className="w-4 h-4" />
              <span>
                Created: {new Date(transaction.created_at).toLocaleString()}
              </span>
            </div>
            <div className="flex items-center gap-2 text-slate-600 dark:text-slate-300">
              <Clock className="w-4 h-4" />
              <span>
                Updated: {new Date(transaction.updated_at).toLocaleString()}
              </span>
            </div>
          </div>
        </div>

        {/* Related Agreement */}
        <div className="bg-white dark:bg-slate-800 rounded-xl shadow-md p-6 mb-6">
          <h2 className="text-2xl font-bold text-slate-900 dark:text-white mb-6 flex items-center gap-2">
            <FileText className="w-6 h-6 text-green-600 dark:text-green-400" />
            Related Subscription Agreement
          </h2>

          <div className="grid md:grid-cols-2 gap-6">
            <div>
              <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                Agreement ID
              </p>
              <p className="text-lg font-semibold text-slate-900 dark:text-white">
                #{transaction.subscription_agreement}
              </p>
            </div>

            {agreement && (
              <div>
                <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                  Agreement Status
                </p>
                <p className="text-lg font-semibold text-slate-900 dark:text-white">
                  {agreement.status.replace(/_/g, " ").toUpperCase()}
                </p>
              </div>
            )}

            {agreement && (
              <div>
                <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                  Total Investment
                </p>
                <p className="text-lg font-semibold text-slate-900 dark:text-white">
                  $
                  {parseFloat(
                    agreement.total_investment_amount,
                  ).toLocaleString()}{" "}
                  {agreement.currency}
                </p>
              </div>
            )}

            {agreement && (
              <div>
                <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                  Shares Subscribed
                </p>
                <p className="text-lg font-semibold text-slate-900 dark:text-white">
                  {agreement.num_shares.toLocaleString()}
                </p>
              </div>
            )}

            {agreement?.includes_warrants &&
              agreement.warrant_shares !== null &&
              agreement.warrant_shares > 0 && (
                <div>
                  <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                    Warrants
                  </p>
                  <p className="text-lg font-semibold text-slate-900 dark:text-white">
                    {agreement.warrant_shares.toLocaleString()}
                  </p>
                </div>
              )}

            {agreement?.investor_signed_at && (
              <div>
                <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                  Signed On
                </p>
                <p className="text-lg font-semibold text-slate-900 dark:text-white flex items-center gap-2">
                  <CheckCircle className="w-5 h-5 text-green-600 dark:text-green-400" />
                  {new Date(agreement.investor_signed_at).toLocaleDateString()}
                </p>
              </div>
            )}
          </div>

          <div className="mt-6">
            <button
              onClick={() =>
                router.push(
                  `/financial-hub/agreements/${transaction.subscription_agreement}`,
                )
              }
              className="px-6 py-3 bg-blue-600 text-white font-semibold rounded-lg hover:bg-blue-700 transition-colors inline-flex items-center gap-2"
            >
              View Agreement Details
              <ExternalLink className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Company & Financing Information */}
        <div className="bg-white dark:bg-slate-800 rounded-xl shadow-md p-6">
          <h2 className="text-2xl font-bold text-slate-900 dark:text-white mb-6 flex items-center gap-2">
            <Building2 className="w-6 h-6 text-slate-600 dark:text-slate-400" />
            Company & Financing Information
          </h2>

          <div className="grid md:grid-cols-2 gap-6">
            <div>
              <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                Company Name
              </p>
              <p className="text-lg font-semibold text-slate-900 dark:text-white">
                {transaction.company_name}
              </p>
            </div>

            {agreement?.company.ticker_symbol && (
              <div>
                <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                  Ticker Symbol
                </p>
                <p className="text-lg font-semibold text-slate-900 dark:text-white">
                  {agreement.company.ticker_symbol}
                </p>
              </div>
            )}

            <div>
              <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                Financing Round
              </p>
              <p className="text-lg font-semibold text-slate-900 dark:text-white">
                #{transaction.financing}
              </p>
            </div>

            {pricePerShare && (
              <div>
                <p className="text-sm text-slate-500 dark:text-slate-400 mb-1">
                  Price Per Share
                </p>
                <p className="text-lg font-semibold text-slate-900 dark:text-white">
                  ${parseFloat(pricePerShare).toFixed(2)}
                </p>
              </div>
            )}
          </div>

          <div className="mt-6">
            <button
              onClick={() =>
                router.push(
                  companyHref(
                    agreement?.company ?? {
                      id: transaction.company_id,
                      name: transaction.company_name,
                    },
                  ),
                )
              }
              className="px-6 py-3 bg-slate-600 text-white font-semibold rounded-lg hover:bg-slate-700 transition-colors inline-flex items-center gap-2"
            >
              View Company Profile
              <ExternalLink className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Status Timeline */}
        {transaction.status === "completed" && (
          <div className="mt-6 bg-green-50 dark:bg-green-900/20 border border-green-200 dark:border-green-800 rounded-xl p-6">
            <div className="flex items-start gap-4">
              <CheckCircle className="w-8 h-8 text-green-600 dark:text-green-400 mt-1 flex-shrink-0" />
              <div>
                <h3 className="text-lg font-semibold text-green-900 dark:text-green-100 mb-2">
                  Transaction Completed
                </h3>
                <p className="text-green-800 dark:text-green-200">
                  This transaction has been successfully processed and
                  completed. All funds have been transferred and recorded.
                </p>
              </div>
            </div>
          </div>
        )}

        {PENDING_STATUSES.includes(transaction.status) && (
          <div className="mt-6 bg-yellow-50 dark:bg-yellow-900/20 border border-yellow-200 dark:border-yellow-800 rounded-xl p-6">
            <div className="flex items-start gap-4">
              <Clock className="w-8 h-8 text-yellow-600 dark:text-yellow-400 mt-1 flex-shrink-0" />
              <div>
                <h3 className="text-lg font-semibold text-yellow-900 dark:text-yellow-100 mb-2">
                  Transaction Pending
                </h3>
                <p className="text-yellow-800 dark:text-yellow-200">
                  This transaction is awaiting processing. It will be completed
                  once the payment is verified and funds are transferred.
                </p>
              </div>
            </div>
          </div>
        )}

        {transaction.status === "failed" && (
          <div className="mt-6 bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 rounded-xl p-6">
            <div className="flex items-start gap-4">
              <AlertCircle className="w-8 h-8 text-red-600 dark:text-red-400 mt-1 flex-shrink-0" />
              <div>
                <h3 className="text-lg font-semibold text-red-900 dark:text-red-100 mb-2">
                  Transaction Failed
                </h3>
                <p className="text-red-800 dark:text-red-200">
                  This transaction could not be completed. Please contact
                  support for assistance or try submitting a new transaction.
                </p>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
