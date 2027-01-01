"""MUDB navigation: sidebar entries and page tabs."""

from django import template
from django.urls import reverse
from django.utils.translation import gettext as _
from django_celery_beat.models import PeriodicTask

from app.models import Item
from app.templatetags.app_tags import media_type_readable_plural

register = template.Library()

# child: (parent, user setting that turns the child into a tab)
TABS = {
    "season": ("tv", "seasons_in_tv"),
    "boardgame": ("game", "boardgames_in_games"),
    "comic": ("book", "comics_in_books"),
    "manga": ("book", "manga_in_books"),
}


def _hidden(user, enabled):
    """Return the types that don't get their own sidebar entry."""
    hidden = {
        child
        for child, (parent, setting) in TABS.items()
        if getattr(user, setting) and child in enabled and parent in enabled
    }
    if user.merge_anime:
        hidden.add("anime")
    if user.merge_manga and "comic" in enabled:
        hidden.add("manga")
    return hidden


def _entry(user, key):
    if key == "collections":
        name, url = _("Collections"), reverse("movie_collections", args=[user.username])
    elif key == "franchises":
        name, url = _("Franchises"), reverse("franchises", args=[user.username])
    elif key == "episode":
        name, url = _("Episodes"), reverse("episode_list", args=[user.username])
    else:
        name = user.tv_label if key == "tv" else media_type_readable_plural(key)
        url = reverse("medialist", args=[user.username, key])
    return {"media_type": key, "display_name": name, "url": url}


@register.simple_tag
def sidebar_entries(user, current=""):
    """Return the sidebar entries, marking the one that is open."""
    enabled = user.get_enabled_media_types()
    hidden = _hidden(user, enabled)
    keys = [key for key in enabled if key not in hidden]
    if user.collections_in_sidebar and "movie" in keys:
        keys.insert(keys.index("movie") + 1, "collections")
    if user.group_set.filter(kind="franchise").exists():
        keys.append("franchises")
    parent = TABS.get(current, (None, None))[0]
    active = parent if current in hidden else current
    return [{**_entry(user, key), "active": key == active} for key in keys]


@register.simple_tag
def page_tabs(user, current):
    """Return the tabs of the open page, or nothing if it has none."""
    enabled = user.get_enabled_media_types()
    hidden = _hidden(user, enabled)
    parent = current
    if current == "collections":
        parent = "movie"
    elif current in hidden and current in TABS:
        parent = TABS[current][0]
    children = [c for c, (p, _s) in TABS.items() if p == parent and c in hidden]
    if user.merge_manga and "comic" in enabled:
        children = [c for c in children if c != "manga"]
    if current == "episode":
        parent = "tv"
        children = [c for c, (p, _s) in TABS.items() if p == "tv" and c in hidden]
    if parent == "tv" and "season" in children:
        children.append("episode")
    if parent == "movie" and not user.collections_in_sidebar:
        children.append("collections")
    if not children:
        return []
    return [
        {**_entry(user, key), "active": key == current}
        for key in [parent, *children]
    ]


@register.simple_tag
def saved_arr(user, kind):
    """Return the saved Radarr or Sonarr settings."""
    return user.arrconnection_set.filter(kind=kind).first()


@register.simple_tag
def group_entries(user):
    """Return the latest entry of every tracked title, by item id."""
    entries = {}
    for kind in ("movie", "tv", "anime", "manga", "game", "book", "comic", "boardgame"):
        queryset = getattr(user, f"{kind}_set").select_related("item")
        entries.update({m.item_id: m for m in queryset.order_by("created_at")})
    return entries


@register.filter
def entry_for(entries, item):
    """Look up the entry of an item."""
    return entries.get(item.id)


@register.simple_tag
def chosen_item(media):
    """Return the stored item behind a details page, if there is one."""
    return Item.objects.filter(
        media_id=str(media.get("media_id")),
        source=media.get("source"),
        media_type=media.get("media_type"),
        season_number=media.get("season_number"),
        episode_number=None,
    ).first()


ORIGIN_NAMES = {"radarr": "Radarr", "sonarr": "Sonarr", "imdb": "IMDb", "mal": "MyAnimeList"}


@register.filter
def origin_name(source):
    """Return the readable name of an import source."""
    if not source:
        return _("Unknown")
    return ORIGIN_NAMES.get(source, source.title())


@register.simple_tag
def item_origin(user, item):
    """Return where the user's title came from."""
    return user.itemorigin_set.filter(item=item).first()


@register.simple_tag
def schedules_for(user, source):
    """Return the active import schedules of a source."""
    return PeriodicTask.objects.filter(
        task__iexact=f"Import from {source}",
        kwargs__contains=f'"user_id": {user.id},',
        enabled=True,
    )
