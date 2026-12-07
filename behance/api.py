"""The /behance/* endpoint functions (route_glue's route_table calls them
with the schema's loaded kwargs).

Caching (cache.cached_call) sits here, on the answers and on the pieces
several endpoints share:

  behance.team         a team record: teams/details answers it, teams/members
                       takes the team's id from it, teams/projects its slug
  behance.galleries    the gallery list: galleries/list answers it,
                       galleries/projects takes a gallery's name from it
  behance.tools        a tool's tag id by its name, behind every `tools` filter
  behance.fields / behance.service_categories    the two lists of search/filters

Three kinds of list, by how the site pages them (page sizes: config's
"--- behance ---" block and the constants below):

  offset lists   the cursor is the number of rows to skip, as base64 text,
                 so any page is one call: the user, asset, service,
                 freelancer and team searches, a gallery, a moodboard's
                 items, a profile's moodboards and its projects. Two
                 variations:
                   the project search  counts the rows of the list, not the
                                       paid rows it puts into an answer
                                       (_projects_search)
                   the image search    counts two rows per cursor step
  numbered       the job search takes a page number
  cursor lists   followers, following, appreciations, comments, a team's
                 members and projects: the cursor of the next page comes
                 with the page before it (_cursor_page). The API takes
                 `page` all the same: each page is cached with the cursor
                 that opens the next one, so a client walking the list pays
                 one upstream call a page, and a page asked cold walks at
                 most config.BEHANCE_COLD_PAGES pages before it.

A search counts its rows up to 10,000 and serves no row past that place:
under 10,000 an answer carries the total and the page count, at 10,000 it
says only whether a next page exists.
"""
import threading
import time
from collections import OrderedDict

import config
from behance import cache_config as ttl
from behance import fetch, parsers, refs
from behance.fetch import BehanceNotFound
from cache import cached_call

SEARCH_CEILING = 10000      # where a search stops counting and serving (2026-12-05)
# Where the project search puts paid rows into an answer when it has a
# query and the recommended sort: the 5th, 10th and 15th row of an answer
# from the top of the list, the 5th of one from further down (27 searches,
# 2026-12-05). Other sorts and a search without a query got none.
INJECTED_FIRST_PAGE = (4, 9, 14)
INJECTED_LATER_PAGE = (4,)
USER_PROJECTS_CALL = 20     # the most projects of a profile the site gives at once (48 and 100 asked, 20 came)
USER_PROJECTS_PAGE = 40     # one page of users/projects: two such calls
APPRECIATIONS_PAGE = 48     # the most appreciated projects the site gives at once (100 asked, 48 came)
USER_MOODBOARDS_PAGE = 48
MOODBOARD_PAGE = 40         # the most items of a moodboard the site gives at once (48, 100 and 200 asked, 40 came)
GALLERY_PAGE = 48           # a gallery page is 48 projects whatever size is asked
COMMENTS_CALL = 24          # the most comments the site gives at once (50 and 200 asked, 24 came)
TEAM_MEMBERS_CALL = 12      # a team's members come 12 at a time, whatever size is asked
TEAM_MEMBERS_PAGE = 48      # one page of teams/members: four such calls
TEAM_PROJECTS_PAGE = 48     # a team's projects come 48 at a time
CURSOR_MEMO_CAP = 20000     # cursors kept in this process (about 100 bytes each)


def _not_found(what):
    return BehanceNotFound(f"{what} not found")


# ---- shared pieces -------------------------------------------------------------------

def _fetch_tools(name):
    return parsers.parse_tools(fetch.fetch_tools(name))


def _tool(tool):
    """The `tools` param ({"id"} or {"name"}) -> {"id", "name"} of the tool
    the search filters on; None for no filter. A name is looked up on the
    site (the lookup behind its own Tools filter): the tool of that exact
    name, else the site's first match."""
    if not tool:
        return None
    if "id" in tool:
        return {"id": tool["id"], "name": None}
    found = cached_call("behance.tools", {"name": tool["name"].lower()}, _fetch_tools, ttl.TOOLS_CACHE)
    if not found:
        raise ValueError(f"tools: no tool named {tool['name']!r} on Behance (Adobe Photoshop, Figma, Blender).")
    exact = [t for t in found if (t["name"] or "").lower() == tool["name"].lower()]
    return (exact or found)[0]


