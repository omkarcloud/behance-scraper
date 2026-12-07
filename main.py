"""Use the scraper straight from Python, no server needed.

    python main.py

Each call validates its params with the same schema the API uses (so the
defaults apply) and returns the same JSON the API does, except that a list
keeps its `pagination` block instead of next / previous links. The results
are written to output/*.json.
"""
import json
import os

from behance import api, schemas
from schema_fields import load_query

os.makedirs("output", exist_ok=True)


def run(schema_cls, impl, **params):
    data, error = load_query(schema_cls, {k: str(v) for k, v in params.items()})
    if error:
        raise ValueError(error)
    return impl(**data)


def save(name, data):
    path = os.path.join("output", name)
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"saved {path}")


if __name__ == "__main__":
    # A creator's full profile: occupation, company, location, website, emails, social links,
    # stats, availability, freelance record, teams and work history
    save("users_details.json", run(schemas.UsersDetailsSchema, api.users_details, username='jessicawalsh'))

    # Search suggestions for the start of a term, plus shortcuts to matching Behance pages
    save("search_suggestions.json", run(schemas.SearchSuggestionsSchema, api.search_suggestions, query='logo'))

    # Creators who match a search, 48 a page: name, location, stats, Pro, availability and projects
    save("users_search.json", run(schemas.UsersSearchSchema, api.users_search, query='ui designer'))
