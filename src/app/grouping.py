"""Merged anime lists and movie collections (MUDB)."""

import logging

from django.core.cache import cache

from app.models import BasicMedia
from app.providers import services
from users.models import MediaSortChoices

logger = logging.getLogger(__name__)


def _metadata(item):
    try:
        return services.get_media_metadata(item.media_type, item.media_id, item.source)
    except Exception:
        logger.warning("No metadata for %s", item, exc_info=True)
        return {}


def _is_movie(media):
    return _metadata(media.item).get("details", {}).get("format") == "Movie"


def _sort(media_list, sort):
    if sort == MediaSortChoices.TITLE:
        return sorted(media_list, key=lambda m: m.item.title.lower())
    # Highest rating and progress first, oldest dates first, blanks last
    descending = sort in (MediaSortChoices.SCORE, MediaSortChoices.PROGRESS)
    ordered = sorted(media_list, key=lambda m: m.item.title.lower())
    known = [m for m in ordered if getattr(m, sort, None) is not None]
    known.sort(key=lambda m: getattr(m, sort), reverse=descending)
    return known + [m for m in ordered if getattr(m, sort, None) is None]


def merge_anime(media_list, media_type, **filters):
    """Add anime series to the TV list, or anime movies to the movie list."""
    anime = BasicMedia.objects.get_media_list(media_type="anime", **filters)
    wanted = [m for m in anime if _is_movie(m) == (media_type == "movie")]
    BasicMedia.objects.annotate_max_progress(wanted, "anime")
    own = list(media_list)
    BasicMedia.objects.annotate_max_progress(own, media_type)
    return _sort(own + wanted, filters["sort_filter"])


def movie_collections(user):
    """Group the user's TMDB movies by TMDB collection."""
    movies = user.movie_set.filter(item__source="tmdb").select_related("item")
    tracked = {str(m.item.media_id) for m in movies}
    collections = {}
    for movie in movies:
        data = _metadata(movie.item)
        if data and "collection_name" not in data:
            # cached before collections were stored
            cache.delete(f"tmdb_movie_{movie.item.media_id}")
            data = _metadata(movie.item)
        name = data.get("collection_name")
        if name and name not in collections:
            parts = data["related"].get(name, [])
            collections[name] = [
                {**part, "tracked": str(part["media_id"]) in tracked}
                for part in parts
            ]
    return sorted(collections.items())
