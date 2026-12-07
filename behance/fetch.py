"""Behance transport: plain curl_cffi with chrome TLS on the data calls the
site's own pages make. No browser, no login. One session per request
thread on the exit config.BEHANCE_EXIT names (the server's own IP in
production); a retryable failure drops the session, so the retry rides a
fresh connection.

Two upstreams on www.behance.net (every call below answered 200 on 2026-12-05):

  POST /v3/graphql     {"query": <the full document>, "variables": {...}}.
                       Every page of the site reads its data here:
                       searches, a project, a profile and its lists, a
                       moodboard, galleries, jobs, freelancers, services.
                       The documents are in queries.py. An unknown record
                       answers HTTP 200 with a null root; a wrong variable
                       answers HTTP 200 with `errors`.
  GET  /v2/teams/<slug or id>            a team (404 for an unknown one)
  GET  /v2/teams/<id>/members            its members
  GET  /<slug>?offset=<cursor>           its projects, 48 at a time
  GET  /tags/search?type=tools&q=<name>  the tool tags behind a tools filter

What a call must carry, each measured by sending the call without it:

  cookie bcp + header x-bcp   the same value in both; any value the client
                              makes up passes. Without the pair: 403.
  x-requested-with            without it: 403 "A client or user is required"
  sec-fetch-dest/mode/site    without them the edge answers 403 "Forbidden"

The HTML pages are another matter (a script challenge, then a second
challenge page on about one load in four), so nothing here reads one.

The labels in an answer (a creative field, a service category, "Now")
follow the Accept-Language header, so every call asks for English,
whatever exit it leaves through.

Failure taxonomy (scraper_errors, mapped to HTTP by route_glue):
  BehanceUpstreamError  transport failure / 5xx / unexpected body   retryable
  BehanceBlocked        401 / 403 / 429 / a page where JSON was due  retryable
  BehanceBadRequest     the site rejected a variable                 never retried
  BehanceNotFound       unknown team (the GraphQL calls answer a
                        null root, which api.py turns into this)     never retried
"""
import threading
import uuid

import config
import egress
from behance import queries
from behance.refs import SITE
from scraper_errors import BadRequest, Blocked, NotFound, UpstreamError
from scraper_utils import retry, sessions

IMPERSONATE = "chrome"
TIMEOUT = 30
HOST = "www.behance.net"
GRAPHQL = SITE + "/v3/graphql"

# The headers the site's own page sends with a data call (samples of
# 2026-12-05). The session adds the browser's own: user-agent, the
# sec-ch-ua hints, accept-encoding and the cookies.
XHR_HEADERS = {
    "accept": "*/*",
    "priority": "u=1, i",
    "referer": SITE + "/",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "x-newrelic-id": "VgUFVldbGwsFU1BRDwUBVw==",
    "x-requested-with": "XMLHttpRequest",
}
GRAPHQL_HEADERS = {**XHR_HEADERS, "content-type": "application/json", "origin": SITE}

LABEL_LANGUAGE_COUNTRY = "us"   # the labels of an answer are asked in English on every exit


class BehanceUpstreamError(UpstreamError):
    """Transport failure, 5xx or an unexpected payload — retryable."""


class BehanceBlocked(BehanceUpstreamError, Blocked):
    """401 / 403 / 429, or a page where JSON was expected — retryable."""


class BehanceBadRequest(BadRequest):
    """The site rejected a variable of the call — never retried."""


class BehanceNotFound(NotFound):
    """No such record — never retried."""


# ---- sessions ------------------------------------------------------------------------

# One curl session per request thread (a curl handle must not be shared
# across threads). It carries the client id pair the site asks for: a
# value made up here, sent as the bcp cookie and as the x-bcp header.
_local = threading.local()


def _new_session():
    sess = egress.exit_session(config.BEHANCE_EXIT, impersonate=IMPERSONATE)
    client_id = str(uuid.uuid4())
    sess.cookies.set("bcp", client_id, domain=HOST)
    sess.headers.update({"x-bcp": client_id,
                         "accept-language": egress.accept_language(country=LABEL_LANGUAGE_COUNTRY)})
    return sess


def _session():
    return sessions.thread_session(_local, _new_session)


def _drop_session():
    """Close the thread's session so the retry rides a fresh connection / exit."""
    sessions.drop(_local)


def _retrying(fn):
    """fn() under the shared retry policy: only BehanceUpstreamError (Blocked
    included) is retried; NotFound and BadRequest surface at once."""
    return retry.run(fn, config, BehanceUpstreamError, lambda e: _drop_session())


# ---- one request ---------------------------------------------------------------------

def _json(resp, label):
    try:
        payload = resp.json()
    except Exception:
        raise BehanceBlocked(f"non-JSON answer for {label}: {resp.text[:120]!r}")
    if not isinstance(payload, dict):
        raise BehanceUpstreamError(f"unexpected payload for {label}: {resp.text[:120]!r}")
    return payload


