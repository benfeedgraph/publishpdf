/* Line icons drawn for PublishPDF on a 24px grid: one 1.6px stroke, rounded ends, no fills
 * except a few small solid details. Each sidebar page has its own shape (a stack of report
 * pages, a swatch book, a usage gauge, plan tiers, a receipt, sliders), and every icon takes
 * its colour from the surrounding text. */
import type { ReactNode } from "react";

type P = { size?: number };
const svg = (children: ReactNode, size = 18, stroke = 1.6) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={stroke}
    strokeLinecap="round" strokeLinejoin="round" aria-hidden className="ico">{children}</svg>
);
/** A small solid detail (a dot, a pivot, a bead). */
const Dot = ({ cx, cy, r = 1.15 }: { cx: number; cy: number; r?: number }) => <circle cx={cx} cy={cy} r={r} fill="currentColor" stroke="none" />;

/** Reports: a report on top of the one before it. */
export const IconReports = ({ size = 18 }: P) => svg(<>
  <path d="M8.5 3H17a2 2 0 0 1 2 2v12.5" />
  <rect x="5" y="6" width="11" height="15" rx="2" />
  <path d="M8 11h5M8 14.5h5M8 18h2.5" /></>, size);
/** One PDF page, corner folded. */
export const IconDocument = ({ size = 18 }: P) => svg(<>
  <path d="M13.5 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8.5z" />
  <path d="M13.5 3v5.5H19M8.5 13h7M8.5 16.5h4.5" /></>, size);
/** Brand & design: a swatch book fanned open. */
export const IconDesign = ({ size = 18 }: P) => svg(<>
  <rect x="3" y="3" width="7" height="18" rx="2" />
  <path d="M10 7.6 13.4 4.2a2 2 0 0 1 2.8 0l2.4 2.4a2 2 0 0 1 0 2.8L10 18" />
  <path d="M10 21h9a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2h-2.6" />
  <Dot cx={6.5} cy={17} /></>, size);
/** Domain: an address bar over the world. */
export const IconGlobe = ({ size = 18 }: P) => svg(<>
  <circle cx="12" cy="12" r="9" />
  <path d="M3.5 9h17M3.5 15h17" />
  <path d="M12 3c2.4 2.5 3.6 5.5 3.6 9s-1.2 6.5-3.6 9c-2.4-2.5-3.6-5.5-3.6-9S9.6 5.5 12 3z" /></>, size);
/** Analytics: three columns on a baseline. */
export const IconChart = ({ size = 18 }: P) => svg(<>
  <path d="M3.5 20.5h17" />
  <rect x="5.5" y="11" width="3" height="6.5" rx="1" />
  <rect x="10.5" y="5.5" width="3" height="12" rx="1" />
  <rect x="15.5" y="8.5" width="3" height="9" rx="1" /></>, size);
/** Team: two people, one behind. */
export const IconUsers = ({ size = 18 }: P) => svg(<>
  <circle cx="9" cy="8" r="3.5" />
  <path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6" />
  <path d="M15.5 4.7a3.5 3.5 0 0 1 0 6.6M17.5 14.4c2 .8 3.5 2.9 3.5 5.6" /></>, size);
/** Usage: a gauge with its needle. */
export const IconGauge = ({ size = 18 }: P) => svg(<>
  <path d="M4.2 17.5a8.5 8.5 0 1 1 15.6 0" />
  <path d="M12 14.5 15.6 9.8" />
  <path d="M7 12.5h.01M8.5 8.5h.01M12 7h.01" strokeWidth={2.2} />
  <Dot cx={12} cy={14.5} r={1.7} /></>, size);
/** Plans: three tiers, stacked. */
export const IconLayers = ({ size = 18 }: P) => svg(<>
  <path d="M12 3.5 3.5 8 12 12.5 20.5 8z" />
  <path d="M3.5 12 12 16.5 20.5 12" />
  <path d="M3.5 16 12 20.5 20.5 16" /></>, size);
/** Billing: a torn-off receipt. */
export const IconReceipt = ({ size = 18 }: P) => svg(<>
  <path d="M6 3h12v18l-2-1.4-2 1.4-2-1.4-2 1.4-2-1.4L6 21z" />
  <path d="M9 7.5h6M9 11h6M9 14.5h3.5" /></>, size);
/** Settings: two sliders. */
export const IconSliders = ({ size = 18 }: P) => svg(<>
  <path d="M4 7.5h8.5M17.5 7.5H20M4 16.5h2.5M11.5 16.5H20" />
  <circle cx="15" cy="7.5" r="2.5" /><circle cx="9" cy="16.5" r="2.5" /></>, size);
/** Kept for older imports: the settings sliders. */
export const IconGear = IconSliders;
/** Audit log: a clock turning back. */
export const IconHistory = ({ size = 18 }: P) => svg(<>
  <path d="M3.6 12.5A8.5 8.5 0 1 0 6 6" />
  <path d="M3.5 3.5V8H8" />
  <path d="M12 7.5V12l3 2" /></>, size);
export const IconShield = ({ size = 18 }: P) => svg(<>
  <path d="M12 3 19.5 6v5.6c0 4.5-3.1 8.2-7.5 9.4-4.4-1.2-7.5-4.9-7.5-9.4V6z" />
  <path d="m9 12 2.2 2.2L15.2 10" /></>, size);
