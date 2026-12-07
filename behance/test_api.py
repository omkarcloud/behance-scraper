"""Offline tests for behance/api.py: how a `page` rides each kind of list,
what is sent upstream for a filter, and what an unknown record answers.
The upstream calls are faked; nothing reaches the network.

    python -m pytest behance/test_api.py -q
"""
import base64
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from behance import api, refs  # noqa: E402
from behance.fetch import BehanceNotFound  # noqa: E402
from behance.test_parsers import load  # noqa: E402


@pytest.fixture(autouse=True)
def no_cache(monkeypatch):
    """Every call builds its answer (the response cache is off), and the cursor memo starts empty."""
    monkeypatch.setattr(api, "cached_call", lambda namespace, data, fn, ttl: fn(**data))
    api._cursors.clear()
    yield
    api._cursors.clear()


def offset_of(cursor):
    return int(base64.b64decode(cursor)) if cursor else 0


def project(place, boosted=False):
    """The project at `place` of a fake list (from 0); its id is the place + 1."""
    number = place + 1
    return {"id": number, "name": f"Project {number}", "url": f"https://www.behance.net/gallery/{number}/p",
            "isBoosted": boosted, "owners": []}


def search_answer(nodes, total=10000):
    return {"search": {"nodes": nodes, "pageInfo": {"hasNextPage": True, "endCursor": "x"},
                       "metaContent": {"totalEntityCount": total}}}


PROJECT_PARAMS = {"query": None, "sort": "recommended", "time": None, "creative_field": None, "tools": None,
                  "color": None, "country": None, "state": None, "city": None, "page": 1}


# ---- the project search ----------------------------------------------------------------

def fake_project_search(monkeypatch, calls, listed_boosted=()):
    """The site's project search over a list of 1,000 projects: with a query
    and the recommended sort it puts paid rows (ids from 900000) into the
    answer at its fixed places and cuts the answer to the size asked."""
    def search(query, search_filter, first, after):
        calls.append({"query": query, "filter": search_filter, "first": first, "after": after})
        offset = offset_of(after)
        rows = [project(n, boosted=n in listed_boosted) for n in range(offset, min(offset + first, 1000))]
        if query and search_filter["sort"] == "recommended":
            for place in ((4, 9, 14) if offset == 0 else (4,)):
                rows.insert(place, project(900000 + place, boosted=True))      # ids from 900001
        return search_answer(rows[:first])
    monkeypatch.setattr(api.fetch, "fetch_projects_search", search)


def test_project_search_page_is_48_rows_of_the_list(monkeypatch):
    calls = []
    fake_project_search(monkeypatch, calls)
    first = api.projects_search(**{**PROJECT_PARAMS, "query": "logo"})
    second = api.projects_search(**{**PROJECT_PARAMS, "query": "logo", "page": 2})
    assert [p["id"] for p in first["projects"]] == list(range(1, 49))
    assert [p["id"] for p in second["projects"]] == list(range(49, 97))          # no gap, no repeat
    # the paid rows are counted in the size asked, not in the cursor
    assert [(c["first"], offset_of(c["after"])) for c in calls] == [(52, 0), (52, 48)]
    assert first["count"] == 48 and first["pagination"] == {"page": 1, "items_per_page": 48, "total_pages": None,
                                                            "total_count": None, "has_next": True}


def test_project_search_without_paid_rows_asks_the_page_size(monkeypatch):
    calls = []
    fake_project_search(monkeypatch, calls)
    api.projects_search(**PROJECT_PARAMS)                                        # no query
    api.projects_search(**{**PROJECT_PARAMS, "query": "logo", "sort": "published_date"})
    assert [c["first"] for c in calls] == [48, 48]


def test_a_listed_boosted_project_stays_unless_the_switch_says_so(monkeypatch):
    fake_project_search(monkeypatch, [], listed_boosted={7, 20})
    params = {**PROJECT_PARAMS, "sort": "appreciations"}
    kept = api.projects_search(**params)["projects"]
    assert len(kept) == 48 and [p["id"] for p in kept if p["is_boosted"]] == [8, 21]
    monkeypatch.setattr(config, "BEHANCE_DROP_LISTED_BOOSTED", True)
    dropped = api.projects_search(**params)["projects"]
    assert len(dropped) == 46 and not any(p["is_boosted"] for p in dropped)


