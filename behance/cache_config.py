"""Cache TTL per /behance/* surface (cache.py, keyed on the validated
params). api.py caches inside, on the answers and on the pieces several
endpoints share.
"""
from datetime import timedelta

# projects/search, users/search, images/search, assets/search,
# freelancers/search, services/search, teams/search: a ranking moves as
# work is published and appreciated, over hours
SEARCH_CACHE = timedelta(hours=1)
# jobs/search: jobs open and close through the day, and a job row shows
# what is open now
JOBS_SEARCH_CACHE = timedelta(minutes=30)
# jobs/details: the applicant count and the closed flag move through the day
JOB_CACHE = timedelta(hours=1)
# projects/details and projects/bulk: a published project is edited
# rarely; its view and appreciation counts grow through the day
PROJECT_CACHE = timedelta(hours=3)
# projects/comments: a popular project gains comments by the hour
COMMENTS_CACHE = timedelta(hours=1)
# users/details and users/bulk: a profile's own facts change over weeks,
# its follower and view counts over the day
USER_CACHE = timedelta(hours=3)
# users/projects, users/appreciations, users/moodboards: a creator
# publishes a project every few days at most
USER_LIST_CACHE = timedelta(hours=3)
# users/followers and users/following: a page of 500 is a snapshot; a
# large profile gains followers by the hour, at the head of the list
FOLLOWERS_CACHE = timedelta(hours=3)
# users/services, services/details: a seller edits a service rarely
SERVICE_CACHE = timedelta(hours=12)
# users/reviews: a freelancer gains a review per finished job
REVIEWS_CACHE = timedelta(hours=12)
# moodboards/details: a curated board gains items over days
MOODBOARD_CACHE = timedelta(hours=6)
# galleries/projects: the site's curators feature new projects through the day
GALLERY_CACHE = timedelta(hours=1)
# galleries/list and the gallery names galleries/projects reads from it:
# the gallery set changes with a site release
GALLERIES_CACHE = timedelta(hours=24)
# teams/details: a team's page is edited rarely; its counts move over the day
TEAM_CACHE = timedelta(hours=6)
# teams/members and teams/projects
TEAM_LIST_CACHE = timedelta(hours=6)
# search/suggestions: the suggestion index follows what people search, over days
SUGGESTIONS_CACHE = timedelta(hours=24)
# search/filters and the two lists behind it (creative fields, service
# categories): they change with a site release
FILTERS_CACHE = timedelta(hours=24)
# a tool's tag id by its name (the lookup behind `tools`): a tag keeps its id
TOOLS_CACHE = timedelta(days=7)
# how long this process trusts the cursor that opens a page of a
# cursor-paged list (followers, following, appreciations, comments, team
# members, team projects). A cursor is a position in the list (a follow's
# id, a timestamp, a comment's id), so it stays right as the list grows
# at its head; the bound is the shortest life of the pages it was read from
CURSOR_CACHE = timedelta(hours=1)
