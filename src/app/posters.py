"""Manual details and alternative posters (MUDB)."""

from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _

from app import extras
from app.models import Item, ItemExtra, MediaTypes
from app.providers import services, tmdb


def save_manual_details(item, data):
    """Store what was typed on the custom entry form."""
    fields = {
        "name": data.get("episode_name", "").strip()[:200],
        "description": data.get("description", "").strip(),
        "tags": data.get("tags", "").strip()[:500],
    }
    if any(fields.values()):
        ItemExtra.objects.update_or_create(item=item, defaults=fields)
    if item.media_type == MediaTypes.SEASON.value:
        names = [n.strip() for n in data.get("episode_names", "").splitlines()]
        for number, name in enumerate(filter(None, names), start=1):
            episode, _created = Item.objects.get_or_create(
                media_id=item.media_id,
                source=item.source,
                media_type=MediaTypes.EPISODE.value,
                season_number=item.season_number,
                episode_number=number,
                defaults={"title": item.title, "image": item.image},
            )
            ItemExtra.objects.update_or_create(
                item=episode, defaults={"name": name[:200]}
            )


def _metadata(item):
    numbers = [item.season_number] if item.season_number is not None else None
    return services.get_media_metadata(
        item.media_type,
        item.media_id,
        item.source,
        numbers,
        item.episode_number,
    )


def _tmdb_posters(item):
    if item.source != "tmdb" or item.media_type not in ("movie", "tv", "season"):
        return []
    path = "movie" if item.media_type == "movie" else "tv"
    url = f"{tmdb.base_url}/{path}/{item.media_id}"
    if item.media_type == "season":
        url += f"/season/{item.season_number}"
    params = {k: v for k, v in tmdb.base_params.items() if k != "language"}
    try:
        data = services.api_request("TMDB", "GET", f"{url}/images", params=params)
    except Exception:
        return []
    return [tmdb.get_image_url(p["file_path"]) for p in data.get("posters", [])[:60]]


def posters(request, item_id):
    """Pick, upload or reset the poster of a tracked item."""
    item = extras.tracked_or_child(request.user, item_id)
    options = _tmdb_posters(item)
    if request.method == "POST":
        extra, _created = ItemExtra.objects.get_or_create(item=item)
        url = request.POST.get("url", "").strip()
        image = None
        if "reset" in request.POST:
            extra.poster = ""
            extra.save()
            image = _metadata(item).get("image") if item.source != "manual" else None
        elif upload := request.FILES.get("image_file"):
            image = extra.poster = extras.save_image(upload) or ""
        elif url.startswith(("http://", "https://")) and len(url) <= 500:
            image = extra.poster = url
        if image:
            extra.save()
            item.image = image
            item.save(update_fields=["image"])
            messages.success(request, _("Poster updated."))
        elif "reset" not in request.POST:
            messages.error(request, _("Choose a valid image."))
        return redirect("posters", item_id=item.id)
    return render(request, "app/posters.html", {"item": item, "options": options})
