"""Import movies from Radarr and shows from Sonarr (MUDB)."""

import logging

import requests
from django.conf import settings

from app.models import TV, Item, Movie, Status

logger = logging.getLogger(__name__)

# kind: (endpoint, media type, model)
KINDS = {"radarr": ("movie", "movie", Movie), "sonarr": ("series", "tv", TV)}


def import_library(kind, url, api_key, user, *, watched):
    """Add the titles that aren't tracked yet. Existing entries are never changed."""
    endpoint, media_type, model = KINDS[kind]
    response = requests.get(
        f"{url.rstrip('/')}/api/v3/{endpoint}",
        headers={"X-Api-Key": api_key},
        timeout=60,
    )
    response.raise_for_status()

    added = skipped = failed = 0
    for entry in response.json():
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
        if model.objects.filter(item=item, user=user).exists():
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
        added += 1
    return f"Added {added}, already tracked {skipped}, failed {failed}."
