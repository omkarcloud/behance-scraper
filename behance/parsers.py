"""Behance answers -> clean dicts for every /behance/* endpoint. Pure
functions, no I/O.

Two raw shapes come in (fixtures/ holds one real answer of each call,
captured through fetch.py on 2026-12-05 and 2026-12-06):

  GraphQL `data` objects   camelCase; a project / a user / a moodboard
                           under the root the document asks for, lists as
                           {nodes, pageInfo}. An unknown record is a null
                           root: the parsers answer None for it.
  the team JSON paths      snake_case records of the older site API (a
                           team, its members, its projects).

What the site writes and what an answer carries:

  dates          unix seconds -> "2026-05-20T10:07:40Z"
  money          a job budget and a service price are cents -> units with
                 a `currency`; the price of a downloadable file is whole units
  pictures       an object of renditions -> the link of the largest one
  text           text modules, job descriptions and comments are HTML -> plain text
  boosted rows   the paid rows the project search puts into a page at fixed
                 places, outside its order -> left out (search_rows). A
                 boosted project standing at its own place in the list
                 stays, with is_boosted true
  masked text    a freelance job's detail fields read "####" for a
                 signed-out visitor -> None
"""
import html as _html
import math
import re

from scraper_utils.dates import epoch_utc
from scraper_utils.text import clean, emails_in, html_to_text, multiline
from scraper_utils.values import as_dict, as_list, g, to_int

from behance.refs import SITE, site_link

MASKED = "####"
_IFRAME_SRC = re.compile(r"<iframe[^>]*\ssrc=[\"']([^\"']+)[\"']", re.I)
_SIZE_RANK = {"original": 10 ** 6, "max": 10 ** 5, "fs": 1920, "hd": 1280, "disp": 600, "disp_still": 1}
SERVICE_CURRENCY = "USD"      # what the site prices a service in when a row does not say


# ---- small values --------------------------------------------------------------------

def _flag(value):
    """True / False for a bool or the site's 0 / 1; None for anything else."""
    if isinstance(value, bool):
        return value
    if value in (0, 1):
        return bool(value)
    return None


def _lower(value):
    return value.lower() if isinstance(value, str) and value else None


def _cents(value):
    """Cents -> units (320000 -> 3200, 1050 -> 10.5); None for nothing and for 0."""
    number = to_int(value)
    if not number:
        return None
    units = number / 100
    return int(units) if units == int(units) else round(units, 2)


def _text(value):
    """Plain text of a value that may be the masked placeholder."""
    text = multiline(value)
    return None if text is None or text.strip("# ") == "" else text


_NOTHING_WORDS = {"", "-", "--", "n/a", "na", "none", "null", "undefined", "."}


def _word(value):
    """A short text a person typed into a field (an employer, a school);
    "-", "N/A" and "none" are their way of leaving it empty -> None."""
    text = clean(value)
    return None if text is None or text.lower() in _NOTHING_WORDS else text


def _color(value):
    """{r, g, b} (or a list of them) -> '#rrggbb'."""
    if isinstance(value, list):
        value = value[0] if value else None
    if not isinstance(value, dict):
        return None
    try:
        return "#{:02x}{:02x}{:02x}".format(int(value["r"]), int(value["g"]), int(value["b"]))
    except (KeyError, TypeError, ValueError):
        return None


def _rank(key):
    """How large the rendition under `key` is: size_808 -> 808, original -> the largest."""
    name = key[5:] if key.startswith("size_") else key
    if name.endswith("_webp"):
        return -1
    digits = re.findall(r"\d+", name)
    if digits:
        return int(digits[-1])
    return _SIZE_RANK.get(name, 0)


def _available_rank(rendition):
    """How large a rendition of an allAvailable list is: its width; the
    original upload comes without one and is the largest."""
    if rendition.get("width"):
        return rendition["width"]
    return 10 ** 6 if re.search(r"/(original|source)/", rendition.get("url") or "") else 0


def image_link(sizes):
    """The link of the largest picture in a renditions object: GraphQL's
    {allAvailable: [{url, width, type}], size_808: {url}, ...} or the older
    API's {"50": link, "808": link, "original": link}. A plain link passes."""
    if isinstance(sizes, str):
        return sizes or None
    if isinstance(sizes, list):
        # a moodboard item: [{"size": "808" | "808_webp" | "original", "url": link}]
        ranked = [(_rank(str(item.get("size") or "")), item.get("url")) if isinstance(item, dict) else (0, item)
                  for item in sizes]
        ranked = [(rank, link) for rank, link in ranked if isinstance(link, str) and link]
        return max(ranked, key=lambda pair: pair[0])[1] if ranked else None
    if not isinstance(sizes, dict):
        return None
    available = [r for r in as_list(sizes.get("allAvailable")) if isinstance(r, dict) and r.get("url")]
    if available:
        plain = [r for r in available if str(r.get("type") or "").upper() != "WEBP"] or available
        return max(plain, key=_available_rank)["url"]
    best, best_rank = None, -1
    for key, value in sizes.items():
        link = value.get("url") if isinstance(value, dict) else value if isinstance(value, str) else None
        if link and link.startswith("http") and _rank(key) > best_rank:
            best, best_rank = link, _rank(key)
    return best


def _project_link(record):
    link = record.get("url")
    if link:
        return site_link(link)
    if record.get("id"):
        slug = record.get("slug")
        return f"{SITE}/gallery/{record['id']}" + (f"/{slug}" if slug else "")
    return None


# ---- people --------------------------------------------------------------------------

def parse_social_links(references):
    """socialReferences -> [{service, link, is_verified, verified_name, verified_company}].
    The last two are what a LinkedIn-verified profile shows."""
    out = []
    for ref in as_list(references):
        if not isinstance(ref, dict) or not (ref.get("url") or ref.get("socialService")):
            continue
        proofs = [a for a in as_list(ref.get("attachments")) if isinstance(a, dict)]
        proof = proofs[0] if proofs else {}
        verified = ref.get("isVerified")
        if verified is None and proofs:
            verified = proof.get("isVerified")
        out.append({
            "service": clean(ref.get("socialService")),
            "link": ref.get("url") or None,
            "is_verified": _flag(verified),
            "verified_name": _word(g(proof, "name", "value")),
            "verified_company": _word(g(proof, "company", "value")),
        })
    return out


def _freelance(info):
    info = as_dict(info)
    if not info:
        return None
    return {
        "completed_projects": to_int(info.get("completedProjectCount")),
        "fully_paid_projects": to_int(info.get("fullyPaidProjectCount")),
        "canceled_projects": to_int(info.get("canceledProjectCount")),
        "reviews": to_int(info.get("reviewCount")),
    }