def _place(data, state=refs.state_name):
    """country / state / city as a search filter reads them."""
    out = {}
    if data.get("country"):
        out["country"] = data["country"]
    if data.get("state"):
        out["state"] = state(data.get("country"), data["state"])
    if data.get("city"):
        out["city"] = data["city"]
    return out


def _search_filter(data, time_sorts=(), field_key="field"):
    """The filter object of a search from the schema's params; the keys an
    endpoint does not have are simply absent. -> (filter, the tool searched)."""
    out = {"sort": data["sort"], **_place(data)}
    if data["sort"] in time_sorts:
        out["time"] = data.get("time") or refs.PERIODS[refs.DEFAULT_TIME]
    if data.get("creative_field"):
        out[field_key] = data["creative_field"]["value"]
    tool = _tool(data.get("tools"))
    if tool:
        out["tools"] = tool["id"]
    if data.get("color"):
        out["color_hex"] = data["color"]
    return out, tool


def _search_pagination(page, per_page, conn, rows_in_answer, asked):
    """The pagination block of a search page: counted under the ceiling,
    else whether the answer was full and the next page is still served."""
    has_next = rows_in_answer >= asked and page * per_page < SEARCH_CEILING
    return parsers.pagination(page, per_page, parsers.total_count(conn), has_next, cap=SEARCH_CEILING)


def _offset_search(data, read, path, parse_row, per_page, rows_key, extra=None):
    """One page of an offset-paged search -> the answer."""
    page = data["page"]
    conn = parsers.connection(read(per_page, refs.cursor((page - 1) * per_page)), *path)
    nodes = parsers.search_rows(conn)
    rows = [row for row in (parse_row(node) for node in nodes) if row]
    asked = {"query": data["query"]} if "query" in data else {}
    return {**asked, **(extra or {}), "count": len(rows), rows_key: rows,
            "pagination": _search_pagination(page, per_page, conn, len(nodes), per_page)}


# ---- cursor-paged lists --------------------------------------------------------------

# (list name, frozen params, page) -> (the cursor that opens the page, or False = no such page; when it was kept)
_cursors = OrderedDict()
_cursors_lock = threading.Lock()


def _list_key(name, params):
    return (name, tuple(sorted((key, str(value)) for key, value in params.items() if value is not None)))


def _known_cursor(key, page):
    """(True, cursor or False) when this process knows what opens `page`, else (False, None)."""
    with _cursors_lock:
        if (key, page) in _cursors:
            cursor, kept_at = _cursors[(key, page)]
            if time.monotonic() - kept_at < ttl.CURSOR_CACHE.total_seconds():
                _cursors.move_to_end((key, page))
                return True, cursor
            del _cursors[(key, page)]       # too old to trust: the list is walked again, and may have grown
    return False, None


def _remember_cursor(key, page, cursor):
    with _cursors_lock:
        _cursors[(key, page)] = (cursor or False, time.monotonic())
        _cursors.move_to_end((key, page))
        while len(_cursors) > CURSOR_MEMO_CAP:
            _cursors.popitem(last=False)


def _cursor_page(name, params, page, read_page, cache_ttl, walked=0):
    """Page `page` of a cursor list -> {"rows": [...], "next": the cursor of
    the page after it or None}. `read_page(cursor)` reads one page upstream
    -> (rows, next cursor); `params` identify the list (the cache key, with
    the page). `walked` counts the pages read upstream on the way to the
    one the caller asked."""
    key = _list_key(name, params)

    def build(**_):
        if walked > config.BEHANCE_COLD_PAGES:
            raise ValueError(f"page: this list is read page after page, and nobody has read the pages before "
                             f"this one lately. Ask the pages in order (at most {config.BEHANCE_COLD_PAGES} "
                             "pages ahead of the last one read).")
        cursor = _cursor_for(page)
        if cursor is False:
            return {"rows": [], "next": None}       # a page past the end is an empty page
        rows, following = read_page(cursor)
        return {"rows": rows, "next": following if rows else None}

    def _cursor_for(wanted):
        if wanted == 1:
            return None
        known, cursor = _known_cursor(key, wanted)
        if known:
            return cursor
        before = _cursor_page(name, params, wanted - 1, read_page, cache_ttl, walked + 1)
        return before["next"] or False

    result = cached_call(f"behance.{name}", {**params, "page": page}, build, cache_ttl)
    _remember_cursor(key, page + 1, result.get("next"))
    return result


