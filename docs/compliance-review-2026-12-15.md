# Compliance review: FeedGraph and PublishPDF

**Date:** 15 December 2026
**Method:** I read the public policy pages and the code behind them, then checked the policies against the code and against the current published rules of Shopify and Razorpay (fetched today).

**What this review can and cannot tell you.** It is not a legal opinion or an audit. Each finding is marked as either:
- **verified**: I read the code path, or
- **organisational**: something the code cannot show, such as contracts, staff processes or insurance.

Paths are given relative to:
- `feedgraph/`
- `feedgraph-website/artifacts/feedgraph-marketing/` (written as `site/`)
- `publishPdf/`

## Short answer

| Framework | FeedGraph | PublishPDF |
|---|---|---|
| **GDPR** | **Not compliant yet.** Its privacy framework is well built (export, erasure, retention job, SCCs, DPA page). But four things fall short: analytics load before consent, AI consent is recorded but never enforced, the subprocessor list is wrong, and one endpoint exposes credentials across workspaces. | **Not compliant.** The policy is written for Indian law only. The code cannot delete or purge data, so the stated retention can't be met, and analytics load without consent. |
| **SOC 2** | **Not attested, and not ready.** No public page claims SOC 2, which is good. Many controls exist: audit chain, encryption, CI secret scanning, MFA step-up. Two critical access-control bugs would fail CC6.1. | **Not attested, and not ready.** It has no CI, no dependency scanning, no backup or incident-response docs and no retention, and two-factor is optional for admins. |
| **ISO 27001** | Same as SOC 2. No certification is claimed. The organisational controls (ISMS, risk register, supplier agreements) can't be checked from code. | Same as SOC 2. |
| **Shopify** | **Mostly OK for an unlisted or custom app. Not ready for an App Store listing.** The compliance webhooks pass HMAC checks. Billing is routed through Shopify. But shop/redact doesn't fully delete data, and the public scope statement is wrong. | n/a |
| **Razorpay** | **Policy pages OK. Recurring billing at risk.** Every INR plan is above the ₹15,000 limit for automatic mandate renewals. There's no GST invoice and no phone number. | **Mostly OK.** Policy pages are present and webhooks verified. Gaps: no GST invoice, no phone number, no About page, and the terms say USD but checkout is INR only. |

SOC 2 and ISO 27001 cannot be "complied with" on your own. They need an independent auditor (SOC 2) or a certification body (ISO 27001). Neither public site currently claims either, so there is no misrepresentation risk today. Keep it that way until an audit is done.

---

## 1. Critical: fix before anything else

### FG-1. Any signed-in user can read every workspace's output-platform credentials *(verified)*
- `feedgraph/server/db-storage.ts:3705-3731` has no tenant filter: `getOutputPlatformCredentials()` is `db.select().from(outputPlatformCredentials)`. `POST` stores `clientSecret` in plaintext.
- `feedgraph/server/routes.ts:5985` (`GET /api/output-credentials`) returns every row, including `client_secret`, `access_token` and `refresh_token`. `GET/PATCH/DELETE /:id` work across workspaces.
- Anyone can sign up and create a workspace, so this is open to the public internet.
- This breaks GDPR Art. 32, SOC 2 CC6.1 and ISO 27001 A.8.3. It also contradicts the policy claims "every workspace's data is isolated", "AES-256-GCM" and "never sent to the browser" (`site/content/legal.ts:249-250`).
- Check production for rows in `output_platform_credentials`. If there are any, rotate those secrets and look at access logs. GDPR Art. 33 requires notifying the supervisory authority within 72 hours if personal data was exposed. India's DPDP rules have their own notification duty.

### FG-2. Mass-assignment on the connections and feed-sources routes *(verified)*
- `POST/PATCH /api/marketing-connections` passes `req.body` straight through (`routes.ts:7143, 7151`).
- `createMarketingConnection` spreads `...data` after `ownerMerchantId` (`db-storage.ts:3914`), so a request body can set the owning workspace.
- Feed sources have the same pattern (`db-storage.ts:441-458`, `routes.ts:616, 630, 638`), plus get and delete by ID with no tenant filter.
- Tokens sent through these generic paths are stored in plaintext. The official Meta and Google OAuth flows do encrypt.

