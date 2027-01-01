"""Contains views for importing and exporting media data from various sources."""

import json
import logging
import secrets
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import ObjectDoesNotExist
from django.http import HttpResponse, StreamingHttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

import users
from app import helpers as app_helpers
from integrations import arr_push, simkl_sync
from integrations import exports, tasks
from integrations.imports import anilist, helpers, simkl, trakt
from integrations.webhooks import emby, jellyfin, plex

logger = logging.getLogger(__name__)


@require_POST
def trakt_oauth(request):
    """View for initiating Trakt OAuth2 authorization flow."""
    try:
        trakt.check_client_id()
    except helpers.MediaImportError as error:
        messages.error(request, str(error))
        return redirect("import_data")

    redirect_uri = app_helpers.build_absolute_app_url(
        request,
        reverse("import_trakt_private"),
    )
    url = "https://auth.trakt.tv/oauth/authorize"
    state = {
        "mode": request.POST["mode"],
        "frequency": request.POST["frequency"],
        "time": request.POST["time"],
        "redirect_uri": redirect_uri,
    }
    code_verifier, code_challenge = trakt.generate_pkce_pair()
    state["code_verifier"] = code_verifier
    state_token = secrets.token_urlsafe(32)
    request.session[state_token] = state
    return redirect(
        f"{url}?{
            urlencode(
                {
                    'client_id': settings.TRAKT_API,
                    'redirect_uri': redirect_uri,
                    'response_type': 'code',
                    'state': state_token,
                    'code_challenge': code_challenge,
                    'code_challenge_method': 'S256',
                }
            )
        }",
    )


@require_GET
def import_trakt_private(request):
    """View for handling Trakt OAuth2 callback and scheduling private import."""
    state_token = request.GET.get("state")
    state = request.session.get(state_token)
    if not state:
        messages.error(request, _("Invalid or expired Trakt authorization request."))
        return redirect("import_data")

    if not request.GET.get("code"):
        messages.error(request, _("Trakt authorization failed."))
        return redirect("import_data")

    redirect_uri = state.get("redirect_uri") or app_helpers.build_absolute_app_url(
        request,
        reverse("import_trakt_private"),
    )
    oauth_callback = trakt.handle_oauth_callback(
        request,
        redirect_uri=redirect_uri,
        code_verifier=state.get("code_verifier"),
    )
    enc_token = helpers.encrypt(oauth_callback["refresh_token"])

    frequency = state["frequency"]
    mode = state["mode"]
    import_time = state["time"]

    if frequency == "once":
        tasks.import_trakt.delay(
            token=enc_token,
            user_id=request.user.id,
            mode=mode,
            username=oauth_callback["username"],
            redirect_uri=redirect_uri,
        )
        messages.info(
            request, _("The task to import media from Trakt has been queued.")
        )
    else:
        helpers.create_import_schedule(
            oauth_callback["username"],
            request,
            mode,
            frequency,
            import_time,
            "Trakt",
            task_kwargs={"token": enc_token, "redirect_uri": redirect_uri},
        )
    request.session.pop(state_token, None)
    return redirect("import_data")


@require_POST
def import_trakt_public(request):
    """View for importing Trakt data using public username."""
    username = request.POST.get("user")
    if not username:
        messages.error(request, _("Trakt username is required."))
        return redirect("import_data")

    try:
        trakt.check_client_id()
    except helpers.MediaImportError as error:
        messages.error(request, str(error))
        return redirect("import_data")

    mode = request.POST["mode"]
    frequency = request.POST["frequency"]
    import_time = request.POST["time"]

    if frequency == "once":
        tasks.import_trakt.delay(
            user_id=request.user.id,
            mode=mode,
            username=username,
        )
        messages.info(
            request, _("The task to import media from Trakt has been queued.")
        )
    else:
        helpers.create_import_schedule(
            username=username,
            request=request,
            mode=mode,
            frequency=frequency,
            import_time=import_time,
            source="Trakt",
        )
    return redirect("import_data")