def _availability(info):
    info = as_dict(info)
    if not info:
        return None
    categories = [clean(c.get("name")) for c in as_list(info.get("categories")) if isinstance(c, dict)]
    out = {
        "is_available_freelance": _flag(info.get("isAvailableFreelance")),
        "is_available_full_time": _flag(info.get("isAvailableFullTime")),
        "timeline": _lower(info.get("availabilityTimeline")),
        "hiring_timeline": clean(g(info, "hiringTimeline", "label")) or _lower(g(info, "hiringTimeline", "key")),
        "is_open_to_relocation": _flag(info.get("isOpenToRelocation")),
        "is_looking_for_remote": _flag(info.get("isLookingForRemote")),
        "categories": [c for c in categories if c],
    }
    # a profile's document asks for all of it, the freelancer search for the first two, the timeline and the categories
    sources = {"timeline": "availabilityTimeline", "is_open_to_relocation": "isOpenToRelocation",
               "is_looking_for_remote": "isLookingForRemote"}
    return {key: value for key, value in out.items() if key not in sources or sources[key] in info}


# what a person's optional keys are read from: a key whose source the list's
# document does not ask for is left out of the brief, not answered as null
_PERSON_SOURCES = {"location": "location", "city": "city", "country": "country", "has_pro": "creatorPro",
                   "is_available_freelance": "availabilityInfo", "is_available_full_time": "availabilityInfo"}


def parse_person(user):
    """A user as a list carries them (an owner, a commenter) -> their brief,
    with the keys that list's document asks for. None for nothing."""
    person = _person(user)
    if not person:
        return None
    return {key: value for key, value in person.items()
            if key not in _PERSON_SOURCES or _PERSON_SOURCES[key] in user}


def _person(user):
    """A user -> every key of the brief (the ones the answer does not carry are None). None for nothing."""
    user = as_dict(user)
    if not user.get("id") and not user.get("username"):
        return None
    availability = as_dict(user.get("availabilityInfo"))
    return {
        "id": user.get("id"),
        "username": user.get("username") or _username_of(user.get("url")),
        "name": clean(user.get("displayName")),
        "link": site_link(user.get("url")),
        "image": image_link(user.get("images")),
        "location": clean(user.get("location")),
        "city": clean(user.get("city")),
        "country": clean(user.get("country")),
        "has_pro": _flag(g(user, "creatorPro", "isActive")),
        "is_available_freelance": _flag(availability.get("isAvailableFreelance")),
        "is_available_full_time": _flag(availability.get("isAvailableFullTime")),
    }


def _username_of(link):
    if not isinstance(link, str) or "behance.net/" not in link:
        return None
    return link.rstrip("/").rsplit("/", 1)[-1] or None


def _when(value):
    """A work or school date as the site keeps it: 2008 -> '2008',
    200806 -> '2008-06'; 0 (unknown) and -1 (today) -> None."""
    number = to_int(value)
    if not number or number < 1000:
        return None
    text = str(number)
    return text if len(text) == 4 else f"{text[:4]}-{text[4:6]}" if len(text) == 6 else None


def _work(items):
    out = []
    for item in as_list(items):
        if isinstance(item, dict) and (item.get("position") or item.get("organization")):
            out.append({
                "position": _word(item.get("position")),
                "organization": _word(item.get("organization")),
                "location": _word(item.get("location")),
                "start_date": _when(item.get("startDate")),
                "end_date": _when(item.get("endDate")),
                "is_current": True if to_int(item.get("endDate")) == -1 else False if item.get("endDate") else None,
            })
    return out


def _education(items):
    return [{"school": _word(item.get("schoolName")), "degree": _word(item.get("degree")),
             "end_date": _when(item.get("endDate"))}
            for item in as_list(items) if isinstance(item, dict) and (item.get("schoolName") or item.get("degree"))]


# ---- projects ------------------------------------------------------------------------

def _stat(stats, name):
    value = as_dict(stats).get(name)
    return to_int(value.get("all")) if isinstance(value, dict) else to_int(value)


def _stats(stats):
    """The counts an answer carries (a list's document asks for views and appreciations, a project's for all three)."""
    return {name: _stat(stats, name) for name in ("views", "appreciations", "comments") if name in as_dict(stats)}


def _features(items):
    """The curated galleries a project was featured in."""
    out = []
    for item in as_list(items):
        site = item.get("site") if isinstance(item, dict) and isinstance(item.get("site"), dict) else item
        if isinstance(site, dict) and site.get("name"):
            out.append({"name": clean(site.get("name")), "link": site_link(site.get("url")),
                        "featured_at": epoch_utc(item.get("featuredOn") or site.get("featuredOn"))})
    return out


def _fields(items):
    names = [clean(f.get("label") or f.get("name")) if isinstance(f, dict) else clean(f) for f in as_list(items)]
    return [name for name in names if name]


def _tools(items):
    names = [clean(t.get("title")) for t in as_list(items) if isinstance(t, dict)]
    return [name for name in names if name]


def _files(items):
    """A project's downloadable files (its "assets")."""
    out = []
    for item in as_list(items):
        if not isinstance(item, dict):
            continue
        price = to_int(item.get("unitAmount"))
        out.append({
            "id": to_int(item.get("sourceFileId")) or to_int(item.get("assetId")),
            "title": clean(item.get("title")),
            "description": multiline(item.get("description")) if _word(item.get("description")) else None,
            "category": _lower(item.get("category")),
            "extension": _lower(item.get("extension")),
            "mime_type": clean(item.get("mimeType")),
            "size_bytes": to_int(item.get("size")),
            "license": _lower(item.get("licenseType")),
            "is_free": (item.get("tier") == "FREE") if item.get("tier") else None,
            "price": price or None,
            "currency": clean(item.get("currency")) if price else None,
            "cover": g(item, "cover", "coverUrl") or None,
        })
    return out


def _license(project):
    """A project's licence by its code: "no-use" (all rights reserved), "cc by-nc-nd", ..."""
    return _lower(g(project, "license", "license"))


def parse_project_card(project):
    """A project as a list shows it (a search row, a gallery row, a profile's
    project, an appreciated project, a moodboard item) -> its card. The keys
    come in one order; the ones a list's document does not ask for are left
    out (_CARD_SOURCES)."""
    project = as_dict(project)
    if not project.get("id"):
        return None
    owners = [o for o in (parse_person(u) for u in as_list(project.get("owners"))) if o]
    card = {
        "id": project.get("id"),
        "name": clean(project.get("name")),
        "link": _project_link(project),
        "cover": image_link(project.get("covers")),
        "published_at": epoch_utc(project.get("publishedOn")),
        "modified_at": epoch_utc(project.get("modifiedOn")),
        "is_featured": _flag(project.get("isFeatured")) if "isFeatured" in project else bool(project.get("features")),
        "is_mature": _flag(project.get("hasMatureContent")),
        "is_private": _flag(project.get("isPrivate")),
        "is_premium": bool(project.get("premium")) if project.get("premium") is not None else None,
        "license": _license(project),
        "dominant_color": _color(project.get("colors")),
        "stats": _stats(project.get("stats")),
        "creative_fields": _fields(project.get("fields")),
        "tools": _tools(project.get("tools")),
        "featured_in": _features(project.get("features")),
        "files": _files(project.get("sourceFiles")),
        "owners": owners,
    }
    return {key: value for key, value in card.items()
            if key not in _CARD_SOURCES or any(source in project for source in _CARD_SOURCES[key])}


