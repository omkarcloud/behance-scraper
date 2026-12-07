"""Reference resolvers and the value tables for /behance/*.

Every input is ONE param that takes the record's id (or name) OR its link
on behance.net:

    project    199017475 | https://www.behance.net/gallery/199017475/Truway-Logo-Design
    username   OpediaDesignAgency | https://www.behance.net/OpediaDesignAgency[/appreciated]
    moodboard  222464861 | https://www.behance.net/moodboard/222464861/Best-of-Behance-2025
    job        https://www.behance.net/joblist/freelance/573621/... (the link says the kind) | 573621
    service    397373 | https://www.behance.net/studiomoara/services/397373/Essential-Package
    team       team_opedia | 473537 | https://www.behance.net/team_opedia
    gallery    graphic-design | https://www.behance.net/galleries/graphic-design/branding

A resolver raises ValueError with the message the caller reads.

The tables hold what the site's filters take, read from its own answers on
2026-12-05: the creative fields (the search pages' field list), the
service categories (the hire pages' list), and the sorts, periods and enums
each search was seen to honour.
"""
import re
from urllib.parse import unquote, urlparse

SITE = "https://www.behance.net"
_HOSTS = ("behance.net", "www.behance.net", "be.net", "www.be.net")

ID_RE = re.compile(r"^\d{1,12}$")
# A username may start with "_": the user search lists "_ui_designer" (2026-12-07).
USERNAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_\-.]{0,79}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{0,79}$")
COLOR_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")

# first path segments of behance.net that are pages of the site, not a profile
_NOT_A_PROFILE = {"gallery", "galleries", "search", "joblist", "hire", "moodboard", "moodboards", "assets",
                  "v2", "v3", "live", "videos", "blog", "careers", "about", "misc", "onboarding", "team",
                  "for_you", "following", "embed", "tags", "collection", "collections", "activity", "pro",
                  "messages", "account", "notifications", "portfolio", "search-by-image", "appreciated"}


def _link_path(value):
    """The path segments of a behance.net link, or None when `value` is not
    a link. Another site's link raises."""
    text = (value or "").strip()
    if not re.match(r"^(https?://|www\.|behance\.net/|be\.net/)", text, re.I):
        return None
    if not re.match(r"^https?://", text, re.I):
        text = "https://" + text
    parsed = urlparse(text)
    if (parsed.hostname or "").lower() not in _HOSTS:
        raise ValueError("not a behance.net link")
    return [unquote(part) for part in parsed.path.split("/") if part]


def _id_after(parts, marker):
    """The numeric segment right after `marker` in a link's path, or None."""
    for i, part in enumerate(parts[:-1]):
        if part == marker and ID_RE.match(parts[i + 1]):
            return int(parts[i + 1])
    return None


def resolve_project(value):
    """A project id or project link -> the id (int)."""
    parts = _link_path(value)
    if parts is None:
        if ID_RE.match(value.strip()):
            return int(value.strip())
        raise ValueError("Use a project id (199017475) or a behance.net project link "
                         "(https://www.behance.net/gallery/199017475/Name).")
    project_id = _id_after(parts, "gallery")
    if project_id is None:
        raise ValueError("Not a project link: a project link looks like "
                         "https://www.behance.net/gallery/199017475/Name.")
    return project_id


def resolve_projects(value):
    """'199017475, <link>, ...' -> the project ids, in order, repeats dropped."""
    return _many(value, resolve_project, "project")


def resolve_username(value):
    """A username or a profile link -> the username as written."""
    parts = _link_path(value)
    if parts is None:
        name = value.strip().lstrip("@")
        if USERNAME_RE.match(name):
            return name
        raise ValueError("Use a username (OpediaDesignAgency) or a behance.net profile link "
                         "(https://www.behance.net/OpediaDesignAgency).")
    if not parts or parts[0].lower() in _NOT_A_PROFILE or not USERNAME_RE.match(parts[0]):
        raise ValueError("Not a profile link: a profile link looks like https://www.behance.net/OpediaDesignAgency.")
    return parts[0]


def resolve_usernames(value):
    """'name, <link>, ...' -> the usernames, in order, repeats dropped."""
    return _many(value, resolve_username, "username")


