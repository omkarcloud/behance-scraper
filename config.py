"""Configuration for the Behance Scraper. Everything can be set with an environment
variable; the defaults work out of the box.

    PORT            port the API listens on (default 8000)
    BEHANCE_PROXY   proxy URL for every request, e.g. http://user:pass@host:port
                    (default: none, requests go out from your own connection). No proxy is
                    needed: Behance answers a home connection and a cloud server alike, and
                    the scraper reads the same data calls the site's own pages make.
    CACHE           0 fetches anew on every call (default 1: an answer is kept in memory for
                    a while)

Everything else below is a plain constant with a working default.
"""
import os

PORT = int(os.environ.get("PORT", "8000"))

BEHANCE_PROXY = os.environ.get("BEHANCE_PROXY") or None


# ---- what the code reads off config: defaults for a direct run ----
BEHANCE_BOOSTED_SPARE = 4
BEHANCE_COLD_PAGES = 5
BEHANCE_COMMENTS_PAGE = 48
BEHANCE_DROP_LISTED_BOOSTED = False
BEHANCE_EXIT = BEHANCE_PROXY      # the exit every session leaves through: your proxy, or direct
BEHANCE_FOLLOWERS_PAGE = 500
BEHANCE_FOLLOWER_PROJECTS = False
BEHANCE_LIST_PAGE = 50
BEHANCE_SEARCH_PAGE = 48
CACHE_ENABLED = os.environ.get("CACHE", "1").lower() not in ("0", "false", "no", "off")   # answers kept in memory for a while (cache.py)
MAX_RETRIES = 3
RETRY_BACKOFF = 2
