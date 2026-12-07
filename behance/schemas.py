"""Marshmallow request schemas for every /behance/* route.

ONE param per input (never a sibling `url` / `id` pair):

    project     a project id (199017475) OR a behance.net project link
    projects    up to 30 of those, comma-separated
    username    a username (OpediaDesignAgency) OR a profile link
    usernames   up to 30 of those, comma-separated
    moodboard   a moodboard id OR a moodboard link
    job         a job id OR a job link (the link says the kind)
    service     a service id OR a service link
    team        a team slug (team_opedia), a team id OR a team link
    gallery     a gallery slug (graphic-design, graphic-design/branding)
                OR a gallery link

The searches share their filters: `creative_field` (a name or id of
search/filters), `tools` (a tool's name or its tag id), `color` (hex),
`country` (ISO code) with `state` and `city` inside it. A value the site
would ignore is refused here (400), so an answer never looks filtered
when it is not: `time` goes only with the sorts that count over a period,
`state` and `city` only with a `country`.

Every list takes `page`; its size is the site's own (48 rows on most, see
api.py), so no list takes a page size.
"""
from marshmallow import ValidationError, pre_load, validates_schema

import config
from behance import refs
from schema_fields import BaseSchema as _SharedBaseSchema
from schema_fields import (ChoiceField, CountryCodeField, PageField, PositiveInt, Price, QueryField,
                           RefField, StrippedString, TrueOnlyFlag)
from scraper_utils.schema import max_length as _max_length