### PP-1. Public demo login gives admin rights in a shared workspace *(verified)*
- `POST /api/auth/demo` (`backend/app/api/auth_routes.py:85`, `auth.py:138-186`) signs anyone in as an admin of one shared "demo" workspace, marked as past two-factor.
- Every visitor sees every other visitor's uploads. They can also invite people and connect domains.
- I found no switch to turn it off in production. If someone uploads a real document there, it is disclosed to every other visitor.

---

## 2. GDPR

GDPR applies to both products. FeedGraph prices in USD and targets overseas clients. PublishPDF's terms offer USD pricing and its published pages are read worldwide (Art. 3(2)).

### Cookies and consent (ePrivacy Art. 5(3) and GDPR Art. 6/7). Both products fail.
- **FeedGraph website:** `site/app/layout.tsx:65` loads Google Tag Manager `GTM-P6ZDGBF7` on every page, before any choice is made. `CookieConsent.tsx` shows a banner, but it has no callbacks and no `data-category` gating, so it blocks nothing. This contradicts the website's own policy: "We do not load an analytics script until then" (`legal.ts:325`).
- **FeedGraph app:** `feedgraph/client/index.html:6-11` loads the same GTM container and shows no banner at all.
- **PublishPDF:** `frontend/index.html:18-22` loads `GTM-THL8WLR5` on the landing page, pricing page and dashboard, with no banner. Google Fonts are loaded from Google too, which a German court (LG München, 2022) has found to be a GDPR breach. Privacy §4 tells users to "block cookies in your browser", which is not valid consent.
- **PublishPDF published pages:** these do gate GA on consent (`backend/app/public.py:152-202`). But PublishPDF's own GA4 tag is injected into customers' pages, and the privacy policy doesn't disclose that.
- **Fix:** set Google Consent Mode v2 defaults to `denied` before GTM loads, and update them from the banner's callback. Add the same banner to the PublishPDF dashboard and the FeedGraph app. Self-host fonts.

### Transparency (Art. 13/14)
- **PublishPDF's privacy policy cites only India's IT Act and DPDP Act.** It is missing:
  - lawful bases for each purpose
  - the controller's identity as stated under GDPR
  - an international transfer mechanism (SCCs or adequacy)
  - the rights to portability and to object
  - the right to complain to an EU or UK supervisory authority
  - named processors (it gives only generic categories)
- PublishPDF processors seen in code but not named: Vercel, Railway, Cloudflare R2, Resend, Google (Gemini/Vertex, GTM, Fonts), GMI Cloud and Anthropic.
- **FeedGraph's processor list is wrong:**
  - The default text AI is **Gemini**, not Anthropic (`feedgraph/server/ai-provider.ts:32`). The DPA says Anthropic does text and Google does images only (`legal.ts:530-537`).
  - **Cursor** (a selectable LLM provider), **Google Cloud Storage** (media, possibly public-read), **PayPal** and **Google Tag Manager/Analytics** are not listed.
  - Hosting is named three ways: the public DPA says Render, the data inventory says Google Cloud Run, and the repo deploys via Replit.
- **Art. 27 EU representative:** if you actively market to people in the EU, you need one (an outsourced service is fine). Organisational.

### Consent for AI processing (Art. 6/7)
- FeedGraph records an `ai_processing` consent but **no AI call checks it**. `hasConsent` is only used to display the consent register (`shared/consent.ts:205`, `compliance-routes.ts:250, 279`).
- The policy says absence of consent "is treated as refusal" (`legal.ts:150`) and that AI enrichment runs "only if that consent is on" (`legal.ts:664`). Either enforce consent before every AI call, or change the lawful basis to contract and rewrite those lines.

