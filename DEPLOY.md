# Deploying the v2 line over production

Production today runs `origin/main` (c44ce1f, PR #33): database schema **0010**, dashboard on Vercel
(auto-deploys `main`), API + worker on the AWS box (deployed by hand: `docs/aws-migration.md`).
This release adds migrations 0011–0017, new settings, two new background jobs and a new dashboard.

## 1. Order (the API goes first)

The new dashboard calls routes the old API doesn't have (`/reports/by-slug/{slug}`, `/billing/*`,
`/credits/*`, `/plan/checkout`, `/ai-usage/range`, ...). The old dashboard keeps working against the
new API (checked route by route; the two routes it needed and the new API had changed are kept for it
until the new dashboard is live: `POST /theme/analyze-references` and `plans[].price_usd_month`).
So:

1. **Stop Vercel from deploying the merge on its own** (Vercel → Project → Settings → Git →
   Ignored Build Step, or deploy the API before merging into `main`). Vercel deploys `main` as soon as
   it changes; the API does not. A new dashboard in front of the old API breaks report links and the
   Usage/Billing pages.
2. **Back up the database** (`pg_dump -Fc`). Migrations 0011+ can be downgraded, but a downgrade
   below 0013 deletes credit-pack payments and below 0011 drops every payment (see 4).
3. **API box:** `git pull` the release commit, then
   ```
   docker compose -f docker-compose.prod.yml build
   docker compose -f docker-compose.prod.yml run --rm api python -m app.cli migrate   # 0010 -> 0017
   docker compose -f docker-compose.prod.yml up -d                                    # API + worker
   ```
   Check `GET https://api.publishpdf.ai/healthz`: `"schema": {"db": "0017", "code": "0017", "behind": false}`.
   Migrations run one transaction each: a failure leaves the ones before it applied; fix and run
   `migrate` again.
4. **Then the dashboard:** let Vercel build `main` (or promote the build). `npm run build` = `tsc -b`,
   the client build, the SSR build and the landing-page prerender; nothing in it needs a new Vercel
   variable.
