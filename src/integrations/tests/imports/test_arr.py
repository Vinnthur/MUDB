from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from app.models import Movie
from integrations.imports import arr, helpers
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


class ManualImportTests(TestCase):
    @patch("integrations.arr_review.tasks.import_arr_selected.delay")
    @patch("app.providers.services.get_media_metadata")
    @patch("requests.get")
    def test_picked_match_is_used_and_remembered(self, get, metadata, delay):
        user = User.objects.create_user(username="m", password="p")
        self.client.force_login(user)
        user.arrconnection_set.create(kind="sonarr", url="http://x", token=helpers.encrypt("k"))
        get.return_value.json.return_value = [{"tvdbId": 5, "tmdbId": 1, "title": "Show"}]
        metadata.return_value = {"title": "Right", "image": "http://i/p.jpg"}
        url = reverse("arr_review", args=["sonarr"])
        self.assertContains(self.client.get(url), "Show")
        self.client.post(url, {"pick": ["5"], "match-5": "2", "watched": "0"})
        self.assertEqual(delay.call_args.args[1][0]["tmdbId"], 2)
        self.assertEqual(user.arrmatch_set.get().tmdb_id, 2)

    @patch("integrations.tasks.import_arr.delay")
    def test_manual_button_saves_without_importing(self, delay):
        user = User.objects.create_user(username="n", password="p")
        self.client.force_login(user)
        data = {"url": "http://x", "api_key": "k", "manual": "1"}
        response = self.client.post(reverse("import_arr", args=["sonarr"]), data)
        self.assertEqual(response.url, reverse("arr_review", args=["sonarr"]))
        self.assertTrue(user.arrconnection_set.exists())
        delay.assert_not_called()