### Data-subject rights (Art. 15-17, 20)
- **FeedGraph:** export and erasure are built, with a real mix of hard delete and anonymisation (`server/privacy-service.ts:398-521`). Gaps:
  - Any role, including Viewer, can export a colleague's personal data (`rbac-guard.ts:256, 334`).
  - There is no workspace-deletion feature, although the data-deletion page says owners can request it from Settings (`legal.ts:728`).
  - Rectification is superadmin-only.
- **PublishPDF:** there is no account or workspace deletion endpoint and no personal-data export.
  - Deleting a report is a soft delete only, and its files are never removed (`backend/app/reports.py:1143-1159`).
  - Published versions are protected from deletion by a database trigger (`migrations/versions/0002_reports.py:115`).
  - The audit log cannot be deleted and stores email addresses (`0001_foundations.py:132-140`).
  - The AI cache is kept outside workspace storage, keyed by the PDF's hash, and never purged (`v2/label.py:455-460`).
  - **Privacy §5 ("delete or anonymise within 90 days") and §7 ("have it deleted") cannot currently be honoured.**

### Storage limitation (Art. 5(1)(e))
- **FeedGraph:** a daily retention job exists, and its periods match the policy (`retention-job.ts`, `data-inventory.ts:340-352`). OK.
- **PublishPDF:** there are no purge jobs. Sessions, login codes (which hold email and IP), visit records, the audit log, uploads and the cache are kept forever.

### Security of processing (Art. 32)
- **FeedGraph is strong apart from FG-1 and FG-2.** It has:
  - AES-256-GCM field encryption that refuses to run in production without a key
  - HSTS with preload
  - scrypt-hashed one-time codes with rate limits
  - optional TOTP with step-up for sensitive actions
  - a hash-chained audit log
  - Gitleaks in CI

  Run `scripts/reencrypt-credentials.ts --apply` so older plaintext rows get encrypted.
- **PublishPDF:** workspace isolation is excellent, with Postgres Row-Level Security forced on every table. Weaknesses:
  - `COOKIE_SECURE` and `MFA_REQUIRED_FOR_ADMINS` default to false (`backend/app/config.py:100-103`). Check that production sets both.
  - No HSTS or CSP on the API.
  - The API trusts all forwarded IPs (`--forwarded-allow-ips=*`), so IPs in audit records can be spoofed.
  - Uploaded PDFs get no malware scan and are parsed without a sandbox.
  - Published sites run on the same origin as the dashboard.

### Breach notification (Art. 33/34)
Neither repo has an incident-response runbook. FeedGraph's internal doc mentions 72 hours, but there is no written procedure. Organisational.

### DPA (Art. 28)
FeedGraph publishes a data-processing page. PublishPDF processes customers' documents as a processor, and those documents may contain personal data, but it offers no DPA. B2B customers in the EU will ask for one.

---

## 3. SOC 2 and ISO 27001 readiness

These are management-system audits. About half the evidence is organisational: policies, risk assessment, vendor reviews, HR onboarding and offboarding, access reviews, and business continuity. None of it can be seen in code. The technical controls look like this:

| Control area | FeedGraph | PublishPDF |
|---|---|---|
| Logical access / tenant isolation (CC6.1, A.8.3) | **Fail:** FG-1, FG-2 | Pass (RLS), but **fail** on the demo login (PP-1) |
| MFA for privileged users (CC6.1, A.8.5) | Step-up enforced for sensitive actions | Optional by default, including for admins |
| Encryption (CC6.7, A.8.24) | Pass (field-level AES-GCM; the key is in an env var, a known gap) | Provider-level only, except for TOTP secrets |
| Audit logging (CC7.2, A.8.15) | Pass (hash-chained) | Pass (append-only) |
| Vulnerability management (CC7.1, A.8.8) | CI scanning exists, but the **allowlist expired on 2026-12-09** (`audit-allowlist.json`), so the gate should now fail. Upgrade drizzle-orm first, since that advisory is SQL injection. | **None:** no `.github/` folder, no scanning |
| Change management (CC8.1) | CI present | No CI |
| Backup / BCP (A1.2, A.5.30) | Not documented in the repo | Not documented |
| Incident response (CC7.3-7.5, A.5.24-26) | Not documented | Not documented |
| Vendor management (CC9.2, A.5.19-22) | The subprocessor list is inaccurate | No named list |
| Test backdoors in production | Demo accounts accept the fixed code `123456` (`otp-service.ts:47-54`) | Public demo admin login |

