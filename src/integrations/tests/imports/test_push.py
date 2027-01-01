import datetime
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from app.models import Anime, Item, Movie
from integrations import arr_push
from integrations.imports.helpers import schedule_fields
from users.models import User


class PushTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="u", password="p", merge_anime=True)
        self.client.force_login(self.user)
        for model, kind, source in ((Movie, "movie", "tmdb"), (Anime, "anime", "mal")):
            item = Item.objects.create(
                media_id="7", source=source, media_type=kind, title="T", image="x"
            )
            model.objects.bulk_create([model(item=item, user=self.user, status="Completed", progress=1)])

    @patch("requests.request")
    def test_preview_writes_nothing_and_push_is_unmonitored(self, request):
        answers = {"movie": [], "rootfolder": [{"path": "/m"}], "qualityprofile": [{"id": 1, "name": "HD"}]}
        request.return_value.json.side_effect = None

        def reply(method, url, **kwargs):
            path = url.split("/api/v3/")[1]
            request.return_value.json.return_value = answers.get(path, {"title": "T"})
            return request.return_value

        request.side_effect = reply
        arr_push.push("radarr", "http://x", "k", self.user, {}, dry_run=True)
        self.assertEqual([c.args[0] for c in request.call_args_list], ["GET"])
        arr_push.push("radarr", "http://x", "k", self.user, {"unmonitored": True}, dry_run=False)
        sent = request.call_args.kwargs["json"]
        self.assertFalse(sent["monitored"])
        self.assertFalse(sent["addOptions"]["searchForMovie"])

    @patch("app.grouping._is_movie", return_value=True)
    def test_statistics_merge_and_pages(self, _):
        response = self.client.get(reverse("statistics"), {"start-date": "all", "end-date": "all"})
        self.assertNotIn("Anime", response.context["status_distribution"]["labels"])
        self.assertEqual(response.context["media_count"]["movie"], 2)
        self.assertContains(self.client.get(reverse("import_data")), "Every X Days")

    def test_schedules(self):
        today = datetime.date(2027, 1, 1)
        time = datetime.time(3, 30)
        self.assertEqual(schedule_fields("twice", time, today)["hour"], "3,15")
        self.assertEqual(schedule_fields("5days", time, today)["day_of_month"], "*/5")
        self.assertEqual(schedule_fields("weekly", time, today)["day_of_week"], "5")
        self.assertIsNone(schedule_fields("99days", time, today))