SEARCH_CEILING = 10000      # a search stops at 10,000 rows: a cursor past it is answered empty (2026-12-05)
MAX_SEARCH_PAGE = -(-SEARCH_CEILING // config.BEHANCE_SEARCH_PAGE)      # the last page that can hold a row
MAX_LIST_SEARCH_PAGE = -(-SEARCH_CEILING // config.BEHANCE_LIST_PAGE)
MAX_LIST_PAGE = 10000       # a profile's or a gallery's list: a page past its end is an empty page
MAX_QUERY = 200
MAX_PLACE = 80
MAX_SUGGESTIONS = 40        # the most suggestions the site gives (50 asked, 40 came; 2026-12-05)



# ---- reference fields ------------------------------------------------------------------

class ProjectRefField(RefField):
    resolver = staticmethod(refs.resolve_project)


class ProjectsRefField(RefField):
    """'199017475, <link>' -> the project ids, in order, repeats dropped."""
    resolver = staticmethod(refs.resolve_projects)


class UsernameRefField(RefField):
    resolver = staticmethod(refs.resolve_username)


class UsernamesRefField(RefField):
    """'name, <link>' -> the usernames, in order, repeats dropped."""
    resolver = staticmethod(refs.resolve_usernames)


class MoodboardRefField(RefField):
    resolver = staticmethod(refs.resolve_moodboard)


class JobRefField(RefField):
    """-> {"id": int, "kind": "freelance" | "fulltime" | None}."""
    resolver = staticmethod(refs.resolve_job)


class ServiceRefField(RefField):
    resolver = staticmethod(refs.resolve_service)


class TeamRefField(RefField):
    resolver = staticmethod(refs.resolve_team)


class GalleryRefField(RefField):
    """-> {"gallery": slug, "sub_gallery": slug or None}."""
    resolver = staticmethod(refs.resolve_gallery)


class CreativeFieldField(RefField):
    """A creative field by name or id -> {"id", "value", "name"}. Optional."""
    resolver = staticmethod(refs.resolve_field)

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("load_default", None)
        super().__init__(**kwargs)


class ToolField(StrippedString):
    """A tool by name ("Adobe Photoshop", "Figma") or by its tag id ->
    {"id": int} or {"name": str}; api.py looks a name up on the site."""

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("load_default", None)
        super().__init__(**kwargs)

    def _deserialize(self, value, attr, data, **kwargs):
        value = super()._deserialize(value, attr, data, **kwargs)
        if value is None:
            return None
        if len(value) > MAX_PLACE:
            raise ValidationError(f"Longer than maximum length {MAX_PLACE}.")
        return {"id": int(value)} if refs.ID_RE.match(value) else {"name": value}


class ColorField(RefField):
    """'#FF0000' / 'ff0000' -> 'FF0000'. Optional."""
    resolver = staticmethod(refs.resolve_color)

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("load_default", None)
        super().__init__(**kwargs)


class DefaultedChoice(ChoiceField):
    """A choice whose empty value means its default, as a missing one does
    (StrippedString hands back None for `?sort=`)."""

    def _deserialize(self, value, attr, data, **kwargs):
        value = super()._deserialize(value, attr, data, **kwargs)
        if value is None and isinstance(self.load_default, str):
            return self.load_default
        return value


# ---- shared fields ---------------------------------------------------------------------

def _query(what, example):
    return QueryField(required=False, load_default=None, validate=_max_length(MAX_QUERY),
                      metadata={"description": f"search keywords ({example}); without it the search lists every {what}"})


def _sort(sorts, default, description):
    return DefaultedChoice(dict(sorts), load_default=sorts[default], metadata={"description": description})


def _page(max_page, description="page number, from 1"):
    return PageField(max_page=max_page, metadata={"description": description})


def _creative_field(what):
    return CreativeFieldField(metadata={"description": f"only {what} in this creative field: a name or id of "
                                                       "search/filters (Graphic Design, UI/UX, 44)"})


def _tools(what):
    return ToolField(metadata={"description": f"only {what} made with this tool: its name (Adobe Photoshop, Figma) "
                                              "or its tag id"})


def _country(what):
    return CountryCodeField(metadata={"description": f"only {what} in this country: a 2-letter ISO code (US, DE)"})


def _state(example="California"):
    return StrippedString(load_default=None, validate=_max_length(MAX_PLACE),
                          metadata={"description": f"state or province inside `country` ({example}); "
                                                   "a US state by name or 2-letter code"})


def _city():
    return StrippedString(load_default=None, validate=_max_length(MAX_PLACE),
                          metadata={"description": "city inside `country` (Los Angeles)"})


def _time(sorts):
    return ChoiceField(dict(refs.PERIODS), metadata={
        "description": f"period the sort counts over: today, week, month or all. Goes with sort "
                       f"{', '.join(sorts)} (default week)"})


class BaseSchema(_SharedBaseSchema):
    """The base of every /behance/* schema."""

    @pre_load
    def empty_is_absent(self, data, **kwargs):
        """An optional param sent empty (`page=`, `sort=`: a form or an
        automation that sends every field) is the absent param. Left in, it
        lost its default, a number or a flag was refused as not valid, and a
        text with a length check was a 500 (the check got None). A required
        param sent empty is still refused."""
        required = {field.data_key or name for name, field in self.fields.items() if field.required}
        return {key: value for key, value in data.items()
                if key in required or not (isinstance(value, str) and not value.strip())}


class _PlaceRules(BaseSchema):
    """`state` and `city` narrow a `country`: the site matches neither without one."""

    @validates_schema
    def _place_needs_country(self, data, **kwargs):
        for key in ("state", "city"):
            if data.get(key) and not data.get("country"):
                raise ValidationError(f"{key} needs a country (country=US).", key)


def _check_time(data, sorts):
    """`time` only with a sort that counts over a period (api.py gives those sorts refs.DEFAULT_TIME)."""
    if data.get("time") and data.get("sort") not in sorts:
        raise ValidationError(f"time goes with sort {', '.join(sorts)}; the other sorts do not use a period.", "time")


# ---- projects --------------------------------------------------------------------------

class ProjectsSearchSchema(_PlaceRules):
    query = _query("project", "logo design")
    sort = _sort(refs.PROJECT_SORTS, "recommended",
                 "recommended (default), featured_date, appreciations, views, comments or published_date")
    time = _time(refs.PROJECT_TIME_SORTS)
    creative_field = _creative_field("projects")
    tools = _tools("projects")
    color = ColorField(metadata={"description": "only projects whose cover is near this color: 6-digit hex (FF0000)"})
    country = _country("projects by creators")
    state = _state()
    city = _city()
    page = _page(MAX_SEARCH_PAGE)

    @validates_schema
    def _time_needs_its_sort(self, data, **kwargs):
        _check_time(data, refs.PROJECT_TIME_SORTS)


class ProjectsDetailsSchema(BaseSchema):
    project = ProjectRefField(metadata={"description": "project id (199017475) or a behance.net project link"})


class ProjectsCommentsSchema(BaseSchema):
    project = ProjectRefField(metadata={"description": "project id (199017475) or a behance.net project link"})
    page = _page(MAX_LIST_PAGE, "page number, from 1; ask the pages in order")


class ProjectsBulkSchema(BaseSchema):
    projects = ProjectsRefField(metadata={"description": "up to 30 project ids or project links, comma-separated"})


# ---- users -----------------------------------------------------------------------------

class UsersSearchSchema(_PlaceRules):
    query = _query("creator", "ui designer")
    sort = _sort(refs.USER_SORTS, "recommended",
                 "recommended (default), followed, appreciations, views, featured_date or published_date")
    time = _time(refs.USER_TIME_SORTS)
    creative_field = _creative_field("creators")
    tools = _tools("creators whose projects are")
    country = _country("creators")
    state = _state()
    city = _city()
    availability = ChoiceField(dict(refs.AVAILABILITY), metadata={
        "description": "only creators open to this kind of work: freelance or full_time"})
    has_pro = TrueOnlyFlag(metadata={"description": "true = only creators with a Behance Pro subscription"})
    is_featured_freelancer = TrueOnlyFlag(metadata={"description": "true = only the freelancers Behance features"})
    page = _page(MAX_SEARCH_PAGE)

    @validates_schema
    def _time_needs_its_sort(self, data, **kwargs):
        _check_time(data, refs.USER_TIME_SORTS)


def _username():
    return UsernameRefField(metadata={"description": "username (OpediaDesignAgency) or a behance.net profile link"})


class UsersDetailsSchema(BaseSchema):
    username = _username()


class UsersBulkSchema(BaseSchema):
    usernames = UsernamesRefField(metadata={"description": "up to 30 usernames or profile links, comma-separated"})


class UsersListSchema(BaseSchema):
    """users/projects and users/moodboards: any page can be asked."""
    username = _username()
    page = _page(MAX_LIST_PAGE)


class UsersCursorListSchema(BaseSchema):
    """users/appreciations, users/followers, users/following: the site pages them with a cursor."""
    username = _username()
    page = _page(MAX_LIST_PAGE, "page number, from 1; ask the pages in order")


class UsersServicesSchema(BaseSchema):
    username = _username()


class UsersReviewsSchema(BaseSchema):
    username = _username()


# ---- moodboards ------------------------------------------------------------------------

class MoodboardsDetailsSchema(BaseSchema):
    moodboard = MoodboardRefField(metadata={"description": "moodboard id (222464861) or a behance.net moodboard link"})
    page = _page(MAX_LIST_PAGE, "page of the moodboard's items, from 1")


# ---- images and assets -----------------------------------------------------------------

class ImagesSearchSchema(BaseSchema):
    query = _query("image", "sunset")
    sort = _sort(refs.IMAGE_SORTS, "recommended", "recommended (default) or recent")
    creative_field = _creative_field("images of projects")
    tools = _tools("images of projects")
    color = ColorField(metadata={"description": "only images near this color: 6-digit hex (FF0000)"})
    is_gif = TrueOnlyFlag(metadata={"description": "true = only animated GIFs"})
    similar_to = RefField(resolver=refs.resolve_image, required=False, load_default=None, metadata={
        "description": "only images in the style of this one: the `id` of an images/search row"})
    page = _page(MAX_SEARCH_PAGE)


class AssetsSearchSchema(BaseSchema):
    query = _query("downloadable file", "ui kit")
    sort = _sort(refs.ASSET_SORTS, "recommended", "recommended (default), appreciations or views")
    category = ChoiceField(dict(refs.ASSET_CATEGORIES), metadata={
        "description": "fonts, templates, vectors, illustrations, photos or brushes"})
    price = ChoiceField(dict(refs.ASSET_PRICES), metadata={"description": "free or paid"})
    file_type = ChoiceField(list(refs.ASSET_FILE_TYPES), metadata={
        "description": "only files of this type: psd, ai, svg, png, otf, ttf, pdf, zip, ... (search/filters lists all)"})
    page = _page(MAX_LIST_SEARCH_PAGE)


# ---- galleries -------------------------------------------------------------------------

class GalleriesListSchema(BaseSchema):
    pass


class GalleriesProjectsSchema(BaseSchema):
    gallery = GalleryRefField(metadata={
        "description": "gallery slug of galleries/list (graphic-design; graphic-design/branding names a "
                       "sub-gallery) or a behance.net gallery link"})
    sub_gallery = RefField(resolver=refs.resolve_slug, required=False, load_default=None, metadata={
        "description": "sub-gallery slug of galleries/list (branding), when `gallery` names the gallery alone"})
    page = _page(MAX_LIST_PAGE)

    @validates_schema
    def _one_sub_gallery(self, data, **kwargs):
        named = (data.get("gallery") or {}).get("sub_gallery")
        if named and data.get("sub_gallery") and named != data["sub_gallery"]:
            raise ValidationError("gallery already names another sub-gallery.", "sub_gallery")


# ---- jobs ------------------------------------------------------------------------------

class JobsSearchSchema(_PlaceRules):
    query = _query("job", "motion designer")
    sort = _sort(refs.JOB_SORTS, "best_match", "best_match (default), recent or applicants_count")
    job_type = ChoiceField(dict(refs.JOB_TYPES), metadata={"description": "fulltime, freelance or contract"})
    remote_status = ChoiceField(dict(refs.REMOTE_STATUSES), metadata={"description": "onsite, remote or hybrid"})
    creative_field = _creative_field("jobs")
    country = _country("jobs")
    state = _state("CA")
    city = _city()
    budget_min = Price(metadata={"description": "lowest budget of a freelance job, in US dollars"})
    budget_max = Price(metadata={"description": "highest budget of a freelance job, in US dollars"})
    page = _page(MAX_LIST_SEARCH_PAGE)

    @validates_schema
    def _budget_in_order(self, data, **kwargs):
        low, high = data.get("budget_min"), data.get("budget_max")
        if low is not None and high is not None and low > high:
            raise ValidationError("budget_min is above budget_max.", "budget_min")


class JobsDetailsSchema(BaseSchema):
    job = JobRefField(metadata={
        "description": "a behance.net job link (it says whether the job is freelance or full-time) or a job id"})
    job_type = ChoiceField({"fulltime": "fulltime", "contract": "fulltime", "freelance": "freelance"}, metadata={
        "description": "fulltime, contract or freelance, for a job id: the site numbers full-time jobs (contract "
                       "ones among them) and freelance jobs apart. Without it a job id is looked up as full-time, "
                       "then as freelance"})

    @validates_schema
    def _one_kind(self, data, **kwargs):
        kind = (data.get("job") or {}).get("kind")
        if kind and data.get("job_type") and kind != data["job_type"]:
            raise ValidationError(f"the job link is a {kind} job.", "job_type")


# ---- freelancers and services ----------------------------------------------------------

class ServiceCategoryField(RefField):
    """A service category by name or id -> the ids the service search filters on. Optional."""
    resolver = staticmethod(refs.resolve_service_category)

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("load_default", None)
        super().__init__(**kwargs)


class FreelancerCategoryField(ServiceCategoryField):
    """The same list, for the freelancer search -> one id: it takes one of
    the two-digit categories (Logo Design, 11), not a top one."""
    resolver = staticmethod(refs.resolve_freelancer_category)


class FreelancersSearchSchema(_PlaceRules):
    query = _query("freelancer", "logo")
    sort = _sort(refs.FREELANCER_SORTS, "recommended",
                 "recommended (default), appreciations, views, featured_date or published_date")
    category = FreelancerCategoryField(metadata={
        "description": "only freelancers offering this kind of work: a subcategory name or id of search/filters "
                       "(Logo Design, 11)"})
    creative_field = _creative_field("freelancers")
    tools = _tools("freelancers whose projects are")
    country = _country("freelancers")
    state = _state()
    city = _city()
    is_available_now = TrueOnlyFlag(metadata={"description": "true = only freelancers who can start now"})
    has_completed_projects = TrueOnlyFlag(metadata={
        "description": "true = only freelancers who have completed a paid job on Behance"})
    has_pro = TrueOnlyFlag(metadata={"description": "true = only freelancers with a Behance Pro subscription"})
    is_featured_freelancer = TrueOnlyFlag(metadata={"description": "true = only the freelancers Behance features"})
    page = _page(MAX_SEARCH_PAGE)


class ServicesSearchSchema(BaseSchema):
    query = _query("service", "logo")
    sort = _sort(refs.SERVICE_SORTS, "recommended", "recommended (default), price_asc, price_desc or delivery_time")
    category = ServiceCategoryField(metadata={
        "description": "a category name or id of search/filters (Logo Design, 11); a top category "
                       "(Graphic Design, 1) covers the ones under it"})
    price_min = PositiveInt(metadata={"description": "lowest price, in whole US dollars"})
    price_max = PositiveInt(metadata={"description": "highest price, in whole US dollars"})
    page = _page(MAX_LIST_SEARCH_PAGE)

    @validates_schema
    def _price_in_order(self, data, **kwargs):
        low, high = data.get("price_min"), data.get("price_max")
        if low is not None and high is not None and low > high:
            raise ValidationError("price_min is above price_max.", "price_min")


class ServicesDetailsSchema(BaseSchema):
    service = ServiceRefField(metadata={"description": "service id (397373) or a behance.net service link"})


# ---- teams -----------------------------------------------------------------------------

class TeamsSearchSchema(_PlaceRules):
    """The site's team search does not read a keyword (every word answered
    the same teams, 2026-12-05) and answers one order whatever its sort says
    (refs.TEAM_SORT), so there is no `query` and no `sort`: the teams are
    listed, filtered by place and creative field."""
    creative_field = _creative_field("teams")
    country = _country("teams")
    state = _state()
    city = _city()
    page = _page(MAX_SEARCH_PAGE)


def _team():
    return TeamRefField(metadata={"description": "team slug (team_opedia), team id (473537) or a behance.net team link"})


class TeamsDetailsSchema(BaseSchema):
    team = _team()


class TeamsCursorListSchema(BaseSchema):
    """teams/members and teams/projects: the site pages them with a cursor."""
    team = _team()
    page = _page(MAX_LIST_PAGE, "page number, from 1; ask the pages in order")


# ---- search helpers --------------------------------------------------------------------

class SearchSuggestionsSchema(BaseSchema):
    query = QueryField(max_length=100, metadata={"description": "the start of a search (logo)"})
    limit = PositiveInt(max_value=MAX_SUGGESTIONS, load_default=10,
                        metadata={"description": "suggestions to return, up to 40 (default 10)"})


class SearchFiltersSchema(BaseSchema):
    pass
