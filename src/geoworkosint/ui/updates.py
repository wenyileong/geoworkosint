"""Is there a newer published release? (UI-20, opt-in)

Nothing here runs unless the person has switched the check on in Settings or pressed Check now. It asks
GitHub's public API for this project's latest published release (drafts and pre-releases are never
"latest"), reads at most 1 MB of the answer, compares version numbers, and reports. It never downloads or
installs anything: a newer release is shown as a link to its page, and only if that link is a release page
of this project. This is the only network request the program makes on its own initiative.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

REPO = "wenyileong/geoworkosint"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASE_PAGES = f"https://github.com/{REPO}/releases/"
TIMEOUT_S = 10
MAX_BYTES = 1_000_000


def parse_version(text: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (text or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def check(current: str, *, url: str = RELEASES_API, opener=None) -> dict:
    """``state`` is newer, current, none (no published release) or failed; with ``latest`` and ``url``."""
    from .. import __version__
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": f"GeoWork-OSINT/{__version__} (update check)"})
    try:
        with (opener or urllib.request.build_opener()).open(req, timeout=TIMEOUT_S) as r:
            data = json.loads(r.read(MAX_BYTES + 1)[:MAX_BYTES])
    except urllib.error.HTTPError as exc:
        if exc.code == 404:                       # the project has published no release yet
            return {"state": "none", "current": current}
        return {"state": "failed", "current": current, "reason": f"HTTP {exc.code}"}
    except (OSError, ValueError) as exc:
        return {"state": "failed", "current": current, "reason": type(exc).__name__}
    latest = parse_version(str(data.get("tag_name", ""))) if isinstance(data, dict) else None
    mine = parse_version(current)
    if latest is None or mine is None:
        return {"state": "failed", "current": current, "reason": "unreadable version"}
    page = data.get("html_url") if isinstance(data.get("html_url"), str) else ""
    if not page.startswith(RELEASE_PAGES) or any(c in page for c in " \"'<>"):
        page = ""                                 # only ever a link to this project's own release pages
    return {"state": "newer" if latest > mine else "current", "current": current,
            "latest": ".".join(map(str, latest)), "url": page, "published": str(data.get("published_at") or "")[:10]}
