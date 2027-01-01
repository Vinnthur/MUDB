import logging

from celery import shared_task
from django.contrib.auth import get_user_model
from django.utils import translation
from django.utils.translation import gettext as _

import events
from app.mixins import disable_fetch_releases
from app.models import MediaTypes
from app.templatetags import app_tags
from app import extras
from integrations import arr_push, simkl_sync
from app.models import ItemOrigin
from integrations.imports import (
    anilist,
    arr,
    goodreads,
    helpers,
    hltb,
    imdb,
    kitsu,
    mal,
    netflix,
    simkl,
    steam,
    trakt,
    yamtrack,
)

logger = logging.getLogger(__name__)
ERROR_TITLE = "\n\n\n Couldn't import the following media: \n\n"


def format_media_type_display(count, media_type):
    """Format media type display with proper pluralization."""
    if count == 0:
        return None
    if count == 1:
        return f"{count} {dict(MediaTypes.choices).get(media_type, media_type)}"
    return f"{count} {app_tags.media_type_readable_plural(media_type)}"


def format_import_message(imported_counts, warning_messages=None):
    """Format the import result message based on counts and warnings."""
    parts = [
        format_media_type_display(count, media_type)
        for media_type, count in imported_counts.items()
    ]
    parts = [p for p in parts if p is not None]

    if not parts:
        info_message = _("No media was imported.")
    else:
        info_message = _("Imported %(media_list)s.") % {
            "media_list": helpers.join_with_commas_and(parts)
        }

    if warning_messages:
        return f"{info_message} {ERROR_TITLE} {warning_messages}"
    return info_message


def import_media(
    importer_func,
    identifier,
    user_id,
    mode,
    oauth_username=None,
    **kwargs,
):
    """Handle the import process for different media services."""
    user = get_user_model().objects.get(id=user_id)

    # Celery tasks run outside a request, so build the warnings, errors and
    # summary in the user's language instead of LANGUAGE_CODE
    before = set(extras.tracked_items(user).values_list("id", flat=True))
    with translation.override(user.language):
        with disable_fetch_releases():
            if oauth_username is None:
                imported_counts, warnings = importer_func(
                    identifier,
                    user,
                    mode,
                    **kwargs,
                )
            else:
                imported_counts, warnings = importer_func(
                    identifier,
                    user,
                    mode,
                    username=oauth_username,
                    **kwargs,
                )

        events.tasks.reload_calendar.delay()
        source = importer_func.__module__.rsplit(".", 1)[-1]
        source = "csv" if source == "yamtrack" else source
        ItemOrigin.objects.bulk_create(
            ItemOrigin(user=user, item=item, source=source, title=item.title)
            for item in extras.tracked_items(user).exclude(id__in=before)
        )

        return format_import_message(imported_counts, warnings)


@shared_task(name="Import from Trakt")
def import_trakt(
    user_id, mode, token=None, file=None, username=None, redirect_uri=None
):
    """Celery task for importing media data from Trakt.

    Can import using OAuth (token provided), public username, or the contents of
    an export archive downloaded from the Trakt website.
    """
    return import_media(
        trakt.importer,
        token,
        user_id,
        mode,
        username,
        redirect_uri=redirect_uri,
        file=file,
    )


@shared_task(name="Import from SIMKL")
def import_simkl(user_id, mode="new", direction="pull", **_kwargs):
    """Celery task for syncing with Simkl."""
    user = get_user_model().objects.get(id=user_id)
    if direction == "pull" and user.simkl_refresh:
        token = simkl_sync.token_request(
            grant_type="refresh_token",
            refresh_token=helpers.decrypt(user.simkl_refresh),
        )["access_token"]
        return import_media(simkl.importer, helpers.encrypt(token), user_id, mode)
    return simkl_sync.run(user, direction)


@shared_task(name="Import from MyAnimeList")
def import_mal(username, user_id, mode):
    """Celery task for importing anime and manga data from MyAnimeList."""
    return import_media(mal.importer, username, user_id, mode)


@shared_task(name="Import from AniList")
def import_anilist(user_id, mode, token=None, username=None):
    """Celery task for importing media data from AniList."""
    return import_media(anilist.importer, token, user_id, mode, username)


@shared_task(name="Import from Kitsu")
def import_kitsu(username, user_id, mode):
    """Celery task for importing anime and manga data from Kitsu."""
    return import_media(kitsu.importer, username, user_id, mode)


@shared_task(name="Import from MUDB")
def import_yamtrack(file, user_id, mode):
    """Celery task for importing media data from MUDB."""
    return import_media(yamtrack.importer, file, user_id, mode)


@shared_task(name="Import from HowLongToBeat")
def import_hltb(file, user_id, mode):
    """Celery task for importing media data from HowLongToBeat."""
    return import_media(hltb.importer, file, user_id, mode)


@shared_task(name="Import from Steam")
def import_steam(username, user_id, mode):
    """Celery task for importing game data from Steam."""
    return import_media(steam.importer, username, user_id, mode)


@shared_task(name="Import from IMDB")
def import_imdb(file, user_id, mode):
    """Celery task for importing media data from IMDB."""
    return import_media(imdb.importer, file, user_id, mode)


@shared_task(name="Import from GoodReads")
def import_goodreads(file, user_id, mode):
    """Celery task for importing media data from GoodReads."""
    return import_media(goodreads.importer, file, user_id, mode)


@shared_task(name="Import from Netflix")
def import_netflix(file, user_id, mode):
    """Celery task for importing the Netflix watch history."""
    return import_media(netflix.importer, file, user_id, mode)


@shared_task(name="Import from Radarr or Sonarr")
def import_arr(kind, url, token, user_id, *, watched):
    """Celery task for importing a Radarr or Sonarr library."""
    user = get_user_model().objects.get(id=user_id)
    return arr.import_library(kind, url, helpers.decrypt(token), user, watched=watched)


@shared_task(name="Manual import from Radarr or Sonarr")
def import_arr_selected(kind, entries, user_id, *, watched):
    """Celery task for importing the titles the user matched by hand."""
    user = get_user_model().objects.get(id=user_id)
    return arr.import_entries(kind, entries, user, watched=watched)


@shared_task(name="Push to Radarr or Sonarr")
def push_arr(kind, url, token, user_id, options):
    """Celery task for adding tracked titles to Radarr or Sonarr."""
    user = get_user_model().objects.get(id=user_id)
    key = helpers.decrypt(token)
    return arr_push.push(kind, url, key, user, options, dry_run=False)


def _run_arr(kind, user_id, direction, options):
    """Run a scheduled pull or push with the saved connection."""
    user = get_user_model().objects.get(id=user_id)
    saved = user.arrconnection_set.get(kind=kind)
    key = helpers.decrypt(saved.token)
    messages = []
    if direction in ("push", "two-way"):
        messages.append(
            arr_push.push(kind, saved.url, key, user, options, dry_run=False)
        )
    if direction in ("pull", "two-way"):
        messages.append(
            arr.import_library(kind, saved.url, key, user, watched=saved.watched)
        )
    return " ".join(messages)


@shared_task(name="Import from Radarr")
def schedule_radarr(user_id, direction, options, **_kwargs):
    """Scheduled Radarr sync."""
    return _run_arr("radarr", user_id, direction, options)


@shared_task(name="Import from Sonarr")
def schedule_sonarr(user_id, direction, options, **_kwargs):
    """Scheduled Sonarr sync."""
    return _run_arr("sonarr", user_id, direction, options)