def test_project_search_filter(monkeypatch):
    calls = []
    fake_project_search(monkeypatch, calls)
    monkeypatch.setattr(api.fetch, "fetch_tools", lambda name: load("tools_photoshop")["tags"])
    answer = api.projects_search(**{**PROJECT_PARAMS, "sort": "views", "creative_field": refs.resolve_field("branding"),
                                    "tools": {"name": "adobe photoshop"}, "color": "FF0000", "country": "US",
                                    "state": "CA", "city": "Los Angeles"})
    assert calls[0]["filter"] == {"sort": "views", "time": "week", "field": "branding", "tools": 185289859,
                                  "color_hex": "FF0000", "country": "US", "state": "California",
                                  "city": "Los Angeles"}
    assert answer["tool"] == {"id": 185289859, "name": "Adobe Photoshop"}
    api.projects_search(**{**PROJECT_PARAMS, "sort": "comments", "time": "all", "tools": {"id": 7}})
    assert calls[1]["filter"] == {"sort": "comments", "time": "all", "tools": 7}


def test_a_tool_nobody_has_is_a_400(monkeypatch):
    monkeypatch.setattr(api.fetch, "fetch_tools", lambda name: [])
    with pytest.raises(ValueError, match="tools: no tool named"):
        api.projects_search(**{**PROJECT_PARAMS, "tools": {"name": "zzz"}})


def test_search_total_under_the_ceiling_is_counted(monkeypatch):
    monkeypatch.setattr(api.fetch, "fetch_projects_search",
                        lambda query, search_filter, first, after: search_answer([project(n) for n in range(30)], 30))
    answer = api.projects_search(**PROJECT_PARAMS)
    assert answer["pagination"] == {"page": 1, "items_per_page": 48, "total_pages": 1, "total_count": 30}
    monkeypatch.setattr(api.fetch, "fetch_projects_search",
                        lambda query, search_filter, first, after: {"search": {"nodes": [], "pageInfo": {},
                                                                                "metaContent": {"totalEntityCount": None}}})
    empty = api.projects_search(**{**PROJECT_PARAMS, "page": 209})
    assert empty["projects"] == [] and empty["pagination"]["has_next"] is False


# ---- the other offset lists ------------------------------------------------------------

def test_image_search_cursor_counts_two_rows_a_step(monkeypatch):
    calls = []

    def search(query, search_filter, first, after):
        calls.append((first, offset_of(after), search_filter))
        return search_answer([])
    monkeypatch.setattr(api.fetch, "fetch_images_search", search)
    params = {"query": "sunset", "sort": "recommended", "creative_field": refs.resolve_field("photography"),
              "tools": None, "color": None, "is_gif": True, "similar_to": 5}
    for page in (1, 2, 3):
        api.images_search(**params, page=page)
    assert [(first, offset) for first, offset, _ in calls] == [(48, 0), (48, 24), (48, 48)]
    assert calls[0][2] == {"sort": "recommended", "creative_fields": "photography", "gif": "1",
                           "similarStyleImagesId": 5}


def test_user_projects_page_is_two_calls_of_twenty(monkeypatch):
    calls = []

    def read(username, first, after):
        calls.append((first, offset_of(after)))
        offset = offset_of(after)
        rows = [project(n) for n in range(offset, min(offset + first, 50))]
        return {"user": {"profileProjects": {"nodes": rows, "pageInfo": {"hasNextPage": offset + first < 50,
                                                                         "endCursor": "x"}}}}
    monkeypatch.setattr(api.fetch, "fetch_user_projects", read)
    first = api.users_projects(username="u", page=1)
    assert [p["id"] for p in first["projects"]] == list(range(1, 41)) and first["pagination"]["has_next"] is True
    second = api.users_projects(username="u", page=2)
    assert [p["id"] for p in second["projects"]] == list(range(41, 51)) and second["pagination"]["has_next"] is False
    assert calls == [(20, 0), (20, 20), (20, 40)]
    monkeypatch.setattr(api.fetch, "fetch_user_projects", lambda username, first, after: {"user": None})
    with pytest.raises(BehanceNotFound, match="user nobody not found"):
        api.users_projects(username="nobody", page=1)


