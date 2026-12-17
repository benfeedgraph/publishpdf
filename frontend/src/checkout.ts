import { post } from "./api";

/** Razorpay Checkout.js, as its docs describe it (only what PublishPDF uses). */
export interface RazorpayFailure { error: { code?: string; description?: string; reason?: string; metadata?: { order_id?: string; payment_id?: string } } }
export interface RazorpaySuccess { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string }
interface RazorpayCheckout { open(): void; on(event: "payment.failed", cb: (r: RazorpayFailure) => void): void }
declare global { interface Window { Razorpay?: new (options: Record<string, unknown>) => RazorpayCheckout } }

/** An order the server opened (plan month or credit pack): priced by the server, never here. */
export interface Order {
  key_id: string; order_id: string; amount: number; currency: string; kind?: "plan" | "credits"; plan?: string;
  credits?: number; name: string; description: string; prefill: { email?: string; name?: string };
  customer_id?: string; remember_customer?: boolean;
}

const CHECKOUT_JS = "https://checkout.razorpay.com/v1/checkout.js";
let checkoutLoading: Promise<void> | null = null;
export function loadCheckout(): Promise<void> {
  if (window.Razorpay) return Promise.resolve();
  checkoutLoading ??= new Promise<void>((resolve, reject) => {
    const s = document.createElement("script");
    s.src = CHECKOUT_JS;
    s.async = true;
    s.onload = () => (window.Razorpay ? resolve() : reject(new Error("no Razorpay")));
    s.onerror = () => { checkoutLoading = null; s.remove(); reject(new Error("checkout.js did not load")); };
    document.head.appendChild(s);
  });
  return checkoutLoading;
}

export const CHECKOUT_DID_NOT_LOAD = "Razorpay's checkout didn't load, so nothing was charged. Check your connection and try again.";
export const checkoutLoadError = (m: string) => m === "checkout.js did not load" || m === "no Razorpay";

/** Options for Checkout.js from a server order: the workspace's Razorpay customer (nothing is
 * saved for next time) and the dashboard's accent colour. */
export function checkoutOptions(order: Order): Record<string, unknown> {
  const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim();
  return {
    key: order.key_id, amount: order.amount, currency: order.currency, order_id: order.order_id,
    name: order.name, description: order.description, prefill: order.prefill,
    notes: { product: "publishpdf" }, // matches the server's PRODUCT_NOTE (backend/app/payments.py)
    ...(order.customer_id ? { customer_id: order.customer_id, remember_customer: order.remember_customer ?? false } : {}),
    ...(accent ? { theme: { color: accent } } : {}),
  };
}

/** Razorpay refused the payment for its currency or because the card is international, not for
 * funds or the bank. PublishPDF charges in rupees, so this is a card issued outside India that the
 * shared Razorpay account (also FeedGraph's) did not accept for a rupee charge. */
export function isCurrencyRefusal(r: RazorpayFailure | null | undefined): boolean {
  const text = `${r?.error?.description ?? ""} ${r?.error?.reason ?? ""}`.toLowerCase();
  return /currency|international_transaction|international card|international transaction/.test(text);
}

export const CURRENCY_REFUSED =
  "PublishPDF charges in Indian rupees, and Razorpay didn't accept this card for a rupee payment. Pay with a card " +
  "issued in India, UPI or net banking, or write to support@intelidex.ai to pay from outside India.";

/** What to tell the client when Checkout reports a failed payment: Razorpay's reason, in plain words. */
export function failureReason(r: RazorpayFailure | null | undefined): string {
  return isCurrencyRefusal(r) ? CURRENCY_REFUSED : (r?.error?.description ?? "");
}

/** Open Checkout for a server order. The server is told what happened: the signed result
 * (verified there, counted once), a failure with Razorpay's reason, or a close without paying.
 * `closed` says whether a failure came first (its message is already shown). */
export async function payOrder<T>(base: string, order: Order, on: {
  paid: (out: T) => void; failed: (why: string) => void; closed: (afterFailure: boolean) => void; error: (message: string) => void;
}): Promise<void> {
  try {
    await loadCheckout();
  } catch (e) {
    on.error(checkoutLoadError((e as Error).message) ? CHECKOUT_DID_NOT_LOAD : (e as Error).message);
    return;
  }
  let failed = false;
  const rzp = new window.Razorpay!({
    ...checkoutOptions(order),
    handler: (r: RazorpaySuccess) => {
      post<T>(`${base}/billing/checkout/verify`, r).then(on.paid, (e: Error) => on.error(e.message));
    },
    modal: {
      ondismiss: () => {
        if (failed) { on.closed(true); return; }
        post(`${base}/billing/checkout/closed`, { razorpay_order_id: order.order_id }).catch(() => undefined)
          .finally(() => on.closed(false));
      },
    },
  });
  rzp.on("payment.failed", (r) => {
    failed = true;
    on.failed(failureReason(r));
    post(`${base}/billing/checkout/failed`, {
      razorpay_order_id: r.error?.metadata?.order_id ?? order.order_id,
      razorpay_payment_id: r.error?.metadata?.payment_id, description: r.error?.description || undefined,
    }).catch(() => undefined);
  });
  rzp.open();
}
