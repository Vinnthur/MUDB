"""Uploads, hand-made groups and the episode list (MUDB)."""

import re
import uuid

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from app.models import Episode, Group, Item, Status
from users.models import User

UPLOADS = settings.BASE_DIR / "db" / "uploads"
SIGNATURES = {b"\xff\xd8\xff": "jpg", b"\x89PNG": "png", b"GIF8": "gif", b"RIFF": "webp"}
TRACKED = ("movie", "tv", "anime", "manga", "game", "book", "comic", "boardgame")


def save_image(upload):
    """Store an uploaded picture and return its path, or None if not allowed."""
    head = upload.read(12)
    upload.seek(0)
    extension = next((e for s, e in SIGNATURES.items() if head.startswith(s)), None)
    if not extension or upload.size > 10 * 1024 * 1024:
        return None
    UPLOADS.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{extension}"
    (UPLOADS / name).write_bytes(upload.read())
    return f"/uploads/{name}"


def uploaded_image(request, name):
    """Serve a stored picture."""
    if not re.fullmatch(r"[0-9a-f]{32}\.(jpg|png|gif|webp)", name):
        raise Http404
    try:
        return FileResponse((UPLOADS / name).open("rb"))
    except FileNotFoundError as error:
        raise Http404 from error


def tracked_items(user):
    """Return everything the user tracks, to pick group members from."""
    ids = set()
    for kind in TRACKED:
        ids.update(getattr(user, f"{kind}_set").values_list("item_id", flat=True))
    return Item.objects.filter(id__in=ids).order_by("media_type", "title")


def tracked_or_child(user, item_id):
    """Return an item the user tracks, including seasons and episodes of a show."""
    item = get_object_or_404(Item, id=item_id)
    shows = tracked_items(user).filter(source=item.source, media_id=item.media_id)
    if not shows.exists() and not user.season_set.filter(item=item).exists():
        raise Http404
    return item


@require_POST
def create_group(request):
    """Create a collection or franchise."""
    name = request.POST.get("name", "").strip()[:100]
    kind = request.POST.get("kind")
    items = tracked_items(request.user).filter(id__in=request.POST.getlist("items"))
    if kind == "collection":
        items = items.filter(media_type="movie")
    if not name or kind not in ("collection", "franchise") or not items:
        messages.error(request, _("Enter a name and pick titles (movies for collections)."))
        return redirect("create_entry")
    group = Group.objects.create(user=request.user, name=name, kind=kind)
    group.items.set(items)
    messages.success(request, _("Saved."))
    if kind == "franchise":
        return redirect("franchises", username=request.user.username)
    return redirect("movie_collections", username=request.user.username)


@require_POST
def delete_group(request, group_id):
    """Delete a group; the titles in it stay tracked."""
    get_object_or_404(Group, id=group_id, user=request.user).delete()
    return redirect(request.POST.get("kind") == "franchise" and "franchises" or "movie_collections", username=request.user.username)


def _visible_user(request, username):
    user = get_object_or_404(User, username=username)
    if request.user != user and user.profile_private:
        raise Http404
    return user


def franchises(request, username):
    """Show the user's franchises."""
    user = _visible_user(request, username)
    context = {
        "nav_key": "franchises",
        "target_user": user,
        "groups": Group.objects.filter(user=user, kind="franchise").prefetch_related("items"),
    }
    return render(request, "app/franchises.html", context)


def episode_list(request, username):
    """Return watched episodes with search, filter, sort and layout."""
    user = _visible_user(request, username)
    query = request.GET.get("search", "")
    status = request.GET.get("status", "All")
    sort = request.GET.get("sort", "end_date")
    episodes = Episode.objects.filter(related_season__user=user).select_related(
        "item", "related_season"
    )
    if query:
        episodes = episodes.filter(item__title__icontains=query)
    if status in Status.values:
        episodes = episodes.filter(related_season__status=status)
    orders = {
        "end_date": ("-end_date",),
        "title": ("item__title", "item__season_number", "item__episode_number"),
        "score": ("-related_season__score", "item__title", "item__episode_number"),
    }
    episodes = episodes.order_by(*orders.get(sort, orders["end_date"]), "-created_at")
    params = request.GET.copy()
    params.pop("page", None)
    params.pop("layout", None)
    context = {
        "media_type": "episode",
        "target_user": user,
        "episodes": Paginator(episodes, 48).get_page(request.GET.get("page")),
        "search": query,
        "status": status,
        "statuses": Status.choices,
        "sort": sort,
        "layout": "table" if request.GET.get("layout") == "table" else "grid",
        "params": params.urlencode(),
    }
    return render(request, "app/episode_list.html", context)