5. After the new dashboard is live, the two compatibility pieces in step 1 can be removed
   (`settings_routes.analyze_references_legacy`, `plans.rows()`'s `price_usd_month`).
6. **The new builder (v2): nothing to set: the new builder is always on in production, with
   gemini-3.5-flash-lite.** `PIPELINE_V2` is on by default. `false` (or `0`) works only with
   `APP_ENV=development` or `test`; on a server (`APP_ENV=production` or any other) it is ignored,
   with one warning in the log, and v2 still builds. Every Gemini call (v2's page reading, the AI
   double-check, AI page layouts) uses `V2_GEMINI_MODEL` (default gemini-3.5-flash-lite);
   `GEMINI_MODEL` is not read any more, so an older `GEMINI_MODEL` left in the server's env changes
   nothing. The old reader never builds a report: when v2 can't read a PDF the build stops
   with a plain message (see section 7). The old dashboard's Schema view shows a v2 table as its
   caption only (v2 tables keep their rows in `page_groups`), so ship the new dashboard with this
   release.

**While the old dashboard is still served** (between steps 3 and 4) it works against the new API;
what it shows differently: Starter/Pro cards say "Talk to us" instead of a USD price (no price is
stated until the new Billing pages), and an AI-credit refusal mentions a Usage page it doesn't have.

**Rolling the code back** (old code on the migrated database, no downgrade) works: the new columns
are nullable or have defaults and the old code never reads the new tables. Only the redirects from
renamed workspaces' old preview slugs stop until the new code is back.

## 2. Migrations

| Rev | What | Data it touches |
|---|---|---|
| 0011 | `payments` table; `tenants.plan_paid_through` | new table only |
| 0012 | `ai_usage.seconds` | new nullable column |
| 0013 | credit packs: `tenants.credit_balance` (default 0), `plan_cancelled_at`; `credit_ledger`, `billing_profiles`, `payment_methods`, `razorpay_events`; `payments.kind/refund_*` | new columns with defaults |
| 0014 | `payments.method/checked_at`, unique receipts, `razorpay_events.object_id` | none (no payments exist before 0011) |
| 0015 | `razorpay_webhook_rejections` | new table |
| 0016 | `reports.slug` for every report (from its period and type, `-2` on a clash, oldest first, deleted reports last); `validation_issues.item_no` numbered per run | fills two new columns |
| 0017 | `tenant_slug_aliases`; a workspace whose slug is a uuid, a dashboard page name (`admin`, `login`, `app`, `api`, `sites`, `t`, ...) or not address-shaped gets a slug made from its name, and its old slug is kept as an alias | renames those workspaces' slugs |

**Renamed workspaces keep their preview links:** `/sites/<old slug>/<page>` (and the old preview
host) answers `301` to the same page under the new slug (or the live custom domain). Dashboard links
from the old dashboard use workspace ids (`/t/<uuid>/...`) and are redirected by the new dashboard.
List who is renamed before migrating:
```sql
SELECT id, slug, name FROM tenants
WHERE slug ~ '^[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}$'
   OR slug IN ('admin','api','app','assets','auth','brand','healthz','invite','login','logout','mfa','signup','sites','static','t')
   OR slug !~ '^[a-z0-9]([a-z0-9-]{0,48}[a-z0-9])?$';
```
**Downgrade** (`alembic downgrade <rev>`, owner role): 0017 gives renamed workspaces their old slug
back; 0016 drops the report slugs and item numbers; 0013 deletes credit-pack, refunded and void
payments (it runs in the system context: before that fix, payments' row-level security hid the rows
from its DELETE and the downgrade stopped at 0013 with "column plan contains null values"); 0011
drops all payments. Never downgrade below 0013 once real payments exist.

## 3. Settings (every new one, and its default when unset)

| Setting | Default when unset | Effect of the default |
|---|---|---|
| `PLATFORM_GA4_ID` | empty | Workspace analytics follow their own settings. Set PublishPDF's GA4 measurement ID (`G-…`) to also measure published report traffic after the visitor accepts. |
| `PIPELINE_V2` | `true` (also when set blank) | every build reads the PDF with v2. `false` (the old reader) works only with `APP_ENV=development` or `test`; on a server it is ignored |
| `V2_PROVIDER` | `""` → `gmi` if `GMI_API_KEY` is set, else `gemini` | with no key for it, builds stop with "AI reading isn't set up on this server yet." (and the worker logs it); an unknown name stops builds with "We couldn't read this PDF right now. Please try again." |
| `GMI_API_KEY` | none | no GMI |
| `GMI_BASE_URL` | `https://api.gmi-serving.com/v1` | |
| `GMI_MODEL` | `google/gemini-3.5-flash-lite` | |
| `GMI_PRICE_IN_PER_M`, `GMI_PRICE_OUT_PER_M` | the `GEMINI_PRICE_*` rates | AI credits for GMI calls |
| `V2_CACHE_DIR` | `v2-cache` beside `STORAGE_LOCAL_ROOT` (inside the container) | model answers kept on the container's disk; with `STORAGE_BACKEND=s3` each one is also kept in the bucket under `v2-cache/` and read back from there after a rebuild, so it isn't paid for again; with local storage, mount a volume there, or they are lost on every rebuild (and re-paid) |
| `V2_GEMINI_MODEL` (**new**) | `gemini-3.5-flash-lite` (also when set blank) | the model every Gemini call uses: v2's page reading on Google's own API, the AI double-check of flagged figures and AI page layouts. Nothing to set on the server; check the `GEMINI_PRICE_*` rates match it |
| `GEMINI_MODEL` (**no longer read**) | ignored | a server whose `GEMINI_MODEL` is still an older model (for example `gemini-2.5-flash`) uses gemini-3.5-flash-lite anyway; the line can be removed whenever convenient |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` | none | payments off: plans and prices are shown, Pay says payments aren't set up |
| `RAZORPAY_ALLOW_LIVE` | `false` | an `rzp_live_` key is refused and payments stay off; `rzp_test_` keys work |
| `RAZORPAY_WEBHOOK_SECRET` | none | `POST /api/payments/razorpay/webhook` answers 404 "aren't set up" and changes nothing; with a secret, a missing or wrong `X-Razorpay-Signature` is refused (400) and only counted |
| `RAZORPAY_API_URL` | `https://api.razorpay.com/v1` | never set in production |
| `RAZORPAY_RECONCILE_AFTER_MINUTES` | `15` | |
| `PLAN_PRICE_INR_STARTER`, `PLAN_PRICE_INR_PRO` | none | that plan shows no price and can't be paid for; anything but a whole number of rupees stops the settings loading (migrate and the API refuse to start) |
| `CREDIT_PACKS` | `""` | no packs on sale; a malformed value stops the settings loading |
| `INDEXNOW` (**new**) | on with `APP_ENV=production`, off elsewhere | after each publish, search engines that use IndexNow (Bing, Yandex, Seznam, Naver and others) are sent the pages of an indexable site that are new, changed or gone. `false` turns it off. Only real https addresses are ever sent |
| `INDEXNOW_ENDPOINT` (**new**) | `https://api.indexnow.org/indexnow` | never set in production (tests point it at a stand-in) |

Report addresses now carry their language: `/sites/<workspace>/en-us/<report>/` on the platform and
`/en-us/<report>/` on a custom domain. Old links without it are sent on to the new address with their
query intact. Deploy the same backend revision to the API, the worker and the custom-domain public
server (`uvicorn app.public:app`, behind the edge in `infra/caddy/Caddyfile`).

Custom domains are now served only once they are marked Live. Before deploying, check that every
connected domain already shows Live in its workspace's Domain page; one still at "verified" or
"issuing certificate" keeps getting its certificate but answers "This site isn't set up." until it is Live.

After deploying, open a previously shared report link with a query string and check that it lands on
the `/en-us/` report with its query intact. With `PLATFORM_GA4_ID` set, open a published report in a
fresh browser session for each cookie choice: Accept should load the platform tag, Decline should leave it off.

Nothing new is set on Vercel. `frontend/vercel.json` now also forwards `/robots.txt` and `/sitemap.xml`
to the API (`/platform/robots.txt`, `/platform/sitemap.xml`), so deploy the API first: until it has
those routes, the two addresses answer 404 on publishpdf.ai, which search engines treat as "no rules"
and "no sitemap" (no harm, but nothing gained). `COOKIE_SECURE`, CORS (none: the dashboard proxies
`/api` and `/sites` on its own domain), the CSRF header rule and the public sites' CSP are unchanged;
the only CSRF exemption is the signed Razorpay webhook.

## 4. Background jobs (new, in the worker)

| Job | Every | Without keys |
|---|---|---|
| `payments.reconcile_due` (ask Razorpay about unsettled orders) | 5 min | returns "payments aren't set up", calls nothing |
| `payments.flush_rejections_due` (one audit row per refused-webhook reason per 10 min) | 5 min | nothing to flush |

Both need migrations 0014/0015: start the worker only after `migrate`. One-off:
`python -m app.cli reconcile-payments [--minutes N]`.

## 5. Platform admins inside a workspace (fixed in this release)

On origin/main a **platform admin** working inside a workspace got a database context in which
row-level security showed every workspace's rows (`app.platform_admin = on`), and some workspace
queries have no tenant filter of their own: the report list listed every workspace's reports,
publishing failed with `500 StorageError: not found` (`rebuild_site` took every workspace's live
reports), and an upload of a year/period/type another workspace has became a version of **that
workspace's** report. Now the admin bypass applies only to platform-wide contexts (`/api/admin/...`,
no workspace); inside a workspace a platform admin is scoped to it exactly as its own admins are.
Nothing in row-level security was loosened. If a workspace already has such a foreign version,
this lists them:
```sql
SET app.system = 'on';
SELECT v.id, v.tenant_id AS version_workspace, r.tenant_id AS report_workspace, r.id AS report_id
FROM report_versions v JOIN reports r ON r.id = v.report_id WHERE v.tenant_id <> r.tenant_id;
```

