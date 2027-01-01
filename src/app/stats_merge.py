"""Fold anime into movies and TV on the statistics page (MUDB)."""

from django.db.models import Sum

from app import grouping, statistics
from app.templatetags import app_tags


def merge(user_media, media_count, status, scores, consumption):
    """Move anime counts into the movie and TV figures, in place."""
    anime = user_media.get("anime")
    if anime is None or "movie" not in user_media or "tv" not in user_media:
        return
    movie_ids = [m.id for m in anime.select_related("item") if grouping._is_movie(m)]
    split = {
        "movie": anime.filter(id__in=movie_ids),
        "tv": anime.exclude(id__in=movie_ids),
    }
    label = app_tags.media_type_readable
    anime_label = label("anime")

    extra = statistics.get_status_distribution(split)
    for main, other in zip(status["datasets"], extra["datasets"], strict=True):
        for index, kind in enumerate(extra["labels"]):
            main["data"][status["labels"].index(kind)] += other["data"][index]
        del main["data"][status["labels"].index(anime_label)]
    status["labels"].remove(anime_label)

    extra, _top = statistics.get_score_distribution(split)
    by_label = {d["label"]: d for d in scores["datasets"]}
    for other in extra["datasets"]:
        main = by_label[other["label"]]
        main["data"] = [a + b for a, b in zip(main["data"], other["data"], strict=True)]
    scores["datasets"] = [d for d in scores["datasets"] if d["label"] != anime_label]

    episodes = split["tv"].aggregate(total=Sum("progress"))["total"] or 0
    added = {"movie": len(movie_ids), "season": episodes, "episode": episodes}
    for entry in consumption:
        entry["value"] += added.get(entry["media_type"], 0)
    consumption[:] = [e for e in consumption if e["media_type"] != "anime"]

    for kind, queryset in split.items():
        media_count[kind] += queryset.count()
    media_count["anime"] = 0