# What a card's optional keys are read from. Each list's document asks for
# its own set (the appreciated list: a cover, the counts, the owners), so a
# card carries the keys its list has, and never a column that is null in
# every row.
_CARD_SOURCES = {"published_at": ("publishedOn",), "modified_at": ("modifiedOn",),
                 "is_featured": ("isFeatured", "features"), "is_mature": ("hasMatureContent",),
                 "is_private": ("isPrivate",), "is_premium": ("premium",), "license": ("license",),
                 "dominant_color": ("colors",),
                 "creative_fields": ("fields",), "tools": ("tools",), "featured_in": ("features",),
                 "files": ("sourceFiles",)}


def _exif(data):
    data = as_dict(data)
    out = {"camera": clean(data.get("makeAndModel")), "lens": clean(data.get("lens")),
           "focal_length": clean(data.get("focalLength")), "aperture": clean(data.get("aperture")),
           "shutter_speed": clean(data.get("shutterSpeed")), "iso": clean(data.get("iso")),
           "flash": clean(data.get("flash")), "exposure_mode": clean(data.get("exposureMode")),
           "software": clean(data.get("software")), "location": clean(data.get("location"))}
    return out if any(value is not None for value in out.values()) else None


def _embed_link(markup):
    match = _IFRAME_SRC.search(markup or "")
    return site_link(_html.unescape(match.group(1))) if match else None


def _kind(typename):
    name = re.sub(r"Module$", "", typename or "")
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower() or None


def parse_module(module):
    """One block of a project's body. Every kind shares the keys; the ones a
    kind does not have are None (a text block has no picture)."""
    module = as_dict(module)
    kind = _kind(module.get("__typename"))
    if not kind:
        return None
    components = [{"id": c.get("id"), "image": image_link(c.get("imageSizes")),
                   "width": to_int(c.get("width")), "height": to_int(c.get("height"))}
                  for c in as_list(module.get("components")) if isinstance(c, dict)]
    is_text = kind == "text"
    is_image = kind == "image"
    width, height = _dimensions(module) if is_image else (None, None)
    return {
        "id": module.get("id"),
        "type": kind,
        "text": html_to_text(module.get("text")) if is_text else None,
        "image": image_link(module.get("imageSizes")) or module.get("src") if is_image else None,
        "width": width or to_int(module.get("originalWidth") or module.get("width")),
        "height": height or to_int(module.get("originalHeight") or module.get("height")),
        "caption": html_to_text(module.get("caption")) or clean(module.get("captionPlain")),
        "alt_text": clean(module.get("altText")),
        "embed_link": _embed_link(module.get("originalEmbed") or module.get("embed") or module.get("fluidEmbed")),
        "images": components,
        "exif": _exif(module.get("exifData")) if is_image else None,
    }


def _dimensions(record):
    """The pixel size of the picture image_link() answers: the largest
    rendition's width, and its height. When the rendition does not say its
    height it is worked out from a named rendition that says both
    (size_1400: {width, height}), else from the shape the site draws the
    picture in. That shape comes second: it is never wider than 2:1, so a
    wider picture is drawn cut (a 1400 x 146 strip as 126 x 63)."""
    largest = _largest(record.get("imageSizes"))
    width, height = to_int(largest.get("width")), to_int(largest.get("height"))
    shown_width, shown_height = to_int(record.get("width")), to_int(record.get("height"))
    if width and not height:
        known_width, known_height = _measured(record.get("imageSizes")) or (shown_width, shown_height)
        if known_width and known_height:
            height = round(width * known_height / known_width)
    return width or shown_width, height or shown_height


def _measured(sizes):
    """(width, height) of the largest named rendition that says both, or None."""
    best = None
    for value in as_dict(sizes).values():
        if isinstance(value, dict):
            width, height = to_int(value.get("width")), to_int(value.get("height"))
            if width and height and (best is None or width > best[0]):
                best = (width, height)
    return best


def _largest(sizes):
    available = [r for r in as_list(as_dict(sizes).get("allAvailable")) if isinstance(r, dict) and r.get("url")]
    plain = [r for r in available if str(r.get("type") or "").upper() != "WEBP"] or available
    return max(plain, key=lambda r: r.get("width") or 0) if plain else {}


def parse_project(data):
    """The ProjectDetails answer -> a project in full. None for an unknown id."""
    project = as_dict(as_dict(data).get("project"))
    if not project.get("id"):
        return None
    card = parse_project_card(project)
    modules = [m for m in (parse_module(m) for m in as_list(project.get("allModules"))) if m]
    creator = as_dict(project.get("creator"))
    return {
        "id": card["id"],
        "name": card["name"],
        "link": card["link"],
        "short_link": project.get("shortUrl") or None,
        "description": multiline(project.get("description")),
        "cover": card.get("cover"),
        "published_at": card.get("published_at"),
        "modified_at": card.get("modified_at"),
        "is_featured": card.get("is_featured"),
        "is_mature": card.get("is_mature"),
        "is_private": card.get("is_private"),
        "is_premium": card.get("is_premium"),
        "is_commenting_allowed": _flag(project.get("isCommentingAllowed")),
        "license": card.get("license"),
        "dominant_color": card.get("dominant_color"),
        "stats": card.get("stats"),
        "creative_fields": [{"id": to_int(f.get("id")), "name": clean(f.get("label"))}
                            for f in as_list(project.get("fields")) if isinstance(f, dict)],
        "tags": [t for t in (clean(t.get("title")) for t in as_list(project.get("tags")) if isinstance(t, dict)) if t],
        "tools": [{"id": to_int(t.get("id")), "name": clean(t.get("title")),
                   "link": site_link(t.get("url"))}
                  for t in as_list(project.get("tools")) if isinstance(t, dict)],
        "featured_in": card.get("featured_in"),
        "files": card.get("files"),
        "creator_id": creator.get("id"),
        "owners": [_owner_in_full(o) for o in as_list(project.get("owners")) if isinstance(o, dict)],
        "modules": modules,
    }


def _owner_in_full(user):
    person = _person(user)
    hiring = clean(g(user, "availabilityInfo", "hiringTimeline", "label")) or _lower(
        g(user, "availabilityInfo", "hiringTimeline", "key"))
    return {**person, "first_name": clean(user.get("firstName")), "state": clean(user.get("state")),
            "hiring_timeline": hiring, "is_responsive_to_hiring": _flag(user.get("isResponsiveToHiring"))}