## 6. Report web addresses (crawlability)

A v2 build names a new report's pages from the PDF's printed title (`metadata.site_path`, `-2` when
another report has it). A report that is **already published keeps its live address** on every
rebuild (v2 or a corrected PDF), so its public URL, canonical link, sitemap entry and search engines'
copies stay where they are; there is never a second copy at a new address.

Which sites search engines may index (`app/search.py`):

- A workspace's **own domain**, once it is live: as before.
- The **platform address** (`publishpdf.ai/sites/<workspace>/`), while the workspace has no live
  domain: only for a workspace on a paid plan (Starter, Pro, Enterprise; a paid month not yet ended,
  or a plan a platform admin assigned) that isn't the shared demo workspace. Free and demo workspaces'
  sites there stay `noindex`, as before: anyone can sign up for free and publish any PDF.
- `publishpdf.ai/robots.txt` and `publishpdf.ai/sitemap.xml` (a sitemap index: the home page, then
  each indexable workspace site's own sitemap) are made by the API. Each workspace's AI-crawler choice
  (Settings) is written into `robots.txt` for its own `/sites/<workspace>/` path. Only indexable
  workspaces are named there, so the list of all workspaces is never public. Both name only sites
  served on the dashboard's own domain, so `DASHBOARD_BASE_URL` must be `https://publishpdf.ai` (the
  address the sites use, `https://publishpdf.ai/sites/<workspace>`); with any other host they list
  no workspace sites (nothing breaks, nothing is gained).
