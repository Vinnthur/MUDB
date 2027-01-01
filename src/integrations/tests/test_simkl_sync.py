from unittest.mock import patch

from django.test import TestCase

from app.models import Item, Movie
from integrations import simkl_sync
from integrations.imports import helpers
from users.models import User


class SimklSyncTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="s", password="p")
        self.user.simkl_refresh = helpers.encrypt("r")
        item = Item.objects.create(
            media_id="5", source="tmdb", media_type="movie", title="M", image="x"
        )
        Movie.objects.bulk_create(
            [Movie(item=item, user=self.user, status="Completed", score=8, progress=1)]
        )

    def test_push_sends_history_and_rating(self):
        uploads, changes = simkl_sync.plan(self.user, {}, two_way=False)
        self.assertEqual(uploads["/sync/history"]["movies"], [{"ids": {"tmdb": 5}}])
        self.assertEqual(uploads["/sync/ratings"]["movies"][0]["rating"], 8)
        self.assertEqual(changes, [])

    @patch("requests.request")
    @patch.object(simkl_sync, "token_request", return_value={"access_token": "a"})
    def test_preview_only_reads(self, _token, request):
        request.return_value.json.return_value = {}
        self.assertIn("nothing changed", simkl_sync.run(self.user, "preview"))
        self.assertEqual([c.args[0] for c in request.call_args_list], ["GET"])

    def test_finished_titles_are_never_moved_backwards(self):
        Movie.objects.update(status="Planning")
        remote = {"movies": [{"status": "completed", "movie": {"ids": {"tmdb": 5}}}]}
        uploads, _changes = simkl_sync.plan(self.user, remote, two_way=False)
        self.assertEqual(uploads["/sync/add-to-list"]["movies"], [])