def parse_comments(data):
    """One ProjectComments answer -> (comments, the cursor of the next call
    or None, whether the project exists)."""
    project = as_dict(data).get("project")
    if not isinstance(project, dict):
        return [], None, False
    connection = as_dict(project.get("comments"))
    comments = []
    for node in as_list(connection.get("nodes")):
        if isinstance(node, dict) and node.get("id"):
            comments.append({
                "id": node.get("id"),
                "text": html_to_text(node.get("comment")),
                "posted_at": epoch_utc(node.get("postedOn")),
                "user": parse_person(node.get("user")),
            })
    info = as_dict(connection.get("pageInfo"))
    following = info.get("endCursor") if info.get("hasNextPage") and comments else None
    return comments, following, True


# ---- lists: rows, totals, cursors ------------------------------------------------------

def connection(data, *path):
    """The {nodes, pageInfo, metaContent} object under `path`, or {}."""
    return as_dict(g(as_dict(data), *path, default=None))


def search_rows(conn, injected_at=()):
    """The rows of a search or gallery page. `injected_at` are the places
    (from 0) where the site puts a paid row into the page, outside the
    list's order: a boosted row standing at one of them is left out."""
    return [row for place, row in enumerate(as_list(as_dict(conn).get("nodes")))
            if isinstance(row, dict) and not (place in injected_at and row.get("isBoosted"))]


def total_count(conn):
    """The total a search publishes (it stops counting at 10,000)."""
    return to_int(g(as_dict(conn), "metaContent", "totalEntityCount"))


def end_cursor(conn):
    """The cursor that opens the next page, or None when the list says it ends."""
    info = as_dict(as_dict(conn).get("pageInfo"))
    return (info.get("endCursor") or None) if info.get("hasNextPage") else None


def pagination(page, per_page, total=None, has_next=None, cap=None):
    """The block route_glue.paginate lifts. With a total the site means
    (under its 10,000 ceiling) the pages are counted; without one the block
    says only whether a next page exists."""
    if total is not None and (cap is None or total < cap):
        return {"page": page, "items_per_page": per_page, "total_pages": math.ceil(total / per_page),
                "total_count": total}
    return {"page": page, "items_per_page": per_page, "total_pages": None, "total_count": None,
            "has_next": bool(has_next)}


def parse_projects(rows, boosted=False):
    """Project cards of a list. `boosted` adds is_boosted (the project
    search and the galleries say which projects run a paid boost)."""
    cards = []
    for row in rows:
        card = parse_project_card(row)
        if not card:
            continue
        if boosted:
            card = _with_after(card, ("is_featured", "modified_at", "published_at", "cover"), "is_boosted",
                               bool(row.get("isBoosted")))
        cards.append(card)
    return cards


def _with_after(record, anchors, key, value):
    """`record` with `key` placed right after the first of `anchors` it has."""
    anchor = next((name for name in anchors if name in record), None)
    out = {}
    for name, held in record.items():
        out[name] = held
        if name == anchor:
            out[key] = value
    out.setdefault(key, value)
    return out


# ---- users ---------------------------------------------------------------------------

def parse_user_row(user):
    """A row of the user search."""
    user = as_dict(user)
    person = _person(user)
    if not person:
        return None
    projects = [{"name": clean(p.get("name")), "link": site_link(p.get("url")), "cover": image_link(p.get("covers"))}
                for p in as_list(g(user, "projects", "nodes")) if isinstance(p, dict)]
    return {
        **{key: person[key] for key in ("id", "username", "name", "link", "image")},
        "company": clean(user.get("company")),
        "location": person["location"],
        "country": person["country"],
        "has_pro": person["has_pro"],
        "is_featured_freelancer": _flag(user.get("isFeaturedFreelancer")),
        "is_available_freelance": person["is_available_freelance"],
        "is_available_full_time": person["is_available_full_time"],
        "has_services": _flag(user.get("isAvailableForFreelanceServices")),
        "stats": {"followers": _stat(user.get("stats"), "followers"),
                  "appreciations": _stat(user.get("stats"), "appreciations"),
                  "views": _stat(user.get("stats"), "views")},
        "freelance": _freelance(user.get("freelanceProjectUserInfo")),
        "social_links": parse_social_links(user.get("socialReferences")),
        "projects": projects,
    }


def parse_user(data):
    """The UserProfile answer -> a profile in full. None for an unknown username."""
    user = as_dict(as_dict(data).get("user"))
    if not user.get("id"):
        return None
    person = _person(user)
    sections = [{"title": clean(s.get("title")), "text": multiline(s.get("value"))}
                for s in as_list(user.get("customSections")) if isinstance(s, dict) and (s.get("title") or s.get("value"))]
    written = " ".join(filter(None, [user.get("company"), user.get("occupation"),
                                     *[s["text"] for s in sections if s["text"]]]))
    stats = as_dict(user.get("stats"))
    return {
        "id": person["id"],
        "username": person["username"],
        "name": person["name"],
        "first_name": clean(user.get("firstName")),
        "link": person["link"],
        "image": person["image"],
        "banner_image": None if user.get("isDefaultBanner") else user.get("bannerImageUrl") or None,
        "occupation": clean(user.get("occupation")),
        "company": clean(user.get("company")),
        "location": person["location"],
        "city": person["city"],
        "state": clean(user.get("state")),
        "country": person["country"],
        "website": user.get("website") or None,
        "emails": emails_in(written),
        "web_links": [{"title": clean(w.get("title")), "link": w.get("url") or None}
                      for w in as_list(user.get("webLinks")) if isinstance(w, dict) and w.get("url")],
        "social_links": parse_social_links(user.get("socialReferences")),
        "about": sections,
        "created_at": epoch_utc(user.get("createdOn")),
        "stats": {"views": to_int(stats.get("views")), "appreciations": to_int(stats.get("appreciations")),
                  "followers": to_int(stats.get("followers")), "following": to_int(stats.get("following"))},
        "creative_fields": _fields(user.get("creativeFields")),
        "has_pro": person["has_pro"],
        "is_featured_freelancer": _flag(user.get("isFeaturedFreelancer")),
        "can_be_recruited": _flag(user.get("canBeRecruited")),
        "has_portfolio": _flag(user.get("hasPortfolio")),
        "availability": _availability(user.get("availabilityInfo")),
        "freelance": _freelance(user.get("freelanceProjectUserInfo")),
        "milestones": [clean(m.get("title")) for m in as_list(g(user, "milestonesReached", "freelanceJobs"))
                       if isinstance(m, dict) and m.get("title")],
        "featured_in": [{"name": clean(g(f, "site", "name")), "link": site_link(g(f, "site", "url")),
                         "projects": to_int(f.get("numOfProjects"))}
                        for f in as_list(user.get("features")) if isinstance(f, dict) and g(f, "site", "name")],
        "tabs": [_lower(t.get("title")) for t in as_list(user.get("profileTabs"))
                 if isinstance(t, dict) and t.get("hasContent") and t.get("title")],
        "teams": [{"id": t.get("id"), "name": clean(t.get("name")), "link": site_link(t.get("url")),
                   "location": clean(t.get("location")), "image": image_link(t.get("images"))}
                  for t in as_list(user.get("teams")) if isinstance(t, dict)],
        "work_experience": _work(user.get("workExperiences")),
        "education": _education(user.get("educations")),
    }