@require_POST
def import_trakt_export(request):
    """View for importing Trakt data from an exported zip file."""
    file = request.FILES.get("trakt_export_zip")

    if not file:
        messages.error(request, _("Trakt export zip file is required."))
        return redirect("import_data")

    mode = request.POST["mode"]
    tasks.import_trakt.delay(
        user_id=request.user.id,
        mode=mode,
        file=file,
    )
    messages.info(
        request,
        _("The task to import media from Trakt export file has been queued."),
    )
    return redirect("import_data")


@require_POST
def simkl_oauth(request):
    """Send the user to Simkl to authorise MUDB."""
    if not settings.SIMKL_V2_ID or not settings.SIMKL_V2_SECRET:
        messages.error(request, _("Set SIMKL_V2_ID and SIMKL_V2_SECRET first."))
        return redirect("import_data")
    redirect_uri = app_helpers.build_absolute_app_url(
        request, reverse("import_simkl_private")
    )
    state = secrets.token_urlsafe(32)
    url, verifier = simkl_sync.authorize_url(redirect_uri, state)
    request.session[state] = {
        "verifier": verifier,
        "redirect_uri": redirect_uri,
        **{k: request.POST.get(k, "") for k in ("mode", "frequency", "time")},
        "direction": request.POST.get("direction", "pull"),
    }
    return redirect(url)


@require_GET
def import_simkl_private(request):
    """Store the Simkl sign-in, then run or schedule what was chosen."""
    chosen = request.session.pop(request.GET.get("state", ""), None)
    if not chosen or "code" not in request.GET:
        messages.error(request, _("Simkl sign-in was cancelled or expired."))
        return redirect("import_data")
    try:
        tokens = simkl_sync.token_request(
            grant_type="authorization_code",
            code=request.GET["code"],
            code_verifier=chosen["verifier"],
            redirect_uri=chosen["redirect_uri"],
        )
        request.user.simkl_refresh = helpers.encrypt(tokens["refresh_token"])
        request.user.save(update_fields=["simkl_refresh"])
        direction, mode = chosen["direction"], chosen["mode"] or "new"
        if direction == "preview":
            messages.info(request, simkl_sync.run(request.user, direction))
        elif chosen["frequency"] in ("", "once"):
            tasks.import_simkl.delay(
                user_id=request.user.id, mode=mode, direction=direction
            )
            messages.info(request, _("The Simkl task has been queued."))
        else:
            helpers.create_import_schedule(
                request.user.username,
                request,
                mode,
                chosen["frequency"],
                chosen["time"],
                "SIMKL",
                task_kwargs={"direction": direction},
            )
    except (requests.RequestException, KeyError):
        messages.error(request, _("Simkl did not accept the request. Check the keys."))
    return redirect("import_data")


@require_POST
def import_mal(request):
    """View for importing anime and manga data from MyAnimeList."""
    username = request.POST.get("user")
    if not username:
        messages.error(request, _("MyAnimeList username is required."))
        return redirect("import_data")

    mode = request.POST["mode"]
    frequency = request.POST["frequency"]

    if frequency == "once":
        tasks.import_mal.delay(username=username, user_id=request.user.id, mode=mode)
        messages.info(
            request,
            _("The task to import media from MyAnimeList has been queued."),
        )
    else:
        import_time = request.POST["time"]
        helpers.create_import_schedule(
            username,
            request,
            mode,
            frequency,
            import_time,
            "MyAnimeList",
        )
    return redirect("import_data")


@require_POST
def anilist_oauth(request):
    """Initiate AniList OAuth flow."""
    redirect_uri = app_helpers.build_absolute_app_url(
        request,
        reverse("import_anilist_private"),
    )
    url = "https://anilist.co/api/v2/oauth/authorize"
    state = {
        "mode": request.POST["mode"],
        "frequency": request.POST["frequency"],
        "time": request.POST["time"],
    }

    state_token = secrets.token_urlsafe(32)
    request.session[state_token] = state

    return redirect(
        f"{url}?{
            urlencode(
                {
                    'client_id': settings.ANILIST_ID,
                    'redirect_uri': redirect_uri,
                    'response_type': 'code',
                    'state': state_token,
                }
            )
        }",
    )