def _many(value, resolve, noun, cap=30):
    items = []
    for raw in str(value).split(","):
        raw = raw.strip()
        if not raw:
            continue
        item = resolve(raw)
        if item not in items:
            items.append(item)
    if not items:
        raise ValueError(f"Give at least one {noun}.")
    if len(items) > cap:
        raise ValueError(f"At most {cap} {noun}s in one request.")
    return items


def resolve_moodboard(value):
    """A moodboard id or moodboard link -> the id (int)."""
    parts = _link_path(value)
    if parts is None:
        if ID_RE.match(value.strip()):
            return int(value.strip())
        raise ValueError("Use a moodboard id (222464861) or a behance.net moodboard link "
                         "(https://www.behance.net/moodboard/222464861/Name).")
    moodboard_id = _id_after(parts, "moodboard") or _id_after(parts, "collection")
    if moodboard_id is None:
        raise ValueError("Not a moodboard link: a moodboard link looks like "
                         "https://www.behance.net/moodboard/222464861/Name.")
    return moodboard_id


JOB_KINDS = ("freelance", "fulltime")
# The order a bare job id is looked up in. The site numbers the two kinds
# apart and the numbers overlap: 360199 is a full-time job of the job search
# and also an old freelance brief ("Label design", expired 2026-02-02). The
# search's full-time and contract jobs sit at 360,000 to 374,000 and its open
# freelance briefs above 570,000 (2026-12-07), so full-time first answers
# every row of the search with itself.
BARE_JOB_ID_KINDS = ("fulltime", "freelance")


def resolve_job(value):
    """A job id or a job link -> {"id": int, "kind": "freelance" | "fulltime" | None}.
    A link names the kind (/joblist/freelance/<id>/..., /joblist/fulltime/<id>/...);
    a bare id does not."""
    parts = _link_path(value)
    if parts is None:
        if ID_RE.match(value.strip()):
            return {"id": int(value.strip()), "kind": None}
        raise ValueError("Use a job id (573621) or a behance.net job link "
                         "(https://www.behance.net/joblist/freelance/573621/Title).")
    if parts and parts[0] == "joblist":
        for kind in JOB_KINDS:
            job_id = _id_after(parts, kind)
            if job_id is not None:
                return {"id": job_id, "kind": kind}
        job_id = _id_after(parts, "joblist")
        if job_id is not None:
            return {"id": job_id, "kind": None}
    raise ValueError("Not a job link: a job link looks like https://www.behance.net/joblist/freelance/573621/Title.")


def resolve_service(value):
    """A service id or a service link -> the id (int)."""
    parts = _link_path(value)
    if parts is None:
        if ID_RE.match(value.strip()):
            return int(value.strip())
        raise ValueError("Use a service id (397373) or a behance.net service link "
                         "(https://www.behance.net/studiomoara/services/397373/Name).")
    service_id = _id_after(parts, "services")
    if service_id is None:
        raise ValueError("Not a service link: a service link looks like "
                         "https://www.behance.net/studiomoara/services/397373/Name.")
    return service_id


def resolve_team(value):
    """A team slug, a team id or a team link -> the slug or id as text (the
    site's team path takes either)."""
    parts = _link_path(value)
    if parts is None:
        name = value.strip()
        if ID_RE.match(name) or USERNAME_RE.match(name):
            return name
        raise ValueError("Use a team slug (team_opedia), a team id (473537) or a behance.net team link "
                         "(https://www.behance.net/team_opedia).")
    if not parts or parts[0].lower() in _NOT_A_PROFILE or not USERNAME_RE.match(parts[0]):
        raise ValueError("Not a team link: a team link looks like https://www.behance.net/team_opedia.")
    return parts[0]


def resolve_gallery(value):
    """A gallery slug or a gallery link -> {"gallery": slug, "sub_gallery": slug or None}.
    "graphic-design/branding" names a sub-gallery too, as the link does."""
    parts = _link_path(value)
    if parts is None:
        parts = [part for part in value.strip().lower().split("/") if part]
    elif parts and parts[0] == "galleries":
        parts = [part.lower() for part in parts[1:]]
    else:
        raise ValueError("Not a gallery link: a gallery link looks like "
                         "https://www.behance.net/galleries/graphic-design.")
    if not 1 <= len(parts) <= 2 or not all(SLUG_RE.match(part) for part in parts):
        raise ValueError("Use a gallery slug (graphic-design, or graphic-design/branding) or a behance.net "
                         "gallery link; galleries/list has every gallery.")
    return {"gallery": parts[0], "sub_gallery": parts[1] if len(parts) == 2 else None}