def parse_bulk_user(user):
    """One record of users/bulk (the compact document of queries.bulk)."""
    user = as_dict(user)
    person = _person(user)
    if not person:
        return None
    sections = [{"title": clean(s.get("title")), "text": multiline(s.get("value"))}
                for s in as_list(user.get("customSections")) if isinstance(s, dict) and (s.get("title") or s.get("value"))]
    written = " ".join(filter(None, [user.get("company"), user.get("occupation"),
                                     *[s["text"] for s in sections if s["text"]]]))
    stats = as_dict(user.get("stats"))
    return {
        **{key: person[key] for key in ("id", "username", "name", "link", "image")},
        "banner_image": None if user.get("isDefaultBanner") else user.get("bannerImageUrl") or None,
        "occupation": clean(user.get("occupation")),
        "company": clean(user.get("company")),
        "location": person["location"],
        "city": person["city"],
        "country": person["country"],
        "website": user.get("website") or None,
        "emails": emails_in(written),
        "web_links": [{"title": clean(w.get("title")), "link": w.get("url") or None}
                      for w in as_list(user.get("webLinks")) if isinstance(w, dict) and w.get("url")],
        "social_links": parse_social_links(user.get("socialReferences")),
        "about": sections,
        "created_at": epoch_utc(user.get("createdOn")),
        "stats": {"views": to_int(stats.get("views")), "appreciations": to_int(stats.get("appreciations")),
                  "followers": to_int(stats.get("followers")), "following": to_int(stats.get("following"))},
        "creative_fields": _fields(user.get("creativeFields")),
        "has_pro": person["has_pro"],
        "is_featured_freelancer": _flag(user.get("isFeaturedFreelancer")),
        "is_available_freelance": person["is_available_freelance"],
        "is_available_full_time": person["is_available_full_time"],
        "freelance": _freelance(user.get("freelanceProjectUserInfo")),
    }


def parse_bulk_project(project):
    """One record of projects/bulk: the card, with the description, the tags
    and the tools by id."""
    project = as_dict(project)
    card = parse_project_card(project)
    if not card:
        return None
    card["description"] = multiline(project.get("description"))
    card["tags"] = [t for t in (clean(t.get("title")) for t in as_list(project.get("tags")) if isinstance(t, dict)) if t]
    return card


def parse_follower(node):
    """A row of a followers / following list."""
    user = as_dict(node.get("user") if isinstance(node, dict) and "user" in node else node)
    person = _person(user)
    if not person:
        return None
    row = {
        **{key: person[key] for key in ("id", "username", "name", "link", "image")},
        "banner_image": user.get("bannerImageUrl") or None,
        "location": person["location"],
        "city": person["city"],
        "has_pro": person["has_pro"],
        "creative_fields": _fields(user.get("creativeFields")),
        "stats": {"appreciations": _stat(user.get("stats"), "appreciations"), "views": _stat(user.get("stats"), "views")},
    }
    if "profileProjects" in user:            # asked for only under config.BEHANCE_FOLLOWER_PROJECTS
        row["projects"] = [{"link": site_link(p.get("url")), "cover": image_link(p.get("covers"))}
                           for p in as_list(g(user, "profileProjects", "nodes")) if isinstance(p, dict)]
    return row


def parse_moodboard_row(board):
    board = as_dict(board)
    if not board.get("id"):
        return None
    return {
        "id": board.get("id"),
        "name": clean(board.get("label")),
        "link": site_link(board.get("url")),
        "privacy": _lower(board.get("privacy")),
        "modified_at": epoch_utc(board.get("modifiedOn")),
        "covers": [link for link in (image_link(item.get("images")) for item in as_list(g(board, "items", "nodes"))
                                     if isinstance(item, dict)) if link],
        "owners": [o for o in (parse_person(u) for u in as_list(board.get("owners"))) if o],
    }


def parse_moodboard(data):
    """The moodboard answer -> (the moodboard, its item rows of this page).
    (None, []) for an unknown id."""
    board = as_dict(as_dict(data).get("moodboard"))
    if not board.get("id"):
        return None, []
    items = []
    for item in as_list(g(board, "items", "nodes")):
        if not isinstance(item, dict):
            continue
        items.append({
            "id": item.get("id"),
            "type": _lower(item.get("entityType")),
            "image": image_link(item.get("images")),
            "project": parse_project_card(item.get("entity")),
        })
    record = {
        "id": board.get("id"),
        "name": clean(board.get("label")),
        "link": site_link(board.get("url")),
        "privacy": _lower(board.get("privacy")),
        "followers": to_int(board.get("followerCount")),
        "project_count": to_int(board.get("projectCount")),
        "owners": [o for o in (parse_person(u) for u in as_list(board.get("owners"))) if o],
    }
    return record, items


# ---- services and reviews --------------------------------------------------------------

def parse_service(service, category_names=None):
    """A freelance service (a search row, a seller's service, the service
    page). `category_names` maps the site's category ids to their names."""
    service = as_dict(service)
    if not service.get("id"):
        return None
    names = category_names or {}
    examples = []
    for example in as_list(service.get("examples")):
        if isinstance(example, dict):
            examples.append({
                "image": image_link(example.get("imageSizes")) or example.get("src") or image_link(example.get("covers")),
                # an example is a picture of a project (projectId) or a project itself (its own id)
                "project_id": to_int(example.get("projectId")) or (
                    to_int(example.get("id")) if example.get("__typename") == "Project" else None),
                "project_name": clean(example.get("name") or g(example, "project", "name")),
                "project_link": site_link(example.get("url")),
            })
    price = _cents(service.get("unitAmount"))
    return {
        "id": service.get("id"),
        "title": clean(service.get("title")),
        "link": site_link(service.get("url")),
        "description": multiline(service.get("description")),
        "price": price,
        "currency": (clean(service.get("currency")) or SERVICE_CURRENCY) if price is not None else None,
        "delivery_time": _lower(service.get("deliveryTime")),
        "revisions": to_int(service.get("revisions")),
        "concepts": to_int(service.get("concepts")),
        "categories": [{"id": to_int(c.get("id")), "name": names.get(to_int(c.get("id")))}
                       for c in as_list(service.get("categories")) if isinstance(c, dict) and c.get("id")],
        "examples": examples,
        "seller": _seller(service.get("user")),
    }


def _seller(user):
    person = _person(user)
    if not person:
        return None
    return {**{key: person[key] for key in ("id", "username", "name", "link", "image", "location", "country", "has_pro")},
            "is_responsive_to_hiring": _flag(user.get("isResponsiveToHiring")),
            "freelance": _freelance(user.get("freelanceProjectUserInfo"))}


