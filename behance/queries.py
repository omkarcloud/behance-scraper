"""The GraphQL documents the Behance scraper sends.

The site's API answers only the fields a document names, so each document
here is the one the site's own page sends for that view (queries/<Name>.graphql,
copied from the page scripts on 2026-12-05), with every fragment it uses.
The server takes the full text; it has no persisted ids.

The three service documents also ask for `currency`, which stands next to
the price on the page and in none of the page's documents; the service
search also asks for each row's categories (the service page has them).

Two list documents take their page size as a variable, where the page
writes a number: a profile's projects (the page asks 12, the site gives
up to 20 at once) and its appreciated projects (24; up to 48).

Four documents are the scraper's own, because no page asks for what the
endpoint returns:

  ProjectDetails   the page's ProjectPage plus the fields its second call
                   (getProjectData) adds: creative fields, the edit date,
                   the featured flag. One request instead of two. The
                   page's argument of allModules for a project its owner
                   locked is left out: nothing here opens a locked one.
  UserProfile      the page's GetUserProfile plus the years of each work
                   experience and the education list (the hire page shows
                   them, the profile document leaves them out).
  ProjectComments  the page's GetMoreComments with the page size as a
                   variable (the page asks for 10 at a time).
  TeamSearch       the page's team search with the fields a team card shows
                   (the page's own document asks for the name and logo only).

bulk() builds one request for up to MAX_ALIASES records, each under its
own alias; the server refuses a document with more ("Too many aliases in
query. Maximum 30 allowed").
"""
import json
import re
from pathlib import Path

_FOLDER = Path(__file__).parent / "queries"
MAX_ALIASES = 30


def _read(name):
    return (_FOLDER / f"{name}.graphql").read_text(encoding="utf-8").strip()


def _patched(text, old, new):
    """`text` with `old` replaced once; a document that no longer has the
    anchor is a build error, not something to send."""
    if text.count(old) != 1:
        raise RuntimeError(f"queries: anchor {old[:40]!r} found {text.count(old)} times")
    return text.replace(old, new)


def _without(text, field):
    """`text` without its one `field { ... }` selection."""
    found = re.findall(rf"\n[ \t]*{field}[ \t]*\{{", text)
    if len(found) != 1:
        raise RuntimeError(f"queries: selection {field!r} found {len(found)} times")
    start = text.index(found[0])
    depth = 0
    for place in range(text.index("{", start), len(text)):
        depth += {"{": 1, "}": -1}.get(text[place], 0)
        if depth == 0:
            return text[:start] + text[place + 1:]
    raise RuntimeError(f"queries: selection {field!r} is never closed")


PROJECTS_SEARCH = _read("ProjectsSearchPage")
USERS_SEARCH = _read("UserSearchPage")
# + the licence's code ("no-use", "cc by-nc-nd"): the page's document asks for its label only
IMAGES_SEARCH = _patched(_read("ImageSearchPage"), "on ProjectLicense {\n  id\n", "on ProjectLicense {\n  id\n  license\n")
ASSETS_SEARCH = _read("GetAssetPage")
USER_PROJECTS = _patched(
    _patched(_read("GetProfileProjects"), "$after: String)", "$after: String, $first: Int!)"),
    "profileProjects(first: 12,", "profileProjects(first: $first,")
USER_FOLLOWERS = _read("GetUserFollowers")
USER_FOLLOWING = _read("GetUserFollowing")
# the same two without each person's own projects: 500 rows then answer in about 2 s, not 6 to 11
# (config.BEHANCE_FOLLOWER_PROJECTS)
USER_FOLLOWERS_BARE = _without(USER_FOLLOWERS, "profileProjects")
USER_FOLLOWING_BARE = _without(USER_FOLLOWING, "profileProjects")
USER_APPRECIATIONS = _patched(
    _patched(_read("GetAppreciatedProjects"), "$after: String)", "$after: String, $first: Int!)"),
    "appreciatedProjects(first: 24,", "appreciatedProjects(first: $first,")