def test_moodboard_counts_its_own_items(monkeypatch):
    calls = []

    def read(moodboard, first, after):
        calls.append((first, offset_of(after)))
        return load("moodboard_222464861")
    monkeypatch.setattr(api.fetch, "fetch_moodboard", read)
    answer = api.moodboards_details(moodboard=222464861, page=3)
    assert calls == [(40, 80)]
    assert answer["moodboard"]["name"] == "Best of Behance 2025"
    assert answer["pagination"] == {"page": 3, "items_per_page": 40, "total_pages": 6, "total_count": 201}
    monkeypatch.setattr(api.fetch, "fetch_moodboard", lambda *a: load("moodboard_not_found"))
    with pytest.raises(BehanceNotFound):
        api.moodboards_details(moodboard=1, page=1)


def test_gallery_projects(monkeypatch):
    calls = []
    monkeypatch.setattr(api.fetch, "fetch_galleries", lambda: load("galleries"))
    monkeypatch.setattr(api.fetch, "fetch_gallery_projects",
                        lambda slug, first, after: calls.append(("root", slug, offset_of(after))) or load("gallery_graphic_design"))
    monkeypatch.setattr(api.fetch, "fetch_sub_gallery_projects",
                        lambda parent, slug, first, after: calls.append(("sub", parent, slug, offset_of(after))) or load("gallery_sub_branding"))
    root = api.galleries_projects(gallery={"gallery": "graphic-design", "sub_gallery": None}, sub_gallery=None, page=2)
    assert root["gallery"]["name"] == "Graphic Design" and root["sub_gallery"] is None and root["count"] == 48
    assert root["pagination"]["has_next"] is True
    named = api.galleries_projects(gallery={"gallery": "graphic-design", "sub_gallery": "branding"}, sub_gallery=None,
                                   page=1)
    param = api.galleries_projects(gallery={"gallery": "graphic-design", "sub_gallery": None}, sub_gallery="branding",
                                   page=1)
    assert named["sub_gallery"]["name"] == "Branding" and named == param
    assert calls == [("root", "graphic-design", 48), ("sub", "graphic-design", "branding", 0),
                     ("sub", "graphic-design", "branding", 0)]
    monkeypatch.setattr(api.fetch, "fetch_gallery_projects", lambda *a: load("gallery_not_found"))
    with pytest.raises(BehanceNotFound, match="gallery nope not found"):
        api.galleries_projects(gallery={"gallery": "nope", "sub_gallery": None}, sub_gallery=None, page=1)


def test_team_search_sends_no_keyword(monkeypatch):
    calls = []

    def search(query, search_filter, first, after):
        calls.append((query, search_filter))
        return load("search_teams")
    monkeypatch.setattr(api.fetch, "fetch_teams_search", search)
    answer = api.teams_search(creative_field=None, country="US", state="ca", city=None, page=1)
    assert calls == [(None, {"sort": "recommended", "country": "US", "state": "California"})]
    assert "query" not in answer and answer["teams"][0]["name"] == "MNML" and answer["count"] == 6


# ---- cursor lists ----------------------------------------------------------------------

def fake_followers(monkeypatch, calls, pages=3):
    """A follower list of `pages` pages of two rows; the cursor of page N is "cN"."""
    def read(username, first, after):
        calls.append(after)
        if username == "nobody":
            return {"user": None}
        number = 1 if after is None else int(after[1:])
        nodes = [{"user": {"id": number * 10 + n, "username": f"f{number}{n}"}} for n in (1, 2)]
        more = number < pages
        return {"user": {"followers": {"nodes": nodes, "pageInfo": {"hasNextPage": more,
                                                                    "endCursor": f"c{number + 1}" if more else None}}}}
    monkeypatch.setattr(api.fetch, "fetch_user_followers", read)