def parse_user_services(data, category_names=None):
    """The seller's services answer -> (seller brief, services). (None, [])
    for an unknown username."""
    user = as_dict(as_dict(data).get("user"))
    if not user.get("id"):
        return None, []
    person = _person(user)
    services = [s for s in (parse_service(node, category_names) for node in as_list(g(user, "freelanceServices", "nodes"))) if s]
    for service in services:
        del service["seller"]
    return {key: person[key] for key in ("id", "username", "name", "link", "image", "has_pro")}, services


def _party(user):
    """A reviewer or hirer: the brief plus what LinkedIn verified about them."""
    person = _person(user)
    if not person:
        return None
    return {**{key: person[key] for key in ("id", "username", "name", "link", "image", "has_pro")},
            "social_links": parse_social_links(as_dict(user).get("socialReferences"))}


def parse_user_reviews(data):
    """The reviews answer -> the freelancer with every review and the jobs
    they completed. None for an unknown username."""
    user = as_dict(as_dict(data).get("user"))
    if not user.get("id"):
        return None
    info = as_dict(user.get("freelanceProjectUserInfo"))
    person = _person(user)
    reviews = []
    for review in as_list(info.get("reviews")):
        if isinstance(review, dict):
            reviews.append({
                "id": review.get("id"),
                "text": multiline(review.get("review")),
                "reply": multiline(review.get("reply")),
                "job_id": g(review, "freelanceProject", "id"),
                "job_status": _lower(g(review, "freelanceProject", "status")),
                "job_completed_at": epoch_utc(g(review, "freelanceProject", "modifiedOn")),
                "reviewer": _party(review.get("reviewer")),
            })
    jobs = [{"id": job.get("id"), "status": _lower(job.get("status")), "completed_at": epoch_utc(job.get("modifiedOn")),
             "hirer": _party(job.get("hirer"))}
            for job in as_list(info.get("completedProjects")) if isinstance(job, dict)]
    return {
        "user": {**{key: person[key] for key in ("id", "username", "name", "link", "image", "has_pro")},
                 "is_featured_freelancer": _flag(user.get("isFeaturedFreelancer"))},
        "freelance": _freelance(info),
        "reviews": reviews,
        "completed_jobs": jobs,
    }


# ---- images and assets -----------------------------------------------------------------

def parse_image_row(image):
    image = as_dict(image)
    if not image.get("id"):
        return None
    project = as_dict(image.get("project"))
    width, height = _dimensions(image)
    return {
        "id": image.get("id"),
        "image": image_link(image.get("imageSizes")),
        "width": width,
        "height": height,
        "dominant_color": _color(image.get("colors")),
        "tags": [t for t in (clean(t) for t in as_list(image.get("tags")) if isinstance(t, str)) if t],
        "project": {
            "id": project.get("id"),
            "name": clean(project.get("name")),
            "link": _project_link(project),
            "creative_fields": _fields(project.get("fields")),
            "tools": _tools(project.get("tools")),
            "license": _license(project),
            "stats": _stats(project.get("stats")),
            "owners": [o for o in (parse_person(u) for u in as_list(project.get("owners"))) if o],
        } if project.get("id") else None,
    }


def parse_asset_row(asset):
    asset = as_dict(asset)
    if not asset.get("id"):
        return None
    project = parse_project_card(asset.get("project"))
    files = project.pop("files", []) if project else []
    own = [f for f in files if str(f.get("id")) == str(asset.get("id"))]
    return {
        "id": to_int(asset.get("id")),
        "title": clean(asset.get("title")),
        "category": _lower(asset.get("category")),
        "is_free": (asset.get("priceTier") == "FREE") if asset.get("priceTier") else None,
        "price": own[0]["price"] if own else None,
        "currency": own[0]["currency"] if own else None,
        "featured_at": _site_time(asset.get("featuredOn")),
        "files": files,
        "project": project,
    }


def _site_time(value):
    """'2024-05-23 18:53:28' (the site's clock is UTC) -> '2024-05-23T18:53:28Z'."""
    if isinstance(value, str) and re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", value):
        return value.replace(" ", "T") + "Z"
    return epoch_utc(value) if isinstance(value, (int, float)) else None


# ---- galleries -------------------------------------------------------------------------

def _gallery_link(slug, parent=None):
    if not slug:
        return None
    return f"{SITE}/galleries/{parent}/{slug}" if parent else f"{SITE}/galleries/{slug}"


def parse_galleries(data):
    out = []
    for gallery in as_list(as_dict(data).get("galleries")):
        if not isinstance(gallery, dict) or not gallery.get("uniqueSlug"):
            continue
        slug = gallery["uniqueSlug"]
        out.append({
            "slug": slug,
            "name": clean(gallery.get("label")),
            "link": _gallery_link(slug),
            "description": clean(gallery.get("description")),
            "image": image_link(gallery.get("backgroundImage")),
            "sub_galleries": [{"slug": s.get("uniqueSlug"), "name": clean(s.get("label")),
                               "link": _gallery_link(s.get("uniqueSlug"), slug),
                               "description": clean(s.get("description"))}
                              for s in as_list(gallery.get("subcategories")) if isinstance(s, dict) and s.get("uniqueSlug")],
        })
    return out


def parse_gallery_page(data, sub=False):
    """A gallery page (or a sub-gallery page) -> its connection of projects.
    None for an unknown slug: the answer's root is null. The answer carries
    the projects only; the gallery's name is in the galleries list."""
    root = as_dict(data).get("gallerySubcategory" if sub else "gallery")
    if not isinstance(root, dict):
        return None
    return as_dict(root.get("projects"))


def gallery_brief(galleries, slug, sub_slug=None):
    """(the gallery, the sub-gallery) as the galleries list names them:
    {slug, name, link, description} each; a slug the list does not have
    keeps its slug and link."""
    found = next((g for g in galleries if g["slug"] == slug), None)
    brief = ({key: found[key] for key in ("slug", "name", "link", "description")} if found
             else {"slug": slug, "name": None, "link": _gallery_link(slug), "description": None})
    if not sub_slug:
        return brief, None
    child = next((s for s in (found or {}).get("sub_galleries", []) if s["slug"] == sub_slug), None)
    return brief, (dict(child) if child else {"slug": sub_slug, "name": None, "link": _gallery_link(sub_slug, slug),
                                              "description": None})


# ---- jobs ------------------------------------------------------------------------------

def _contact(user):
    """Who posted a job; the site blanks them for a signed-out visitor of a freelance job."""
    user = as_dict(user)
    if not user.get("id"):
        return None
    person = _person(user)
    return {**{key: person[key] for key in ("id", "username", "name", "link", "image", "has_pro")},
            "is_verified_recruiter": _flag(user.get("isVerifiedRecruiterOrganization")),
            "social_links": parse_social_links(user.get("socialReferences"))}


