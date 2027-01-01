from django.test import TestCase
from django.urls import reverse

from app.models import TV, Episode, Item, Movie, Season
from users.models import User


class DeleteAllMediaTests(TestCase):
    def make(self, name):
        user = User.objects.create_user(username=name, password="p")
        movie, _ = Item.objects.get_or_create(
            media_id="1", source="manual", media_type="movie", title="M", image="x"
        )
        Movie.objects.bulk_create([Movie(item=movie, user=user, status="Planning")])
        show, _ = Item.objects.get_or_create(
            media_id="2", source="manual", media_type="tv", title="S", image="x"
        )
        season, _ = Item.objects.get_or_create(
            media_id="2", source="manual", media_type="season", title="S", image="x", season_number=1
        )
        episode, _ = Item.objects.get_or_create(
            media_id="2", source="manual", media_type="episode", title="S", image="x",
            season_number=1, episode_number=1,
        )
        tv = TV.objects.bulk_create([TV(item=show, user=user, status="Planning")])[0]
        s = Season.objects.bulk_create(
            [Season(item=season, user=user, related_tv=tv, status="Planning")]
        )[0]
        Episode.objects.bulk_create([Episode(item=episode, related_season=s)])
        return user

    def test_only_own_media_and_only_when_confirmed(self):
        user = self.make("a")
        self.make("b")
        self.client.force_login(user)
        url = reverse("delete_all_media")
        self.client.post(url, {"confirm": ""})
        self.assertEqual(Movie.objects.count(), 2)
        self.client.post(url, {"confirm": "DELETE"})
        for model in (Movie, TV, Season, Episode):
            self.assertEqual(model.objects.count(), 1, model)
        self.assertFalse(Movie.history.filter(history_user_id=user.id).exists())