def test_the_follower_lists_ask_for_projects_only_under_the_switch(monkeypatch):
    sent = []
    monkeypatch.setattr(api.fetch, "gql", lambda document, variables, what: sent.append(document) or {"user": None})
    for wanted in (True, False):
        monkeypatch.setattr(config, "BEHANCE_FOLLOWER_PROJECTS", wanted)
        api.fetch.fetch_user_followers("u", 500, None)
        api.fetch.fetch_user_following("u", 500, None)
    assert ["profileProjects" in document for document in sent] == [True, True, False, False]
    assert all(document.count("{") == document.count("}") and "bannerImageUrl" in document for document in sent)
    assert "followers(first: $first" in sent[2] and "following(first: $first" in sent[3]


def test_a_cursor_list_walked_in_order_pays_one_call_a_page(monkeypatch):
    calls = []
    fake_followers(monkeypatch, calls)
    pages = [api.users_followers(username="u", page=page) for page in (1, 2, 3)]
    assert calls == [None, "c2", "c3"]
    assert [[f["username"] for f in page["followers"]] for page in pages] == [["f11", "f12"], ["f21", "f22"],
                                                                              ["f31", "f32"]]
    assert [page["pagination"]["has_next"] for page in pages] == [True, True, False]
    assert pages[0]["pagination"]["items_per_page"] == config.BEHANCE_FOLLOWERS_PAGE


def test_a_page_past_the_end_is_an_empty_page(monkeypatch):
    calls = []
    fake_followers(monkeypatch, calls)
    answer = api.users_followers(username="u", page=4)                # cold: walks pages 1..3, then knows there is no 4th
    assert answer["followers"] == [] and answer["pagination"]["has_next"] is False
    assert calls == [None, "c2", "c3"]


def test_a_cold_page_far_ahead_is_a_400(monkeypatch):
    calls = []
    fake_followers(monkeypatch, calls, pages=50)
    assert api.users_followers(username="u", page=config.BEHANCE_COLD_PAGES + 1)["count"] == 2
    api._cursors.clear()
    calls.clear()
    with pytest.raises(ValueError, match="Ask the pages in order"):
        api.users_followers(username="u", page=config.BEHANCE_COLD_PAGES + 2)
    # the walk gives up before it reads anything upstream
    assert calls == []


def test_an_unknown_user_is_a_404_on_every_list(monkeypatch):
    fake_followers(monkeypatch, [])
    with pytest.raises(BehanceNotFound, match="user nobody not found"):
        api.users_followers(username="nobody", page=1)
    monkeypatch.setattr(api.fetch, "fetch_user_appreciations", lambda *a: {"user": None})
    with pytest.raises(BehanceNotFound):
        api.users_appreciations(username="nobody", page=1)
    monkeypatch.setattr(api.fetch, "fetch_user_moodboards", lambda *a: {"user": None})
    with pytest.raises(BehanceNotFound):
        api.users_moodboards(username="nobody", page=1)
    monkeypatch.setattr(api.fetch, "fetch_user_services", lambda *a: {"user": None})
    with pytest.raises(BehanceNotFound):
        api.users_services(username="nobody")
    monkeypatch.setattr(api.fetch, "fetch_user", lambda *a: load("user_not_found"))
    with pytest.raises(BehanceNotFound):
        api.users_details(username="nobody")


