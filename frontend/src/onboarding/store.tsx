/* Onboarding state: what a person has seen, kept per user in this browser (localStorage). A backend
 * flag can replace `load`/`save` later without touching the components. */
import { useQuery } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, type Report } from "../api";
import { cachedReports, rememberReports } from "../session";

export interface OnboardingState {
  welcomed?: boolean;          // the welcome popup was answered (tour or skip)
  tourDone?: boolean;          // the dashboard tour was finished or skipped
  reportTourDone?: boolean;    // the short tour inside a report was finished or skipped
  checklistHidden?: boolean;   // "Hide checklist"
  celebrated?: boolean;        // the all-done celebration was shown
  firstKind?: string;          // the answer to "What are you publishing first?"
}
export type TourName = "dashboard" | "report";

const key = (uid: string) => `ppdf:onboarding:v1:${uid}`;
function load(uid: string): OnboardingState {
  try { return JSON.parse(localStorage.getItem(key(uid)) ?? "{}") as OnboardingState; } catch { return {}; }
}
function save(uid: string, s: OnboardingState) {
  try { localStorage.setItem(key(uid), JSON.stringify(s)); } catch { /* private mode: lasts for this visit */ }
}

/** The reports list, shared with the Reports page (same query key, same cache). */
export function useReports(tenantId: string | undefined) {
  return useQuery({
    queryKey: ["reports", tenantId],
    queryFn: async () => {
      const data = await api<{ reports: Report[] }>(`/api/tenants/${tenantId}/reports`);
      rememberReports(tenantId, data);
      return data;
    },
    enabled: !!tenantId,
    // Last visit's list shows at once; it's marked stale so the server is asked right away.
    initialData: () => cachedReports<{ reports: Report[] }>(tenantId),
    initialDataUpdatedAt: 0,
    refetchInterval: (q) => (q.state.data?.reports.some((r) => r.status === "Processing") ? 2500 : false),
  });
}

interface Ctx {
  state: OnboardingState;
  update: (patch: Partial<OnboardingState>) => void;
  tour: TourName | null;
  startTour: (t: TourName) => void;
  endTour: (t: TourName) => void;
  welcomeOpen: boolean;
  openWelcome: () => void;
  closeWelcome: () => void;
  checklistOpen: boolean;
  setChecklistOpen: (o: boolean) => void;
  reset: () => void;
}
const OnboardingCtx = createContext<Ctx | null>(null);
export const useOnboarding = () => useContext(OnboardingCtx);

export function OnboardingProvider({ userId, children }: { userId: string; children: ReactNode }) {
  const [state, setState] = useState<OnboardingState>(() => load(userId));
  const [tour, setTour] = useState<TourName | null>(null);
  const [welcomeOpen, setWelcomeOpen] = useState(false);
  const [checklistOpen, setChecklistOpen] = useState(false);
  useEffect(() => { setState(load(userId)); }, [userId]);
  const update = useCallback((patch: Partial<OnboardingState>) => setState((s) => { const n = { ...s, ...patch }; save(userId, n); return n; }), [userId]);
  const startTour = useCallback((t: TourName) => { setWelcomeOpen(false); setChecklistOpen(false); setTour(t); }, []);
  const endTour = useCallback((t: TourName) => { setTour(null); update(t === "dashboard" ? { tourDone: true, welcomed: true } : { reportTourDone: true }); }, [update]);
  const reset = useCallback(() => { save(userId, {}); setState({}); }, [userId]);
  const openWelcome = useCallback(() => setWelcomeOpen(true), []);
  const closeWelcome = useCallback(() => { setWelcomeOpen(false); update({ welcomed: true }); }, [update]);
  const value = useMemo<Ctx>(() => ({
    state, update, tour, startTour, endTour, welcomeOpen, openWelcome, closeWelcome, checklistOpen, setChecklistOpen, reset,
  }), [state, update, tour, startTour, endTour, welcomeOpen, openWelcome, closeWelcome, checklistOpen, reset]);
  return <OnboardingCtx.Provider value={value}>{children}</OnboardingCtx.Provider>;
}

export const reducedMotion = () => typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