def _cursor_pagination(page, per_page, result):
    # the site publishes no total for these lists: has_next follows the cursor it hands out
    return parsers.pagination(page, per_page, has_next=bool(result.get("next")))


# ---- projects ------------------------------------------------------------------------

def _projects_search(**data):
    """One page of the project search. With a query and the recommended
    sort the site puts paid rows into every answer at fixed places and
    cuts the answer to the size asked; its cursor counts the list's own
    rows. So the page asks a few rows more than it returns, leaves the
    paid rows out and keeps the page's size: page N is rows (N-1)*48 ..
    N*48 of the list, whatever was put in between."""
    page, per_page = data["page"], config.BEHANCE_SEARCH_PAGE
    offset = (page - 1) * per_page
    search_filter, tool = _search_filter(data, refs.PROJECT_TIME_SORTS)
    injected = ()
    if data.get("query") and data["sort"] == refs.PROJECT_SORTS["recommended"]:
        injected = INJECTED_LATER_PAGE if offset else INJECTED_FIRST_PAGE
    asked = per_page + (config.BEHANCE_BOOSTED_SPARE if injected else 0)
    conn = parsers.connection(fetch.fetch_projects_search(data.get("query"), search_filter, asked,
                                                          refs.cursor(offset)), "search")
    answered = len(conn.get("nodes") or [])
    rows = parsers.search_rows(conn, injected)[:per_page]
    if config.BEHANCE_DROP_LISTED_BOOSTED:
        rows = [row for row in rows if not row.get("isBoosted")]
    projects = parsers.parse_projects(rows, boosted=True)
    return {"query": data.get("query"), "tool": tool, "count": len(projects), "projects": projects,
            "pagination": _search_pagination(page, per_page, conn, answered, asked)}


def projects_search(**data):
    return cached_call("behance.projects_search", data, _projects_search, ttl.SEARCH_CACHE)


def _projects_details(project):
    record = parsers.parse_project(fetch.fetch_project(project))
    if not record:
        raise _not_found(f"project {project}")
    return record


def projects_details(**data):
    return cached_call("behance.project", data, _projects_details, ttl.PROJECT_CACHE)


def _read_comments(project):
    """read_page for a project's comments: one page is as many calls of
    COMMENTS_CALL as fill config.BEHANCE_COMMENTS_PAGE."""
    def read(cursor):
        comments = []
        while len(comments) < config.BEHANCE_COMMENTS_PAGE:
            wanted = min(COMMENTS_CALL, config.BEHANCE_COMMENTS_PAGE - len(comments))
            got, cursor, exists = parsers.parse_comments(fetch.fetch_project_comments(project, wanted, cursor))
            if not exists:
                raise _not_found(f"project {project}")
            comments += got
            if not cursor:
                break
        return comments, cursor
    return read


def projects_comments(**data):
    project, page = data["project"], data["page"]
    result = _cursor_page("project_comments", {"project": project}, page, _read_comments(project),
                          ttl.COMMENTS_CACHE)
    return {"project_id": project, "count": len(result["rows"]), "comments": result["rows"],
            "pagination": _cursor_pagination(page, config.BEHANCE_COMMENTS_PAGE, result)}


