"""Runtime configuration. Every value comes from the environment (see ../.env.example).

Nothing product-defining is hardcoded here: domains, limits and thresholds are all
placeholders the operator must confirm.
"""

from functools import lru_cache

from pydantic import AliasChoices, Field, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Hosts that exist on a laptop or inside Railway, and nowhere Vercel can dial.
_PRIVATE_DB_MARKERS = ("localhost", "127.0.0.1", "0.0.0.0", "railway.internal")


def _private_database_host(url: str) -> bool:
    return any(marker in url for marker in _PRIVATE_DB_MARKERS)


def normalize_database_url(url: str) -> str:
    """Accept Railway's postgresql:// URL and talk to Postgres with psycopg 3.

    ``postgresql://`` makes SQLAlchemy look for psycopg2, which this app does not
    install. Remote hosts also need TLS; the local test database does not.
    """
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql+psycopg2://"):
        url = "postgresql+psycopg://" + url[len("postgresql+psycopg2://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    if not _private_database_host(url) and "sslmode=" not in url:
        url += ("&" if "?" in url else "?") + "sslmode=require"
    return url


def _inside_railway() -> bool:
    import os

    return bool(os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("RAILWAY_PROJECT_ID"))


def choose_database_url(*candidates: str) -> str:
    """Pick a URL this host can open. A public URL wins over localhost or Railway's private host;
    a service running on Railway itself (the worker) may use the private host."""
    cleaned = [c.strip().strip('"').strip("'") for c in candidates if c and c.strip()]
    if not cleaned:
        raise ValueError(
            "No database URL is set. On the publishpdf API project, set DATABASE_APP_URL and "
            "DATABASE_OWNER_URL to Railway's public URL (the host looks like proxy.rlwy.net)."
        )
    public = [c for c in cleaned if not _private_database_host(c)]
    chosen = public[0] if public else cleaned[0]
    if "railway.internal" in chosen and not _inside_railway():
        raise ValueError(
            "postgres.railway.internal only works inside Railway. Use the public database URL "
            "(DATABASE_PUBLIC_URL), whose host looks like proxy.rlwy.net."
        )
    return normalize_database_url(chosen)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    env: str = Field(default="development", alias="APP_ENV")

    # --- Database -------------------------------------------------------------
    # Owner role: runs migrations, owns tables. Never used by the app at runtime.
    # Empty defaults let a Railway-style DATABASE_URL fill these in (see the validator).
    database_owner_url: str = Field(default="", alias="DATABASE_OWNER_URL")
    # App role: NOT superuser, NOT table owner -> Row-Level Security applies to it.
    database_app_url: str = Field(default="", alias="DATABASE_APP_URL")
    database_public_url: str = Field(default="", alias="DATABASE_PUBLIC_URL")
    database_url: str = Field(default="", alias="DATABASE_URL")
    postgres_url: str = Field(default="", alias="POSTGRES_URL")

    @model_validator(mode="after")
    def _fill_database_urls(self) -> "Settings":
        fallbacks = (self.database_public_url, self.database_url, self.postgres_url)
        self.database_app_url = choose_database_url(self.database_app_url, *fallbacks)
        self.database_owner_url = choose_database_url(self.database_owner_url, *fallbacks)
        return self

    # --- Platform domains (placeholders; confirm before production) ------------
    platform_domain: str = Field(alias="PLATFORM_DOMAIN")
    platform_target_hostname: str = Field(alias="PLATFORM_TARGET_HOSTNAME")
    preview_url_pattern: str = Field(alias="PREVIEW_URL_PATTERN")
    verify_prefix: str = Field(alias="VERIFY_PREFIX")
    dashboard_base_url: str = Field(alias="DASHBOARD_BASE_URL")

    # --- Auth -----------------------------------------------------------------
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt TOTP secrets at rest.
    app_secret_key: str = Field(alias="APP_SECRET_KEY")
    session_cookie_name: str = Field(default="ppdf_session", alias="SESSION_COOKIE_NAME")
    session_ttl_hours: int = Field(default=12, alias="SESSION_TTL_HOURS")
    magic_link_ttl_minutes: int = Field(default=15, alias="MAGIC_LINK_TTL_MINUTES")
    invite_ttl_days: int = Field(default=7, alias="INVITE_TTL_DAYS")
    totp_issuer: str = Field(default="PublishPDF", alias="TOTP_ISSUER")
    totp_max_attempts: int = Field(default=5, alias="TOTP_MAX_ATTEMPTS")
    cookie_secure: bool = Field(default=False, alias="COOKIE_SECURE")
    # Two-factor (TOTP) is optional per user by default; set true to force it for
    # platform admins and client admins (the original PLAN D14 setting).
    mfa_required_for_admins: bool = Field(default=False, alias="MFA_REQUIRED_FOR_ADMINS")
    email_code_ttl_minutes: int = Field(default=10, alias="EMAIL_CODE_TTL_MINUTES")
    allow_self_signup: bool = Field(default=True, alias="ALLOW_SELF_SIGNUP")

    # --- Email ----------------------------------------------------------------
    email_backend: str = Field(default="console", alias="EMAIL_BACKEND")  # console | smtp
    email_from: str = Field(default="no-reply@example.invalid", alias="EMAIL_FROM")
    smtp_host: str | None = Field(default=None, alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_user: str | None = Field(default=None, alias="SMTP_USER")
    smtp_password: str | None = Field(default=None, alias="SMTP_PASSWORD")

    # --- Storage --------------------------------------------------------------
    # local | s3 | vercel_blob. Unset: Vercel Blob when a Blob store is connected
    # (Vercel injects BLOB_READ_WRITE_TOKEN), otherwise the local disk.
    storage_backend: str = Field(default="", alias="STORAGE_BACKEND")
    blob_read_write_token: str | None = Field(default=None, alias="BLOB_READ_WRITE_TOKEN")

    @model_validator(mode="after")
    def _find_blob_token(self) -> "Settings":
        # Vercel lets a connected Blob store use a custom prefix (e.g. MYSTORE_READ_WRITE_TOKEN);
        # the token itself always starts with vercel_blob_rw_.
        if not self.blob_read_write_token:
            import os
            self.blob_read_write_token = next(
                (v for k, v in sorted(os.environ.items())
                 if k.endswith("READ_WRITE_TOKEN") and v.startswith("vercel_blob_rw_")), None)
        return self
    storage_local_root: str = Field(default="./.data/storage", alias="STORAGE_LOCAL_ROOT")
    # S3-compatible: AWS S3, Cloudflare R2, Railway buckets, MinIO. The names Railway's
    # bucket integration injects (BUCKET, ENDPOINT, ...) are accepted too.
    s3_bucket: str | None = Field(default=None, validation_alias=AliasChoices("S3_BUCKET", "BUCKET"))
    s3_region: str | None = Field(default=None, validation_alias=AliasChoices("S3_REGION", "REGION"))
    s3_endpoint_url: str | None = Field(default=None, validation_alias=AliasChoices("S3_ENDPOINT_URL", "ENDPOINT"))
    s3_access_key_id: str | None = Field(default=None, validation_alias=AliasChoices(
        "S3_ACCESS_KEY_ID", "ACCESS_KEY_ID", "AWS_ACCESS_KEY_ID"))
    s3_secret_access_key: str | None = Field(default=None, validation_alias=AliasChoices(
        "S3_SECRET_ACCESS_KEY", "SECRET_ACCESS_KEY", "AWS_SECRET_ACCESS_KEY"))
    # AWS encrypts with SSE-S3; R2/Railway/MinIO encrypt at rest themselves and some
    # reject the header, so it's sent only to AWS unless set explicitly.
    s3_sse: str | None = Field(default=None, alias="S3_SSE")
    s3_path_style: bool = Field(default=False, alias="S3_FORCE_PATH_STYLE")

    # --- Limits (proposed values; to confirm — PLAN.md D12) ---------------------
    max_upload_mb: int = Field(default=100, alias="MAX_UPLOAD_MB")
    max_pages: int = Field(default=600, alias="MAX_PAGES")
    ocr_confidence_threshold: float = Field(default=0.95, alias="OCR_CONFIDENCE_THRESHOLD")

    # --- Public sites ------------------------------------------------------------
    # Where preview sites are served by path: <base>/<tenant slug>/... (the API answers
    # /sites/<slug>/; the dashboard domain forwards /sites to it). Unset: derived — a
    # localhost PREVIEW_URL_PATTERN is never used outside development.
    public_sites_base_url: str | None = Field(default=None, alias="PUBLIC_SITES_BASE_URL")
    # Scheme and port suffix of tenant sites. Production: https and "".
    public_scheme: str = Field(default="https", alias="PUBLIC_SCHEME")
    public_port_suffix: str = Field(default="", alias="PUBLIC_PORT_SUFFIX")
    # IndexNow (app.search): after a publish, tell search engines which pages of an indexable site
    # changed. Unset: on in production only. The endpoint is never changed in production.
    indexnow: bool | None = Field(default=None, alias="INDEXNOW")
    indexnow_endpoint: str = Field(default="https://api.indexnow.org/indexnow", alias="INDEXNOW_ENDPOINT")
    # PublishPDF's own Google Analytics 4 tag (G-XXXXXXXXXX), on every workspace's published report
    # pages beside the workspace's own tag, so the platform sees the traffic of every site it built.
    # It loads only after a visitor accepts the cookie banner. Unset: no platform tag.
    platform_ga4_id: str = Field(default="", alias="PLATFORM_GA4_ID")
    # No longer printed on pages (issue #7: it went out as "DEVELOPMENT PLACEHOLDER. …"). A page
    # shows only the disclaimer its workspace saved; still read so an existing setting isn't an error.
    disclaimer_default_text: str | None = Field(default=None, alias="DISCLAIMER_DEFAULT_TEXT")

    # --- Custom domains / TLS (PLAN D5) --------------------------------------------
    # caddy: certificates via Caddy on-demand TLS; we probe the edge for a valid cert.
    # off:   development only — a verified domain is marked live without a certificate.
    tls_mode: str = Field(default="caddy", alias="TLS_MODE")
    edge_probe_address: str | None = Field(default=None, alias="EDGE_PROBE_ADDRESS")   # host:port of the edge
    acme_ca_domains: str = Field(default="letsencrypt.org,pki.goog,sectigo.com", alias="ACME_CA_DOMAINS")
    internal_api_token: str | None = Field(default=None, alias="INTERNAL_API_TOKEN")    # for the TLS ask hook
    # The API's /healthz URL: the worker requests it every few minutes so a serverless API
    # stays warm (a cold start was ~9 s for the first sign-in). Unset = off.
    keep_warm_url: str | None = Field(default=None, alias="KEEP_WARM_URL")
    # How many instances to keep warm (requests sent at once on each ping).
    keep_warm_instances: int = Field(default=4, alias="KEEP_WARM_INSTANCES")

    # --- LLM assist (PLAN D4; off per tenant by default) ----------------------------
    anthropic_api_key: str | None = Field(default=None, alias="ANTHROPIC_API_KEY")
    llm_model: str = Field(default="claude-sonnet-5", alias="LLM_MODEL")
    # AI double-check of flagged figures (opt-in per report, estimate shown first).
    gemini_api_key: str | None = Field(default=None, validation_alias=AliasChoices("GEMINI_API_KEY", "GEMINI_KEY"))
    # The Gemini model every Gemini call uses: v2's page reading, the AI double-check and AI page
    # layouts. GEMINI_MODEL is not read any more, so a server whose env still names an older model
    # (for example gemini-2.5-flash) uses this one. Blank: gemini-3.5-flash-lite.
    gemini_model: str = Field(default="gemini-3.5-flash-lite", alias="V2_GEMINI_MODEL")
    # "gemini" (AI Studio key, AIza...) or "vertex" (Vertex AI express key, AQ....). Unset: by the key.
    gemini_api: str = Field(default="", alias="GEMINI_API")
    # Your plan's prices, USD per million tokens — confirm against Google's current price list.
    gemini_price_in_per_m: float = Field(default=0.30, alias="GEMINI_PRICE_IN_PER_M")
    gemini_price_out_per_m: float = Field(default=2.50, alias="GEMINI_PRICE_OUT_PER_M")
    # Claude section labelling (LLM assist), USD per million tokens. Defaults are Anthropic's
    # first-party Sonnet 5 list prices; set these if LLM_MODEL is changed.
    anthropic_price_in_per_m: float = Field(default=2.00, alias="ANTHROPIC_PRICE_IN_PER_M")
    anthropic_price_out_per_m: float = Field(default=10.00, alias="ANTHROPIC_PRICE_OUT_PER_M")
    # What one credit is worth in USD; estimates and usage are shown in credits.
    ai_credit_usd: float = Field(default=0.01, alias="AI_CREDIT_USD")
    # The AI double-check runs by itself, once per version, on flagged figures (those read from
    # images first) — as many as fit in this many credits, within the workspace's monthly
    # limit. Shown to the user before upload. 0 = off: the button only.
    ai_auto_check_max_credits: int = Field(default=20, alias="AI_AUTO_CHECK_MAX_CREDITS")
    # AI layout of design-led pages, on top of the built-in layout (which is free and always
    # on): at most this many credits per render; cached per PDF. 0 = off (the default).
    ai_layout_max_credits: int = Field(default=0, alias="AI_LAYOUT_MAX_CREDITS")

    # --- PublishPDF v2: the AI reads each page, our code draws it, our checks verify it --------
    # On (the default, and what production runs): every new build reads the PDF with app/v2
    # (pieces -> one model call per page -> assemble -> verify) and draws the v2 web edition (no
    # AI layout). When v2 can't read a PDF the build stops with a plain message; the old reader
    # never builds it instead. Off (the old pipeline) only on a development machine and in the
    # tests (APP_ENV development/test); a server ignores false. A version keeps the path it was
    # read with (its schema_version says which).
    pipeline_v2: bool = Field(default=True, alias="PIPELINE_V2")

    @field_validator("gemini_model", mode="before")
    @classmethod
    def _empty_gemini_model(cls, v: object) -> object:
        """An empty V2_GEMINI_MODEL (a template's blank line) means the default model."""
        return "gemini-3.5-flash-lite" if v is None or (isinstance(v, str) and not v.strip()) else v

    @field_validator("indexnow", mode="before")
    @classmethod
    def _empty_indexnow(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("pipeline_v2", mode="before")
    @classmethod
    def _empty_pipeline_v2(cls, v: object) -> object:
        """An empty PIPELINE_V2 (a template's blank line) means the default, v2 on; only an
        explicit false turns it off."""
        return True if isinstance(v, str) and not v.strip() else v

    @model_validator(mode="after")
    def _v2_always_on_when_deployed(self) -> "Settings":
        """The off switch works on a development machine and in the tests only: a server (any
        other APP_ENV, production included) builds with v2 even if its env still says false."""
        if not self.pipeline_v2 and self.env not in ("development", "test"):
            import logging
            import multiprocessing
            if multiprocessing.parent_process() is None:     # (said once, not again by each job slot)
                logging.getLogger(__name__).warning(
                    "PIPELINE_V2 is set off, but that is ignored with APP_ENV=%s: reports are built with "
                    "the new builder (v2) only", self.env)
            self.pipeline_v2 = True
        return self

    # Which model provider v2 reads pages with: "gmi" (GMI Cloud's OpenAI-compatible API, paid) or
    # "gemini" (Google's own API, the GEMINI_API_KEY above). Unset: gmi when its key is set.
    v2_provider: str = Field(default="", alias="V2_PROVIDER")
    gmi_api_key: str | None = Field(default=None, alias="GMI_API_KEY")
    gmi_base_url: str = Field(default="", alias="GMI_BASE_URL")
    gmi_model: str = Field(default="", alias="GMI_MODEL")
    # GMI's prices, USD per million tokens. Unset: priced at the Gemini rates above.
    gmi_price_in_per_m: float | None = Field(default=None, alias="GMI_PRICE_IN_PER_M")
    gmi_price_out_per_m: float | None = Field(default=None, alias="GMI_PRICE_OUT_PER_M")

    @field_validator("gmi_price_in_per_m", "gmi_price_out_per_m", mode="before")
    @classmethod
    def _empty_price(cls, v: object) -> object:
        """An empty GMI_PRICE_* (a template's blank line) means not set, not a settings error."""
        return None if isinstance(v, str) and not v.strip() else v

    # Where v2 keeps every model answer on disk (keyed by the PDF, page, provider, model and prompt),
    # so building the same PDF again costs nothing. Unset: "v2-cache" next to STORAGE_LOCAL_ROOT.
    v2_cache_dir: str = Field(default="", alias="V2_CACHE_DIR")

    # --- Plan payments (Razorpay Standard Checkout) ------------------------------
    # Both keys set = admins can pay for a plan on Credits & plan; unset = the page says
    # payments aren't set up. Prices are the PLAN_PRICE_INR_* settings below, never the browser's.
    razorpay_key_id: str | None = Field(default=None, alias="RAZORPAY_KEY_ID")
    razorpay_key_secret: str | None = Field(default=None, alias="RAZORPAY_KEY_SECRET")
    # Optional: the secret of a Razorpay webhook (payment.captured, payment.failed, order.paid,
    # refund.processed) pointed at
    # /api/payments/razorpay/webhook, so a payment still counts if the browser closes first.
    razorpay_webhook_secret: str | None = Field(default=None, alias="RAZORPAY_WEBHOOK_SECRET")
    # Razorpay's API. Only a local test stand-in changes this; production always uses Razorpay's.
    razorpay_api_url: str = Field(default="https://api.razorpay.com/v1", alias="RAZORPAY_API_URL")
    # Live keys (rzp_live_...) take real money. They are refused (payments stay off) unless this is
    # set to true on purpose; test keys (rzp_test_...) always work.
    razorpay_allow_live: bool = Field(default=False, alias="RAZORPAY_ALLOW_LIVE")
    # An order still waiting this many minutes after it was opened is checked with Razorpay's
    # Orders API (the worker does it every few minutes), in case the browser and the webhook both
    # missed the payment. A closed or failed order is checked once, after the same time.
    razorpay_reconcile_after_minutes: int = Field(default=15, ge=0, alias="RAZORPAY_RECONCILE_AFTER_MINUTES")
    # What one month of Starter and of Pro costs, in whole rupees. No default: they are set with
    # the Razorpay keys. A plan whose price isn't set shows no price and can't be paid for yet.
    plan_price_inr_starter: int | None = Field(default=None, alias="PLAN_PRICE_INR_STARTER")
    plan_price_inr_pro: int | None = Field(default=None, alias="PLAN_PRICE_INR_PRO")
    # The free trial (app.trial): a workspace on the Free plan may upload for this many days after
    # it was made, at most this many PDFs in any 24 hours, each built up to this many pages (the
    # rest shown blurred on the web page and in the PDF), within this many AI credits in all.
    # Then it is asked to upgrade. TRIAL_ENABLED=false: the Free plan is 50 AI credits a month.
    trial_enabled: bool = Field(default=True, alias="TRIAL_ENABLED")
    trial_days: int = Field(default=7, ge=1, alias="TRIAL_DAYS")
    trial_daily_pdfs: int = Field(default=3, ge=1, alias="TRIAL_DAILY_PDFS")
    trial_pages: int = Field(default=10, ge=1, alias="TRIAL_PAGES")
    trial_credits: int = Field(default=150, ge=0, alias="TRIAL_CREDITS")

    @field_validator("cookie_secure", "mfa_required_for_admins", "allow_self_signup", "s3_path_style",
                     "razorpay_allow_live", "razorpay_reconcile_after_minutes", "trial_enabled", "trial_days",
                     "trial_daily_pdfs", "trial_pages", "trial_credits", "smtp_port", mode="before")
    @classmethod
    def _empty_means_default(cls, v: object, info: ValidationInfo) -> object:
        """An empty switch or number (a template's blank line, e.g. `RAZORPAY_ALLOW_LIVE=`) means
        its default, not a settings error: one blank line stopped the worker from starting."""
        if isinstance(v, str) and not v.strip():
            return cls.model_fields[info.field_name].default
        return v

    @field_validator("plan_price_inr_starter", "plan_price_inr_pro", mode="before")
    @classmethod
    def _whole_rupees(cls, v: object) -> int | None:
        """Empty = not set. Anything but a whole number of rupees above 0 (no commas, decimals
        or currency signs) stops the settings from loading, so a typo can't charge a wrong price."""
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        text = str(v).strip()
        if isinstance(v, bool) or not (text.isascii() and text.isdigit()) or int(text) <= 0:
            raise ValueError("must be a whole number of rupees above 0, like 1500")
        return int(text)

    # Credit packs a workspace admin buys on Usage ("Add more"), as credits:rupees pairs,
    # comma-separated, e.g. "500:2000,2000:7000". No default: with none set, Add more says packs
    # aren't on sale yet. Bought credits are added once Razorpay's signature (or webhook) is
    # checked, never from the browser's word, and are used after the plan's monthly credits.
    credit_packs: str = Field(default="", alias="CREDIT_PACKS")

    @field_validator("credit_packs", mode="before")
    @classmethod
    def _packs(cls, v: object) -> str:
        """Each pack is "<credits>:<whole rupees>", both whole numbers above 0, one pack per
        number of credits. Anything else stops the settings from loading, like a plan price."""
        if v is None or not str(v).strip():
            return ""
        seen: set[int] = set()
        for part in str(v).split(","):
            credits, sep, rupees = part.strip().partition(":")
            if not (sep and credits.isascii() and credits.isdigit() and rupees.isascii() and rupees.isdigit()
                    and int(credits) > 0 and int(rupees) > 0):
                raise ValueError('must be credits:rupees pairs of whole numbers above 0, like "500:2000,2000:7000"')
            if int(credits) in seen:
                raise ValueError("lists the same number of credits twice")
            seen.add(int(credits))
        return str(v).strip()

    @property
    def credit_pack_prices(self) -> list[tuple[int, int]]:
        """The packs on sale as (credits, whole rupees), fewest credits first."""
        if not self.credit_packs:
            return []
        return sorted((int(c), int(r)) for c, _, r in (p.strip().partition(":") for p in self.credit_packs.split(",")))

    # --- Jobs -----------------------------------------------------------------
    job_max_attempts: int = Field(default=3, alias="JOB_MAX_ATTEMPTS")
    # Several jobs at once, so one long report never holds up a new upload.
    job_concurrency: int = Field(default=3, alias="JOB_CONCURRENCY")
    # A job running longer than this is stopped and recorded as failed (the worker slot restarts).
    job_timeout_seconds: int = Field(default=1200, alias="JOB_TIMEOUT_SECONDS")
    job_poll_seconds: float = Field(default=1.0, alias="JOB_POLL_SECONDS")

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def indexnow_on(self) -> bool:
        return self.indexnow if self.indexnow is not None else self.is_production

    @property
    def dashboard_url(self) -> str:
        """Where emailed links point. A localhost DASHBOARD_BASE_URL (a laptop's .env) is
        never sent from a deployed platform: the platform domain is used instead."""
        import os
        url = self.dashboard_base_url.rstrip("/")
        deployed = self.is_production or bool(os.environ.get("VERCEL") or os.environ.get("RAILWAY_ENVIRONMENT"))
        if deployed and any(m in url for m in ("localhost", "127.0.0.1")):
            return f"https://{self.platform_domain}"
        return url

    def preview_origin(self, slug: str) -> str:
        """The workspace's preview site. A host pattern made for a laptop (localhost) is
        only used in local development; anywhere else the site is served by path on the
        platform domain, which needs no wildcard DNS or separate server."""
        import os
        if self.public_sites_base_url:
            return f"{self.public_sites_base_url.rstrip('/')}/{slug}"
        local = any(m in self.preview_url_pattern for m in ("localhost", "127.0.0.1"))
        deployed = self.is_production or bool(os.environ.get("VERCEL") or os.environ.get("RAILWAY_ENVIRONMENT"))
        if local and deployed:
            return f"https://{self.platform_domain}/sites/{slug}"
        return f"{self.public_scheme}://{self.preview_url_pattern.replace('{tenant_slug}', slug)}{self.public_port_suffix}"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
