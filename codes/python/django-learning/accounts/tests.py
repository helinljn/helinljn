from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class RegistrationTests(TestCase):
    def test_user_can_register_and_is_logged_in(self):
        response = self.client.post(
            reverse("register"),
            {
                "username": "newuser",
                "password1": "strong-test-password-123",
                "password2": "strong-test-password-123",
            },
        )

        self.assertRedirects(response, reverse("task_list"))

        user = get_user_model().objects.get(username="newuser")
        self.assertTrue(user.check_password("strong-test-password-123"))
        self.assertEqual(
            int(self.client.session["_auth_user_id"]),
            user.id,
        )