def _refuse(status, label):
    if status in (401, 403, 429):
        raise BehanceBlocked(f"HTTP {status} for {label}")
    raise BehanceUpstreamError(f"HTTP {status} for {label}")


def _error_text(payload):
    errors = payload.get("errors")
    if not isinstance(errors, list) or not errors:
        return ""
    first = errors[0]
    return str(first.get("message") if isinstance(first, dict) else first)[:300]


def _is_variable_error(message):
    """The server's answer to a value it does not take: a wrong enum, a
    sort it does not have, a cursor it cannot read."""
    return message.startswith("Variable ") or "failed validation" in message or "must be a valid" in message


def gql(document, variables, label):
    """One GraphQL call -> the answer's `data` object. A call the server
    answers with `errors` and no data is a BadRequest when it names a
    variable, else an upstream error."""
    body = {"query": document, "variables": variables}

    def once():
        try:
            resp = _session().post(GRAPHQL, json=body, headers=GRAPHQL_HEADERS, timeout=TIMEOUT)
        except Exception as e:
            raise BehanceUpstreamError(f"request failed for {label}: {type(e).__name__}: {e}")
        if resp.status_code != 200:
            _refuse(resp.status_code, label)
        payload = _json(resp, label)
        data = payload.get("data")
        if not isinstance(data, dict):
            message = _error_text(payload)
            if _is_variable_error(message):
                raise BehanceBadRequest(message)
            raise BehanceUpstreamError(f"{label} answered no data: {message or str(payload)[:160]!r}")
        return data
    return _retrying(once)


def get_json(path, params, label, not_found=None):
    """GET one of the site's JSON paths -> the decoded object. A 404 raises
    BehanceNotFound with `not_found` as its message."""
    def once():
        try:
            resp = _session().get(SITE + path, params=params or None, headers=XHR_HEADERS, timeout=TIMEOUT)
        except Exception as e:
            raise BehanceUpstreamError(f"request failed for {label}: {type(e).__name__}: {e}")
        if resp.status_code == 404:
            raise BehanceNotFound(not_found or f"{label} not found")
        if resp.status_code != 200:
            _refuse(resp.status_code, label)
        return _json(resp, label)
    return _retrying(once)


# ---- searches ------------------------------------------------------------------------

def fetch_projects_search(query, search_filter, first, after):
    variables = {"query": query or "", "queryString": query or "", "filter": search_filter, "first": first,
                 "after": after, "shouldFetchRecommendedTags": False, "shouldFetchProjectCovers": False,
                 "tagLimit": 0}
    return gql(queries.PROJECTS_SEARCH, variables, f"project search {query!r}")


def fetch_users_search(query, search_filter, first, after):
    variables = {"query": query or "", "filter": search_filter, "first": first, "after": after}
    return gql(queries.USERS_SEARCH, variables, f"user search {query!r}")


def fetch_images_search(query, search_filter, first, after):
    variables = {"query": query or "", "queryString": query or "", "filter": search_filter, "first": first,
                 "after": after, "shouldIncludeSimilarStyles": False, "shouldFetchRecommendedTags": False,
                 "tagLimit": 0}
    return gql(queries.IMAGES_SEARCH, variables, f"image search {query!r}")


def fetch_assets_search(query, search_filter, first, after):
    variables = {"query": query or "", "filter": search_filter, "first": first, "after": after}
    return gql(queries.ASSETS_SEARCH, variables, f"asset search {query!r}")


def fetch_teams_search(query, search_filter, first, after):
    variables = {"query": query or "", "filter": search_filter, "first": first, "after": after}
    return gql(queries.TEAMS_SEARCH, variables, f"team search {query!r}")


def fetch_freelancers_search(query, search_filter, first, after):
    variables = {"query": query or "", "filter": search_filter, "first": first, "after": after}
    if search_filter.get("category"):
        variables["category"] = search_filter["category"]      # the page sends it in both places
    return gql(queries.FREELANCERS_SEARCH, variables, f"freelancer search {query!r}")


def fetch_services_search(query, search_filter, first, after):
    variables = {"query": query or "", "serviceSearchFilter": search_filter, "first": first, "after": after}
    return gql(queries.SERVICES_SEARCH, variables, f"service search {query!r}")


def fetch_jobs_search(query, search_filter, sort, first, page):
    variables = {"first": first, "page": page, "filter": search_filter, "sort": sort,
                 "isFetchingJobsFromFeed": True, "isFetchingSavedJobs": False, "isFetchingAppliedJobs": False}
    if query:
        variables["query"] = query
    return gql(queries.JOBS_SEARCH, variables, f"job search {query!r}")


def fetch_suggestions(term, limit):
    return gql(queries.SUGGESTIONS, {"term": term, "limit": limit}, f"suggestions {term!r}")


# ---- one record ----------------------------------------------------------------------

def fetch_project(project_id):
    return gql(queries.PROJECT, {"projectId": project_id}, f"project {project_id}")