def _units(value):
    """An amount the site sends in whole units (a salary: 6000 -> 6000); None for nothing and for 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value:
        return None
    return int(value) if value == int(value) else value


def _money_range(low, high, currency, timeframe=None, in_cents=True):
    """A budget (cents on the site) or, with in_cents=False, a salary (whole units:
    job 360149 sends salaryMin 6000 for SGD 6,000 a month, 2026-12-07)."""
    read = _cents if in_cents else _units
    low, high = read(low), read(high)
    if low is None and high is None:
        return None
    out = {"min": low, "max": high, "currency": clean(currency)}
    if timeframe is not None:
        out["timeframe"] = _lower(timeframe)
    return out


def _job_locations(job):
    names = [clean(l.get("displayName")) for l in as_list(job.get("locations")) if isinstance(l, dict)]
    return [name for name in names if name]


def parse_job_row(job):
    """A row of the job search: a full-time job or a freelance job."""
    job = as_dict(job)
    if not job.get("id"):
        return None
    freelance = job.get("jobType") == "FREELANCE"
    locations = _job_locations(job)
    return {
        "id": job.get("id"),
        "title": clean(job.get("title")),
        "link": site_link(job.get("url")),
        "job_type": _lower(job.get("jobType")),
        "company": clean(job.get("companyName")),
        "company_logo": image_link(g(job, "company", "imageSizes")) or image_link(job.get("freelanceCompanyLogo")),
        "location": locations[0] if locations else clean(job.get("location")),
        "locations": locations,
        "is_remote": _flag(job.get("isRemote")),
        "remote_status": _lower(job.get("remoteStatus")),
        "budget": _money_range(job.get("budgetMin"), job.get("budgetMax"), job.get("salaryCurrency")) if freelance else None,
        "hiring_contact": _contact(job.get("hiringContact")),
    }


def parse_job(data):
    """The job answer -> a job in full, the same keys for both kinds (the
    ones a kind does not have are None). None for an unknown id."""
    data = as_dict(data)
    job, brief = as_dict(data.get("job")), as_dict(data.get("freelanceBriefPublicInfo"))
    if job.get("id"):
        locations = [{"name": clean(l.get("displayName")), "city": clean(l.get("city")), "state": clean(l.get("state")),
                      "country": clean(l.get("country"))} for l in as_list(job.get("locations")) if isinstance(l, dict)]
        return {
            "id": job.get("id"),
            "title": clean(job.get("title")),
            "link": site_link(job.get("url")),
            "job_type": _lower(job.get("jobType")),
            "description": html_to_text(job.get("description")),
            "company": clean(g(job, "company", "name")),
            "company_type": _lower(job.get("companyType")),
            "company_logo": image_link(g(job, "company", "imageSizes")),
            "company_website": g(job, "company", "url") or None,
            "creative_fields": _fields(job.get("creativeFields")),
            "categories": _fields(job.get("categories")),
            "locations": locations,
            "remote_status": _lower(job.get("remoteStatus")),
            "salary": _money_range(job.get("salaryMin"), job.get("salaryMax"), job.get("salaryCurrency"),
                                   job.get("salaryTimeframe") or "", in_cents=False),
            "budget": None,
            "applicants": to_int(job.get("publicApplicantCount")),
            "apply_link": job.get("applicationUrl") or None,
            "apply_on": _lower(job.get("allowedApplyPlace")),
            "posted_at": epoch_utc(job.get("postedOn")),
            "expires_at": epoch_utc(job.get("expiresOn")),
            "is_closed": bool(job.get("archivedOn")),
            "is_ai_assisted": None,
            "additional_details": None,
            "candidate_info": None,
            "deliverables": None,
            "design_style": None,
            "hiring_contact": _contact(job.get("creator")),
        }
    if brief.get("id"):
        return {
            "id": brief.get("id"),
            "title": clean(brief.get("title")),
            "link": site_link(brief.get("url")),
            "job_type": "freelance",
            "description": _text(brief.get("description")),
            "company": clean(brief.get("company")),
            "company_type": None,
            "company_logo": image_link(brief.get("companyLogo")),
            "company_website": brief.get("companyUrl") or None,
            "creative_fields": [],
            "categories": _fields(brief.get("categories")),
            "locations": [],
            "remote_status": None,
            "salary": None,
            "budget": _money_range(brief.get("budgetMin"), brief.get("budgetMax"), brief.get("currency")),
            "applicants": to_int(brief.get("applicantCount")),
            "apply_link": None,
            "apply_on": None,
            "posted_at": None,
            "expires_at": epoch_utc(brief.get("expirationDate")),
            "is_closed": _flag(brief.get("isClosed")),
            "is_ai_assisted": _flag(brief.get("aiAssistedContent")),
            "additional_details": _text(brief.get("additionalDetails")),
            "candidate_info": _text(brief.get("candidateInfo")),
            "deliverables": _text(brief.get("deliverables")),
            "design_style": _text(brief.get("designStyle")),
            "hiring_contact": _contact(brief.get("hiringContact")),
        }
    return None


# ---- freelancers -----------------------------------------------------------------------

def parse_freelancer_row(user):
    user = as_dict(user)
    person = _person(user)
    if not person:
        return None
    projects = [{"id": p.get("id"), "name": clean(p.get("name")), "link": _project_link(p),
                 "cover": image_link(p.get("covers"))}
                for p in as_list(g(user, "projects", "nodes")) if isinstance(p, dict)]
    return {
        **{key: person[key] for key in ("id", "username", "name", "link", "image")},
        "occupation": clean(user.get("occupation")),
        "location": person["location"],
        "has_pro": person["has_pro"],
        "is_featured_freelancer": _flag(user.get("isFeaturedFreelancer")),
        "availability": _availability(user.get("availabilityInfo")),
        "top_tools": _tools(user.get("topTools")),
        "freelance": _freelance(user.get("freelanceProjectUserInfo")),
        "social_links": parse_social_links(user.get("socialReferences")),
        "work_experience": _work(user.get("workExperiences")),
        "education": _education(user.get("educations")),
        "projects": projects,
    }


# ---- teams (the older JSON paths) --------------------------------------------------------

def parse_team_row(team):
    """A row of the team search (GraphQL)."""
    team = as_dict(team)
    if not team.get("id"):
        return None
    stats = as_dict(team.get("stats"))
    return {
        "id": team.get("id"),
        "name": clean(team.get("displayName")),
        "slug": team.get("slug") or None,
        "link": site_link(team.get("url")),
        "image": image_link(team.get("images")),
        "location": clean(team.get("location")),
        "city": clean(team.get("city")),
        "state": clean(team.get("state")),
        "country": clean(team.get("country")),
        "website": _website(team.get("website")),
        "stats": {"members": to_int(stats.get("members")), "followers": to_int(stats.get("followers")),
                  "appreciations": to_int(stats.get("appreciations")), "views": to_int(stats.get("views"))},
    }


def _website(value):
    """'opediastudio.com' -> 'https://opediastudio.com'; a full link stays."""
    text = clean(value)
    if not text:
        return None
    return text if re.match(r"^https?://", text, re.I) else "https://" + text.lstrip("/")


def parse_team(team):
    """A team record of /v2/teams/<slug>."""
    team = as_dict(team)
    if not team.get("id"):
        return None
    stats = as_dict(team.get("stats"))
    return {
        "id": team.get("id"),
        "name": clean(team.get("display_name") or team.get("name")),
        "slug": team.get("slug") or None,
        "link": site_link(team.get("url")),
        "image": image_link(team.get("images")),
        "about": multiline(team.get("about")),
        "location": clean(team.get("location")),
        "city": clean(team.get("city")),
        "state": clean(team.get("state")),
        "country": clean(team.get("country")),
        "website": _website(team.get("website")),
        "emails": emails_in(team.get("about") or ""),
        "web_links": [{"title": clean(l.get("title")), "link": l.get("url") or None}
                      for l in as_list(team.get("links")) if isinstance(l, dict) and l.get("url")],
        "social_links": [{"service": clean(s.get("service_name")), "link": s.get("url") or None,
                          "handle": clean(s.get("value")), "is_verified": _flag(s.get("is_verified"))}
                         for s in as_list(team.get("social_links")) if isinstance(s, dict) and s.get("url")],
        "created_at": epoch_utc(team.get("created_on")),
        "is_verified": _flag(team.get("is_verified")),
        "is_invite_only": _flag(team.get("invite_only")),
        "stats": {"members": to_int(stats.get("members")), "projects": to_int(stats.get("projects")),
                  "followers": to_int(stats.get("followers")), "appreciations": to_int(stats.get("appreciations")),
                  "views": to_int(stats.get("views")), "jobs": to_int(stats.get("jobs"))},
        "featured_in": [{"name": clean(g(f, "site", "name")), "link": site_link(g(f, "site", "url")),
                         "projects": len(as_list(f.get("projects")))}
                        for f in as_list(team.get("features")) if isinstance(f, dict) and g(f, "site", "name")],
    }


def parse_rest_person(user):
    """A user of the older API (a team member, a team project's owner)."""
    user = as_dict(user)
    if not user.get("id"):
        return None
    stats = as_dict(user.get("stats"))
    return {
        "id": user.get("id"),
        "username": user.get("username") or None,
        "name": clean(user.get("display_name")),
        "link": site_link(user.get("url")),
        "image": image_link(user.get("images")),
        "banner_image": user.get("banner_image_url") or None,
        "occupation": clean(user.get("occupation")),
        "company": clean(user.get("company")),
        "location": clean(user.get("location")),
        "city": clean(user.get("city")),
        "state": clean(user.get("state")),
        "country": clean(user.get("country")),
        "website": _website(user.get("website")),
        "creative_fields": _fields(user.get("fields")),
        "created_at": epoch_utc(user.get("created_on")),
        "stats": {"followers": to_int(stats.get("followers")), "following": to_int(stats.get("following")),
                  "appreciations": to_int(stats.get("appreciations")), "views": to_int(stats.get("views")),
                  "comments": to_int(stats.get("comments"))},
    }


def parse_team_members(payload):
    """-> (members, the cursor of the next page or None)."""
    payload = as_dict(payload)
    members = [m for m in (parse_rest_person(u) for u in as_list(payload.get("members"))) if m]
    return members, payload.get("offset") or None


def parse_rest_project(project):
    """A project of the older API -> a project card, with the keys that API has."""
    project = as_dict(project)
    if not project.get("id"):
        return None
    owners = []
    for user in as_list(project.get("owners")):
        person = parse_rest_person(user)
        if person:
            owners.append({"id": person["id"], "username": person["username"], "name": person["name"],
                           "link": person["link"], "image": person["image"], "location": person["location"],
                           "city": person["city"], "country": person["country"],
                           # the older API does not say who has Behance Pro: its has_premium_access is
                           # false for members whose creatorPro is active on GraphQL
                           "has_pro": None,
                           "is_available_freelance": None, "is_available_full_time": None})
    return {
        "id": project.get("id"),
        "name": clean(project.get("name")),
        "link": site_link(project.get("url")),
        "cover": image_link(project.get("covers")),
        "published_at": epoch_utc(project.get("published_on")),
        "modified_at": epoch_utc(project.get("modified_on")),
        "is_featured": bool(project.get("featured_on")),
        "is_mature": _flag(project.get("mature_content")),
        "is_private": _flag(project.get("private")),
        "is_premium": bool(project.get("premium")) if project.get("premium") is not None else None,
        "dominant_color": _color(project.get("colors")),
        "stats": _stats(project.get("stats")),
        "creative_fields": _fields(project.get("fields")),
        "owners": owners,
    }


def parse_team_projects(payload):
    """-> (project cards, the cursor of the next page or None)."""
    payload = as_dict(payload)
    # a row flagged `boosted` is one of the team's own projects, at its own place in the list: it stays
    projects = [p for p in (parse_rest_project(row) for row in as_list(payload.get("section_content"))) if p]
    return projects, (payload.get("offset") or None) if projects else None


# ---- reference lists ---------------------------------------------------------------------

def parse_suggestions(data):
    data = as_dict(data)
    suggestions = [clean(s.get("text")) for s in as_list(data.get("searchTermSuggestions")) if isinstance(s, dict)]
    shortcuts = [{"title": clean(s.get("title")), "description": clean(s.get("description")),
                  "link": site_link(g(s, "entity", "urlPath"))}
                 for s in as_list(data.get("searchShortcuts")) if isinstance(s, dict) and s.get("title")]
    return [s for s in suggestions if s], shortcuts


def parse_creative_fields(data):
    """-> every creative field as {id, name, value}, by name; `value` is
    what the `field` param of a search takes."""
    fields = as_dict(g(as_dict(data), "searchFilters", "creativeFields", default=None))
    popular = {str(f.get("id")) for f in as_list(fields.get("popular")) if isinstance(f, dict)}
    out = []
    for group in as_list(fields.get("alphabetized")):
        for entry in as_list(as_dict(group).get("entries")):
            if isinstance(entry, dict) and entry.get("id"):
                out.append({"id": to_int(entry.get("id")), "name": clean(entry.get("label")),
                            "value": clean(entry.get("value")), "is_popular": str(entry.get("id")) in popular})
    return out


def parse_service_categories(data):
    out = []
    for category in as_list(g(as_dict(data), "freelanceServiceOptions", "categories", default=None)):
        if isinstance(category, dict) and category.get("id"):
            out.append({"id": to_int(category.get("id")), "name": clean(category.get("name")),
                        "subcategories": [{"id": to_int(c.get("id")), "name": clean(c.get("name"))}
                                          for c in as_list(category.get("children")) if isinstance(c, dict) and c.get("id")]})
    return out


def parse_tools(tags):
    """The tools lookup -> [{id, name}]."""
    return [{"id": to_int(t.get("id")), "name": clean(t.get("title"))}
            for t in as_list(tags) if isinstance(t, dict) and t.get("id") and t.get("title")]