def resolve_slug(value):
    """A sub-gallery slug ("branding")."""
    slug = value.strip().lower()
    if not SLUG_RE.match(slug):
        raise ValueError("Use a sub-gallery slug (branding); galleries/list has every one.")
    return slug


def resolve_image(value):
    """An image id (the `id` of an images/search row) -> int."""
    if ID_RE.match(value.strip()):
        return int(value.strip())
    raise ValueError("Use the id of an image (the `id` of an images/search row).")


def resolve_color(value):
    """'#FF0000' / 'ff0000' -> 'FF0000'."""
    match = COLOR_RE.match(value.strip())
    if not match:
        raise ValueError("Use a 6-digit hex color (FF0000).")
    return match.group(1).upper()


# ---- links the answers carry ---------------------------------------------------------

def site_link(path):
    """'/moodboard/1/x' -> the full link; a full link stays; None for nothing."""
    if not path or not isinstance(path, str):
        return None
    if path.startswith("//"):
        return "https:" + path
    if path.startswith("/"):
        return SITE + path
    return path


def cursor(offset):
    """How the site writes an offset cursor: the number as base64 text. None for 0."""
    import base64
    return base64.b64encode(str(offset).encode()).decode() if offset else None


# ---- sorts, periods and enums (public value -> the site's token) ----------------------

PROJECT_SORTS = {"recommended": "recommended", "featured_date": "featured_date", "appreciations": "appreciations",
                 "views": "views", "comments": "comments", "published_date": "published_date"}
USER_SORTS = {"recommended": "recommended", "followed": "followed", "appreciations": "appreciations",
              "views": "views", "featured_date": "featured_date", "published_date": "published_date"}
IMAGE_SORTS = {"recommended": "recommended", "recent": "recent"}
ASSET_SORTS = {"recommended": "recommended", "appreciations": "appreciations", "views": "views"}
FREELANCER_SORTS = {"recommended": "recommended", "appreciations": "appreciations", "views": "views",
                    "featured_date": "featured_date", "published_date": "published_date"}
SERVICE_SORTS = {"recommended": "recommended", "price_asc": "price_asc", "price_desc": "price_desc",
                 "delivery_time": "delivery_time"}
# The team search answers one order whatever its sort says: "followed" answered
# the rows of "recommended" without a filter, with a country and with a creative
# field (2026-12-07), "appreciations" did too (2026-12-05). It is sent as the
# site's own page sends it, and teams/search takes no sort.
TEAM_SORT = "recommended"
JOB_SORTS = {"best_match": "best_match", "recent": "recent", "applicants_count": "applicants_count"}
PERIODS = {"today": "today", "week": "week", "month": "month", "all": "all"}
# The sorts that count over a period: only they honour `time` (every other
# sort answered the same rows for each period, 2026-12-05).
PROJECT_TIME_SORTS = ("appreciations", "views", "comments")
USER_TIME_SORTS = ("appreciations", "views")
DEFAULT_TIME = "week"       # the period the site's own pages send with those sorts
JOB_TYPES = {"fulltime": "FULLTIME", "freelance": "FREELANCE", "contract": "CONTRACT"}
REMOTE_STATUSES = {"onsite": "ONSITE", "remote": "REMOTE", "hybrid": "HYBRID"}
AVAILABILITY = {"freelance": "isAvailableFreelance", "full_time": "isAvailableFullTime"}
ASSET_PRICES = {"free": "FREE", "paid": "PAID"}