def fetch_project_comments(project_id, first, after):
    variables = {"projectId": project_id, "first": first, "endCursor": after}
    return gql(queries.PROJECT_COMMENTS, variables, f"comments of project {project_id}")


def fetch_user(username):
    variables = {"username": username, "shouldIncludeDismissedLinkedInPrompt": False,
                 "shouldFetchIntentProject": False}
    return gql(queries.USER, variables, f"user {username}")


def fetch_bulk(kind, refs):
    """Up to queries.MAX_ALIASES records in one request -> {alias: record or None}."""
    return gql(queries.bulk(kind, refs), {}, f"{len(refs)} {kind}")


def fetch_job(job_id, freelance):
    variables = ({"freelanceJobId": job_id, "isFreelanceBrief": True} if freelance
                 else {"fullTimeJobId": job_id, "isFreelanceBrief": False})
    return gql(queries.JOB, variables, f"job {job_id}")


def fetch_service(service_id):
    return gql(queries.SERVICE, {"id": service_id}, f"service {service_id}")


def fetch_moodboard(moodboard_id, first, after):
    variables = {"id": moodboard_id, "firstItem": first, "afterItem": after, "shouldGetRecommendations": False,
                 "shouldGetItems": True, "shouldGetMoodboardFields": True}
    return gql(queries.MOODBOARD, variables, f"moodboard {moodboard_id}")


# ---- a user's lists ------------------------------------------------------------------

def fetch_user_projects(username, first, after):
    return gql(queries.USER_PROJECTS, {"username": username, "first": first, "after": after},
               f"projects of {username}")


def fetch_user_appreciations(username, first, after):
    return gql(queries.USER_APPRECIATIONS, {"username": username, "first": first, "after": after},
               f"appreciations of {username}")


def fetch_user_followers(username, first, after):
    document = queries.USER_FOLLOWERS if config.BEHANCE_FOLLOWER_PROJECTS else queries.USER_FOLLOWERS_BARE
    return gql(document, {"username": username, "first": first, "after": after}, f"followers of {username}")


def fetch_user_following(username, first, after):
    document = queries.USER_FOLLOWING if config.BEHANCE_FOLLOWER_PROJECTS else queries.USER_FOLLOWING_BARE
    return gql(document, {"username": username, "first": first, "after": after}, f"following of {username}")


def fetch_user_moodboards(username, first, after):
    return gql(queries.USER_MOODBOARDS, {"username": username, "first": first, "after": after},
               f"moodboards of {username}")


def fetch_user_services(username):
    return gql(queries.USER_SERVICES, {"username": username}, f"services of {username}")


def fetch_user_reviews(username):
    return gql(queries.USER_REVIEWS, {"username": username}, f"reviews of {username}")


# ---- galleries -----------------------------------------------------------------------

def fetch_galleries():
    return gql(queries.GALLERIES, {}, "galleries")


def fetch_gallery_projects(slug, first, after):
    variables = {"slug": slug, "after": after, "isWebp": False, "itemsPerPage": first}
    return gql(queries.GALLERY_PROJECTS, variables, f"gallery {slug}")


def fetch_sub_gallery_projects(parent_slug, slug, first, after):
    variables = {"slug": slug, "parentSlug": parent_slug, "after": after, "isWebp": False, "itemsPerPage": first}
    return gql(queries.SUB_GALLERY_PROJECTS, variables, f"gallery {parent_slug}/{slug}")


# ---- reference lists -----------------------------------------------------------------

def fetch_creative_fields():
    return gql(queries.CREATIVE_FIELDS, {}, "creative fields")


def fetch_service_categories():
    return gql(queries.SERVICE_CATEGORIES, {}, "service categories")


def fetch_tools(name):
    """The tool tags whose name matches `name` (the lookup behind the
    search page's Tools filter) -> the raw tag rows."""
    payload = get_json("/tags/search", {"type": "tools", "q": name}, f"tools {name!r}")
    tags = payload.get("tags")
    return tags if isinstance(tags, list) else []


# ---- teams ---------------------------------------------------------------------------

def fetch_team(team):
    """A team by slug or id -> its record. Unknown -> BehanceNotFound."""
    payload = get_json(f"/v2/teams/{team}", None, f"team {team}", not_found=f"team {team} not found")
    record = payload.get("team")
    if not isinstance(record, dict):
        raise BehanceUpstreamError(f"team {team} answered no team: {str(payload)[:120]!r}")
    return record


def fetch_team_members(team_id, offset=None):
    return get_json(f"/v2/teams/{team_id}/members", {"offset": offset} if offset else None,
                    f"members of team {team_id}")


def fetch_team_projects(slug, offset=None):
    """One page of a team's projects (the team page asked as a data call)."""
    payload = get_json(f"/{slug}", {"offset": offset} if offset else None, f"projects of team {slug}",
                       not_found=f"team {slug} not found")
    if not isinstance(payload.get("section_content"), list):
        raise BehanceUpstreamError(f"projects of team {slug} answered no list: {str(payload)[:120]!r}")
    return payload