**Realistic path:** start with SOC 2 Type I, using Vanta, Drata or Secureframe. Close the technical gaps above first; most are small fixes. ISO 27001 needs a documented ISMS on top of that.

**Wording risk:**
- Drop "SOC-style evidence" from FeedGraph's `site/content/legal.ts:575`.
- `feedgraph/docs/SECURITY_CONTROLS.md` mentions SOC 2 and ISO as design rationale. Don't share it with prospects as if it were evidence of certification.

---

## 4. Shopify (FeedGraph)

The requirements come from:
- shopify.dev/docs/apps/launch/shopify-app-store/app-store-requirements
- shopify.dev/docs/apps/build/compliance/privacy-law-compliance
- shopify.com/legal/api-terms

| Requirement | Status |
|---|---|
| Mandatory compliance webhooks with HMAC check and 401 on a bad signature | **Met** (`shopify.app.toml:12-22`, `shopify-compliance-routes.ts:105-134`, `shopify-sync.ts:117-129`) |
| shop/redact deletes shop data (API Terms §6.2.3: within 30 days) | **Gap.** Only active products are soft-deleted and purged on day 30, right at the limit. The `shopify_connections` row (shop domain and encrypted tokens), `shopify_custom_apps`, derived feeds and rules, sales aggregates and product titles in audit snapshots all remain. |
| customers/data_request and customers/redact | **OK while no customer personal data is stored.** Today they only log. No customer or order scopes are requested, so that holds. |
| Billing through Shopify for App Store installs (§1.2) | **Met for public-app installs** (`policy.ts:44-45`). Two small leaks: an existing Razorpay subscription keeps running after a store connects via Shopify (`service.ts:153-160`), and the legacy Stripe checkout doesn't reconcile the billing source first (`stripe-routes.ts:73-76`). |
| Least-privilege scopes (§3.2) | **Met in code** (`read_products, read_inventory`). **The public pages are wrong:** the permissions page lists `write_products`/`write_inventory` as defaults (`legal.ts:614, 622`), and the security page says "read and write". Also, `sales-data-provider.ts:109` calls `orders.json`, which needs `read_orders` and fails quietly. |
| Expiring offline tokens (§3.1.2) | **Met** (migration 0045) |
| Embedded app with App Bridge, GraphQL-only, no typed shop domain (§2.2, §2.2.4, §2.3.1) | **Gap, but only if listed on the App Store.** `embedded = false`, REST calls remain, the install page asks the merchant to type a myshopify domain, and `use_legacy_install_flow = true`. Migration 0043 says FeedGraph is not on the App Store. If it stays unlisted, these rules don't apply. |

---

## 5. Razorpay

The requirements come from:
- Razorpay's business-website-details page
- the Razorpay activation checklist
- Razorpay's RBI card-mandate announcement
- CGST Rule 46

