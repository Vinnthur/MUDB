from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from app.models import Group, Item, Movie
from users.models import User


class ExtrasTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="x", password="p")
        self.client.force_login(self.user)

    def test_upload_then_group(self):
        picture = SimpleUploadedFile("a.png", b"\x89PNG\r\n\x1a\n0000", "image/png")
        self.client.post(
            reverse("create_entry"),
            {"media_type": "movie", "title": "Mine", "status": "Completed", "image_file": picture},
        )
        item = Item.objects.get(title="Mine")
        self.assertTrue(item.image.startswith("/uploads/"))
        self.assertEqual(self.client.get(item.image).status_code, 200)
        self.assertEqual(Movie.objects.count(), 1)
        for kind in ("collection", "franchise"):
            self.client.post(reverse("create_group"), {"name": kind, "kind": kind, "items": [item.id]})
        self.assertEqual(Group.objects.count(), 2)
        for name in ("franchises", "movie_collections", "episode_list"):
            response = self.client.get(reverse(name, args=["x"]), {"layout": "table", "sort": "score"})
            self.assertEqual(response.status_code, 200)
        self.assertContains(self.client.get(reverse("create_entry")), "Drag an image")

    def test_arr_settings_are_kept(self):
        self.user.arrconnection_set.create(kind="radarr", url="http://saved", token="t")
        self.assertContains(self.client.get(reverse("integrations")), "http://saved")
