// The upload form's Currency and Reporting unit boxes: the same checks the server makes
// (backend/app/extraction/tokens.py parse_reporting_unit, reports.validate_metadata), run as
// the person types so a bad value is caught before "Next", not at the last step.

/** Active ISO 4217 currency codes. */
export const ISO_CURRENCIES = new Set(`
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD
CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD
GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT
LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR
NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SLL SOS SRD
SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UZS VES VND VUV WST XAF XCD
XCG XOF XPF YER ZAR ZMW ZWG ZWL`.split(/\s+/).filter(Boolean));

const SIGNS: Record<string, string> = { "₹": "INR", "rs": "INR", "rs.": "INR", "us$": "USD", "$": "USD", "€": "EUR", "£": "GBP" };
const UNIT_FIELD = /^\s*(?:(₹|Rs\.?|US\$|\$|€|£|[A-Za-z]{3})\s*)?(?:in\s+)?(crores?|cr\.?|lakhs?|lacs?|millions?|mn|billions?|bn|thousands?|'000)\s*$/i;

/** Why the Currency box can't be used, or null when it's a real currency code. */
export function currencyError(value: string): string | null {
  const cur = value.trim().toUpperCase();
  if (!cur) return null;                                   // (empty: the box is required)
  if (!/^[A-Z]{3}$/.test(cur)) return "Currency must be a 3-letter code like INR or USD.";
  if (!ISO_CURRENCIES.has(cur)) return `${cur} isn't a currency code. Use one like INR, USD or EUR.`;
  return null;
}

/** Why the Reporting unit box can't be used, or null when it reads as "<currency> <scale>". */
export function unitError(value: string, currency: string): string | null {
  if (!value.trim()) return null;
  const m = UNIT_FIELD.exec(value);
  if (!m) return "Enter a currency and a scale, e.g. ₹ crore, ₹ lakh or USD million.";
  if (m[1]) {
    const code = SIGNS[m[1].toLowerCase()] ?? m[1].toUpperCase();
    if (!ISO_CURRENCIES.has(code)) return "Enter a currency and a scale, e.g. ₹ crore, ₹ lakh or USD million.";
    const cur = currency.trim().toUpperCase();
    if (cur && !currencyError(cur) && code !== cur) return `This unit is in ${code}, but the currency is ${cur}. Make them match.`;
  }
  return null;
}

/** Ready-made units for the Reporting unit box's suggestions, in the chosen currency. */
export function unitSuggestions(currency: string): string[] {
  const cur = currency.trim().toUpperCase();
  const sign = cur === "INR" ? "₹" : cur && !currencyError(cur) ? cur : "";
  const scales = cur === "INR" || !cur ? ["crore", "lakh", "million", "billion", "thousand"] : ["million", "billion", "thousand"];
  return scales.map((s) => `${sign} ${s}`.trim());
}

/** The workspace's reports of the same year, period and report type as the form's: the PDF
 * can be made the next version of one of them (a corrected copy) instead of a page of its own.
 * `year`: the year the Year box was read as (the server's reading); unknown, nothing matches. */
export function samePeriodReports<R extends { fiscal_year: number; period: string; report_type: string }>(
  reports: R[], year: number | undefined, period: string, reportType: string,
): R[] {
  if (year == null || !period || !reportType) return [];
  return reports.filter((r) => r.fiscal_year === year && r.period === period && r.report_type === reportType);
}
