"""Re-match a movie or show to another TMDB title (MUDB)."""

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _

from app import extras
from app.models import TV, Episode, Item, ItemOrigin, Movie, Season
from app.providers import services
from lists.models import CustomListItem


def _twin(old, media_id, data):
    """Return the item of the new title that takes the place of an old one."""
    item, _created = Item.objects.get_or_create(
        media_id=media_id,
        source="tmdb",
        media_type=old.media_type,
        season_number=old.season_number,
        episode_number=old.episode_number,
        defaults={"title": data["title"], "image": data["image"]},
    )
    return item


def _move(model, rows, new):
    ids = list(rows.values_list("id", flat=True))
    # update() keeps dates, ratings and notes exactly as they are
    model.objects.filter(id__in=ids).update(item=new)


@transaction.atomic
def rematch(user, old, media_id, data):
    """Move the user's tracking from one title to another."""
    new = _twin(old, media_id, data)
    if old.media_type == "movie":
        _move(Movie, Movie.objects.filter(item=old, user=user), new)
    else:
        for season in Season.objects.filter(related_tv__item=old, user=user):
            for episode in Episode.objects.filter(related_season=season):
                twin = _twin(episode.item, media_id, data)
                _move(Episode, Episode.objects.filter(id=episode.id), twin)
            twin = _twin(season.item, media_id, data)
            _move(Season, Season.objects.filter(id=season.id), twin)
        _move(TV, TV.objects.filter(item=old, user=user), new)

    for entry in CustomListItem.objects.filter(item=old, custom_list__owner=user):
        if CustomListItem.objects.filter(item=new, custom_list=entry.custom_list):
            entry.delete()
        else:
            CustomListItem.objects.filter(id=entry.id).update(item=new)
    for group in user.group_set.filter(items=old):
        group.items.remove(old)
        group.items.add(new)

    # Remember the choice, so that a later import doesn't bring the old one back
    for origin in ItemOrigin.objects.filter(user=user, item=old):
        if origin.source in ("radarr", "sonarr") and origin.key:
            user.arrmatch_set.update_or_create(
                kind=origin.source, key=origin.key, defaults={"tmdb_id": media_id}
            )
        origin.item = new
        origin.save()
    return new


def identify(request, item_id):
    """Show the original title and let the user pick the right match."""
    item = extras.tracked_or_child(request.user, item_id)
    if item.media_type not in ("movie", "tv") or item.source != "tmdb":
        return redirect("home")
    origin = ItemOrigin.objects.filter(user=request.user, item=item).first()

    if request.method == "POST":
        media_id = request.POST.get("media_id", "")
        if not media_id.isdigit() or media_id == item.media_id:
            return redirect("identify", item_id=item.id)
        data = services.get_media_metadata(item.media_type, media_id, "tmdb")
        model = Movie if item.media_type == "movie" else TV
        if model.objects.filter(
            user=request.user, item__source="tmdb", item__media_id=media_id
        ).exists():
            messages.error(request, _("You already track that title. Delete one first."))
            return redirect("identify", item_id=item.id)
        new = rematch(request.user, item, media_id, data)
        messages.success(request, _("Match updated."))
        return redirect(
            "media_details", "tmdb", new.media_type, new.media_id, "match"
        )

    query = request.GET.get("q", origin.title if origin else item.title).strip()
    results = []
    if query:
        results = services.search(item.media_type, query, 1)["results"][:12]
    context = {"item": item, "origin": origin, "query": query, "results": results}
    return render(request, "app/identify.html", context)