def _bulk(kind, wanted, parse, key):
    """Up to 30 records in one upstream request -> the ones the site has,
    in the order asked, and the refs it does not have."""
    answered = fetch.fetch_bulk(kind, wanted)
    records, missing = [], []
    for place, ref in enumerate(wanted):
        record = parse(answered.get(f"r{place}"))
        if record:
            records.append(record)
        else:
            missing.append(ref)
    return {"count": len(records), key: records, "not_found": missing}


def _projects_bulk(projects):
    return _bulk("projects", projects, parsers.parse_bulk_project, "projects")


def projects_bulk(**data):
    return cached_call("behance.projects_bulk", data, _projects_bulk, ttl.PROJECT_CACHE)


# ---- users ---------------------------------------------------------------------------

def _users_search(**data):
    search_filter, tool = _search_filter(data, refs.USER_TIME_SORTS)
    if data.get("availability"):
        search_filter["userAvailability"] = {data["availability"]: True}
    if data.get("has_pro"):
        search_filter["hasSubscription"] = True
    if data.get("is_featured_freelancer"):
        search_filter["isFeaturedFreelancer"] = True
    return _offset_search(data, lambda first, after: fetch.fetch_users_search(data.get("query"), search_filter,
                                                                              first, after),
                          ("search",), parsers.parse_user_row, config.BEHANCE_SEARCH_PAGE, "users", {"tool": tool})


def users_search(**data):
    return cached_call("behance.users_search", data, _users_search, ttl.SEARCH_CACHE)


def _users_details(username):
    record = parsers.parse_user(fetch.fetch_user(username))
    if not record:
        raise _not_found(f"user {username}")
    return record


def users_details(**data):
    return cached_call("behance.user", data, _users_details, ttl.USER_CACHE)


def _users_bulk(usernames):
    return _bulk("users", usernames, parsers.parse_bulk_user, "users")


def users_bulk(**data):
    return cached_call("behance.users_bulk", data, _users_bulk, ttl.USER_CACHE)


def _user_connection(data, username, field):
    """The list `field` of a profile answer; an unknown username (a null user) -> NotFound."""
    if not isinstance(data.get("user"), dict):
        raise _not_found(f"user {username}")
    return parsers.connection(data, "user", field)


def _users_projects(username, page):
    offset = (page - 1) * USER_PROJECTS_PAGE
    nodes, more = [], False
    for start in range(offset, offset + USER_PROJECTS_PAGE, USER_PROJECTS_CALL):
        conn = _user_connection(fetch.fetch_user_projects(username, USER_PROJECTS_CALL, refs.cursor(start)),
                                username, "profileProjects")
        got = parsers.search_rows(conn)
        nodes += got
        more = bool(parsers.end_cursor(conn)) and len(got) >= USER_PROJECTS_CALL
        if not more:
            break
    projects = parsers.parse_projects(nodes)
    return {"username": username, "count": len(projects), "projects": projects,
            "pagination": parsers.pagination(page, USER_PROJECTS_PAGE, has_next=more)}


def users_projects(**data):
    return cached_call("behance.user_projects", data, _users_projects, ttl.USER_LIST_CACHE)


def _read_appreciations(username):
    def read(cursor):
        conn = _user_connection(fetch.fetch_user_appreciations(username, APPRECIATIONS_PAGE, cursor), username,
                                "appreciatedProjects")
        return parsers.parse_projects(parsers.search_rows(conn)), parsers.end_cursor(conn)
    return read


def users_appreciations(**data):
    username, page = data["username"], data["page"]
    result = _cursor_page("user_appreciations", {"username": username}, page, _read_appreciations(username),
                          ttl.USER_LIST_CACHE)
    return {"username": username, "count": len(result["rows"]), "projects": result["rows"],
            "pagination": _cursor_pagination(page, APPRECIATIONS_PAGE, result)}


def _read_follows(username, read_upstream, field):
    def read(cursor):
        conn = _user_connection(read_upstream(username, config.BEHANCE_FOLLOWERS_PAGE, cursor), username, field)
        rows = [row for row in (parsers.parse_follower(node) for node in parsers.search_rows(conn)) if row]
        return rows, parsers.end_cursor(conn)
    return read


