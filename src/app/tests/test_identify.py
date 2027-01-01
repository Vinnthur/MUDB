from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from app.models import Item, ItemOrigin, Movie
from users.models import User


class IdentifyTests(TestCase):
    @patch("app.providers.services.search")
    @patch("app.providers.services.get_media_metadata")
    def test_rematch_keeps_rating_and_is_remembered(self, metadata, search):
        user = User.objects.create_user(username="i", password="p")
        self.client.force_login(user)
        old = Item.objects.create(
            media_id="1", source="tmdb", media_type="movie", title="Wrong", image="x"
        )
        Movie.objects.bulk_create([Movie(item=old, user=user, status="Completed", score=8)])
        ItemOrigin.objects.create(user=user, item=old, source="radarr", title="Orig", key="1")
        metadata.return_value = {"title": "Right", "image": "y"}
        search.return_value = {"results": []}
        url = reverse("identify", args=[old.id])
        self.assertContains(self.client.get(url), "Orig")
        self.client.post(url, {"media_id": "2"}, follow=False)
        movie = Movie.objects.get()
        self.assertEqual((movie.item.media_id, movie.score), ("2", 8))
        self.assertEqual(user.arrmatch_set.get().tmdb_id, 2)
        self.assertEqual(ItemOrigin.objects.get().item, movie.item)
