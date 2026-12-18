import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, put } from "../api";
import { type AdminPlanDef, type AdminWorkspace } from "../adminAccounts";
import { Button } from "./Spinner";

export const usePlanDefs = () =>
  useQuery({ queryKey: ["admin-plans"], queryFn: () => api<{ plans: AdminPlanDef[] }>("/api/admin/plans"), staleTime: 300_000 });

/** Every admin view that shows a workspace's plan: refreshed after a plan changes. */
export function useRefreshAdmin() {
  const qc = useQueryClient();
  return () => {
    for (const key of ["admin-accounts", "admin-overview", "admin-tenants", "admin-tenant"]) qc.invalidateQueries({ queryKey: [key] });
  };
}

/** Put a workspace on a plan (PUT /api/admin/tenants/{id}/plan, the same as its own admin page).
 *  An assigned plan runs until it is changed; nobody is charged. */
export default function AdminPlanPicker({ workspace, onDone }: { workspace: AdminWorkspace; onDone?: () => void }) {
  const plans = usePlanDefs();
  const refresh = useRefreshAdmin();
  const [key, setKey] = useState(workspace.requested ?? (workspace.plan && workspace.plan !== "free" ? workspace.plan : "starter"));
  const [custom, setCustom] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const chosen = plans.data?.plans.find((p) => p.key === key);
  const customN = custom.trim() === "" ? null : Number(custom);
  const customOk = customN === null || (Number.isInteger(customN) && customN >= 0);
  const save = useMutation({
    mutationFn: () => put(`/api/admin/tenants/${workspace.id}/plan`, { plan: key, monthly_credits: chosen?.credits === null ? customN : null }),
    onSuccess: () => { setMsg(null); refresh(); onDone?.(); },
    onError: (e: Error) => setMsg(e.message),
  });
  if (!plans.data) return <span className="muted small">Loading plans…</span>;
  const members = workspace.members > 1 ? ` It applies to all ${workspace.members} members of ${workspace.name}.` : "";
  return (
    <form className="toolbar" style={{ gap: 8, flexWrap: "wrap" }}
      onSubmit={(e) => {
        e.preventDefault();
        if (!customOk) return;
        if (window.confirm(`Put ${workspace.name} on the ${chosen?.name ?? key} plan?${members} It runs until you change it, and nobody is charged.`)) save.mutate();
      }}>
      <label className="sr-only" htmlFor={`plan-${workspace.id}`}>Plan for {workspace.name}</label>
      <select id={`plan-${workspace.id}`} value={key} onChange={(e) => { setKey(e.target.value); setMsg(null); }}>
        {plans.data.plans.map((p) => (
          <option key={p.key} value={p.key}>
            {p.name}{p.credits !== null ? ` · ${p.credits.toLocaleString()} credits/month` : " · custom credits"}
            {p.price_inr_month ? ` · ₹${p.price_inr_month.toLocaleString("en-IN")}/month` : ""}
            {p.key === workspace.plan ? " (current)" : ""}
          </option>
        ))}
      </select>
      {chosen?.credits === null && (
        <input aria-label="Monthly credits" inputMode="numeric" placeholder="No limit" value={custom} style={{ width: 110 }}
          aria-invalid={!customOk} onChange={(e) => setCustom(e.target.value)} />
      )}
      <Button className="primary" disabled={!customOk} busy={save.isPending} busyLabel="Saving the plan">Save plan</Button>
      {onDone && <Button type="button" className="link" onClick={onDone}>Cancel</Button>}
      {!customOk && <span className="error small">Whole number, 0 or more.</span>}
      {msg && <span className="error small" role="alert">{msg}</span>}
    </form>
  );
}