# ---- creative fields (the search pages' own list, 2026-12-05): value -> (id, name) -------
# `value` is what a search's `field` takes; the project and user searches also take the id.
CREATIVE_FIELDS = {
    '3d art': (145, '3D Art'),
    '3d modeling': (147, '3D Modeling'),
    '3d motion': (149, '3D Motion'),
    'advertising': (108, 'Advertising'),
    'advertising photography': (151, 'Advertising Photography'),
    'animation': (3, 'Animation'),
    'app design': (153, 'App Design'),
    'apparel': (155, 'Apparel'),
    'ar/vr': (141, 'AR/VR'),
    'architecture': (4, 'Architecture'),
    'architecture concept': (157, 'Architecture Concept'),
    'architecture photography': (159, 'Architecture Photography'),
    'architecture visualization': (161, 'Architecture Visualization'),
    'art direction': (5, 'Art Direction'),
    'automotive design': (130, 'Automotive Design'),
    'beauty photography': (163, 'Beauty Photography'),
    'branding': (109, 'Branding'),
    'calligraphy': (133, 'Calligraphy'),
    'cgi': (241, 'CGI'),
    'character design': (124, 'Character Design'),
    'cinematography': (12, 'Cinematography'),
    'collage': (165, 'Collage'),
    'coloring': (167, 'Coloring'),
    'comic': (169, 'Comic'),
    'concept art': (171, 'Concept Art'),
    'copywriting': (19, 'Copywriting'),
    'costume design': (20, 'Costume Design'),
    'crafts': (21, 'Crafts'),
    'creative direction': (137, 'Creative Direction'),
    'culinary arts': (23, 'Culinary Arts'),
    'digital art': (122, 'Digital Art'),
    'digital painting': (173, 'Digital Painting'),
    'directing': (28, 'Directing'),
    'drawing': (110, 'Drawing'),
    'editing': (31, 'Editing'),
    'editorial design': (32, 'Editorial Design'),
    'education': (143, 'Education'),
    'environmental graphics': (175, 'Environmental Graphics'),
    'exhibition design': (36, 'Exhibition Design'),
    'fashion': (37, 'Fashion'),
    'fashion design': (177, 'Fashion Design'),
    'fashion illustration': (179, 'Fashion Illustration'),
    'fashion photography': (181, 'Fashion Photography'),
    'fashion retouching': (183, 'Fashion Retouching'),
    'fashion styling': (93, 'Fashion Styling'),
    'film': (38, 'Film'),
    'fine arts': (112, 'Fine Arts'),
    'flower arrangement': (185, 'Flower Arrangement'),
    'food photography': (187, 'Food Photography'),
    'food styling': (189, 'Food Styling'),
    'furniture design': (40, 'Furniture Design'),
    'game design': (41, 'Game Design'),
    'gif animation': (191, 'GIF Animation'),
    'graffiti': (43, 'Graffiti'),
    'graphic design': (44, 'Graphic Design'),
    'icon design': (131, 'Icon Design'),
    'illustration': (48, 'Illustration'),
    'industrial design': (49, 'Industrial Design'),
    'infographic': (193, 'Infographic'),
    'information architecture': (50, 'Information Architecture'),
    'interaction design': (51, 'Interaction Design'),
    'interior design': (52, 'Interior Design'),
    'jewelry design': (53, 'Jewelry Design'),
    'label design': (195, 'Label Design'),
    'landscape design': (55, 'Landscape Design'),
    'lettering': (197, 'Lettering'),
    'logo design': (199, 'Logo Design'),
    'makeup': (203, 'Makeup'),
    'makeup arts': (201, 'Makeup Arts'),
    'model test photography': (205, 'Model Test Photography'),
    'modeling': (207, 'Modeling'),
    'motion graphics': (63, 'Motion Graphics'),
    'music': (64, 'Music'),
    'music packaging': (209, 'Music Packaging'),
    'packaging': (66, 'Packaging'),
    'painting': (67, 'Painting'),
    'paperworks': (211, 'Paperworks'),
    'pattern design': (69, 'Pattern Design'),
    'performing arts': (70, 'Performing Arts'),
    'photography': (73, 'Photography'),
    'photography styling': (213, 'Photography Styling'),
    'photojournalism': (74, 'Photojournalism'),
    'poster design': (215, 'Poster Design'),
    'product design': (79, 'Product Design'),
    'product photography': (217, 'Product Photography'),
    'programming': (123, 'Programming'),
    'projection mapping': (219, 'Projection Mapping'),
    'props design': (221, 'Props Design'),
    'retouching': (136, 'Retouching'),
    'sculpting': (86, 'Sculpting'),
    'set design': (87, 'Set Design'),
    'shoe design': (223, 'Shoe Design'),
    'sketching': (225, 'Sketching'),
    'sound design': (118, 'Sound Design'),
    'storyboarding': (91, 'Storyboarding'),
    'street art': (135, 'Street Art'),
    'styleframing': (227, 'Styleframing'),
    'surface design': (229, 'Surface Design'),
    't-shirt design': (231, 'T-Shirt Design'),
    'textile design': (95, 'Textile Design'),
    'toy design': (126, 'Toy Design'),
    'type design': (233, 'Type Design'),
    'typography': (97, 'Typography'),
    'ui/ux': (132, 'UI/UX'),
    'visual effects': (120, 'Visual Effects'),
    'visualization': (235, 'Visualization'),
    'web design': (102, 'Web Design'),
    'window design': (237, 'Window Design'),
    'woodworking': (239, 'Woodworking'),
    'writing': (105, 'Writing'),
}
CREATIVE_FIELD_BY_ID = {field_id: value for value, (field_id, _) in CREATIVE_FIELDS.items()}

