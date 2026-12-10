"""Public English report addresses. Published bundles and private previews keep their storage paths."""

from __future__ import annotations

from functools import lru_cache
import html
import re

from app.render.site import ORIGIN_PLACEHOLDER

LOCALE = "en-us"
PREFIX = "/" + LOCALE + "/"
WORKSPACE_PAGES = frozenset(("/", "/archive/", "/latest/"))
# Workspace pages that only redirect to a report: a sitemap lists pages, never redirects
REDIRECT_PAGES = frozenset(("/latest/",))


def report_path(path: str) -> str:
    """The reader-facing address for a raw bundle path, including a report titled “en-us”."""
    return PREFIX + path.lstrip("/")


@lru_cache(maxsize=128)
def _report_links(roots: tuple[str, ...]) -> re.Pattern:
    # Only URLs bearing the renderer's origin marker can be ours. A report's trailing slash
    # keeps a similarly named report or a workspace-level asset from matching its prefix.
    return re.compile(re.escape(ORIGIN_PLACEHOLDER) + "((?:" + "|".join(re.escape(r) for r in roots) + r")[\w.%~+/-]*)")


def site_text(text: str, origin: str, manifest: dict, *, workspace_path: str | None = None) -> str:
    """Resolve links in HTML, Markdown and machine-readable files, including immutable older bundles."""
    roots = tuple(r["base"] for r in manifest.get("reports", ()) if r.get("base") and r["base"] != "/")
    if not roots and "reports" not in manifest:
        # Early manifests have a report_id on their files but no report listing. Its shortest
        # directory entry is the report landing page; all its sections and files share that root.
        starts = {}
        for path, entry in manifest.get("paths", {}).items():
            rid = entry.get("report_id")
            if rid and path.endswith("/") and (rid not in starts or len(path) < len(starts[rid])):
                starts[rid] = path
        roots = tuple(starts.values())
    if roots and ORIGIN_PLACEHOLDER in text:
        collisions = WORKSPACE_PAGES.intersection(roots)
        if collisions:
            # A report titled “Archive” can have the same raw URL as the workspace archive.
            # Protect the template's workspace navigation while its report cards keep their own URLs.
            def navigation(match: re.Match) -> str:
                block = match[0]
                for path in collisions:
                    block = block.replace(f'href="{ORIGIN_PLACEHOLDER}{path}"', f'href="{origin}{path}"')
                return block
            text = re.sub(r'<nav aria-label="Site">.*?</nav>', navigation, text, flags=re.S)
            if workspace_path in collisions:
                text = re.sub(r"<head>.*?</head>",
                              lambda m: m[0].replace(ORIGIN_PLACEHOLDER + workspace_path + '"',
                                                     origin + workspace_path + '"'), text, count=1, flags=re.S)
            if workspace_path == "/llms.txt":
                text = text.replace(f"- [Archive]({ORIGIN_PLACEHOLDER}/archive/)", f"- [Archive]({origin}/archive/)")
        paths = manifest.get("paths", {})
        def published(match: re.Match) -> str:
            path = match[1]
            entry = paths.get(path)
            # A workspace asset such as its logo can sit below a report titled “Assets”.
            if entry and not entry.get("report_id") and path not in roots:
                return origin + path
            return origin + report_path(path)
        text = _report_links(roots).sub(published, text)
    return text.replace(ORIGIN_PLACEHOLDER, origin)


def sitemap(xml: str, origin: str) -> str:
    """Serve and submit the same canonical page list, including already published sitemap files."""
    workspace_pages = set(WORKSPACE_PAGES)

    def entry(match: re.Match) -> str:
        path = match[1]
        # The index writes the workspace pages first. A subsequent report may have that same raw path.
        if path in workspace_pages:
            workspace_pages.remove(path)
            if path in REDIRECT_PAGES:
                return ""
        else:
            path = report_path(path)
        return "<url><loc>" + html.escape(origin) + path + "</loc>" + match[2] + "</url>"

    return re.sub(r"<url>\s*<loc>" + re.escape(ORIGIN_PLACEHOLDER) + r"(/[^<]*)</loc>(.*?)</url>", entry, xml, flags=re.S)


def html_language(text: str) -> str:
    """Public-page language, social metadata and the one available language version."""
    text = text.replace('<html lang="en">', '<html lang="en-US">', 1)
    canonical = re.search(r'<link rel="canonical" href="([^"]+)">', text)
    if canonical:
        tags = '<meta property="og:locale" content="en_US">'
        tags += f'\n<link rel="alternate" hreflang="en-US" href="{canonical[1]}">'
        text = text[:canonical.end()] + "\n" + tags + text[canonical.end():]
    # Only edit the publisher's JSON-LD, which contains the Report's inLanguage property.
    return re.sub(r'(<script type="application/ld\+json">)(.*?)(</script>)',
                  lambda m: m[1] + re.sub(r'("inLanguage"\s*:\s*)"en"', r'\1"en-US"', m[2]) + m[3],
                  text, flags=re.S)