@require_GET
def import_anilist_private(request):
    """View for getting the AniList OAuth2 token."""
    oauth_callback = anilist.get_token(request)
    enc_token = helpers.encrypt(oauth_callback["access_token"])
    state_token = request.GET["state"]
    username = oauth_callback["username"]

    if not username:
        messages.error(request, _("AniList username is required."))
        return redirect("import_data")

    frequency = request.session[state_token]["frequency"]
    mode = request.session[state_token]["mode"]
    import_time = request.session[state_token]["time"]

    if frequency == "once":
        tasks.import_anilist.delay(
            user_id=request.user.id,
            mode=mode,
            username=username,
            token=enc_token,
        )
        messages.info(request, _("AniList import queued."))
    else:
        helpers.create_import_schedule(
            username=username,
            request=request,
            mode=mode,
            frequency=frequency,
            import_time=import_time,
            source="AniList",
            task_kwargs={"token": enc_token},
        )
    return redirect("import_data")


@require_POST
def import_anilist_public(request):
    """View for importing anime and manga data from AniList."""
    username = request.POST.get("user")
    if not username:
        messages.error(request, _("AniList username is required."))
        return redirect("import_data")

    mode = request.POST["mode"]
    frequency = request.POST["frequency"]
    import_time = request.POST["time"]

    if frequency == "once":
        tasks.import_anilist.delay(
            user_id=request.user.id,
            mode=mode,
            username=username,
        )
        messages.info(request, _("AniList import queued."))
    else:
        helpers.create_import_schedule(
            username=username,
            request=request,
            mode=mode,
            frequency=frequency,
            import_time=import_time,
            source="AniList",
        )
    return redirect("import_data")


@require_POST
def import_kitsu(request):
    """View for importing anime and manga data from Kitsu by user ID."""
    kitsu_id = request.POST.get("user")
    if not kitsu_id:
        messages.error(request, _("Kitsu user ID is required."))
        return redirect("import_data")

    mode = request.POST["mode"]
    frequency = request.POST["frequency"]

    if frequency == "once":
        tasks.import_kitsu.delay(username=kitsu_id, user_id=request.user.id, mode=mode)
        messages.info(
            request, _("The task to import media from Kitsu has been queued.")
        )
    else:
        import_time = request.POST["time"]
        helpers.create_import_schedule(
            kitsu_id,
            request,
            mode,
            frequency,
            import_time,
            "Kitsu",
        )
    return redirect("import_data")


@require_POST
def import_yamtrack(request):
    """View for importing anime and manga data from MUDB CSV."""
    file = request.FILES.get("yamtrack_csv")

    if not file:
        messages.error(request, _("MUDB CSV file is required."))
        return redirect("import_data")

    mode = request.POST["mode"]
    tasks.import_yamtrack.delay(
        file=request.FILES["yamtrack_csv"],
        user_id=request.user.id,
        mode=mode,
    )
    messages.info(
        request,
        _("The task to import media from MUDB CSV file has been queued."),
    )
    return redirect("import_data")


@require_POST
def import_hltb(request):
    """View for importing game date from HowLongToBeat."""
    file = request.FILES.get("hltb_csv")

    if not file:
        messages.error(request, _("HowLongToBeat CSV file is required."))
        return redirect("import_data")

    mode = request.POST["mode"]
    tasks.import_hltb.delay(
        file=request.FILES["hltb_csv"],
        user_id=request.user.id,
        mode=mode,
    )
    messages.info(
        request,
        _("The task to import media from HowLongToBeat CSV file has been queued."),
    )
    return redirect("import_data")