def _follows(name, read_upstream, field, rows_key, data):
    username, page = data["username"], data["page"]
    result = _cursor_page(name, {"username": username}, page, _read_follows(username, read_upstream, field),
                          ttl.FOLLOWERS_CACHE)
    return {"username": username, "count": len(result["rows"]), rows_key: result["rows"],
            "pagination": _cursor_pagination(page, config.BEHANCE_FOLLOWERS_PAGE, result)}


def users_followers(**data):
    return _follows("user_followers", fetch.fetch_user_followers, "followers", "followers", data)


def users_following(**data):
    return _follows("user_following", fetch.fetch_user_following, "following", "following", data)


def _users_moodboards(username, page):
    conn = _user_connection(fetch.fetch_user_moodboards(username, USER_MOODBOARDS_PAGE,
                                                        refs.cursor((page - 1) * USER_MOODBOARDS_PAGE)),
                            username, "moodboards")
    nodes = parsers.search_rows(conn)
    boards = [row for row in (parsers.parse_moodboard_row(node) for node in nodes) if row]
    more = bool(parsers.end_cursor(conn)) and len(nodes) >= USER_MOODBOARDS_PAGE
    return {"username": username, "count": len(boards), "moodboards": boards,
            "pagination": parsers.pagination(page, USER_MOODBOARDS_PAGE, has_next=more)}


def users_moodboards(**data):
    return cached_call("behance.user_moodboards", data, _users_moodboards, ttl.USER_LIST_CACHE)


def _users_services(username):
    user, services = parsers.parse_user_services(fetch.fetch_user_services(username), refs.SERVICE_CATEGORIES)
    if not user:
        raise _not_found(f"user {username}")
    return {"user": user, "count": len(services), "services": services}


def users_services(**data):
    return cached_call("behance.user_services", data, _users_services, ttl.SERVICE_CACHE)


def _users_reviews(username):
    record = parsers.parse_user_reviews(fetch.fetch_user_reviews(username))
    if not record:
        raise _not_found(f"user {username}")
    return {"user": record["user"], "freelance": record["freelance"], "count": len(record["reviews"]),
            "reviews": record["reviews"], "completed_jobs": record["completed_jobs"]}


def users_reviews(**data):
    return cached_call("behance.user_reviews", data, _users_reviews, ttl.REVIEWS_CACHE)


# ---- moodboards ----------------------------------------------------------------------

def _moodboards_details(moodboard, page):
    record, items = parsers.parse_moodboard(fetch.fetch_moodboard(moodboard, MOODBOARD_PAGE,
                                                                  refs.cursor((page - 1) * MOODBOARD_PAGE)))
    if not record:
        raise _not_found(f"moodboard {moodboard}")
    # the board counts its items itself (project_count); its own "has next" flag is wrong on a full page
    return {"moodboard": record, "count": len(items), "items": items,
            "pagination": parsers.pagination(page, MOODBOARD_PAGE, total=record["project_count"] or 0)}


def moodboards_details(**data):
    return cached_call("behance.moodboard", data, _moodboards_details, ttl.MOODBOARD_CACHE)


# ---- images and assets ---------------------------------------------------------------

