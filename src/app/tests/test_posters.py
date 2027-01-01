from django.test import TestCase
from django.urls import reverse

from app.models import Item
from app.providers import manual
from users.models import User


class PosterTests(TestCase):
    def test_details_episode_names_and_poster(self):
        user = User.objects.create_user(username="p", password="p")
        self.client.force_login(user)
        self.client.post(
            reverse("create_entry"),
            {"media_type": "tv", "title": "Show", "status": "Planning",
             "description": "<script>x</script> About", "tags": "a, b"},
        )
        item = Item.objects.get(media_type="tv")
        data = manual.metadata(item.media_id, "tv")
        self.assertEqual(data["genres"], ["a", "b"])

        page = self.client.get(reverse("media_details", args=["manual", "tv", item.media_id, "show"]))
        self.assertContains(page, "About")
        self.assertNotContains(page, "<script>x</script>")

        self.client.post(reverse("posters", args=[item.id]), {"url": "https://example.com/p.jpg"})
        item.refresh_from_db()
        item.image = "https://example.com/refreshed.jpg"
        item.save()
        self.assertEqual(item.image, "https://example.com/p.jpg")
        self.assertEqual(self.client.get(reverse("posters", args=[item.id])).status_code, 200)