| Requirement | FeedGraph | PublishPDF |
|---|---|---|
| Terms, Privacy, Refund/Cancellation, Shipping/Delivery and Contact pages, naming the legal entity and address | Met | Met |
| Phone number on Contact | **Missing** | **Missing** (`legal.ts:34` `phone: ""`) |
| About us page | Present | **Missing** |
| Pricing visible in INR | **Gap:** public pricing is USD only; INR appears only inside the app | Gap: Terms say USD, but checkout is INR only (`payments.py:242`) |
| Both domains registered on the Razorpay account, matching KYC | Organisational. Two brands share one entity. Razorpay allows extra websites mainly for e-commerce accounts, so confirm with Razorpay. | same |
| Webhook and checkout signature verification, amounts checked on the server | Met (constant-time HMAC, de-duplication) | Met |
| PCI (no card data on our servers) | Met (Checkout.js / Tokens) | Met; card expiry is no longer stored (old values remain until the next sync) |
| **RBI e-mandate: no customer action needed only up to ₹15,000** | **Gap.** Plans are ₹26,000, ₹71,000 and ₹1,90,000 a month through Razorpay Subscriptions. Card and UPI renewals above ₹15,000 need the customer to authenticate every debit, so renewals will lapse unless they do, or pay by net-banking eMandate. The Terms' "you approve the recurring payment … once" (`legal.ts:423`) is inaccurate. | Not applicable: no automatic renewal |
| Renewal terms match the code | **Gap.** The policy says plans renew monthly "until cancelled". The code sells 12-month subscriptions and then needs a new approval (`shared/billing.ts:28-33`). | Met |
| GST tax invoice (CGST Rule 46) and sample invoice for Razorpay | **Gap if GST-registered.** No invoice generation or GSTIN, and the buyer's GSTIN isn't collected. | **Gap if GST-registered.** Commit 542e591 changed the copy to "price shown is the price charged" without saying "inclusive of GST", yet Privacy §2 says you "issue invoices". |
| International payments (USD subscriptions) | Check that International Payments and international subscriptions are enabled on the account | n/a |

---

## 6. Fix list in priority order

**This week (security exposure)**
1. FG-1: add tenant filters to output credentials, encrypt them, stop returning secrets, and check production rows.
2. FG-2: whitelist request-body fields on the connections and feed-sources routes, and add tenant filters to feed-source get/update/delete.
3. PP-1: turn off the PublishPDF demo login in production, or reset that workspace often and block uploads to it. Remove FeedGraph's fixed `123456` demo code, or make sure demo tenants can never hold real connections.
4. Confirm production sets PublishPDF's `COOKIE_SECURE=true` and `MFA_REQUIRED_FOR_ADMINS=true`, and that `DATABASE_APP_URL` is the non-superuser role.
5. Upgrade drizzle-orm and renew the expired audit allowlist.

**Next two weeks (GDPR and policy accuracy)**
6. Put GTM behind real consent (Consent Mode v2 defaulting to denied) on both websites and both apps. Self-host fonts.
7. Enforce FeedGraph's `ai_processing` consent, or change the lawful basis and the policy text.
8. Rewrite both subprocessor lists from what the code actually uses.
9. Add GDPR sections to PublishPDF's privacy policy: lawful bases, transfers, rights, the supervisory-authority right and named processors. Offer a DPA.
10. PublishPDF: build account deletion with a hard purge of files, versions and cache, plus a retention purge job. Or, until then, change Privacy §5 and §7 to describe what actually happens.
11. FeedGraph: restrict privacy export to admins, and build workspace deletion or change the data-deletion copy.
12. Make the three Shopify scope statements match `read_products, read_inventory`.

**Payments**
13. FeedGraph INR plans: tell customers about per-debit authentication, push eMandate, or ask Razorpay about a higher limit. Fix the "approve once" and "until cancelled" wording.
14. Decide on GST. If registered: say "inclusive of 18% GST", issue Rule 46 invoices with GSTIN and SAC, and collect the buyer's GSTIN. Upload a sample invoice to Razorpay.
15. Add a phone number to both Contact pages and an About page for PublishPDF. Show INR prices on feedgraph.ai. Fix PublishPDF's USD and "pages a month" wording.
16. Make shop/redact delete the connection row, custom-app row and derived data well within 30 days.

**SOC 2 / ISO groundwork**
17. Add CI with dependency and secret scanning to PublishPDF. Write backup/restore, incident-response and access-review procedures. Choose a compliance platform and target SOC 2 Type I.

## Not checkable from code (confirm separately)
- Whether signed DPAs or SCCs exist with each vendor, and whether AI providers are on paid tiers with no training on your data.
- Whether the FeedGraph Shopify app is listed on the App Store.
- That production environment variables match the secure settings above.
- GST registration status, and whether the Razorpay KYC details match the website text exactly.
- The response-time commitments in the policies (DSRs within 30 days, complaints within 5 business days).
