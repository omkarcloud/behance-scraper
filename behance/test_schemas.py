"""Offline tests for the /behance/* request schemas and the reference
resolvers.

    python -m pytest behance/test_schemas.py -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from behance import refs, schemas  # noqa: E402
from schema_fields import load_query  # noqa: E402

PROJECT_LINK = "https://www.behance.net/gallery/199017475/Truway-Logo-Design-I-Travel-Tourism-Agency-Branding"
FREELANCE_JOB = "https://www.behance.net/joblist/freelance/573621/Developmental-and-Line-Editing"
FULLTIME_JOB = "https://www.behance.net/joblist/fulltime/373581/3D-Game-Animator"


def ok(schema, **params):
    data, error = load_query(schema, params)
    assert error is None, error
    return data


def refused(schema, field, **params):
    data, error = load_query(schema, params)
    assert data is None and field in error["errors"], (data, error)
    return " ".join(error["errors"][field])


# ---- refs ----------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("199017475", 199017475),
    (" 199017475 ", 199017475),
    (PROJECT_LINK, 199017475),
    (PROJECT_LINK + "?tracking_source=search_projects", 199017475),
    ("www.behance.net/gallery/199017475/x", 199017475),
    ("behance.net/gallery/199017475", 199017475),
])
def test_resolve_project(value, expected):
    assert refs.resolve_project(value) == expected


@pytest.mark.parametrize("value", ["abc", "19901747512345", "https://www.behance.net/OpediaDesignAgency",
                                   "https://example.com/gallery/199017475/x"])
def test_resolve_project_rejects(value):
    with pytest.raises(ValueError):
        refs.resolve_project(value)


def test_resolve_many():
    assert refs.resolve_projects(f"199017475, {PROJECT_LINK},231265649,") == [199017475, 231265649]
    assert refs.resolve_usernames("behance, https://www.behance.net/OpediaDesignAgency , behance") == [
        "behance", "OpediaDesignAgency"]
    with pytest.raises(ValueError, match="At most 30"):
        refs.resolve_projects(",".join(str(100000000 + n) for n in range(31)))
    with pytest.raises(ValueError, match="at least one"):
        refs.resolve_usernames(" , ")


@pytest.mark.parametrize("value, expected", [
    ("OpediaDesignAgency", "OpediaDesignAgency"),
    ("@OpediaDesignAgency", "OpediaDesignAgency"),
    ("https://www.behance.net/OpediaDesignAgency", "OpediaDesignAgency"),
    ("https://www.behance.net/OpediaDesignAgency/appreciated", "OpediaDesignAgency"),
    ("behance.net/team_opedia", "team_opedia"),
    ("_ui_designer", "_ui_designer"),                                  # a username the user search lists
    ("https://www.behance.net/_ui_designer", "_ui_designer"),
])
def test_resolve_username(value, expected):
    assert refs.resolve_username(value) == expected


@pytest.mark.parametrize("value", ["a b", PROJECT_LINK, "https://www.behance.net/joblist", "https://dribbble.com/x"])
def test_resolve_username_rejects(value):
    with pytest.raises(ValueError):
        refs.resolve_username(value)


def test_resolve_job_reads_the_kind_from_a_link():
    assert refs.resolve_job(FREELANCE_JOB) == {"id": 573621, "kind": "freelance"}
    assert refs.resolve_job(FULLTIME_JOB) == {"id": 373581, "kind": "fulltime"}
    assert refs.resolve_job("373581") == {"id": 373581, "kind": None}
    with pytest.raises(ValueError):
        refs.resolve_job("https://www.behance.net/OpediaDesignAgency")


def test_resolve_the_other_records():
    assert refs.resolve_moodboard("https://www.behance.net/moodboard/222464861/Best-of-Behance-2025") == 222464861
    assert refs.resolve_service("https://www.behance.net/studiomoara/services/397373/Essential") == 397373
    assert refs.resolve_team("https://www.behance.net/team_opedia") == "team_opedia"
    assert refs.resolve_team("473537") == "473537"
    assert refs.resolve_gallery("graphic-design") == {"gallery": "graphic-design", "sub_gallery": None}
    assert refs.resolve_gallery("Graphic-Design/Branding") == {"gallery": "graphic-design", "sub_gallery": "branding"}
    assert refs.resolve_gallery("https://www.behance.net/galleries/graphic-design/branding") == {
        "gallery": "graphic-design", "sub_gallery": "branding"}
    assert refs.resolve_color("#ff0000") == "FF0000"
    for bad in (lambda: refs.resolve_moodboard("abc"), lambda: refs.resolve_service(PROJECT_LINK),
                lambda: refs.resolve_gallery("a/b/c"), lambda: refs.resolve_color("red")):
        with pytest.raises(ValueError):
            bad()


def test_cursor_is_the_offset_as_base64():
    assert refs.cursor(0) is None and refs.cursor(48) == "NDg=" and refs.cursor(1000) == "MTAwMA=="


def test_creative_field_by_name_or_id():
    assert refs.resolve_field("Graphic Design") == {"id": 44, "value": "graphic design", "name": "Graphic Design"}
    assert refs.resolve_field("44") == refs.resolve_field("graphic  design")
    assert refs.resolve_field("UI/UX")["id"] == 132
    with pytest.raises(ValueError, match="search/filters"):
        refs.resolve_field("zzz")


def test_service_category_for_each_search():
    # the service search filters on the two-digit categories, so a top one becomes the ones under it
    assert refs.resolve_service_category("Logo Design") == [11]
    assert refs.resolve_service_category("1") == [11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 70, 71]
    assert refs.resolve_service_category("Architecture & Interior Design") == [47, 48]       # the top one of that name
    assert refs.resolve_service_category("47") == [47]
    # the freelancer search takes one two-digit category
    assert refs.resolve_freelancer_category("logo design") == 11
    assert refs.resolve_freelancer_category("Architecture & Interior Design") == 47
    with pytest.raises(ValueError, match=r"Logo Design \(11\)"):
        refs.resolve_freelancer_category("Graphic Design")
    for resolve in (refs.resolve_service_category, refs.resolve_freelancer_category):
        with pytest.raises(ValueError, match="search/filters"):
            resolve("bogus")


def test_a_us_state_is_written_the_way_each_search_reads_it():
    assert refs.state_name("US", "CA") == "California" and refs.state_name("US", "California") == "California"
    assert refs.state_code("US", "California") == "CA" and refs.state_code("US", "ca") == "ca"
    assert refs.state_name("DE", "Bayern") == "Bayern" and refs.state_code("CA", "Ontario") == "Ontario"


# ---- searches ------------------------------------------------------------------------

def test_project_search_defaults():
    data = ok(schemas.ProjectsSearchSchema)
    assert data == {"query": None, "sort": "recommended", "time": None, "creative_field": None, "tools": None,
                    "color": None, "country": None, "state": None, "city": None, "page": 1}
    assert ok(schemas.ProjectsSearchSchema, sort="")["sort"] == "recommended"


def test_project_search_params():
    data = ok(schemas.ProjectsSearchSchema, query=" logo  design ", sort="Appreciations", time="month",
              creative_field="branding", tools="Adobe Photoshop", color="#ff0000", country="us", state="CA",
              city="Los Angeles", page="3")
    assert data["query"] == "logo design" and data["sort"] == "appreciations" and data["time"] == "month"
    assert data["creative_field"] == {"id": 109, "value": "branding", "name": "Branding"}
    assert data["tools"] == {"name": "Adobe Photoshop"} and data["color"] == "FF0000"
    assert (data["country"], data["state"], data["city"], data["page"]) == ("US", "CA", "Los Angeles", 3)
    assert ok(schemas.ProjectsSearchSchema, tools="185289859")["tools"] == {"id": 185289859}


def test_a_value_the_site_would_ignore_is_refused():
    # `time` under a sort that does not count over a period
    assert "appreciations, views, comments" in refused(schemas.ProjectsSearchSchema, "time", time="week")
    assert refused(schemas.ProjectsSearchSchema, "time", sort="featured_date", time="week")
    assert refused(schemas.UsersSearchSchema, "time", sort="followed", time="today")
    assert ok(schemas.UsersSearchSchema, sort="views", time="today")["time"] == "today"
    # a state or city without its country matches nothing
    for schema in (schemas.ProjectsSearchSchema, schemas.UsersSearchSchema, schemas.JobsSearchSchema,
                   schemas.FreelancersSearchSchema, schemas.TeamsSearchSchema):
        assert "country" in refused(schema, "state", state="CA")
        assert "country" in refused(schema, "city", city="Paris")
    # a flag the site can only filter one way
    assert refused(schemas.UsersSearchSchema, "has_pro", has_pro="false")
    assert refused(schemas.ImagesSearchSchema, "is_gif", is_gif="false")
    # a sort a search does not have
    assert refused(schemas.FreelancersSearchSchema, "sort", sort="followed")
    assert refused(schemas.TeamsSearchSchema, "sort", sort="followed")       # it answers one order whatever the sort
    assert refused(schemas.AssetsSearchSchema, "sort", sort="published_date")


def test_bad_values_name_their_param():
    assert refused(schemas.ProjectsSearchSchema, "sort", sort="bogus")
    assert refused(schemas.ProjectsSearchSchema, "creative_field", creative_field="zzz")
    assert refused(schemas.ProjectsSearchSchema, "color", color="red")
    assert refused(schemas.ProjectsSearchSchema, "country", country="USA")
    assert refused(schemas.ProjectsSearchSchema, "page", page="0")
    assert refused(schemas.ProjectsSearchSchema, "page", page=str(schemas.MAX_SEARCH_PAGE + 1))
    assert refused(schemas.ProjectsSearchSchema, "limit", limit="10")            # an unknown param
    assert refused(schemas.TeamsSearchSchema, "query", query="studio")           # the team search reads no keyword


def test_the_last_search_page_is_where_the_site_stops():
    assert schemas.MAX_SEARCH_PAGE == 209 and schemas.MAX_LIST_SEARCH_PAGE == 200
    assert ok(schemas.ProjectsSearchSchema, page="209")["page"] == 209


def test_user_and_freelancer_filters():
    data = ok(schemas.UsersSearchSchema, query="designer", availability="full_time", has_pro="true",
              is_featured_freelancer="1")
    assert data["availability"] == "isAvailableFullTime" and data["has_pro"] is True
    assert data["is_featured_freelancer"] is True
    data = ok(schemas.FreelancersSearchSchema, category="Logo Design", is_available_now="true")
    assert data["category"] == 11 and data["is_available_now"] is True and data["has_pro"] is None
    assert "Logo Design (11)" in refused(schemas.FreelancersSearchSchema, "category", category="Graphic Design")


def test_image_and_asset_filters():
    data = ok(schemas.ImagesSearchSchema, query="sunset", sort="recent", is_gif="true", similar_to="670985553")
    assert data["sort"] == "recent" and data["is_gif"] is True and data["similar_to"] == 670985553
    assert refused(schemas.ImagesSearchSchema, "similar_to", similar_to="abc")
    data = ok(schemas.AssetsSearchSchema, category="Fonts", price="free", file_type="PSD")
    assert (data["category"], data["price"], data["file_type"]) == ("FONTS", "FREE", "psd")
    assert refused(schemas.AssetsSearchSchema, "file_type", file_type="exe")


def test_job_search_and_job_details():
    data = ok(schemas.JobsSearchSchema, job_type="freelance", remote_status="hybrid", budget_min="500",
              budget_max="5000", creative_field="44")
    assert data["job_type"] == "FREELANCE" and data["remote_status"] == "HYBRID" and data["sort"] == "best_match"
    assert (data["budget_min"], data["budget_max"]) == (500.0, 5000.0) and data["creative_field"]["value"] == "graphic design"
    assert refused(schemas.JobsSearchSchema, "budget_min", budget_min="900", budget_max="100")
    assert ok(schemas.JobsDetailsSchema, job=FULLTIME_JOB) == {"job": {"id": 373581, "kind": "fulltime"},
                                                                 "job_type": None}
    assert ok(schemas.JobsDetailsSchema, job="373581", job_type="fulltime")["job_type"] == "fulltime"
    assert ok(schemas.JobsDetailsSchema, job="372125", job_type="contract")["job_type"] == "fulltime"   # as the search rows say
    assert ok(schemas.JobsDetailsSchema, job=FULLTIME_JOB, job_type="contract")["job"]["kind"] == "fulltime"
    assert "fulltime job" in refused(schemas.JobsDetailsSchema, "job_type", job=FULLTIME_JOB, job_type="freelance")
    assert "freelance job" in refused(schemas.JobsDetailsSchema, "job_type", job=FREELANCE_JOB, job_type="fulltime")
    assert refused(schemas.JobsDetailsSchema, "job", job="abc")


def test_service_search():
    data = ok(schemas.ServicesSearchSchema, category="Graphic Design", price_min="100", price_max="300",
              sort="price_asc")
    assert data["category"][:2] == [11, 12] and (data["price_min"], data["price_max"]) == (100, 300)
    assert refused(schemas.ServicesSearchSchema, "price_min", price_min="500", price_max="100")
    assert refused(schemas.ServicesSearchSchema, "price_min", price_min="0")


def test_gallery_takes_its_sub_gallery_either_way():
    assert ok(schemas.GalleriesProjectsSchema, gallery="graphic-design/branding")["gallery"]["sub_gallery"] == "branding"
    data = ok(schemas.GalleriesProjectsSchema, gallery="graphic-design", sub_gallery="Branding", page="2")
    assert data["gallery"] == {"gallery": "graphic-design", "sub_gallery": None} and data["sub_gallery"] == "branding"
    assert ok(schemas.GalleriesProjectsSchema, gallery="graphic-design/branding", sub_gallery="branding")
    assert refused(schemas.GalleriesProjectsSchema, "sub_gallery", gallery="graphic-design/branding",
                   sub_gallery="logos")
    assert refused(schemas.GalleriesProjectsSchema, "gallery", gallery="a b c!")


def test_records_take_an_id_or_a_link():
    assert ok(schemas.ProjectsDetailsSchema, project=PROJECT_LINK) == {"project": 199017475}
    assert ok(schemas.ProjectsCommentsSchema, project="199017475", page="2") == {"project": 199017475, "page": 2}
    assert ok(schemas.ProjectsBulkSchema, projects=f"231265649,{PROJECT_LINK}") == {"projects": [231265649, 199017475]}
    assert ok(schemas.UsersDetailsSchema, username="https://www.behance.net/behance") == {"username": "behance"}
    assert ok(schemas.UsersBulkSchema, usernames="a1, b2")["usernames"] == ["a1", "b2"]
    assert ok(schemas.UsersListSchema, username="behance") == {"username": "behance", "page": 1}
    assert ok(schemas.MoodboardsDetailsSchema, moodboard="222464861")["moodboard"] == 222464861
    assert ok(schemas.ServicesDetailsSchema, service="397373") == {"service": 397373}
    assert ok(schemas.TeamsDetailsSchema, team="https://www.behance.net/team_opedia") == {"team": "team_opedia"}
    assert ok(schemas.TeamsCursorListSchema, team="473537") == {"team": "473537", "page": 1}
    for schema, field in ((schemas.ProjectsDetailsSchema, "project"), (schemas.UsersDetailsSchema, "username"),
                          (schemas.MoodboardsDetailsSchema, "moodboard"), (schemas.ServicesDetailsSchema, "service"),
                          (schemas.TeamsDetailsSchema, "team"), (schemas.JobsDetailsSchema, "job")):
        assert "Missing data" in refused(schema, field)
        assert refused(schema, field, **{field: "a b"})


def test_suggestions_and_the_paramless_routes():
    assert ok(schemas.SearchSuggestionsSchema, query="logo") == {"query": "logo", "limit": 10}
    assert ok(schemas.SearchSuggestionsSchema, query="logo", limit="40")["limit"] == 40
    assert refused(schemas.SearchSuggestionsSchema, "limit", query="logo", limit="41")
    assert refused(schemas.SearchSuggestionsSchema, "query")
    assert ok(schemas.SearchFiltersSchema) == {} and ok(schemas.GalleriesListSchema) == {}


def test_every_param_says_what_it_takes():
    for name in dir(schemas):
        schema = getattr(schemas, name)
        if isinstance(schema, type) and issubclass(schema, schemas.BaseSchema) and name.endswith("Schema"):
            for field_name, field in schema().fields.items():
                assert field.metadata.get("description"), f"{name}.{field_name} has no description"


# ---- empty params (a form or an automation that sends every field) -------------------

from marshmallow import Schema as _Schema  # noqa: E402
from schema_fields import load_query as _load_query  # noqa: E402

_REQUIRED = {"gallery": "graphic-design",
             "job": "373581",
             "moodboard": "222464861",
             "projects": "199017475,231265649",
             "project": "199017475",
             "query": "logo",
             "service": "397373",
             "team": "team_opedia",
             "usernames": "bilaldesigner10,opediastudio",
             "username": "bilaldesigner10"}
# what a schema needs besides the values above before it loads at all
_ALSO = {}
_EVERY_SCHEMA = [value for value in vars(schemas).values()
                 if isinstance(value, type) and issubclass(value, _Schema) and value.__module__ == schemas.__name__
                 and value is not schemas.BaseSchema and not value.__name__.startswith("_")]


@pytest.mark.parametrize("schema", _EVERY_SCHEMA, ids=lambda s: s.__name__)
def test_an_empty_optional_param_is_the_absent_param(schema):
    # `page=` was refused as not a valid integer, `sort=` lost its default, a text with a length check was a 500
    fields = {field.data_key or name: field for name, field in schema().fields.items()}
    also = _ALSO.get(schema.__name__, {})
    base = {**{key: _REQUIRED[key] for key, field in fields.items() if field.required}, **also}
    expected, error = _load_query(schema, base)
    assert error is None, error
    for key, field in fields.items():
        for empty in ("", "  "):
            data, error = _load_query(schema, dict(base, **{key: empty}))
            if field.required:
                assert data is None and key in error["errors"], key
            elif key not in also:
                assert error is None and data == expected, key
    everything = {key: "" for key in fields if key not in base}
    assert _load_query(schema, dict(base, **everything)) == (expected, None)
