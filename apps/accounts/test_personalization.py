from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from apps.articles.models import Tag

from .models import User

BASE = "/api/v1/accounts"
PASSWORD = "Strong-password-123"


class PersonalizationTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user("alya", "alya@example.com", PASSWORD)
        self.daur = Tag.objects.get(slug="daur-ulang")
        self.plain = Tag.objects.create(name="Bebas", is_interest=False)

    def login(self):
        token, _ = Token.objects.get_or_create(user=self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

    def save(self, **data):
        self.login()
        return self.client.patch(f"{BASE}/me/personalization/", data, format="json")

    def test_options_are_public_and_list_the_choices(self):
        response = self.client.get(f"{BASE}/personalization/options/")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(
            [item["value"] for item in data["genders"]],
            ["female", "male", "private"],
        )
        self.assertEqual(
            [item["value"] for item in data["age_groups"]],
            ["under_18", "18_24", "25_34", "35_plus"],
        )
        self.assertIn("college", [item["value"] for item in data["professions"]])
        self.assertEqual(data["genders"][0]["label"], "Perempuan")

    def test_options_only_offer_curated_interests(self):
        data = self.client.get(f"{BASE}/personalization/options/").json()

        slugs = [item["slug"] for item in data["interests"]]
        self.assertIn("daur-ulang", slugs)
        self.assertNotIn(self.plain.slug, slugs)
        self.assertEqual(data["interests"][0].keys(), {"slug", "name"})

    def test_a_new_profile_starts_unpersonalised(self):
        self.login()

        data = self.client.get(f"{BASE}/me/").json()

        self.assertEqual(data["gender"], "")
        self.assertEqual(data["age_group"], "")
        self.assertEqual(data["profession"], "")
        self.assertEqual(data["interests"], [])
        self.assertFalse(data["personalized"])

    def test_registering_says_the_account_is_not_personalised_yet(self):
        response = self.client.post(
            f"{BASE}/register/",
            {
                "username": "budi",
                "email": "budi@example.com",
                "password": PASSWORD,
                "password_confirm": PASSWORD,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertFalse(response.json()["user"]["personalized"])

    def test_saving_keeps_the_answers_and_marks_it_done(self):
        response = self.save(
            gender="female",
            age_group="18_24",
            profession="college",
            interests=["daur-ulang"],
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["gender"], "female")
        self.assertEqual(data["age_group"], "18_24")
        self.assertEqual(data["profession"], "college")
        self.assertEqual(data["interests"], ["daur-ulang"])
        self.assertTrue(data["personalized"])
        self.user.refresh_from_db()
        self.assertEqual(list(self.user.interests.all()), [self.daur])

    def test_skipping_with_nothing_still_marks_it_done(self):
        response = self.save()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["personalized"])
        self.assertEqual(response.json()["gender"], "")

    def test_an_edit_changes_only_what_was_sent(self):
        self.save(gender="male", interests=["daur-ulang"])

        response = self.save(profession="employee")

        data = response.json()
        self.assertEqual(data["gender"], "male")
        self.assertEqual(data["profession"], "employee")
        self.assertEqual(data["interests"], ["daur-ulang"])

    def test_interests_can_be_cleared(self):
        self.save(interests=["daur-ulang"])

        response = self.save(interests=[])

        self.assertEqual(response.json()["interests"], [])

    def test_unknown_and_non_curated_interests_are_refused(self):
        for slug in ("tidak-ada", self.plain.slug):
            response = self.save(interests=[slug])
            self.assertEqual(response.status_code, 400, slug)
            self.assertIn("interests", response.json())
        self.user.refresh_from_db()
        self.assertIsNone(self.user.personalized_at)

    def test_unknown_choices_are_refused(self):
        for field in ("gender", "age_group", "profession"):
            response = self.save(**{field: "nope"})
            self.assertEqual(response.status_code, 400, field)
            self.assertIn(field, response.json())

    def test_a_blank_answer_clears_it(self):
        self.save(gender="male")

        response = self.save(gender="")

        self.assertEqual(response.json()["gender"], "")

    def test_it_needs_a_signed_in_user(self):
        response = self.client.patch(f"{BASE}/me/personalization/", {}, format="json")

        self.assertEqual(response.status_code, 401)

    def test_the_profile_edit_cannot_change_the_answers(self):
        self.login()

        self.client.patch(f"{BASE}/me/", {"gender": "male"}, format="json")

        self.user.refresh_from_db()
        self.assertEqual(self.user.gender, "")