- A report's `report.md` is no longer in its site's sitemap (it is in `llms.txt` for AI tools) and
  answers with a canonical link to the report's page, so search engines index the page, not a copy.

## 7. Settings the PR was tested with (to make production behave like the local test)

The new builder, the payments and the readable addresses were tested end to end with these settings.
Production behaves the same only when it has the same ones (values come from your own key store; none
are in the repo):

| Setting | Tested value | Note |
|---|---|---|
| `PIPELINE_V2` | unset (on by default) | never set it off in production (a server ignores `false`) |
| `V2_PROVIDER` | `gmi` | GMI first; Google is the fallback when GMI fails or runs out of credit |
| `GMI_API_KEY` | set | the GMI key |
| `GEMINI_API_KEY` | set | Google's key, used as the fallback (production already has it) |
| `GMI_MODEL` / `V2_GEMINI_MODEL` | `google/gemini-3.5-flash-lite` / unset (`gemini-3.5-flash-lite`) | the same model on both |
| `V2_CACHE_DIR` | unset | with `STORAGE_BACKEND=s3` the model answers are also kept in the bucket under `v2-cache/`, so a container rebuild doesn't lose them (the bucket's access must allow `s3:GetObject` and `s3:PutObject` on `v2-cache/*`, and `s3:ListBucket` so an answer not kept yet reads as not found rather than as an error) |
| `JOB_TIMEOUT_SECONDS` | `3000` in the test stack | the default `1200` is enough: the slowest of 282 test builds took 600 s |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | test keys (`rzp_test_`) | live keys are refused unless `RAZORPAY_ALLOW_LIVE=true` |
| `PLAN_PRICE_INR_STARTER`, `PLAN_PRICE_INR_PRO`, `CREDIT_PACKS` | `999`, `2999`, `100:299,500:1299,2000:4499` | the prices shown in Billing come only from these |

The old reader (PR #33's) is still in the code for tests and development (`PIPELINE_V2=false` with
`APP_ENV=development` or `test`); a production build never reaches it.

**When v2 can't build a PDF** the build stops and Step 1 shows why (the person's Try again starts it
over; the job is not retried by itself, as every attempt would pay for the model again). The audit
log has `pipeline.v2_stopped` with the reason:

| Case | Message shown |
|---|---|
| a scan (every page an image, no text layer) | This PDF is a scan: its pages are images with no text. Only PDFs with real text can be turned into a web page for now. |
| the workspace's AI credits used up | This month's AI credits are used up. Buy more credits in Billing, then build again. |
| no model key on the server | AI reading isn't set up on this server yet. |
| the model answered for no page, or the reading crashed | We couldn't read this PDF right now. Please try again. |
