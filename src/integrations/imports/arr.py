"""Import movies from Radarr and shows from Sonarr (MUDB)."""

import logging

import requests
from django.conf import settings

from app.models import TV, Item, ItemOrigin, Movie, Status

logger = logging.getLogger(__name__)

# kind: (endpoint, media type, model)
KINDS = {"radarr": ("movie", "movie", Movie), "sonarr": ("series", "tv", TV)}


def fetch_library(kind, url, api_key):
    """Return the movies or series that the server holds."""
    response = requests.get(
        f"{url.rstrip('/')}/api/v3/{KINDS[kind][0]}",
        headers={"X-Api-Key": api_key},
        timeout=60,
    )
    response.raise_for_status()
    return [
        {
            "key": str(entry.get("tvdbId") if kind == "sonarr" else entry.get("tmdbId")),
            "title": entry["title"],
            "original": entry["title"],
            "year": entry.get("year"),
            "tmdbId": entry.get("tmdbId"),
            "images": entry.get("images", []),
        }
        for entry in response.json()
    ]


def import_library(kind, url, api_key, user, *, watched):
    """Import everything, using the matches the user has picked before."""
    matches = dict(
        user.arrmatch_set.filter(kind=kind).values_list("key", "tmdb_id")
    )
    entries = fetch_library(kind, url, api_key)
    for entry in entries:
        if entry["key"] in matches:
            # The server's poster belongs to its own match, not the picked one
            entry.update(tmdbId=matches[entry["key"]], images=[])
    return import_entries(kind, entries, user, watched=watched)


def import_entries(kind, entries, user, *, watched):
    """Add the titles that aren't tracked yet. Existing entries are never changed."""
    _, media_type, model = KINDS[kind]
    added = skipped = failed = 0
    for entry in entries:
        if not entry.get("tmdbId"):
            failed += 1
            continue
        poster = next(
            (
                image.get("remoteUrl")
                for image in entry.get("images", [])
                if image.get("coverType") == "poster"
            ),
            None,
        )
        item, _ = Item.objects.get_or_create(
            media_id=str(entry["tmdbId"]),
            source="tmdb",
            media_type=media_type,
            defaults={"title": entry["title"], "image": poster or settings.IMG_NONE},
        )
        origin = {
            "source": kind,
            "title": entry.get("original", entry["title"]),
            "year": entry.get("year"),
            "key": entry.get("key", ""),
        }
        if model.objects.filter(item=item, user=user).exists():
            ItemOrigin.objects.get_or_create(user=user, item=item, defaults=origin)
            skipped += 1
            continue
        media = model(
            item=item,
            user=user,
            status=Status.COMPLETED.value if watched else Status.PLANNING.value,
        )
        if watched and model is Movie:
            media.progress = 1
        try:
            media.save()
        except Exception:
            logger.exception("Could not import %s", entry["title"])
            # Don't leave a half-marked entry, so that a rerun retries it
            if media.pk:
                media.delete()
            failed += 1
            continue
        ItemOrigin.objects.get_or_create(user=user, item=item, defaults=origin)
        added += 1
    return f"Added {added}, already tracked {skipped}, failed {failed}."