def test_a_comments_page_is_two_calls_of_24(monkeypatch):
    calls = []

    def read(project_id, first, after):
        calls.append((first, after))
        start = 0 if after is None else int(after)
        nodes = [{"id": n + 1, "comment": f"<p>c{n + 1}</p>", "postedOn": 1700000000,
                  "user": {"id": 1, "username": "a"}} for n in range(start, min(start + first, 60))]
        more = start + first < 60
        return {"project": {"comments": {"nodes": nodes, "pageInfo": {"hasNextPage": more,
                                                                      "endCursor": str(start + first) if more else None}}}}
    monkeypatch.setattr(api.fetch, "fetch_project_comments", read)
    first = api.projects_comments(project=5, page=1)
    assert [c["id"] for c in first["comments"]] == list(range(1, 49)) and first["comments"][0]["text"] == "c1"
    assert first["pagination"] == {"page": 1, "items_per_page": 48, "total_pages": None, "total_count": None,
                                   "has_next": True}
    second = api.projects_comments(project=5, page=2)
    assert [c["id"] for c in second["comments"]] == list(range(49, 61)) and second["pagination"]["has_next"] is False
    assert calls == [(24, None), (24, "24"), (24, "48")]
    monkeypatch.setattr(api.fetch, "fetch_project_comments", lambda *a: load("project_comments_not_found"))
    with pytest.raises(BehanceNotFound, match="project 7 not found"):
        api.projects_comments(project=7, page=1)


def test_team_members_page_is_four_calls_of_twelve(monkeypatch):
    calls = []
    monkeypatch.setattr(api.fetch, "fetch_team", lambda team: load("team_team_opedia")["team"])

    def read(team_id, offset=None):
        calls.append((team_id, offset))
        start = offset or 0
        members = [{"id": n + 1, "username": f"m{n}"} for n in range(start, min(start + 12, 60))]
        return {"members": members, "offset": start + 12 if start + 12 < 60 else None}
    monkeypatch.setattr(api.fetch, "fetch_team_members", read)
    first = api.teams_members(team="team_opedia", page=1)
    assert first["team"] == {"id": 473537, "name": "Team Opedia", "slug": "team_opedia",
                             "link": "https://www.behance.net/team_opedia"}
    assert first["count"] == 48 and [c[1] for c in calls] == [None, 12, 24, 36]
    second = api.teams_members(team="team_opedia", page=2)
    assert second["count"] == 12 and calls[-1] == (473537, 48)
    # the team counts its own members, so the list has a total
    assert second["pagination"]["total_count"] == 8 and second["pagination"]["items_per_page"] == 48


# ---- records ---------------------------------------------------------------------------

def test_bulk_names_what_the_site_does_not_have(monkeypatch):
    monkeypatch.setattr(api.fetch, "fetch_bulk", lambda kind, refs_: load(f"bulk_{kind}"))
    projects = api.projects_bulk(projects=[199017475, 999999999, 231265649])
    assert [p["id"] for p in projects["projects"]] == [199017475, 231265649]
    assert projects["not_found"] == [999999999] and projects["count"] == 2
    users = api.users_bulk(usernames=["OpediaDesignAgency", "zz", "designerpreis"])
    assert [u["username"] for u in users["users"]] == ["OpediaDesignAgency", "designerpreis"]
    assert users["not_found"] == ["zz"]


def test_a_job_id_is_tried_as_fulltime_then_as_freelance(monkeypatch):
    calls = []

    def read(job_id, freelance):
        calls.append((job_id, freelance))
        if freelance:      # 360199: a number both kinds have, as on the site (a full-time job and an old brief)
            return load("job_freelance") if job_id in (578521, 360199) else load("job_not_found")
        return load("job_fulltime_373581") if job_id in (373581, 360199) else {"job": None}
    monkeypatch.setattr(api.fetch, "fetch_job", read)
    assert api.jobs_details(job={"id": 360199, "kind": None}, job_type=None)["job_type"] == "fulltime"
    assert calls == [(360199, False)]                    # the full-time job, as the job search lists it
    calls.clear()
    assert api.jobs_details(job={"id": 578521, "kind": None}, job_type=None)["job_type"] == "freelance"
    assert calls == [(578521, False), (578521, True)]
    calls.clear()
    assert api.jobs_details(job={"id": 360199, "kind": None}, job_type="freelance")["job_type"] == "freelance"
    assert api.jobs_details(job={"id": 373581, "kind": "fulltime"}, job_type=None)["title"] == "3D Game Animator"
    assert api.jobs_details(job={"id": 373581, "kind": None}, job_type="fulltime")["id"] == 373581
    assert calls == [(360199, True), (373581, False), (373581, False)]
    with pytest.raises(BehanceNotFound, match="job 5 not found"):
        api.jobs_details(job={"id": 5, "kind": None}, job_type=None)
    with pytest.raises(BehanceNotFound, match="freelance job 373581 not found"):
        api.jobs_details(job={"id": 373581, "kind": "freelance"}, job_type=None)


