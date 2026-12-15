/* The business details and the list of policy pages (terms, privacy, refunds, delivery, contact)
 * that a payment gateway such as Razorpay checks for on the website before it accepts payments.
 * Every page reads the company's details from BUSINESS, so they are changed here once. */

export interface Business {
  /** The legal entity that sells PublishPDF and is named on invoices. */
  legalName: string;
  brand: string;
  website: string;
  /** Registered office, one line per entry. */
  address: string[];
  supportEmail: string;
  phone: string;
  /** When someone answers, in the time zone named. */
  hours: string;
  /** The city whose courts the Terms name. */
  jurisdiction: string;
  /** Grievance Officer (IT Rules 2011, DPDP Act 2023): a named person and an email. */
  grievanceOfficer: { name: string; email: string };
  /** When these policies last changed, as shown on every page. */
  updated: string;
}

// TODO before going live: replace every value marked FILL IN with the company's real details.
// Razorpay compares them with the KYC documents, so they must match exactly.
export const BUSINESS: Business = {
  legalName: "Intelidex AI Private Limited",
  brand: "PublishPDF",
  website: "https://publishpdf.ai",
  address: ["FILL IN: registered office, line 1", "FILL IN: city, state, PIN code", "India"],
  supportEmail: "support@publishpdf.ai",
  phone: "FILL IN: +91 phone number",
  hours: "Monday to Friday, 10:00 to 18:00 IST, except public holidays",
  jurisdiction: "FILL IN: city",
  grievanceOfficer: { name: "FILL IN: officer's name", email: "grievance@publishpdf.ai" },
  updated: "15 December 2026",
};

/** How long after a payment a refund can be asked for, and how long one takes to arrive. */
export const REFUND_TERMS = { requestDays: 7, processingDays: "5–7 working days" };

export type LegalKey = "terms" | "privacy" | "refunds" | "shipping" | "contact";

export interface LegalPage {
  key: LegalKey;
  path: string;
  /** The page heading and the footer link. */
  title: string;
  /** The <meta name="description"> of the prerendered page. */
  description: string;
}

export const LEGAL_PAGES: LegalPage[] = [
  { key: "terms", path: "/legal/terms", title: "Terms and Conditions",
    description: "The terms for using PublishPDF: accounts, plans and payment, your content, acceptable use and liability." },
  { key: "privacy", path: "/legal/privacy", title: "Privacy Policy",
    description: "What PublishPDF collects, why, who processes it, how long it is kept and how to reach our Grievance Officer." },
  { key: "refunds", path: "/legal/refunds", title: "Cancellation and Refund Policy",
    description: "How to cancel a PublishPDF plan, when a payment is refunded and how long a refund takes." },
  { key: "shipping", path: "/legal/shipping", title: "Shipping and Delivery Policy",
    description: "PublishPDF is an online service: nothing is shipped. How and when a plan or top-up is delivered after payment." },
  { key: "contact", path: "/contact", title: "Contact us",
    description: "How to reach PublishPDF for support, billing, refunds and privacy requests." },
];

export const legalPage = (key: LegalKey): LegalPage => LEGAL_PAGES.find((p) => p.key === key)!;

/** The legal page at an address, if it is one (a trailing slash is allowed). */
export const legalPageAt = (pathname: string): LegalPage | undefined => {
  const path = pathname.length > 1 && pathname.endsWith("/") ? pathname.slice(0, -1) : pathname;
  return LEGAL_PAGES.find((p) => p.path === path);
};
