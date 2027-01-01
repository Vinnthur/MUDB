from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from app import hours
from app.models import Anime, Item, Movie
from users.models import User


class HoursTests(TestCase):
    @patch("app.providers.services.get_media_metadata")
    def test_anime_movies_count_as_movies_when_merged(self, metadata):
        cache.clear()
        user = User.objects.create_user(username="h", password="p", merge_anime=True)
        for model, kind, source in ((Movie, "movie", "tmdb"), (Anime, "anime", "mal")):
            item = Item.objects.create(
                media_id="1", source=source, media_type=kind, title="T", image="x"
            )
            model.objects.bulk_create(
                [model(item=item, user=user, status="Completed", progress=1)]
            )
        metadata.return_value = {"details": {"runtime": "1h 30m", "format": "Movie"}}
        with patch.object(hours.fetch_runtimes, "delay", hours.fetch_runtimes):
            hours.hours_watched(user, None, None)
        result = hours.hours_watched(user, None, None)
        self.assertEqual((result["categories"], result["total"]), (["Movies"], 3.0))
        self.client.force_login(user)
        self.assertContains(self.client.get(reverse("statistics")), "Hours watched")