JOB_PARAMS = {"query": None, "sort": "best_match", "job_type": None, "remote_status": None, "creative_field": None,
              "country": None, "state": None, "city": None, "budget_min": None, "budget_max": None, "page": 1}


def test_job_search_filter_and_the_remote_fallback(monkeypatch):
    calls = []

    def search(query, search_filter, sort, first, page):
        calls.append((query, search_filter, sort, first, page))
        return load("search_jobs")
    monkeypatch.setattr(api.fetch, "fetch_jobs_search", search)
    answer = api.jobs_search(**{**JOB_PARAMS, "query": "designer", "job_type": "FREELANCE", "country": "US",
                                "state": "California", "creative_field": refs.resolve_field("44"),
                                "budget_min": 500.0, "budget_max": 2500.5, "page": 2})
    assert calls == [("designer", {"country": "US", "locationState": "CA", "jobTypes": ["FREELANCE"],
                                   "creativeFields": ["graphic design"], "budgetMin": 50000, "budgetMax": 250050},
                      "best_match", 50, 2)]
    assert answer["count"] == 8 and answer["pagination"] == {"page": 2, "items_per_page": 50, "total_pages": 18,
                                                             "total_count": 873}
    # a place without a job: the site answers its remote jobs and says so; those were not asked for
    fallback = load("search_jobs")
    fallback["combinedJobListings"]["metaContent"]["isRemoteFallback"] = True
    monkeypatch.setattr(api.fetch, "fetch_jobs_search", lambda *a: fallback)
    answer = api.jobs_search(**{**JOB_PARAMS, "country": "US", "city": "Zzyzx"})
    assert answer["jobs"] == [] and answer["pagination"]["total_count"] == 0


def test_service_search_and_service(monkeypatch):
    calls = []

    def search(query, search_filter, first, after):
        calls.append((query, search_filter, first, offset_of(after)))
        return load("search_services")
    monkeypatch.setattr(api.fetch, "fetch_services_search", search)
    answer = api.services_search(query="logo", sort="price_asc", category=[11, 12], price_min=100, price_max=None,
                                 page=3)
    assert calls == [("logo", {"sort": "price_asc", "categories": [11, 12], "priceMin": 100}, 50, 100)]
    assert answer["query"] == "logo" and answer["services"][0]["categories"][0] == {"id": 11, "name": "Logo Design"}
    monkeypatch.setattr(api.fetch, "fetch_service", lambda service: load("service_not_found"))
    with pytest.raises(BehanceNotFound, match="service 9 not found"):
        api.services_details(service=9)


def test_suggestions_are_cut_to_the_limit(monkeypatch):
    monkeypatch.setattr(api.fetch, "fetch_suggestions", lambda term, limit: load("suggestions_logo"))
    answer = api.search_suggestions(query="logo", limit=3)
    assert answer["count"] == 3 and len(answer["suggestions"]) == 3 and answer["query"] == "logo"


def test_search_filters_lists_what_the_params_take(monkeypatch):
    monkeypatch.setattr(api.fetch, "fetch_creative_fields", lambda: load("creative_fields"))
    monkeypatch.setattr(api.fetch, "fetch_service_categories", lambda: load("service_categories"))
    filters = api.search_filters()
    assert len(filters["creative_fields"]) == 110 and filters["service_categories"][0]["name"] == "Graphic Design"
    assert "teams" not in filters["sorts"]                # the team search answers one order whatever its sort
    assert filters["sorts_with_time"] == {"projects": ["appreciations", "views", "comments"],
                                          "users": ["appreciations", "views"]}
    assert filters["asset_categories"] == ["fonts", "templates", "vectors", "illustrations", "photos", "brushes"]