@require_POST
def import_steam(request):
    """View for importing game data from Steam."""
    steam_id = request.POST.get("user")
    if not steam_id:
        messages.error(request, _("Steam ID is required."))
        return redirect("import_data")

    mode = request.POST["mode"]
    frequency = request.POST["frequency"]

    if frequency == "once":
        tasks.import_steam.delay(username=steam_id, user_id=request.user.id, mode=mode)
        messages.info(
            request, _("The task to import media from Steam has been queued.")
        )
    else:
        import_time = request.POST["time"]
        helpers.create_import_schedule(
            steam_id,
            request,
            mode,
            frequency,
            import_time,
            "Steam",
        )
    return redirect("import_data")


def import_imdb(request):
    """View for importing data from IMDB."""
    file = request.FILES.get("imdb_csv")

    if not file:
        messages.error(request, _("IMDB CSV file is required."))
        return redirect("import_data")

    mode = request.POST["mode"]
    tasks.import_imdb.delay(
        file=request.FILES["imdb_csv"],
        user_id=request.user.id,
        mode=mode,
    )
    messages.info(
        request,
        _("The task to import media from IMDB CSV file has been queued."),
    )
    return redirect("import_data")


@require_POST
def import_goodreads(request):
    """View for importing books data from GoodReads CSV."""
    file = request.FILES.get("goodreads_csv")

    if not file:
        messages.error(request, _("GoodReads CSV file is required."))
        return redirect("import_data")

    mode = request.POST["mode"]
    tasks.import_goodreads.delay(
        file=request.FILES["goodreads_csv"],
        user_id=request.user.id,
        mode=mode,
    )
    messages.info(
        request,
        _("The task to import media from GoodReads CSV file has been queued."),
    )
    return redirect("import_data")


@require_POST
def import_netflix(request):
    """View for importing the Netflix watch history CSV."""
    file = request.FILES.get("netflix_csv")

    if not file:
        messages.error(request, _("Netflix watch history CSV file is required."))
        return redirect("import_data")

    mode = request.POST["mode"]
    tasks.import_netflix.delay(
        file=request.FILES["netflix_csv"],
        user_id=request.user.id,
        mode=mode,
    )
    messages.info(
        request,
        _(
            "The task to import media from the Netflix watch history CSV"
            " has been queued."
        ),
    )
    return redirect("import_data")


@require_GET
def export_csv(request):
    """View for exporting all media data to a CSV file."""
    now = timezone.localtime()
    response = StreamingHttpResponse(
        streaming_content=exports.generate_rows(request.user),
        content_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="yamtrack_{now}.csv"'},
    )
    logger.info("User %s started CSV export", request.user.username)
    return response


@login_not_required
@csrf_exempt
@require_POST
def jellyfin_webhook(request, token):
    """Handle Jellyfin webhook notifications for media playback."""
    try:
        user = users.models.User.objects.get(token=token)
    except ObjectDoesNotExist:
        logger.warning(
            "Could not process Jellyfin webhook: Invalid token: %s",
            token,
        )
        return HttpResponse(status=401)

    # Attach User instance so history_user_id is populated
    request.user = user
    data = request.body
    if not data:
        logger.warning("Missing payload in Jellyfin webhook request")
        return HttpResponse("Missing payload", status=400)

    try:
        payload = json.loads(data, strict=False)
    except json.JSONDecodeError as exc:
        logger.warning("Invalid JSON in Jellyfin webhook request: %s", exc)
        return HttpResponse("Invalid JSON payload", status=400)

    processor = jellyfin.JellyfinWebhookProcessor()
    processor.process_payload(payload, user)
    return HttpResponse(status=200)