# ---- service categories (the hire pages' own list, 2026-12-05): id -> name ----------------
# A top category (1 Graphic Design) holds the two-digit ones under it (11 Logo Design).
SERVICE_CATEGORIES = {
    1: 'Graphic Design',
    11: 'Logo Design',
    12: 'Stationery Design',
    13: 'Fonts & Typography',
    14: 'Branding Services',
    15: 'Book Design',
    16: 'Packaging Design',
    17: 'Album Cover Design',
    18: 'Signage Design',
    19: 'Invitation Design',
    20: 'T-Shirt & Merchandise',
    21: 'Flyer & Brochure Design',
    22: 'Poster Design',
    70: 'Identity Design',
    71: 'Brand Guidelines',
    2: 'Web & App Design',
    23: 'Website Design',
    24: 'App Design',
    25: 'UI/UX Design',
    26: 'Landing Page Design',
    27: 'Icon Design',
    3: 'Drawing & Illustration',
    28: 'Illustrations',
    29: 'Portraits',
    30: 'Comics & Character Design',
    31: 'Fashion Design',
    32: 'Pattern Design',
    33: 'Storyboards',
    34: 'Tattoo Design',
    35: 'NFT Art',
    68: '3D Illustration',
    69: "Children's Illustration",
    4: 'Marketing Design',
    36: 'Social Media Design',
    39: 'Presentation Design',
    40: 'Infographic Design',
    41: 'Resume Design',
    42: 'Copywriting',
    5: 'Photography & Editing',
    43: 'Product Photography',
    44: 'Landscape Photography',
    45: 'Image Editing & Retouching',
    46: 'Portrait Photography',
    6: 'Architecture & Interior Design',
    47: 'Architecture & Interior Design',
    48: 'Landscape Design',
    7: 'Product & Game Design',
    49: 'Industrial Design',
    50: 'Graphics for Streamers',
    51: 'Game Design',
    9: 'Career & Learning',
    59: 'Creative Tool Coaching',
    61: 'Mentorship & Career Advice',
    10: '3D',
    62: 'Modeling Projects',
    63: 'Architecture Renderings',
    64: 'Audio & Music',
    66: 'Music Composition & Production',
    67: 'Sound Design',
    72: 'Animation & Motion Graphics',
    73: 'Animated Gifs',
    74: 'Logo Animation',
    75: 'Motion Graphics',
    76: 'Video Production & Editing',
    77: 'Video Production & Editing',
    78: 'Explainer Videos',
    79: 'Short Video Ads',
}

# a top category -> the categories under it (the service search filters on these)
SERVICE_CATEGORY_CHILDREN = {
    1: (11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 70, 71),
    2: (23, 24, 25, 26, 27),
    3: (28, 29, 30, 31, 32, 33, 34, 35, 68, 69),
    4: (36, 39, 40, 41, 42),
    5: (43, 44, 45, 46),
    6: (47, 48),
    7: (49, 50, 51),
    9: (59, 61),
    10: (62, 63),
    64: (66, 67),
    72: (73, 74, 75),
    76: (77, 78, 79),
}

ASSET_CATEGORIES = {"fonts": "FONTS", "templates": "TEMPLATES", "vectors": "VECTORS",
                    "illustrations": "ILLUSTRATIONS", "photos": "PHOTOS", "brushes": "BRUSHES"}
