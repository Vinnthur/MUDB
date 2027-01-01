"""Send tracked movies and shows to Radarr and Sonarr (MUDB). Only ever adds."""

import logging

import requests

from app.providers import services

logger = logging.getLogger(__name__)


def _call(method, url, api_key, path, **kwargs):
    response = requests.request(
        method,
        f"{url.rstrip('/')}/api/v3/{path}",
        headers={"X-Api-Key": api_key},
        timeout=60,
        **kwargs,
    )
    response.raise_for_status()
    return response.json()


def _wanted(kind, user, *, collections):
    """Return {TMDB or TVDB id: title} of what the server should hold."""
    media_type = "movie" if kind == "radarr" else "tv"
    tracked = getattr(user, f"{media_type}_set").filter(item__source="tmdb")
    wanted = {}
    for media in tracked.select_related("item"):
        item = media.item
        if kind == "radarr" and not collections:
            wanted[int(item.media_id)] = item.title
            continue
        try:
            data = services.get_media_metadata(media_type, item.media_id, "tmdb")
        except Exception:
            logger.warning("No metadata for %s", item, exc_info=True)
            continue
        if kind == "sonarr":
            if data.get("tvdb_id"):
                wanted[int(data["tvdb_id"])] = item.title
            continue
        wanted[int(item.media_id)] = item.title
        for part in data.get("related", {}).get(data.get("collection_name"), []):
            wanted[int(part["media_id"])] = part["title"]
    return wanted


def _pick(options, choice, field):
    """Find the named option, or take the first when none is named."""
    return next((o for o in options if not choice or o[field] == choice), None)


def push(kind, url, api_key, user, options, *, dry_run):
    """Add what is missing on the server, without searching for downloads."""
    endpoint = "movie" if kind == "radarr" else "series"
    id_field = "tmdbId" if kind == "radarr" else "tvdbId"
    held = {e.get(id_field) for e in _call("GET", url, api_key, endpoint)}
    wanted = _wanted(kind, user, collections=options.get("collections"))
    missing = {key: title for key, title in wanted.items() if key not in held}
    if dry_run:
        names = ", ".join(sorted(missing.values())[:30])
        return f"Preview: {len(missing)} would be added. {names}"

    root = _pick(
        _call("GET", url, api_key, "rootfolder"), options.get("root"), "path"
    )
    profile = _pick(
        _call("GET", url, api_key, "qualityprofile"), options.get("profile"), "name"
    )
    if not root or not profile:
        return "Nothing added: root folder or quality profile not found."

    monitored = not options.get("unmonitored")
    added = failed = 0
    for key in missing:
        try:
            if kind == "radarr":
                entry = _call(
                    "GET", url, api_key, "movie/lookup/tmdb", params={"tmdbId": key}
                )
                extra = {"addOptions": {"searchForMovie": False}}
            else:
                entry = _call(
                    "GET", url, api_key, "series/lookup", params={"term": f"tvdb:{key}"}
                )[0]
                extra = {
                    "seasonFolder": True,
                    "addOptions": {
                        "searchForMissingEpisodes": False,
                        "monitor": "all" if monitored else "none",
                    },
                }
            entry.update(
                extra,
                rootFolderPath=root["path"],
                qualityProfileId=profile["id"],
                monitored=monitored,
            )
            _call("POST", url, api_key, endpoint, json=entry)
            added += 1
        except (requests.RequestException, IndexError, ValueError):
            logger.warning("Could not add %s to %s", key, kind, exc_info=True)
            failed += 1
    return f"Added {added} to {kind.title()}, failed {failed}."
