/* "Choose how to pay": one row per payment method with its icon, name, a short description and a
 * radio, like a store's "Select a payment method". Razorpay (cards, UPI, net banking, wallets) is
 * the one that works; paying by credit or debit card directly is shown as coming soon and can't
 * be picked. */
import { type ReactNode, useId } from "react";
import { IconCard, IconWallet } from "./Icons";

export type PayMethod = "razorpay";
interface Option { key: string; name: string; detail: string; icon: ReactNode; soon?: boolean }

export const PAY_METHODS: Option[] = [
  { key: "razorpay", name: "Razorpay", detail: "Cards, UPI, net banking, wallets", icon: <IconWallet /> },
  { key: "credit_card", name: "Credit card", detail: "Pay with your credit card directly", icon: <IconCard />, soon: true },
  { key: "debit_card", name: "Debit card", detail: "Pay with your debit card directly", icon: <IconCard />, soon: true },
];

export function PayMethodChooser({ value, onChange, disabled }: {
  value: PayMethod | null; onChange: (m: PayMethod) => void; disabled?: boolean;
}) {
  const group = useId();
  return (
    <fieldset className="bp-paymethods" disabled={disabled}>
      <legend>Choose how to pay</legend>
      {PAY_METHODS.map((m) => {
        const on = !m.soon && value === m.key;
        return (
          <label key={m.key} className={`bp-paymethod${on ? " on" : ""}${m.soon ? " soon" : ""}`}>
            <input type="radio" name={group} value={m.key} checked={on} disabled={m.soon}
              onChange={() => { if (!m.soon) onChange(m.key as PayMethod); }} />
            <span className="bp-method-icon" aria-hidden>{m.icon}</span>
            <span className="bp-paymethod-text">
              <span className="bp-paymethod-name">{m.name}</span>
              <span className="muted small">{m.detail}</span>
            </span>
            {m.soon && <span className="bp-pill">Coming soon</span>}
          </label>
        );
      })}
    </fieldset>
  );
}