# the file types the asset search lists (its own allowedAssetExtensions, 2026-12-05)
ASSET_FILE_TYPES = ("psd", "eps", "dng", "raw", "svg", "jpg", "png", "gif", "heic", "webp", "tif", "tiff", "pdf",
                    "indd", "ai", "ase", "ppt", "pptx", "doc", "docx", "xls", "xlsx", "txt", "zip", "abr", "xmp",
                    "woff2", "woff", "ttf", "otf", "asl", "pat")

# The user, project and team searches take a state by its full name
# ("California"; "CA" matches nothing), the job search by its code ("CA";
# "California" is ignored). For the United States both forms are accepted
# on every search and written the way that search reads them.
US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
    "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin",
    "WY": "Wyoming",
}
_US_STATE_CODES = {name.lower(): code for code, name in US_STATES.items()}


def state_name(country, state):
    """A state the way the user, project and team searches read it: for the
    United States a code becomes the full name; anything else stays."""
    if state and country == "US" and state.upper() in US_STATES:
        return US_STATES[state.upper()]
    return state


def state_code(country, state):
    """A state the way the job search reads it: for the United States a
    full name becomes the code; anything else stays."""
    if state and country == "US" and state.lower() in _US_STATE_CODES:
        return _US_STATE_CODES[state.lower()]
    return state


def resolve_field(value):
    """A creative field by name ("Graphic Design", "ui/ux") or id (44) ->
    {"id", "value", "name"}. An unknown one raises: the site would search
    every field for it, or drop the query."""
    text = " ".join(value.strip().lower().split())
    if ID_RE.match(text) and int(text) in CREATIVE_FIELD_BY_ID:
        text = CREATIVE_FIELD_BY_ID[int(text)]
    if text not in CREATIVE_FIELDS:
        raise ValueError("Unknown creative field. Use a name or id that search/filters lists "
                         "(Graphic Design, Photography, UI/UX, 44).")
    field_id, name = CREATIVE_FIELDS[text]
    return {"id": field_id, "value": text, "name": name}


_SERVICE_TOP_IDS = {SERVICE_CATEGORIES[top].lower(): top for top in SERVICE_CATEGORY_CHILDREN}
_SERVICE_SUB_IDS = {SERVICE_CATEGORIES[sub].lower(): sub for subs in SERVICE_CATEGORY_CHILDREN.values() for sub in subs}


def resolve_service_category(value):
    """A service category by name ("Logo Design") or id (11) -> the ids the
    service search filters on. The search knows the two-digit categories
    only (a top one alone matched nothing, 2026-12-05), so a top one
    (1, "Graphic Design") becomes the ones under it; a name both levels
    carry ("Architecture & Interior Design") means the top one."""
    text = " ".join(value.strip().lower().split())
    category_id = int(text) if ID_RE.match(text) else _SERVICE_TOP_IDS.get(text) or _SERVICE_SUB_IDS.get(text)
    if category_id in SERVICE_CATEGORY_CHILDREN:
        return list(SERVICE_CATEGORY_CHILDREN[category_id])
    if category_id in SERVICE_CATEGORIES:
        return [category_id]
    raise ValueError("Unknown service category. Use a name or id that search/filters lists (Logo Design, 11).")


def resolve_freelancer_category(value):
    """A category for the freelancer search -> one id. That search takes one
    two-digit category (11, "Logo Design"); a top one matched 3 freelancers
    or none (2026-12-05), so it is refused with the way out. A name both
    levels carry means the two-digit one here."""
    text = " ".join(value.strip().lower().split())
    category_id = int(text) if ID_RE.match(text) else _SERVICE_SUB_IDS.get(text) or _SERVICE_TOP_IDS.get(text)
    if category_id in SERVICE_CATEGORY_CHILDREN:
        under = ", ".join(f"{SERVICE_CATEGORIES[sub]} ({sub})" for sub in SERVICE_CATEGORY_CHILDREN[category_id])
        raise ValueError(f"{SERVICE_CATEGORIES[category_id]} is a top category; use one under it: {under}.")
    if category_id in SERVICE_CATEGORIES:
        return category_id
    raise ValueError("Unknown category. Use a subcategory name or id that search/filters lists (Logo Design, 11).")
