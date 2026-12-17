// TEMPORARY — platform-admin page for small live Razorpay test payments (₹1, a fraction of a
// dollar). Grants nothing. Remove with the /api/admin/payment-test routes once testing is done.
import { useState } from "react";
import { post } from "../api";
import { loadCheckout, type RazorpayFailure, type RazorpaySuccess } from "../checkout";

type Currency = "INR" | "USD";
interface TestOrder { key_id: string; order_id: string; amount: number; currency: Currency; prefill: { email?: string } }
interface TestResult { payment_id: string; status: string; amount: number; currency: string; method?: string; international?: boolean }
interface LogLine { at: string; ok: boolean; text: string }

function TestRow({ currency, start, title, hint, onLog }: {
  currency: Currency; start: string; title: string; hint: string; onLog: (ok: boolean, text: string) => void;
}) {
  const [amount, setAmount] = useState(start);
  const [busy, setBusy] = useState(false);
  const sym = currency === "INR" ? "₹" : "$";

  async function pay() {
    const minor = Math.round(Number(amount) * 100);
    if (!Number.isFinite(minor) || minor < 1) { onLog(false, `${currency}: enter an amount.`); return; }
    setBusy(true);
    try {
      const order = await post<TestOrder>("/api/admin/payment-test/order", { currency, amount_minor: minor });
      onLog(true, `${currency}: order ${order.order_id} created for ${sym}${(minor / 100).toFixed(2)}`);
      await loadCheckout();
      const rzp = new window.Razorpay!({
        key: order.key_id, order_id: order.order_id, amount: order.amount, currency: order.currency,
        name: "PublishPDF", description: `Test payment ${sym}${(minor / 100).toFixed(2)}`, prefill: order.prefill,
        notes: { product: "publishpdf", purpose: "platform admin payment test" },
        handler: (r: RazorpaySuccess) => {
          post<TestResult>("/api/admin/payment-test/verify", r)
            .then((v) => onLog(v.status === "captured",
              `${currency}: payment ${v.payment_id} → ${v.status} (${v.method ?? "?"}${v.international ? ", international card" : ""}), ${v.amount / 100} ${v.currency}`))
            .catch((e: Error) => onLog(false, `${currency}: verify failed — ${e.message}`))
            .finally(() => setBusy(false));
        },
        modal: { ondismiss: () => { onLog(false, `${currency}: checkout closed without paying.`); setBusy(false); } },
      });
      rzp.on("payment.failed", (r: RazorpayFailure) =>
        onLog(false, `${currency}: payment failed — ${r.error?.description ?? "unknown"} (${r.error?.code ?? ""}/${r.error?.reason ?? ""})`));
      rzp.open();
    } catch (e) {
      onLog(false, `${currency}: ${(e as Error).message}`);
      setBusy(false);
    }
  }

  return (
    <section className="card" style={{ marginBottom: 16 }}>
      <h2>{title}</h2>
      <p className="muted">{hint}</p>
      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <span>{sym}</span>
        <input type="number" step="0.01" min="0.01" max="5" value={amount} onChange={(e) => setAmount(e.target.value)} style={{ width: 110 }} />
        <span className="muted">{currency}</span>
        <button className="primary" onClick={pay} disabled={busy}>{busy ? "Working…" : `Pay ${sym}${amount || "0"}`}</button>
      </div>
    </section>
  );
}

export default function AdminPaymentTest() {
  const [log, setLog] = useState<LogLine[]>([]);
  const onLog = (ok: boolean, text: string) => setLog((l) => [{ at: new Date().toLocaleTimeString(), ok, text }, ...l]);
  return (
    <>
      <h1>Payment test <small className="muted">(temporary · platform admin only)</small></h1>
      <p className="muted">
        Live Razorpay charges for small amounts. Nothing is added to any workspace. Refund from the Razorpay dashboard if
        needed. USD needs a card issued outside India; if Razorpay refuses an amount, its reason appears below.
      </p>
      <TestRow currency="INR" start="1" title="₹1 INR payment" hint="UPI, card or net banking in rupees." onLog={onLog} />
      <TestRow currency="USD" start="0.50" title="Fraction of a dollar (USD)" hint="International card. Change the amount to find Razorpay's minimum." onLog={onLog} />
      <section className="card">
        <h2>Results</h2>
        {log.length === 0 && <p className="muted">Nothing yet.</p>}
        {log.map((l, i) => (
          <div key={i} style={{ fontFamily: "monospace", fontSize: 13, color: l.ok ? "#15803d" : "#b91c1c" }}>{l.at} · {l.text}</div>
        ))}
      </section>
    </>
  );
}
