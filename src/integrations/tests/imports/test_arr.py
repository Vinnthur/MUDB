from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from app.models import Movie
from integrations.imports import arr
from users.models import User


class ArrTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="a", password="p", seasons_in_tv=True)
        self.client.force_login(self.user)

    @patch("requests.get")
    def test_radarr_import_never_overwrites(self, get):
        get.return_value.json.return_value = [{"tmdbId": 348, "title": "Alien", "images": []}]
        arr.import_library("radarr", "http://x", "k", self.user, watched=False)
        result = arr.import_library("radarr", "http://x", "k", self.user, watched=True)
        self.assertEqual(Movie.objects.get().status, "Planning")
        self.assertIn("already tracked 1", result)

    def test_pages_render(self):
        for name in ("episode_list", "movie_collections"):
            self.assertEqual(self.client.get(reverse(name, args=["a"])).status_code, 200)
        self.assertContains(self.client.get(reverse("integrations")), "Sonarr")

    @patch("integrations.tasks.import_arr.delay")
    def test_view_queues_import(self, delay):
        data = {"url": "http://x", "api_key": "secret", "watched": "1"}
        self.client.post(reverse("import_arr", args=["sonarr"]), data)
        self.assertTrue(delay.call_args.kwargs["watched"])
        self.assertNotIn("secret", delay.call_args.args)
