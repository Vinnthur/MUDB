"""Match Radarr and Sonarr titles by hand before importing (MUDB)."""

import requests
from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from app.models import Item
from app.providers import services
from integrations import tasks
from integrations.imports import arr, helpers


@require_GET
def search(request, kind):
    """Return TMDB results for the match picker."""
    if kind not in arr.KINDS:
        raise Http404
    query = request.GET.get("q", "").strip()
    results = []
    if query:
        results = services.search(arr.KINDS[kind][1], query, 1)["results"][:10]
    return JsonResponse({"results": results})


def _match(media_type, tmdb_id):
    if not tmdb_id:
        return None
    try:
        return services.get_media_metadata(media_type, str(tmdb_id), "tmdb")
    except Exception:
        return None


def review(request, kind):
    """List the server's titles so each can be matched, then import the ticked ones."""
    if kind not in arr.KINDS or request.user.is_demo:
        raise Http404
    saved = request.user.arrconnection_set.filter(kind=kind).first()
    if not saved:
        messages.error(request, _("Enter the server address and API key first."))
        return redirect("integrations")
    try:
        library = arr.fetch_library(kind, saved.url, helpers.decrypt(saved.token))
    except (requests.RequestException, ValueError):
        messages.error(request, _("Could not reach the server. Check the address and key."))
        return redirect("integrations")
    media_type = arr.KINDS[kind][1]
    matches = dict(
        request.user.arrmatch_set.filter(kind=kind).values_list("key", "tmdb_id")
    )

    if request.method == "POST":
        chosen = []
        for entry in library:
            key = entry["key"]
            if key not in request.POST.getlist("pick"):
                continue
            tmdb_id = request.POST.get(f"match-{key}", "")
            if not tmdb_id.isdigit():
                continue
            if tmdb_id != str(entry["tmdbId"]):
                request.user.arrmatch_set.update_or_create(
                    kind=kind, key=key, defaults={"tmdb_id": tmdb_id}
                )
                data = _match(media_type, tmdb_id) or {}
                entry.update(
                    tmdbId=int(tmdb_id),
                    title=data.get("title", entry["title"]),
                    images=[{"coverType": "poster", "remoteUrl": data.get("image")}],
                )
            else:
                request.user.arrmatch_set.filter(kind=kind, key=key).delete()
            chosen.append(entry)
        if chosen:
            tasks.import_arr_selected.delay(
                kind, chosen, request.user.id, watched=request.POST.get("watched") == "1"
            )
            messages.info(request, _("The import has been queued."))
        return redirect("integrations")

    query = request.GET.get("q", "")
    library = sorted(
        (e for e in library if query.lower() in e["title"].lower()),
        key=lambda e: e["title"].lower(),
    )
    page = Paginator(library, 25).get_page(request.GET.get("page"))
    tracked = set(
        Item.objects.filter(
            **{f"{media_type}__user": request.user}, source="tmdb", media_type=media_type
        ).values_list("media_id", flat=True)
    )
    for entry in page:
        entry["match_id"] = matches.get(entry["key"]) or entry["tmdbId"] or ""
        entry["match"] = _match(media_type, entry["match_id"])
        entry["tracked"] = str(entry["match_id"]) in tracked
    context = {"kind": kind, "page": page, "query": query, "saved": saved}
    return render(request, "integrations/arr_review.html", context)
