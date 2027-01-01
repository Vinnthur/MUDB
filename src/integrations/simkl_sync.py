"""Simkl AUTH V2 sign-in, push and two-way sync (MUDB). Nothing is ever deleted."""

import base64
import hashlib
import secrets
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.utils.dateparse import parse_datetime

from app.models import TV, Anime, Episode, Movie, Status
from integrations.imports import helpers, simkl

API = "https://api.simkl.com"
PARAMS = {"app-name": "mudb", "app-version": "1.0"}
TO_SIMKL = {
    "Planning": "plantowatch",
    "In progress": "watching",
    "Paused": "hold",
    "Dropped": "dropped",
    "Completed": "completed",
}
FROM_SIMKL = {value: key for key, value in TO_SIMKL.items()}


def authorize_url(redirect_uri, state):
    """Return the consent page address and the PKCE secret to keep."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    query = {
        "response_type": "code",
        "client_id": settings.SIMKL_V2_ID,
        "redirect_uri": redirect_uri,
        "scope": "media:read media:write",
        "state": state,
        "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
        "code_challenge_method": "S256",
        **PARAMS,
    }
    return f"https://simkl.com/oauth2/authorize?{urlencode(query)}", verifier


def token_request(**data):
    """Exchange a code or refresh token."""
    data |= {
        "client_id": settings.SIMKL_V2_ID,
        "client_secret": settings.SIMKL_V2_SECRET,
    }
    response = requests.post(
        f"{API}/oauth2/token",
        data=data,
        params={"client_id": settings.SIMKL_V2_ID, **PARAMS},
        headers={"User-Agent": "mudb/1.0"},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def _call(method, token, path, **kwargs):
    params = {"client_id": settings.SIMKL_V2_ID, **PARAMS, **kwargs.pop("params", {})}
    response = requests.request(
        method,
        f"{API}{path}",
        params=params,
        headers={"Authorization": f"Bearer {token}", "User-Agent": "mudb/1.0"},
        timeout=120,
        **kwargs,
    )
    response.raise_for_status()
    return response.json()


def _remote(data):
    """Index Simkl's library by (kind, id)."""
    index = {}
    for section, key, id_name, kind in (
        ("movies", "movie", "tmdb", "movie"),
        ("shows", "show", "tmdb", "tv"),
        ("anime", "show", "mal", "anime"),
    ):
        for entry in (data or {}).get(section, []):
            media_id = entry[key]["ids"].get(id_name)
            if media_id:
                index[kind, str(media_id)] = entry
    return index


def _changed_at(entry):
    times = [
        parse_datetime(entry[name])
        for name in ("user_rated_at", "last_watched_at", "added_to_watchlist_at")
        if entry.get(name)
    ]
    return max(times, default=None)


def _watched_episodes(entry):
    return {
        (season["number"], episode["number"])
        for season in entry.get("seasons", [])
        for episode in season.get("episodes", [])
    }


def _local(user):
    for kind, model, source in (
        ("movie", Movie, "tmdb"),
        ("tv", TV, "tmdb"),
        ("anime", Anime, "mal"),
    ):
        rows = model.objects.filter(user=user, item__source=source)
        # Oldest first, so that the latest repeat entry wins
        latest = {m.item.media_id: m for m in rows.select_related("item").order_by("id")}
        for media_id, media in latest.items():
            yield kind, str(media_id), media


def plan(user, data, *, two_way):
    """Work out what to send to Simkl and what to change here."""
    remote = _remote(data)
    history = {"movies": [], "shows": []}
    statuses = {"movies": [], "shows": []}
    ratings = {"movies": [], "shows": []}
    local_changes = []

    for kind, media_id, media in _local(user):
        entry = remote.get((kind, media_id))
        ids = {"mal" if kind == "anime" else "tmdb": int(media_id)}
        group = "movies" if kind == "movie" else "shows"
        theirs_newer = False
        if two_way and entry:
            last = media.history.order_by("-history_date").first()
            when = _changed_at(entry)
            theirs_newer = bool(last and when and when > last.history_date)

        score = None if media.score is None else round(float(media.score))
        rating = entry.get("user_rating") if entry else None
        status = FROM_SIMKL.get(entry.get("status")) if entry else None
        if theirs_newer:
            changes = {}
            if rating and rating != score:
                changes["score"] = rating
            # Completing a show here would invent episodes, so pull brings those
            if status and status != media.status and (kind != "tv" or status != "Completed"):
                changes["status"] = status
            if changes:
                local_changes.append((media, changes))
        elif score and score != rating:
            ratings[group].append({"ids": ids, "rating": score})

        completed = media.status == Status.COMPLETED.value
        if kind == "movie" and completed and status != "Completed":
            watched = {"watched_at": media.end_date.isoformat()} if media.end_date else {}
            history["movies"].append({"ids": ids, **watched})
        elif kind == "tv":
            seen = _watched_episodes(entry or {})
            seasons = {}
            episodes = Episode.objects.filter(related_season__related_tv=media)
            for episode in episodes.select_related("item"):
                number = (episode.item.season_number, episode.item.episode_number)
                if number in seen:
                    continue
                watched = {"number": number[1]}
                if episode.end_date:
                    watched["watched_at"] = episode.end_date.isoformat()
                seasons.setdefault(number[0], {})[number[1]] = watched
            if seasons:
                history["shows"].append(
                    {
                        "ids": ids,
                        "seasons": [
                            {"number": n, "episodes": list(e.values())}
                            for n, e in seasons.items()
                        ],
                    }
                )
        elif kind == "anime":
            done = (entry or {}).get("watched_episodes_count", 0)
            if media.progress > done:
                numbers = range(done + 1, media.progress + 1)
                history["shows"].append(
                    {"ids": ids, "episodes": [{"number": n} for n in numbers]}
                )

        # Watch history already moves completed and started titles
        wanted = TO_SIMKL[media.status]
        # Never move a finished or started title backwards on Simkl
        backwards = status == "Completed" or (wanted == "plantowatch" and status)
        if not (theirs_newer or completed or backwards) and status != media.status:
            statuses[group].append({"ids": ids, "to": wanted})

    return {
        "/sync/history": history,
        "/sync/add-to-list": statuses,
        "/sync/ratings": ratings,
    }, local_changes


def run(user, direction):
    """Run a preview, push or two-way sync, or a plain pull."""
    if not user.simkl_refresh:
        return "Connect Simkl again first."
    token = token_request(
        grant_type="refresh_token", refresh_token=helpers.decrypt(user.simkl_refresh)
    )["access_token"]
    if direction == "pull":
        return simkl.importer(helpers.encrypt(token), user, "new")

    data = _call(
        "GET",
        token,
        "/sync/all-items/",
        params={"extended": "full", "episode_watched_at": "yes"},
    )
    uploads, local_changes = plan(user, data, two_way=direction != "push")
    counts = ", ".join(
        f"{sum(map(len, body.values()))} {path.rsplit('/', 1)[1]}"
        for path, body in uploads.items()
    )
    if direction == "preview":
        return (
            f"Preview, nothing changed. To send: {counts}. "
            f"A two-way run would change {len(local_changes)} titles here."
        )

    for path, body in uploads.items():
        if any(body.values()):
            _call("POST", token, path, json=body)
    if direction == "two-way":
        for media, changes in local_changes:
            for name, value in changes.items():
                setattr(media, name, value)
            media.save()
        simkl.importer(helpers.encrypt(token), user, "new")
    return f"Sent to Simkl: {counts}. Changed here: {len(local_changes)}."