USER_MOODBOARDS = _read("MoodboardsByUsername")
USER_SERVICES = _patched(_read("GetUserFreelanceServices"), "unitAmount\n", "unitAmount\n    currency\n")
USER_REVIEWS = _read("ReviewsModal")
MOODBOARD = _read("GetMoodboardItemsAndRecommendations")
GALLERIES = _read("ExplorePage")
GALLERY_PROJECTS = _read("GetRootGalleryProjects")
SUB_GALLERY_PROJECTS = _read("GetSubGalleryProjects")
JOBS_SEARCH = _read("JobsDoublePaneView")
JOB = _read("JobDetails")
FREELANCERS_SEARCH = _read("HireFreelancersUsers")
SERVICES_SEARCH = _patched(_read("HireServices"), "unitAmount\n", "unitAmount\n  currency\n  categories {\n    id\n  }\n")
SERVICE = _patched(_read("GetFreelanceService"), "unitAmount\n", "unitAmount\n    currency\n")
SERVICE_CATEGORIES = _read("GetFreelanceServiceCategories")
SUGGESTIONS = _read("getSearchTermSuggestions")
CREATIVE_FIELDS = _read("getCreativeFieldsValues")

PROJECT = _patched(
    _read("ProjectPage").replace("query ProjectPage(", "query ProjectDetails(", 1),
    "    stylesInline\n",
    "    stylesInline\n    modifiedOn\n    isFeatured\n    fields {\n      id\n      label\n      slug\n      url\n    }\n")

USER = _patched(
    _patched(
        _read("GetUserProfile").replace("query GetUserProfile(", "query UserProfile(", 1),
        "  workExperiences {\n    position\n    organization\n    location\n  }\n",
        "  workExperiences {\n    position\n    organization\n    location\n    startDate\n    endDate\n  }\n"
        "  educations {\n    schoolName\n    degree\n    endDate\n  }\n"),
    # + the place and the creative fields the page shows but its document does not ask (the bulk document does)
    "  location\n  locationUrl\n",
    "  location\n  locationUrl\n  city\n  state\n  country\n  creativeFields {\n    id\n    name\n  }\n")

PROJECT_COMMENTS = _patched(
    _patched(_read("GetMoreComments").replace("query GetMoreComments(", "query ProjectComments(", 1),
             "$endCursor: String)", "$endCursor: String, $first: Int!)"),
    "comments(first: 10, after: $endCursor)", "comments(first: $first, after: $endCursor)")

TEAMS_SEARCH = """query TeamSearch($query: query, $filter: SearchResultFilter, $first: Int!, $after: String) {
  search(query: $query, type: TEAM, filter: $filter, first: $first, after: $after, alwaysHasNext: true) {
    pageInfo {
      hasNextPage
      endCursor
    }
    nodes {
      ... on Team {
        id
        displayName
        slug
        url
        location
        city
        state
        country
        website
        stats {
          followers
          appreciations
          views
          members
        }
        images {
          size_276 {
            url
          }
        }
      }
    }
    metaContent {
      totalEntityCount
    }
  }
}"""

# What one record of a bulk call carries: the card of a project or a
# profile's own facts. The full documents above are ~10 KB of selection
# each; thirty of them in one request was not measured.
BULK_PROJECT = """{
    id
    name
    slug
    url
    description
    publishedOn
    modifiedOn
    isFeatured
    isPrivate
    premium
    hasMatureContent
    stats { views { all } appreciations { all } comments { all } }
    fields { id label }
    tags { title }
    tools { id title }
    colors { r g b }
    covers { size_808 { url } size_original { url } }
    features { name url featuredOn }
    license { license }
    owners { id username displayName url location city country images { size_276 { url } } creatorPro { isActive } }
  }"""

BULK_USER = """{
    id
    username
    displayName
    firstName
    lastName
    url
    occupation
    company
    location
    city
    country
    website
    createdOn
    bannerImageUrl
    isDefaultBanner
    isFeaturedFreelancer
    stats { followers following appreciations views }
    images { size_276 { url } }
    webLinks { title url }
    socialReferences { socialService url isVerified }
    customSections { title value }
    creativeFields { id name }
    availabilityInfo { isAvailableFullTime isAvailableFreelance }
    creatorPro { isActive }
    freelanceProjectUserInfo { completedProjectCount reviewCount }
  }"""


def bulk(kind, refs):
    """One document asking for every ref under its own alias (r0, r1, ...):
    kind "projects" takes project ids, "users" usernames."""
    if len(refs) > MAX_ALIASES:
        raise ValueError(f"at most {MAX_ALIASES} records in one request")
    if kind == "projects":
        lines = [f"  r{i}: project(id: {int(ref)}) {BULK_PROJECT}" for i, ref in enumerate(refs)]
    else:
        lines = [f"  r{i}: user(username: {json.dumps(str(ref))}) {BULK_USER}" for i, ref in enumerate(refs)]
    return "query Bulk {\n" + "\n".join(lines) + "\n}"