/** Job queue: rows waiting their turn. */
export const IconList = ({ size = 18 }: P) => svg(<>
  <path d="M9 6.5h11M9 12h11M9 17.5h7" />
  <Dot cx={4.8} cy={6.5} /><Dot cx={4.8} cy={12} /><Dot cx={4.8} cy={17.5} /></>, size);
export const IconBuilding = ({ size = 18 }: P) => svg(<>
  <path d="M3 21h18M5 21V5a2 2 0 0 1 2-2h6a2 2 0 0 1 2 2v16M15 9h2.5a2 2 0 0 1 2 2v10" />
  <path d="M8.5 7.5h3M8.5 11h3M8.5 14.5h3" /></>, size);
export const IconUpload = ({ size = 26 }: P) => svg(<>
  <path d="M12 15V4M7.5 8.5 12 4l4.5 4.5" />
  <path d="M4 14.5V18a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3.5" /></>, size);
export const IconSidebar = ({ size = 18 }: P) => svg(<><rect x="3" y="4" width="18" height="16" rx="2.5" /><path d="M9 4v16" /></>, size);
export const IconCheck = ({ size = 18 }: P) => svg(<path d="M20 6.5 9.5 17 4 11.5" />, size, 2);
export const IconLock = ({ size = 18 }: P) => svg(<>
  <rect x="5" y="10.5" width="14" height="10" rx="2.5" /><path d="M8.5 10.5V7.5a3.5 3.5 0 0 1 7 0v3" /><path d="M12 14.5v2.5" />
</>, size);
export const IconCheckCircle = ({ size = 18 }: P) => svg(<>
  <circle cx="12" cy="12" r="9" /><path d="m8.2 12.4 2.6 2.6 5-5.2" /></>, size);
export const IconAlert = ({ size = 18 }: P) => svg(<>
  <circle cx="12" cy="12" r="9" /><path d="M12 7.5v5.2" /><Dot cx={12} cy={16.2} /></>, size);
export const IconClose = ({ size = 16 }: P) => svg(<path d="M6 6l12 12M18 6 6 18" />, size, 2);
/** AI features: a four-point spark, with a smaller one beside it. */
export const IconSparkle = ({ size = 18 }: P) => svg(<>
  <path d="M10 3.5c.5 3.6 2.4 5.5 6 6-3.6.5-5.5 2.4-6 6-.5-3.6-2.4-5.5-6-6 3.6-.5 5.5-2.4 6-6z" />
  <path d="M18 14.5c.2 1.5 1 2.3 2.5 2.5-1.5.2-2.3 1-2.5 2.5-.2-1.5-1-2.3-2.5-2.5 1.5-.2 2.3-1 2.5-2.5z" /></>, size);
export const IconLogout = ({ size = 18 }: P) => svg(<>
  <path d="M10 4H6.5A2.5 2.5 0 0 0 4 6.5v11A2.5 2.5 0 0 0 6.5 20H10" />
  <path d="M15 16l4-4-4-4M19 12H9.5" /></>, size);
export const IconCalendar = ({ size = 16 }: P) => svg(<>
  <rect x="3.5" y="5" width="17" height="15.5" rx="2.5" /><path d="M3.5 9.5h17M8 3v4M16 3v4" /></>, size);
export const IconDownload = ({ size = 16 }: P) => svg(<path d="M12 4v11M7 10l5 5 5-5M5 20h14" />, size);
export const IconCard = ({ size = 18 }: P) => svg(<>
  <rect x="3" y="5.5" width="18" height="13" rx="2.5" /><path d="M3 10h18M7 14.5h4" /></>, size);
/** UPI: a phone with a tick. */
export const IconPhonePay = ({ size = 18 }: P) => svg(<>
  <rect x="6.5" y="2.5" width="11" height="19" rx="2.5" /><path d="m9.5 12 1.8 1.8L14.5 10.5M11 18.5h2" /></>, size);
/** Netbanking, mandates: a bank. */
export const IconBank = ({ size = 18 }: P) => svg(<>
  <path d="M3.5 9 12 4l8.5 5M5 20.5h14M6.5 11v6.5M10.5 11v6.5M13.5 11v6.5M17.5 11v6.5" /></>, size);
export const IconChevronRight = ({ size = 16 }: P) => svg(<path d="m9 6 6 6-6 6" />, size, 2);
export const IconMore = ({ size = 18 }: P) => svg(<>
  <Dot cx={5} cy={12} r={1.5} /><Dot cx={12} cy={12} r={1.5} /><Dot cx={19} cy={12} r={1.5} /></>, size);
export const IconPlus = ({ size = 16 }: P) => svg(<path d="M12 5v14M5 12h14" />, size, 2);
export const IconPencil = ({ size = 16 }: P) => svg(<>
  <path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16z" /><path d="m13.5 6.5 4 4" /></>, size);
/** Light theme: a sun. */
export const IconSun = ({ size = 18 }: P) => svg(<>
  <circle cx="12" cy="12" r="4" />
  <path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4" /></>, size);
/** Dark theme: a crescent moon. */
export const IconMoon = ({ size = 18 }: P) => svg(<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" />, size);
/** Follow the device's theme: a monitor on its stand. */
export const IconMonitor = ({ size = 18 }: P) => svg(<>
  <rect x="3" y="4" width="18" height="12.5" rx="2.5" /><path d="M9 20.5h6M12 16.5v4" /></>, size);
