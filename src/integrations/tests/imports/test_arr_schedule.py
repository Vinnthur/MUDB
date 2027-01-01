import json

from django.test import TestCase
from django.urls import reverse
from django_celery_beat.models import PeriodicTask

from users.models import User


class ScheduleAndMemoryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="s", password="p")
        self.client.force_login(self.user)

    def test_arr_schedule_holds_no_key_and_is_listed(self):
        data = {"url": "http://x", "api_key": "secretkey", "frequency": "daily", "time": "03:00", "direction": "two-way"}
        self.client.post(reverse("import_arr", args=["radarr"]), data)
        task = PeriodicTask.objects.get(task="Import from Radarr")
        self.assertNotIn("secretkey", task.kwargs)
        page = self.client.get(reverse("import_data"))
        self.assertContains(page, "Already scheduled")

    def test_choices_are_remembered(self):
        values = {"|importFrequency": "weekly"}
        self.client.post(reverse("remember_forms"), json.dumps(values), content_type="application/json")
        self.user.refresh_from_db()
        self.assertEqual(self.user.form_memory, values)
        self.assertContains(self.client.get(reverse("import_data")), "importFrequency")
