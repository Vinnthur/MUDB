from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from app.models import Anime, Item, Movie
from app.templatetags.mudb_tags import page_tabs, sidebar_entries
from users.models import User


def metadata(media_type, media_id, source, *args):
    if media_type == "anime":
        return {"details": {"format": "Movie"}, "max_progress": 1}
    part = {"media_id": 1, "media_type": "movie", "source": "tmdb", "title": "A", "image": "x"}
    return {"collection_name": "Saga", "related": {"Saga": [part]}, "max_progress": 1}


@patch("app.providers.services.get_media_metadata", side_effect=metadata)
class GroupingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="u", password="p", merge_anime=True)
        self.client.force_login(self.user)
        for model, kind, source, title in (
            (Movie, "movie", "tmdb", "Alpha"),
            (Anime, "anime", "mal", "Spirited"),
        ):
            item = Item.objects.create(
                media_id="1", source=source, media_type=kind, title=title, image="x"
            )
            model.objects.bulk_create([model(item=item, user=self.user, status="Completed")])

    def test_anime_movie_listed_with_movies(self, _):
        for sort in ("title", "score", "start_date", "end_date", "progress"):
            response = self.client.get(reverse("medialist", args=["u", "movie"]), {"sort": sort})
            self.assertContains(response, "Spirited")
        response = self.client.get(reverse("medialist", args=["u", "tv"]))
        self.assertNotContains(response, "Spirited")

    def test_collections(self, _):
        response = self.client.get(reverse("movie_collections", args=["u"]))
        self.assertContains(response, "Saga")


class NavigationTests(TestCase):
    def test_every_option(self):
        user = User.objects.create_user(
            username="n", password="p", tv_label="Shows", merge_manga=True,
            collections_in_sidebar=True, seasons_in_tv=True,
            boardgames_in_games=True, comics_in_books=True, manga_in_books=True,
        )
        self.client.force_login(user)
        for kind in ("tv", "season", "game", "boardgame", "book", "comic"):
            response = self.client.get(reverse("medialist", args=["n", kind]))
            self.assertContains(response, "Shows")
        entries = [e["media_type"] for e in sidebar_entries(user)]
        self.assertIn("collections", entries)
        for hidden in ("season", "boardgame", "comic", "manga"):
            self.assertNotIn(hidden, entries)
        tabs = [t["media_type"] for t in page_tabs(user, "comic")]
        self.assertEqual(tabs, ["book", "comic"])
