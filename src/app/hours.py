"""Hours watched, for the statistics page (MUDB)."""

import logging
import re
from collections import defaultdict

from celery import shared_task
from django.core.cache import cache
from django.utils import timezone

from app.models import Anime, Episode, Movie, Status
from app.providers import services

logger = logging.getLogger(__name__)


def _key(media_type, source, media_id, season):
    return f"mudb_runtime_{source}_{media_type}_{media_id}_{season}"


def _minutes(text):
    """Turn '1h 38m' or '24m' into minutes."""
    hours = re.search(r"(\d+)h", text or "")
    minutes = re.search(r"(\d+) ?m", text or "")
    return (int(hours[1]) * 60 if hours else 0) + (int(minutes[1]) if minutes else 0)


@shared_task(name="Look up runtimes")
def fetch_runtimes(titles):
    """Look up runtimes in the background and remember them."""
    for media_type, source, media_id, season in titles:
        try:
            data = services.get_media_metadata(
                media_type,
                media_id,
                source,
                [season] if media_type == "season" else None,
            )
        except Exception:
            logger.warning("No runtime for %s %s", source, media_id, exc_info=True)
            continue
        details = data.get("details", {})
        value = {
            "minutes": _minutes(details.get("runtime")),
            "movie": details.get("format") == "Movie",
            "episodes": {
                e["episode_number"]: e.get("runtime") or 0
                for e in data.get("episodes", [])
                if "episode_number" in e
            },
        }
        cache.set(_key(media_type, source, media_id, season), value, 60 * 60 * 24 * 90)


def hours_watched(user, start, end):
    """Return chart data of hours per category and per month."""
    movies = Movie.objects.filter(user=user, status=Status.COMPLETED.value)
    episodes = Episode.objects.filter(related_season__user=user)
    anime = Anime.objects.filter(user=user, progress__gt=0)
    if start and end:
        movies = movies.filter(end_date__range=(start, end))
        episodes = episodes.filter(end_date__range=(start, end))
        anime = anime.filter(end_date__range=(start, end))

    # (category, item, season to look up, episode number, times, date)
    watched = [
        ("Movies", m.item, None, None, 1, m.end_date)
        for m in movies.select_related("item")
    ]
    watched += [
        ("TV", e.item, e.item.season_number, e.item.episode_number, 1, e.end_date)
        for e in episodes.select_related("item")
    ]
    watched += [
        ("Anime", a.item, None, None, a.progress, a.end_date)
        for a in anime.select_related("item")
    ]

    totals = defaultdict(float)
    months = defaultdict(lambda: defaultdict(float))
    missing = set()
    for category, item, season, number, times, date in watched:
        media_type = "season" if season is not None else item.media_type
        title = (media_type, item.source, item.media_id, season)
        runtime = cache.get(_key(*title))
        if runtime is None:
            missing.add(title)
            continue
        if category == "Anime" and user.merge_anime:
            category = "Movies" if runtime["movie"] else "TV"
        minutes = runtime["episodes"].get(number) or runtime["minutes"]
        hours = minutes * times / 60
        totals[category] += hours
        if date:
            months[timezone.localtime(date).strftime("%Y-%m")][category] += hours

    # Don't queue the same lookups again on every refresh
    if missing and cache.add(f"mudb_runtime_queued_{user.id}", value=True, timeout=120):
        fetch_runtimes.delay(sorted(missing, key=str))

    categories = [c for c in ("Movies", "TV", "Anime") if c in totals]
    return {
        "categories": categories,
        "totals": [round(totals[c], 1) for c in categories],
        "months": sorted(months),
        "monthly": [
            [round(months[m][c], 1) for m in sorted(months)] for c in categories
        ],
        "total": round(sum(totals.values()), 1),
        "missing": len(missing),
    }