def _images_search(**data):
    """One page of the image search. Its cursor counts two rows a step
    (cursor 24 opens at the 49th row), so page N opens at cursor (N-1)*24."""
    page, per_page = data["page"], config.BEHANCE_SEARCH_PAGE
    search_filter, tool = _search_filter(data, field_key="creative_fields")
    if data.get("is_gif"):
        search_filter["gif"] = "1"
    if data.get("similar_to"):
        search_filter["similarStyleImagesId"] = data["similar_to"]
    conn = parsers.connection(fetch.fetch_images_search(data.get("query"), search_filter, per_page,
                                                        refs.cursor((page - 1) * per_page // 2)), "search")
    nodes = parsers.search_rows(conn)
    images = [row for row in (parsers.parse_image_row(node) for node in nodes) if row]
    return {"query": data.get("query"), "tool": tool, "count": len(images), "images": images,
            "pagination": _search_pagination(page, per_page, conn, len(nodes), per_page)}


def images_search(**data):
    return cached_call("behance.images_search", data, _images_search, ttl.SEARCH_CACHE)


def _assets_search(**data):
    search_filter = {"sort": data["sort"]}
    if data.get("category"):
        search_filter["category"] = data["category"]
    if data.get("price"):
        search_filter["priceTier"] = data["price"]
    if data.get("file_type"):
        search_filter["extensionTypes"] = [data["file_type"]]
    return _offset_search(data, lambda first, after: fetch.fetch_assets_search(data.get("query"), search_filter,
                                                                               first, after),
                          ("assets",), parsers.parse_asset_row, config.BEHANCE_LIST_PAGE, "assets")


def assets_search(**data):
    return cached_call("behance.assets_search", data, _assets_search, ttl.SEARCH_CACHE)


# ---- galleries -----------------------------------------------------------------------

def _fetch_galleries():
    return parsers.parse_galleries(fetch.fetch_galleries())


def _galleries():
    return cached_call("behance.galleries", {}, _fetch_galleries, ttl.GALLERIES_CACHE)


def galleries_list(**data):
    galleries = _galleries()
    return {"count": len(galleries), "galleries": galleries}


def _galleries_projects(gallery, sub_gallery, page):
    after = refs.cursor((page - 1) * GALLERY_PAGE)
    if sub_gallery:
        answer = fetch.fetch_sub_gallery_projects(gallery, sub_gallery, GALLERY_PAGE, after)
    else:
        answer = fetch.fetch_gallery_projects(gallery, GALLERY_PAGE, after)
    conn = parsers.parse_gallery_page(answer, sub=bool(sub_gallery))
    if conn is None:
        raise _not_found(f"gallery {gallery}/{sub_gallery}" if sub_gallery else f"gallery {gallery}")
    nodes = parsers.search_rows(conn)
    projects = parsers.parse_projects(nodes)
    brief, sub_brief = parsers.gallery_brief(_galleries(), gallery, sub_gallery)
    more = bool(parsers.end_cursor(conn)) and len(nodes) >= GALLERY_PAGE
    return {"gallery": brief, "sub_gallery": sub_brief, "count": len(projects), "projects": projects,
            "pagination": parsers.pagination(page, GALLERY_PAGE, has_next=more)}


def galleries_projects(**data):
    named = data["gallery"]
    params = {"gallery": named["gallery"], "sub_gallery": named["sub_gallery"] or data.get("sub_gallery"),
              "page": data["page"]}
    return cached_call("behance.gallery_projects", params, _galleries_projects, ttl.GALLERY_CACHE)


# ---- jobs ----------------------------------------------------------------------------

def _dollars_to_cents(value):
    return int(round(value * 100)) if value is not None else None


def _jobs_search(**data):
    """One page of the job search. A location with no job answers the
    site's remote jobs instead, flagged as a fallback: those are not what
    was asked, so the page is empty."""
    page, per_page = data["page"], config.BEHANCE_LIST_PAGE
    search_filter = _place(data, state=refs.state_code)
    if "state" in search_filter:
        search_filter["locationState"] = search_filter.pop("state")
    if data.get("job_type"):
        search_filter["jobTypes"] = [data["job_type"]]
    if data.get("remote_status"):
        search_filter["remoteStatus"] = data["remote_status"]
    if data.get("creative_field"):
        search_filter["creativeFields"] = [data["creative_field"]["value"]]
    for key, name in (("budget_min", "budgetMin"), ("budget_max", "budgetMax")):
        if data.get(key) is not None:
            search_filter[name] = _dollars_to_cents(data[key])
    conn = parsers.connection(fetch.fetch_jobs_search(data.get("query"), search_filter, data["sort"], per_page, page),
                              "combinedJobListings")
    meta = conn.get("metaContent") or {}
    fallback = bool(meta.get("isRemoteFallback"))
    jobs = [] if fallback else [row for row in (parsers.parse_job_row(node) for node in parsers.search_rows(conn))
                                if row]
    total = 0 if fallback else (meta.get("totalJobs") or 0)
    return {"query": data.get("query"), "count": len(jobs), "jobs": jobs,
            "pagination": parsers.pagination(page, per_page, total=total)}


def jobs_search(**data):
    return cached_call("behance.jobs_search", data, _jobs_search, ttl.JOBS_SEARCH_CACHE)


def _job(job_id, kind):
    record = parsers.parse_job(fetch.fetch_job(job_id, freelance=(kind == "freelance")))
    if not record:
        raise _not_found(f"{kind} job {job_id}")
    return record


def jobs_details(**data):
    """A job link says its kind. A bare id does not, and the two kinds
    number their jobs apart: it is looked up as full-time, then as
    freelance (refs.BARE_JOB_ID_KINDS), unless `job_type` says which."""
    job = data["job"]
    kind = job["kind"] or data.get("job_type")
    for candidate in ((kind,) if kind else refs.BARE_JOB_ID_KINDS):
        try:
            return cached_call("behance.job", {"job_id": job["id"], "kind": candidate}, _job, ttl.JOB_CACHE)
        except BehanceNotFound:
            continue
    raise _not_found(f"{kind} job {job['id']}" if kind else f"job {job['id']}")


# ---- freelancers and services --------------------------------------------------------

def _freelancers_search(**data):
    search_filter, tool = _search_filter(data)
    if data.get("category"):
        search_filter["category"] = data["category"]
    for key, name in (("is_available_now", "isAvailableNow"), ("has_completed_projects", "hasCompletedProjects"),
                      ("has_pro", "hasSubscription"), ("is_featured_freelancer", "isFeaturedFreelancer")):
        if data.get(key):
            search_filter[name] = True
    return _offset_search(data, lambda first, after: fetch.fetch_freelancers_search(data.get("query"), search_filter,
                                                                                    first, after),
                          ("search",), parsers.parse_freelancer_row, config.BEHANCE_SEARCH_PAGE, "freelancers",
                          {"tool": tool})


def freelancers_search(**data):
    return cached_call("behance.freelancers_search", data, _freelancers_search, ttl.SEARCH_CACHE)


def _service_row(node):
    return parsers.parse_service(node, refs.SERVICE_CATEGORIES)


def _services_search(**data):
    search_filter = {"sort": data["sort"]}
    if data.get("category"):
        search_filter["categories"] = data["category"]
    if data.get("price_min") is not None:
        search_filter["priceMin"] = data["price_min"]
    if data.get("price_max") is not None:
        search_filter["priceMax"] = data["price_max"]
    return _offset_search(data, lambda first, after: fetch.fetch_services_search(data.get("query"), search_filter,
                                                                                 first, after),
                          ("services",), _service_row, config.BEHANCE_LIST_PAGE, "services")


def services_search(**data):
    return cached_call("behance.services_search", data, _services_search, ttl.SEARCH_CACHE)


def _services_details(service):
    record = _service_row(fetch.fetch_service(service).get("freelanceService"))
    if not record:
        raise _not_found(f"service {service}")
    return record


def services_details(**data):
    return cached_call("behance.service", data, _services_details, ttl.SERVICE_CACHE)


# ---- teams ---------------------------------------------------------------------------

def _teams_search(**data):
    """The teams, filtered. The site's team search takes a keyword and a sort
    and reads neither (any word, any sort answers one and the same list), so
    no keyword is sent and the sort is the one its page sends."""
    search_filter, _ = _search_filter({**data, "sort": refs.TEAM_SORT})
    return _offset_search(data, lambda first, after: fetch.fetch_teams_search(None, search_filter, first, after),
                          ("search",), parsers.parse_team_row, config.BEHANCE_SEARCH_PAGE, "teams")


def teams_search(**data):
    return cached_call("behance.teams_search", data, _teams_search, ttl.SEARCH_CACHE)


def _fetch_team(team):
    record = parsers.parse_team(fetch.fetch_team(team))
    if not record:
        raise _not_found(f"team {team}")
    return record


def _team(team):
    """A team by slug or id (cached). Unknown -> NotFound."""
    return cached_call("behance.team", {"team": team}, _fetch_team, ttl.TEAM_CACHE)


def teams_details(**data):
    return _team(data["team"])


def _brief(team):
    return {key: team[key] for key in ("id", "name", "slug", "link")}


def _read_members(team_id):
    """read_page for a team's members: one page is as many calls of
    TEAM_MEMBERS_CALL as fill TEAM_MEMBERS_PAGE."""
    def read(cursor):
        members = []
        while len(members) < TEAM_MEMBERS_PAGE:
            got, cursor = parsers.parse_team_members(fetch.fetch_team_members(team_id, cursor))
            members += got
            if not got or not cursor:
                return members, None
        return members, cursor
    return read


def teams_members(**data):
    team, page = _team(data["team"]), data["page"]
    result = _cursor_page("team_members", {"team": team["id"]}, page, _read_members(team["id"]), ttl.TEAM_LIST_CACHE)
    # the team counts its members itself, so this cursor list has a total
    return {"team": _brief(team), "count": len(result["rows"]), "members": result["rows"],
            "pagination": parsers.pagination(page, TEAM_MEMBERS_PAGE, total=team["stats"]["members"])
            if team["stats"]["members"] is not None else _cursor_pagination(page, TEAM_MEMBERS_PAGE, result)}


def _read_team_projects(slug):
    def read(cursor):
        return parsers.parse_team_projects(fetch.fetch_team_projects(slug, cursor))
    return read


def teams_projects(**data):
    team, page = _team(data["team"]), data["page"]
    result = _cursor_page("team_projects", {"team": team["id"]}, page, _read_team_projects(team["slug"]),
                          ttl.TEAM_LIST_CACHE)
    return {"team": _brief(team), "count": len(result["rows"]), "projects": result["rows"],
            "pagination": _cursor_pagination(page, TEAM_PROJECTS_PAGE, result)}


# ---- search helpers ------------------------------------------------------------------

def _search_suggestions(query, limit):
    suggestions, shortcuts = parsers.parse_suggestions(fetch.fetch_suggestions(query, limit))
    suggestions = suggestions[:limit]       # the site answers one more than asked
    return {"query": query, "count": len(suggestions), "suggestions": suggestions, "shortcuts": shortcuts}


def search_suggestions(**data):
    return cached_call("behance.suggestions", data, _search_suggestions, ttl.SUGGESTIONS_CACHE)


def _fetch_creative_fields():
    return parsers.parse_creative_fields(fetch.fetch_creative_fields())


def _fetch_service_categories():
    return parsers.parse_service_categories(fetch.fetch_service_categories())


def search_filters(**data):
    """What the searches' params take: the two lists the site publishes
    (read live, cached a day) and the fixed values of each search."""
    return {
        "creative_fields": cached_call("behance.fields", {}, _fetch_creative_fields, ttl.FILTERS_CACHE),
        "service_categories": cached_call("behance.service_categories", {}, _fetch_service_categories,
                                          ttl.FILTERS_CACHE),
        "asset_categories": list(refs.ASSET_CATEGORIES),
        "asset_file_types": list(refs.ASSET_FILE_TYPES),
        "asset_prices": list(refs.ASSET_PRICES),
        "job_types": list(refs.JOB_TYPES),
        "remote_statuses": list(refs.REMOTE_STATUSES),
        "availability": list(refs.AVAILABILITY),
        "time": list(refs.PERIODS),
        "sorts": {
            "projects": list(refs.PROJECT_SORTS),
            "users": list(refs.USER_SORTS),
            "images": list(refs.IMAGE_SORTS),
            "assets": list(refs.ASSET_SORTS),
            "jobs": list(refs.JOB_SORTS),
            "freelancers": list(refs.FREELANCER_SORTS),
            "services": list(refs.SERVICE_SORTS),
        },
        "sorts_with_time": {"projects": list(refs.PROJECT_TIME_SORTS), "users": list(refs.USER_TIME_SORTS)},
    }