@login_not_required
@csrf_exempt
@require_POST
def plex_webhook(request, token):
    """Handle Plex webhook notifications for media playback."""
    try:
        user = users.models.User.objects.get(token=token)
    except ObjectDoesNotExist:
        logger.warning(
            "Could not process Plex webhook: Invalid token: %s",
            token,
        )
        return HttpResponse(status=401)

    # Attach User instance so history_user_id is populated
    request.user = user

    # https://support.plex.tv/hc/en-us/articles/115002267687-Webhooks
    # As stated above, the payload is sent in JSON format inside a multipart
    # HTTP POST request. For the media.play and media.rate events, a second part of
    # the POST request contains a JPEG thumbnail for the media.

    data = request.POST.get("payload")
    if not data:
        logger.warning("Missing payload in Plex webhook request")
        return HttpResponse(_("Missing payload"), status=400)

    try:
        payload = json.loads(data, strict=False)
    except json.JSONDecodeError as exc:
        logger.warning("Invalid JSON in Plex webhook request: %s", exc)
        return HttpResponse("Invalid JSON payload", status=400)

    processor = plex.PlexWebhookProcessor()
    processor.process_payload(payload, user)
    return HttpResponse(status=200)


@login_not_required
@csrf_exempt
@require_POST
def emby_webhook(request, token):
    """Handle Emby webhook notifications for media playback."""
    try:
        user = users.models.User.objects.get(token=token)
    except ObjectDoesNotExist:
        logger.warning(
            "Could not process Emby webhook: Invalid token: %s",
            token,
        )
        return HttpResponse(status=401)

    # Attach User instance so history_user_id is populated
    request.user = user

    # The payload is sent in JSON format inside a multipart
    # HTTP POST request.

    data = request.POST.get("data")
    if not data:
        logger.warning("Missing payload in Emby webhook request")
        return HttpResponse(_("Missing payload"), status=400)

    try:
        payload = json.loads(data, strict=False)
    except json.JSONDecodeError as exc:
        logger.warning("Invalid JSON in Emby webhook request: %s", exc)
        return HttpResponse("Invalid JSON payload", status=400)

    processor = emby.EmbyWebhookProcessor()
    processor.process_payload(payload, user)
    return HttpResponse(status=200)


@require_POST
def import_arr(request, kind):
    """Queue an import from Radarr or Sonarr."""
    url = request.POST.get("url", "").strip()
    api_key = request.POST.get("api_key", "").strip()
    saved = request.user.arrconnection_set.filter(kind=kind).first()
    # Only reuse the saved key for the server it was saved for
    if not api_key and saved and saved.url == url:
        api_key = helpers.decrypt(saved.token)
    if request.user.is_demo or kind not in ("radarr", "sonarr"):
        messages.error(request, _("This import is not available."))
    elif not url.startswith(("http://", "https://")) or not api_key:
        messages.error(request, _("A server URL and API key are required."))
    else:
        watched = request.POST.get("watched") == "1"
        token = helpers.encrypt(api_key)
        request.user.arrconnection_set.update_or_create(
            kind=kind,
            defaults={"url": url, "token": token, "watched": watched},
        )
        if "manual" in request.POST:
            return redirect("arr_review", kind=kind)
        direction = request.POST.get("direction", "pull")
        options = {
            "unmonitored": "unmonitored" in request.POST,
            "collections": "collections" in request.POST,
            "root": request.POST.get("root", "").strip(),
            "profile": request.POST.get("profile", "").strip(),
        }
        if direction == "preview":
            try:
                messages.info(
                    request,
                    arr_push.push(
                        kind, url, api_key, request.user, options, dry_run=True
                    ),
                )
            except (requests.RequestException, ValueError):
                messages.error(request, _("Could not reach the server."))
            return redirect("import_data")
        frequency = request.POST.get("frequency", "once")
        if frequency != "once":
            helpers.create_import_schedule(
                request.user.username,
                request,
                "new",
                frequency,
                request.POST.get("time", ""),
                kind.title(),
                task_kwargs={"direction": direction, "options": options},
            )
            return redirect("import_data")
        if direction in ("push", "two-way"):
            tasks.push_arr.delay(kind, url, token, request.user.id, options)
            messages.info(request, _("The push has been queued."))
        if direction == "push":
            return redirect("import_data")
        tasks.import_arr.delay(
            kind,
            url,
            token,
            request.user.id,
            watched=watched,
        )
        messages.info(request, _("The import has been queued."))
    return redirect("import_data")
