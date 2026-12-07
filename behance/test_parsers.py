"""Offline tests for behance/parsers.py against the raw captures in
fixtures/ (taken 2026-12-05 and 2026-12-06 through fetch.py, untrimmed;
the larger ones are gzipped).

    python -m pytest behance/test_parsers.py -q
"""
import gzip
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from behance import parsers, refs  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def load(name):
    """A fixture by name (without .json / .json.gz). A GraphQL capture is
    {"data": ...}: its `data` is what fetch.gql() hands the parsers."""
    path = os.path.join(FIXTURES, f"{name}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    else:
        with gzip.open(path + ".gz", "rt", encoding="utf-8") as f:
            raw = json.load(f)
    return raw["data"] if isinstance(raw, dict) and set(raw) == {"data"} else raw


def keys_are_clean(value):
    """No camelCase key, no `url` key and no GraphQL marker anywhere in an answer."""
    if isinstance(value, dict):
        for key, item in value.items():
            assert key == key.lower() and "url" not in key and not key.startswith("__"), key
            keys_are_clean(item)
    elif isinstance(value, list):
        for item in value:
            keys_are_clean(item)


# ---- small values --------------------------------------------------------------------

def test_image_link_takes_the_largest_rendition():
    assert parsers.image_link({"size_115": {"url": "https://x/115.jpg"}, "size_808": {"url": "https://x/808.jpg"},
                               "size_202_webp": {"url": "https://x/202.webp"}}) == "https://x/808.jpg"
    assert parsers.image_link({"50": "https://x/50.jpg", "276": "https://x/276.jpg"}) == "https://x/276.jpg"
    assert parsers.image_link({"allAvailable": [{"url": "https://x/a.webp", "width": 4000, "type": "WEBP"},
                                                {"url": "https://x/b.jpg", "width": 1400, "type": "JPG"}]}) == "https://x/b.jpg"
    # the original upload comes without a width and is the largest
    assert parsers.image_link({"allAvailable": [{"url": "https://x/projects/808/a.jpg", "width": 808, "type": "JPG"},
                                                {"url": "https://x/projects/original/a.jpg", "width": None,
                                                 "type": "JPG"}]}) == "https://x/projects/original/a.jpg"
    assert parsers.image_link("https://x/plain.jpg") == "https://x/plain.jpg"
    assert parsers.image_link(None) is None and parsers.image_link({}) is None


def test_pagination_block():
    assert parsers.pagination(2, 48, total=100, cap=10000) == {"page": 2, "items_per_page": 48, "total_pages": 3,
                                                              "total_count": 100}
    # at the site's ceiling the total is not a count: the block says only whether a next page exists
    assert parsers.pagination(1, 48, total=10000, has_next=True, cap=10000) == {
        "page": 1, "items_per_page": 48, "total_pages": None, "total_count": None, "has_next": True}
    assert parsers.pagination(3, 500, has_next=False)["has_next"] is False
    assert parsers.pagination(1, 40, total=0) == {"page": 1, "items_per_page": 40, "total_pages": 0, "total_count": 0}


# ---- projects ------------------------------------------------------------------------

def test_project_search_leaves_out_the_rows_put_in():
    conn = parsers.connection(load("search_projects_logo_design"), "search")
    assert len(conn["nodes"]) == 16
    assert [place for place, row in enumerate(conn["nodes"]) if row.get("isBoosted")] == [4, 9, 14]
    assert len(parsers.search_rows(conn)) == 16                      # nothing is dropped without the places
    rows = parsers.search_rows(conn, (4, 9, 14))
    assert len(rows) == 13 and not any(row.get("isBoosted") for row in rows)
    # a boosted row standing anywhere else is a row of the list: it stays
    assert len(parsers.search_rows(conn, (4,))) == 15
    assert parsers.total_count(conn) == 10000 and parsers.end_cursor(conn) == "MTY="


def test_project_card():
    conn = parsers.connection(load("search_projects_logo_design"), "search")
    cards = parsers.parse_projects(parsers.search_rows(conn, (4, 9, 14)), boosted=True)
    card = cards[0]
    assert card["id"] == 252076827 and card["name"] == "GRAPHIC DESIGN PORTFOLIO 2026"
    assert card["link"] == "https://www.behance.net/gallery/252076827/GRAPHIC-DESIGN-PORTFOLIO-2026"
    # the original upload, not the 808-pixel rendition the page shows
    assert card["cover"] == ("https://mir-s3-cdn-cf.behance.net/projects/original/"
                             "9ce0b0252076827.Y3JvcCw1NzUzLDQ1MDAsMTEyNSww.png")
    assert card["published_at"] == "2026-07-21T15:46:21Z" and card["modified_at"] == "2026-12-04T14:38:10Z"
    assert card["is_boosted"] is False and card["is_private"] is False and card["dominant_color"] == "#efefef"
    assert card["stats"] == {"views": 140943, "appreciations": 6091}
    assert list(card)[list(card).index("is_featured") + 1] == "is_boosted"
    # the search document asks for no creative fields, tools or mature flag: the card has no such column
    assert list(card) == ["id", "name", "link", "cover", "published_at", "modified_at", "is_featured", "is_boosted",
                          "is_private", "is_premium", "dominant_color", "stats", "featured_in", "files", "owners"]
    owner = card["owners"][0]
    assert owner["username"] == "raagavsundar" and owner["link"] == "https://www.behance.net/raagavsundar"
    assert owner["city"] == "Jalandhar" and owner["country"] == "India" and owner["has_pro"] is False
    assert "is_boosted" not in parsers.parse_projects(parsers.search_rows(conn))[0]
    keys_are_clean(cards)


def test_project_search_without_a_result():
    conn = parsers.connection(load("search_projects_no_result"), "search")
    assert parsers.search_rows(conn) == [] and parsers.parse_projects([]) == []
    assert not parsers.total_count(conn)


def test_project_in_full():
    project = parsers.parse_project(load("project_199017475"))
    assert project["id"] == 199017475
    assert project["name"] == "Truway® - Logo Design I Travel Tourism Agency Branding"
    assert project["link"] == ("https://www.behance.net/gallery/199017475/"
                               "Truway-Logo-Design-I-Travel-Tourism-Agency-Branding")
    assert project["short_link"].startswith("http://be.net/gallery/199017475/")
    assert project["published_at"] == "2024-05-20T10:07:40Z" and project["modified_at"] == "2026-12-05T05:30:15Z"
    assert project["is_featured"] is True and project["is_mature"] is False and project["is_commenting_allowed"] is True
    assert project["license"] == "no-use" and project["dominant_color"] == "#070d5d"
    assert project["stats"] == {"views": 220429, "appreciations": 9251, "comments": 661}
    assert project["creative_fields"] == [{"id": 199, "name": "Logo Design"}, {"id": 109, "name": "Branding"},
                                          {"id": 44, "name": "Graphic Design"}]
    assert project["tags"][:3] == ["tourism", "Travel", "travel agency"] and len(project["tags"]) == 10
    assert project["tools"][0] == {"id": 185308071, "name": "Adobe Illustrator",
                                   "link": "https://www.behance.net/search/projects?tools=185308071"}
    assert project["featured_in"][0]["name"] == "Branding"
    assert project["featured_in"][0]["link"] == "https://www.behance.net/galleries/graphic-design/branding"
    owner = project["owners"][0]
    assert owner["username"] == "OpediaDesignAgency" and owner["first_name"] == "Opedia"
    assert owner["has_pro"] is True and owner["is_responsive_to_hiring"] is True
    assert [o["username"] for o in project["owners"]] == ["OpediaDesignAgency", "habibbranding", "OpediaStudio"]
    assert len(project["modules"]) == 28 and project["modules"][0]["type"] == "image"
    image = project["modules"][0]
    assert image["image"].startswith("https://") and image["text"] is None
    assert (image["width"], image["height"]) == (3840, 2161)             # the upload is 3840 wide, drawn 600 x 338
    # a 3840 x 1080 strip, drawn cut to 338 x 169: not 3840 x 1920
    assert (project["modules"][4]["width"], project["modules"][4]["height"]) == (3840, 1081)
    text = next(m for m in project["modules"] if m["type"] == "text")
    assert text["text"] and "<" not in text["text"] and text["image"] is None
    keys_are_clean(project)


def test_project_modules_of_every_kind():
    project = parsers.parse_project(load("project_every_module_231265649"))
    kinds = {}
    for module in project["modules"]:
        kinds.setdefault(module["type"], module)
    assert sorted(kinds) == ["embed", "image", "media_collection", "text", "video"]
    assert kinds["embed"]["embed_link"].startswith("https://")
    # a picture wider than 2:1 is drawn cut (126 x 63 here): its height comes from the renditions (1400 x 146)
    assert (kinds["image"]["width"], kinds["image"]["height"]) == (1400, 146)
    assert kinds["media_collection"]["images"] and kinds["media_collection"]["images"][0]["image"].startswith("https://")
    # every kind shares its keys
    assert len({tuple(module) for module in project["modules"]}) == 1


def test_sparse_project_and_unknown_project():
    project = parsers.parse_project(load("project_sparse_256384861"))
    assert project["name"] == "TSUM" and project["description"] == "Animation city for TSUM"
    assert project["tags"] == [] and project["files"] == []
    assert parsers.parse_project(load("project_not_found")) is None
    assert parsers.parse_project({}) is None


def test_comments():
    comments, following, exists = parsers.parse_comments(load("project_comments_199017475"))
    assert exists and len(comments) == 24 and following == "MTQyNTY2MzEx"
    first = comments[0]
    assert first["id"] == 143325349 and first["posted_at"] == "2026-12-05T05:30:15Z"
    assert first["text"].startswith("That white road-arrow mark") and "<" not in first["text"]
    assert first["user"]["username"] == "anikr311" and first["user"]["link"] == "https://www.behance.net/anikr311"
    assert parsers.parse_comments(load("project_comments_not_found")) == ([], None, False)
    keys_are_clean(comments)


def test_bulk_projects():
    answered = load("bulk_projects")
    first = parsers.parse_bulk_project(answered["r0"])
    assert first["id"] == 199017475 and first["tags"][0] == "tourism" and first["license"] == "no-use"
    assert first["creative_fields"] == ["Logo Design", "Branding", "Graphic Design"]
    assert first["tools"] == ["Adobe Illustrator", "Adobe After Effects", "Adobe Photoshop"]
    assert first["stats"]["comments"] == 661 and first["owners"][0]["username"] == "OpediaDesignAgency"
    assert first["owners"][0]["image"].startswith("https://") and first["owners"][0]["has_pro"] is True
    assert parsers.parse_bulk_project(answered["r1"]) is None            # an id the site does not have
    assert parsers.parse_bulk_project(answered["r2"])["id"] == 231265649
    keys_are_clean(first)


# ---- users ---------------------------------------------------------------------------

def test_user_search_row():
    conn = parsers.connection(load("search_users_designer"), "search")
    assert len(conn["nodes"]) == 6 and parsers.total_count(conn) == 10000
    row = parsers.parse_user_row(conn["nodes"][0])
    assert row["id"] == 718333249 and row["username"] == "yahiasmaoui" and row["name"] == "Yahia SM"
    assert row["company"] == "Yahia SM LLC" and row["location"] == "MI, USA" and row["country"] == "United States"
    assert row["has_pro"] is True and row["is_featured_freelancer"] is True and row["has_services"] is True
    assert row["stats"] == {"followers": 7147, "appreciations": 30083, "views": 415050}
    assert row["freelance"] == {"completed_projects": 59, "fully_paid_projects": 59, "canceled_projects": 1,
                                "reviews": 17}
    assert row["social_links"][0] == {"service": "Instagram", "link": "http://instagram.com/yahiaa.design",
                                      "is_verified": True, "verified_name": None, "verified_company": None}
    assert row["projects"] and row["projects"][0]["link"].startswith("https://www.behance.net/gallery/")
    assert parsers.search_rows(parsers.connection(load("search_users_no_result"), "search")) == []
    keys_are_clean(row)


def test_user_in_full():
    user = parsers.parse_user(load("user_OpediaDesignAgency"))
    assert user["id"] == 1373025983 and user["username"] == "OpediaDesignAgency"
    assert user["name"] == "Opedia Design Agency" and user["first_name"] == "Opedia"
    assert user["link"] == "https://www.behance.net/OpediaDesignAgency"
    assert user["company"] == "Affiliates of Opedia Studio" and user["location"] == "Dhaka, Bangladesh"
    # the place and the creative fields the page's own document does not ask for (queries.USER adds them)
    assert (user["city"], user["state"], user["country"]) == ("Dhaka", None, "Bangladesh")
    assert user["creative_fields"] == ["Branding", "Logo Design", "Graphic Design"]
    assert user["website"] == "https://calendar.app.google/ihHEEbcFMBxBPEf2A"
    assert user["emails"] == ["info@opediastudio.com"]
    assert user["web_links"][3] == {"title": "Opedia Studio", "link": "https://opediastudio.com/"}
    assert len(user["social_links"]) == 4 and user["social_links"][0]["service"] == "Instagram"
    assert user["created_at"] == "2022-10-14T03:52:09Z"
    assert user["stats"]["views"] == 721086 and user["stats"]["appreciations"] == 41167
    assert user["has_pro"] is True and len(user["about"]) == 3
    assert user["teams"][0] == {"id": 473537, "name": "Team Opedia", "link": "https://www.behance.net/team_opedia",
                                "location": "Dhaka, Bangladesh",
                                "image": "https://mir-s3-cdn-cf.behance.net/team/115/7fbc07473537.63fef61d3738e.jpg"}
    assert user["featured_in"][0] == {"name": "Branding",
                                      "link": "https://www.behance.net/galleries/graphic-design/branding", "projects": 6}
    # the website's contacts are placed after social_links (routes.py): the contact block ends there
    assert list(user).index("website") < list(user).index("emails") < list(user).index("social_links")
    keys_are_clean(user)


def test_user_work_and_education():
    user = parsers.parse_user(load("user_work_experience_designerpreis"))
    assert user["work_experience"][0] == {"position": "Creative Director, Illustrator & Artist",
                                          "organization": "Andreas Preis", "location": "Berlin, Germany",
                                          "start_date": "2008", "end_date": None, "is_current": True}
    assert user["work_experience"][1]["start_date"] == "2008-06" and user["work_experience"][1]["end_date"] == "2013-05"
    assert user["work_experience"][1]["is_current"] is False
    assert user["education"][0] == {"school": "Georg-Simon-Ohm Hochschule",
                                    "degree": "Diplom-Kommunikationsdesigner (FH)", "end_date": None}
    assert user["availability"]["timeline"] == "within_next_few_weeks"
    assert user["availability"]["is_looking_for_remote"] is True


def test_sparse_user_and_unknown_user():
    user = parsers.parse_user(load("user_sparse_bilaldesigner10"))
    assert user["username"] == "bilaldesigner10" and user["location"] == "Pakistan"
    assert user["website"] is None and user["emails"] == [] and user["company"] is None and user["teams"] == []
    assert user["work_experience"] == [] and user["education"] == [] and user["banner_image"] is None
    # what LinkedIn verified about the person rides on the social link
    assert user["social_links"][0]["verified_name"] == "Bilal Afzal"
    assert user["social_links"][0]["verified_company"] == "Artify Buzz"
    assert parsers.parse_user(load("user_not_found")) is None


def test_bulk_users():
    answered = load("bulk_users")
    first = parsers.parse_bulk_user(answered["r0"])
    assert first["username"] == "OpediaDesignAgency" and first["city"] == "Dhaka" and first["country"] == "Bangladesh"
    assert first["website"] == "https://calendar.app.google/ihHEEbcFMBxBPEf2A"
    assert first["emails"] == ["info@opediastudio.com"] and first["stats"]["views"] == 720500
    assert parsers.parse_bulk_user(answered["r1"]) is None               # a username the site does not have
    assert parsers.parse_bulk_user(answered["r2"])["username"] == "designerpreis"
    # the site's stock banner is nobody's own picture: null, as users/details answers it
    assert first["banner_image"].startswith("https://mir-s3-cdn-cf.behance.net/")
    stock = load("user_sparse_bilaldesigner10")["user"]
    assert stock["isDefaultBanner"] is True and stock["bannerImageUrl"]
    assert parsers.parse_bulk_user(stock)["banner_image"] is None
    from behance import queries
    assert "isDefaultBanner" in queries.BULK_USER
    keys_are_clean(first)


def test_followers_and_following():
    conn = parsers.connection(load("user_followers_OpediaDesignAgency"), "user", "followers")
    assert len(conn["nodes"]) == 6 and parsers.end_cursor(conn) == "MTY3NzgzMDM0NDE="
    row = parsers.parse_follower(conn["nodes"][0])
    assert row["id"] == 2173189769 and row["username"] == "decentarinola" and row["city"] == "Ilorin"
    assert row["creative_fields"] == ["Graphic Design", "Advertising", "Branding"]
    assert row["stats"] == {"appreciations": 3, "views": 19}
    assert row["projects"] and set(row["projects"][0]) == {"link", "cover"}
    bare = {key: value for key, value in conn["nodes"][0]["user"].items() if key != "profileProjects"}
    assert "projects" not in parsers.parse_follower({"user": bare})       # config.BEHANCE_FOLLOWER_PROJECTS = False
    conn = parsers.connection(load("user_following_OpediaDesignAgency"), "user", "following")
    assert parsers.parse_follower(conn["nodes"][0])["username"] == "ranaalshamali"
    assert parsers.end_cursor(conn) == "OTAxMTcxNTQxMw=="
    assert load("user_followers_not_found") == {"user": None}            # what api.py answers 404 for
    keys_are_clean(row)


def test_user_projects_and_appreciations():
    conn = parsers.connection(load("user_projects_OpediaDesignAgency"), "user", "profileProjects")
    cards = parsers.parse_projects(parsers.search_rows(conn))
    assert len(cards) == 12 and cards[0]["id"] == 257505027 and parsers.end_cursor(conn) == "MTI="
    past = parsers.connection(load("user_projects_past_end"), "user", "profileProjects")
    assert parsers.search_rows(past) == [] and parsers.end_cursor(past) is None
    assert load("user_projects_not_found") == {"user": None}
    conn = parsers.connection(load("user_appreciations_OpediaDesignAgency"), "user", "appreciatedProjects")
    cards = parsers.parse_projects(parsers.search_rows(conn))
    assert len(cards) == 24 and cards[0]["id"] == 247972115
    assert cards[0]["name"] == "Travel & Tour Management Web Application UX UI Design"
    assert parsers.end_cursor(conn) == "MjAyNS0wMi0xMSAxODoxNDo1NA=="
    keys_are_clean(cards)


def test_a_card_carries_the_keys_its_list_asks_for():
    appreciated = parsers.connection(load("user_appreciations_OpediaDesignAgency"), "user", "appreciatedProjects")
    card = parsers.parse_projects(parsers.search_rows(appreciated))[0]
    assert list(card) == ["id", "name", "link", "cover", "dominant_color", "stats", "owners"]
    own = parsers.connection(load("user_projects_OpediaDesignAgency"), "user", "profileProjects")
    card = parsers.parse_projects(parsers.search_rows(own))[0]
    assert {"published_at", "modified_at", "is_mature", "creative_fields", "tools", "featured_in", "files"} <= set(card)
    # a commenter comes with a name and a picture only
    comments, _, _ = parsers.parse_comments(load("project_comments_199017475"))
    assert list(comments[0]["user"]) == ["id", "username", "name", "link", "image", "has_pro"]


def test_typed_placeholders_are_nothing():
    work = parsers._work([{"position": "Designer", "organization": "-", "location": "N/A", "startDate": 2019,
                           "endDate": -1}])
    assert work == [{"position": "Designer", "organization": None, "location": None, "start_date": "2019",
                     "end_date": None, "is_current": True}]
    links = parsers.parse_social_links([{"socialService": "LinkedIn", "url": "https://x", "attachments": [
        {"isVerified": True, "name": {"value": "A B"}, "company": {"value": "None"}}]}])
    assert links[0]["verified_name"] == "A B" and links[0]["verified_company"] is None
    assert parsers._files([{"sourceFileId": 1, "title": "Kit", "description": "-"}])[0]["description"] is None


def test_user_moodboards():
    conn = parsers.connection(load("user_moodboards_behance"), "user", "moodboards")
    row = parsers.parse_moodboard_row(conn["nodes"][0])
    assert row["id"] == 222464861 and row["name"] == "Best of Behance 2025" and row["privacy"] == "public"
    assert row["link"] == "https://www.behance.net/moodboard/222464861/Best-of-Behance-2025"
    assert row["modified_at"] == "2026-11-24T05:33:40Z" and len(row["covers"]) == 4
    assert row["owners"][0]["username"] == "behance"
    assert parsers.search_rows(parsers.connection(load("user_moodboards_none"), "user", "moodboards")) == []
    keys_are_clean(row)


def test_user_services():
    user, services = parsers.parse_user_services(load("user_services_OpediaDesignAgency"), refs.SERVICE_CATEGORIES)
    assert user["username"] == "OpediaDesignAgency" and user["has_pro"] is True and len(services) == 8
    first = services[0]
    assert first["id"] == 848921 and first["title"] == "Logo Animation Or Intro"
    assert first["link"] == "https://www.behance.net/OpediaDesignAgency/services/848921/Logo-Animation-Or-Intro"
    assert first["price"] == 150 and first["currency"] == "USD"          # the site writes 15000 cents
    assert first["delivery_time"] == "within_1_to_2_weeks" and first["revisions"] == 3 and first["concepts"] == 2
    assert first["categories"] == [{"id": 11, "name": "Logo Design"}, {"id": 74, "name": "Logo Animation"},
                                   {"id": 75, "name": "Motion Graphics"}]
    assert "seller" not in first
    user, services = parsers.parse_user_services(load("user_services_none"))
    assert user["username"] == "bilaldesigner10" and services == []
    assert parsers.parse_user_services({"user": None}) == (None, [])
    keys_are_clean(first)


def test_user_reviews():
    record = parsers.parse_user_reviews(load("user_reviews_OpediaDesignAgency"))
    assert record["user"]["username"] == "OpediaDesignAgency"
    assert record["freelance"] == {"completed_projects": 45, "fully_paid_projects": 45, "canceled_projects": 0,
                                   "reviews": 3}
    assert len(record["reviews"]) == 3 and len(record["completed_jobs"]) == 45
    review = record["reviews"][0]
    assert review["id"] == 11941 and review["text"].startswith("Ich bin absolut begeistert")
    assert review["reply"].startswith("Es freut mich") and review["reviewer"]["link"].startswith("https://www.behance.net/")
    assert record["completed_jobs"][0]["completed_at"].endswith("Z")
    none = parsers.parse_user_reviews(load("user_reviews_none"))
    assert none["reviews"] == [] and none["completed_jobs"] == [] and none["freelance"]["reviews"] == 0
    assert parsers.parse_user_reviews({"user": None}) is None
    keys_are_clean(record)


# ---- moodboards, images, assets ------------------------------------------------------

def test_moodboard():
    board, items = parsers.parse_moodboard(load("moodboard_222464861"))
    assert {key: board[key] for key in ("id", "name", "privacy", "followers", "project_count")} == {
        "id": 222464861, "name": "Best of Behance 2025", "privacy": "public", "followers": 709, "project_count": 201}
    assert board["link"] == "https://www.behance.net/moodboard/222464861/Best-of-Behance-2025"
    assert len(items) == 6
    item = items[0]
    assert item["id"] == 225052801 and item["type"] == "project" and set(item) == {"id", "type", "image", "project"}
    assert item["image"] == ("https://mir-s3-cdn-cf.behance.net/projects/original/"
                             "70c350225052801.Y3JvcCwyMjM4LDE3NTEsOTM2LDI0Mw.jpg")           # the upload, not "808" or a webp
    assert item["project"]["id"] == 225052801 and item["project"]["name"] == "Noodlz"
    assert item["project"]["license"] == "no-use"
    board, items = parsers.parse_moodboard(load("moodboard_past_end"))
    assert board["id"] == 222464861 and items == []                      # a page past the end still names the board
    assert parsers.parse_moodboard(load("moodboard_not_found")) == (None, [])
    keys_are_clean(item)


def test_image_row():
    conn = parsers.connection(load("search_images_sunset"), "search")
    assert len(conn["nodes"]) == 6 and parsers.total_count(conn) == 10000
    row = parsers.parse_image_row(conn["nodes"][0])
    assert row["id"] == 670985553
    assert row["image"] == "https://mir-s3-cdn-cf.behance.net/project_modules/source/846681117756799.607c2758435c5.jpg"
    assert (row["width"], row["height"]) == (3958, 3111) and row["dominant_color"] == "#345b57"
    project = row["project"]
    assert project["id"] == 117756799 and project["name"] == "Sunset Glow"
    assert project["link"] == "https://www.behance.net/gallery/117756799/Sunset-Glow"
    assert project["creative_fields"] == ["Photography", "Architecture"]
    assert project["tools"] == ["Adobe Lightroom", "Adobe Photoshop"] and project["license"] == "no-use"
    assert project["stats"]["views"] == 16204 and project["owners"]
    keys_are_clean(row)


def test_asset_row():
    conn = parsers.connection(load("search_assets_ui_kit"), "assets")
    assert len(conn["nodes"]) == 6 and parsers.total_count(conn) == 10000
    row = parsers.parse_asset_row(conn["nodes"][0])
    assert row["id"] == 507217 and row["title"] == "Mindify - AI Mental Health App UI Kit"
    assert row["category"] == "templates" and row["is_free"] is False
    assert row["price"] == 38 and row["currency"] == "USD"               # a file's price is whole dollars
    assert row["featured_at"] == "2024-05-23T18:53:28Z"
    assert row["files"][0]["id"] == 507217 and row["files"][0]["description"].startswith("Mindify is a premium")
    assert row["project"]["id"] and "files" not in row["project"]
    keys_are_clean(row)


# ---- galleries -----------------------------------------------------------------------

def test_galleries():
    galleries = parsers.parse_galleries(load("galleries"))
    assert len(galleries) == 28
    assert [g["slug"] for g in galleries][:4] == ["best-of-behance", "graphic-design", "photography", "illustration"]
    design = galleries[1]
    assert design["name"] == "Graphic Design" and design["link"] == "https://www.behance.net/galleries/graphic-design"
    assert design["description"].startswith("The best graphic design work") and design["image"].startswith("https://")
    assert design["sub_galleries"][0] == {
        "slug": "typography", "name": "Typography", "link": "https://www.behance.net/galleries/graphic-design/typography",
        "description": "The art and technique of arranging type, including type design, lettering, and calligraphy"}
    keys_are_clean(galleries)


def test_gallery_pages():
    conn = parsers.parse_gallery_page(load("gallery_graphic_design"))
    cards = parsers.parse_projects(parsers.search_rows(conn))
    assert len(cards) == 48 and cards[0]["id"] == 249081455 and parsers.end_cursor(conn) == "NDg="
    conn = parsers.parse_gallery_page(load("gallery_sub_branding"), sub=True)
    assert len(parsers.search_rows(conn)) == 48
    # an unknown slug is a null root, which is not an empty gallery
    assert parsers.parse_gallery_page(load("gallery_not_found")) is None
    assert parsers.parse_gallery_page(load("gallery_sub_not_found"), sub=True) is None
    assert parsers.parse_gallery_page({"gallery": {"projects": {"nodes": []}}}) == {"nodes": []}


def test_gallery_brief():
    galleries = parsers.parse_galleries(load("galleries"))
    brief, sub = parsers.gallery_brief(galleries, "graphic-design", "branding")
    assert brief == {"slug": "graphic-design", "name": "Graphic Design",
                     "link": "https://www.behance.net/galleries/graphic-design",
                     "description": "The best graphic design work, including poster, logo, branding, music packaging "
                                    "and more"}
    assert sub["name"] == "Branding" and sub["link"] == "https://www.behance.net/galleries/graphic-design/branding"
    assert parsers.gallery_brief(galleries, "graphic-design") == (brief, None)
    # a gallery the list does not name keeps its slug and link
    brief, sub = parsers.gallery_brief(galleries, "nope", "x")
    assert brief == {"slug": "nope", "name": None, "link": "https://www.behance.net/galleries/nope", "description": None}
    assert sub["link"] == "https://www.behance.net/galleries/nope/x" and sub["name"] is None


# ---- jobs ----------------------------------------------------------------------------

def test_job_rows():
    conn = parsers.connection(load("search_jobs"), "combinedJobListings")
    rows = [parsers.parse_job_row(node) for node in conn["nodes"]]
    assert len(rows) == 8 and conn["metaContent"]["totalJobs"] == 873
    freelance, fulltime = rows[0], rows[1]
    assert freelance["id"] == 578521 and freelance["job_type"] == "freelance"
    assert freelance["budget"] == {"min": 1000, "max": 2500, "currency": "USD"}      # 100000 .. 250000 cents
    assert freelance["company"] is None and freelance["locations"] == [] and freelance["is_remote"] is True
    assert fulltime["id"] == 367345 and fulltime["job_type"] == "fulltime" and fulltime["company"] == "Hyre"
    assert fulltime["link"] == "https://www.behance.net/joblist/fulltime/367345/SEO-and-Web-Dev-Specialist"
    assert fulltime["location"] == "Philippines" and fulltime["locations"][:2] == ["Philippines", "Mexico"]
    assert fulltime["remote_status"] == "remote" and fulltime["budget"] is None
    assert fulltime["company_logo"].startswith("https://")
    assert parsers.search_rows(parsers.connection(load("search_jobs_past_end"), "combinedJobListings")) == []
    keys_are_clean(rows)


def test_fulltime_job():
    job = parsers.parse_job(load("job_fulltime_373581"))
    assert job["id"] == 373581 and job["title"] == "3D Game Animator" and job["job_type"] == "fulltime"
    assert job["link"] == "https://www.behance.net/joblist/fulltime/373581/3D-Game-Animator"
    assert job["description"].startswith("ABOUT OMNILOJO") and "<" not in job["description"]
    assert job["company"] == "Omnilojo" and job["company_type"] == "company"
    assert job["company_website"] == "https://omnilojo.com/"
    assert job["creative_fields"] == ["3D Motion", "Animation", "Game Design"]
    assert job["locations"] == [{"name": "Singapore, Singapore", "city": "Singapore", "state": None,
                                 "country": "Singapore"}]
    assert job["remote_status"] == "onsite" and job["apply_on"] == "behance"
    assert job["apply_link"] == "https://www.behance.net/joblist/apply/373581"
    assert job["posted_at"] == "2026-11-29T12:07:17Z" and job["expires_at"] == "2026-12-29T12:07:17Z"
    assert job["is_closed"] is False and job["budget"] is None and job["hiring_contact"]["id"]
    keys_are_clean(job)


def test_freelance_job_masks_come_back_null():
    raw = load("job_freelance")["freelanceBriefPublicInfo"]
    assert raw["deliverables"] == parsers.MASKED                          # what a signed-out visitor is shown
    job = parsers.parse_job(load("job_freelance"))
    assert job["id"] == 578521 and job["job_type"] == "freelance" and job["categories"] == ["Copywriting"]
    assert job["budget"] == {"min": 1000, "max": 2500, "currency": "USD"} and job["salary"] is None
    assert job["description"].startswith("I need an experienced professional")
    assert job["deliverables"] is None and job["design_style"] is None
    assert job["candidate_info"] is None and job["additional_details"] is None
    assert job["hiring_contact"] is None and job["is_ai_assisted"] is True
    assert job["expires_at"] == "2026-12-16T23:52:04Z"
    # both kinds answer the same keys
    assert list(job) == list(parsers.parse_job(load("job_fulltime_373581")))
    assert parsers.parse_job(load("job_not_found")) is None
    # a full-time salary is sent in whole units, not cents: job 360149 answered salaryMin 6000,
    # salaryMax 12000, MONTHLY, SGD (2026-12-07); here on the 373581 answer
    data = load("job_fulltime_373581")
    data["job"].update({"salaryMin": 6000, "salaryMax": 12000, "salaryTimeframe": "MONTHLY", "salaryCurrency": "SGD"})
    assert parsers.parse_job(data)["salary"] == {"min": 6000, "max": 12000, "currency": "SGD", "timeframe": "monthly"}


# ---- freelancers and services --------------------------------------------------------

def test_freelancer_row():
    conn = parsers.connection(load("search_freelancers"), "search")
    row = parsers.parse_freelancer_row(conn["nodes"][0])
    assert row["username"] and row["link"] == f"https://www.behance.net/{row['username']}"
    # the freelancer search asks for less of the availability than a profile does
    assert set(row["availability"]) == {"is_available_freelance", "is_available_full_time", "hiring_timeline",
                                        "categories"}
    assert row["projects"] and row["projects"][0]["link"].startswith("https://www.behance.net/gallery/")
    assert isinstance(row["work_experience"], list) and isinstance(row["top_tools"], list)
    keys_are_clean(row)


def test_service_rows_and_service():
    conn = parsers.connection(load("search_services"), "services")
    row = parsers.parse_service(conn["nodes"][0], refs.SERVICE_CATEGORIES)
    assert row["id"] == 308679 and row["title"] == "Logo Design | App Icon"
    assert row["price"] == 250 and row["currency"] == "USD" and row["seller"]["username"] == "usmanmahmood"
    assert row["link"] == "https://www.behance.net/usmanmahmood/services/308679/Logo-Design-App-Icon"
    assert row["delivery_time"] == "less_than_a_week" and row["revisions"] == 5 and row["concepts"] == 3
    assert row["categories"] == [{"id": 11, "name": "Logo Design"}, {"id": 14, "name": "Branding Services"}]
    service = parsers.parse_service(load("service_397373")["freelanceService"], refs.SERVICE_CATEGORIES)
    assert service["id"] == 397373 and service["price"] == 3200 and service["currency"] == "USD"
    assert service["link"].startswith("https://www.behance.net/studiomoara/services/397373/")
    assert service["categories"] and all(c["name"] for c in service["categories"])
    assert service["examples"] and service["seller"]["username"] == "studiomoara"
    # an example is a picture of a project or a project itself: both name the project
    assert service["examples"][0]["project_id"] == 209812585
    assert service["examples"][2]["project_id"] == 206383585
    assert service["examples"][2]["project_link"].startswith("https://www.behance.net/gallery/206383585/")
    assert parsers.parse_service(load("service_not_found")["freelanceService"]) is None
    keys_are_clean(service)


# ---- teams ---------------------------------------------------------------------------

def test_team_search_row():
    conn = parsers.connection(load("search_teams"), "search")
    assert len(conn["nodes"]) == 6 and parsers.total_count(conn) == 10000
    row = parsers.parse_team_row(conn["nodes"][0])
    assert row == {"id": 11431, "name": "MNML", "slug": "MNML", "link": "https://www.behance.net/MNML",
                   "image": "https://mir-s3-cdn-cf.behance.net/team/276/bd395411431.5b4fa9054b78b.png",
                   "location": "Chicago, IL, USA", "city": "Chicago", "state": "Illinois",
                   "country": "United States", "website": "https://www.mnml.com/work",
                   "stats": {"members": 10, "followers": 36956, "appreciations": 65423, "views": 1864204}}
    keys_are_clean(row)


def test_team_in_full():
    team = parsers.parse_team(load("team_team_opedia")["team"])
    assert team["id"] == 473537 and team["name"] == "Team Opedia" and team["slug"] == "team_opedia"
    assert team["link"] == "https://www.behance.net/team_opedia" and team["location"] == "Dhaka, Bangladesh"
    assert team["stats"]["members"] == 8 and team["stats"]["projects"] >= 377
    assert team["website"].startswith("https://") and team["created_at"].endswith("Z")
    assert list(team).index("website") < list(team).index("social_links")
    assert parsers.parse_team({}) is None
    assert load("team_not_found")["http_code"] == 404                    # what fetch.py raises NotFound for
    keys_are_clean(team)


def test_team_members_and_projects():
    members, following = parsers.parse_team_members(load("team_members_473537"))
    assert len(members) == 8 and following == 1904645
    assert members[0]["id"] and members[0]["link"].startswith("https://www.behance.net/")
    assert set(members[0]["stats"]) == {"followers", "following", "appreciations", "views", "comments"}
    assert parsers.parse_team_members({"members": []}) == ([], None)
    projects, following = parsers.parse_team_projects(load("team_projects_team_opedia"))
    assert len(projects) == 48 and following == 3950893
    # a project of the team that runs a paid boost stands at its own place in the list: it stays
    assert projects[2]["id"] == 257505027 and load("team_projects_team_opedia")["section_content"][2]["boosted"] is True
    # the older API does not say who has Behance Pro (its has_premium_access is false for Pro members)
    assert {owner["has_pro"] for project in projects for owner in project["owners"]} == {None}
    card = projects[0]
    assert card["link"].startswith("https://www.behance.net/gallery/") and card["published_at"].endswith("Z")
    assert list(card) == ["id", "name", "link", "cover", "published_at", "modified_at", "is_featured", "is_mature",
                          "is_private", "is_premium", "dominant_color", "stats", "creative_fields", "owners"]
    assert set(card["stats"]) == {"views", "appreciations", "comments"}
    assert parsers.parse_team_projects({"section_content": [], "offset": 5}) == ([], None)
    keys_are_clean(members)
    keys_are_clean(projects)


# ---- reference lists -----------------------------------------------------------------

def test_suggestions():
    suggestions, shortcuts = parsers.parse_suggestions(load("suggestions_logo"))
    assert suggestions and all("logo" in s.lower() for s in suggestions[:3])
    assert all(set(s) == {"title", "description", "link"} for s in shortcuts)
    assert parsers.parse_suggestions({}) == ([], [])


def test_creative_fields_match_the_table_in_refs():
    fields = parsers.parse_creative_fields(load("creative_fields"))
    assert len(fields) == 110 == len(refs.CREATIVE_FIELDS)
    for field in fields:
        assert refs.CREATIVE_FIELDS[field["value"]] == (field["id"], field["name"])
    assert {"id": 44, "name": "Graphic Design", "value": "graphic design", "is_popular": True} in fields


def test_service_categories_match_the_table_in_refs():
    categories = parsers.parse_service_categories(load("service_categories"))
    assert categories[0]["id"] == 1 and categories[0]["name"] == "Graphic Design"
    assert categories[0]["subcategories"][0] == {"id": 11, "name": "Logo Design"}
    for category in categories:
        assert refs.SERVICE_CATEGORIES[category["id"]] == category["name"]
        assert refs.SERVICE_CATEGORY_CHILDREN[category["id"]] == tuple(s["id"] for s in category["subcategories"])
        for sub in category["subcategories"]:
            assert refs.SERVICE_CATEGORIES[sub["id"]] == sub["name"]


def test_tools_lookup():
    tools = parsers.parse_tools(load("tools_photoshop")["tags"])
    assert tools[0] == {"id": 185289859, "name": "Adobe Photoshop"}
    assert parsers.parse_tools(None) == []
