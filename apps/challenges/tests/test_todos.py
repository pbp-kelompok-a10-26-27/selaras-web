from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.challenges.forms import ChallengeForm
from apps.challenges.models import (
    Badge,
    Challenge,
    ChallengeParticipation,
    ChallengeTodo,
    TodoCompletion,
    UserBadge,
)


class TodoBase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user("ayu", "ayu@example.com", "rahasia-123")
        self.other = User.objects.create_user("budi", "b@example.com", "rahasia-123")
        self.token = Token.objects.create(user=self.user)
        today = timezone.localdate()
        self.badge = Badge.objects.create(name="Pahlawan Plastik", icon="recycle")
        self.challenge = Challenge.objects.create(
            title="7 Hari Tanpa Plastik",
            description="Kurangi plastik.",
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=6),
            is_published=True,
            badge=self.badge,
        )
        self.todos = [
            ChallengeTodo.objects.create(
                challenge=self.challenge, title=title, position=i
            )
            for i, title in enumerate(["Bawa tumbler", "Tolak sedotan", "Bawa tas"])
        ]

    def api(self, token=True):
        client = APIClient()
        if token:
            client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        return client

    def join(self, user=None):
        return ChallengeParticipation.objects.create(
            challenge=self.challenge, user=user or self.user
        )

    def url(self, todo=None, slug=None):
        slug = slug or self.challenge.slug
        if todo is None:
            return reverse("challenges_drf:challenge-todos", args=(slug,))
        return reverse("challenges_drf:challenge-todo", args=(slug, todo.pk))


class TodoListTests(TodoBase):
    def test_anyone_can_read_the_steps_without_progress(self):
        response = self.api(token=False).get(self.url())

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(
            [t["title"] for t in data["todos"]],
            ["Bawa tumbler", "Tolak sedotan", "Bawa tas"],
        )
        self.assertTrue(all(t["done"] is False for t in data["todos"]))
        self.assertEqual(data["progress"], {"done": 0, "total": 3, "percent": 0})
        self.assertFalse(data["joined"])

    def test_joined_user_sees_own_ticks_only(self):
        mine = self.join()
        theirs = self.join(self.other)
        TodoCompletion.objects.create(participation=mine, todo=self.todos[0])
        TodoCompletion.objects.create(participation=theirs, todo=self.todos[1])

        data = self.api().get(self.url()).json()

        self.assertTrue(data["joined"])
        self.assertEqual([t["done"] for t in data["todos"]], [True, False, False])
        self.assertEqual(data["progress"], {"done": 1, "total": 3, "percent": 33})

    def test_unknown_or_draft_challenge_is_missing(self):
        self.assertEqual(self.api().get(self.url(slug="nope")).status_code, 404)
        self.challenge.is_published = False
        self.challenge.save()
        self.assertEqual(self.api().get(self.url()).status_code, 404)

    def test_challenge_without_steps_has_an_empty_list(self):
        self.challenge.todos.all().delete()

        data = self.api().get(self.url()).json()

        self.assertEqual(data["todos"], [])
        self.assertEqual(data["progress"], {"done": 0, "total": 0, "percent": 0})


class TickTests(TodoBase):
    def test_ticking_records_it_and_reports_progress(self):
        self.join()

        response = self.api().post(self.url(self.todos[0]))

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["todo"]["done"])
        self.assertEqual(data["progress"], {"done": 1, "total": 3, "percent": 33})
        self.assertFalse(data["challenge_completed"])
        self.assertIsNone(data["newly_earned_badge"])
        self.assertEqual(TodoCompletion.objects.count(), 1)

    def test_ticking_twice_is_harmless(self):
        self.join()
        self.api().post(self.url(self.todos[0]))

        response = self.api().post(self.url(self.todos[0]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(TodoCompletion.objects.count(), 1)
        # Only the first tick is something to celebrate
        self.assertFalse(response.json()["newly_done"])

    def test_first_tick_is_a_new_one_to_celebrate(self):
        self.join()

        self.assertTrue(self.api().post(self.url(self.todos[0])).json()["newly_done"])

    def test_untick_removes_it(self):
        self.join()
        self.api().post(self.url(self.todos[0]))

        response = self.api().delete(self.url(self.todos[0]))

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["todo"]["done"])
        self.assertEqual(TodoCompletion.objects.count(), 0)

    def test_must_be_signed_in_and_joined(self):
        self.assertEqual(
            self.api(token=False).post(self.url(self.todos[0])).status_code, 401
        )
        response = self.api().post(self.url(self.todos[0]))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(TodoCompletion.objects.count(), 0)

    def test_step_of_another_challenge_is_not_found(self):
        self.join()
        other = Challenge.objects.create(
            title="Lain",
            description="x",
            start_date=self.challenge.start_date,
            end_date=self.challenge.end_date,
            is_published=True,
        )
        foreign = ChallengeTodo.objects.create(challenge=other, title="Y")

        self.assertEqual(self.api().post(self.url(foreign)).status_code, 404)

    def test_cannot_tick_before_it_starts_or_after_it_ends(self):
        self.join()
        today = timezone.localdate()
        self.challenge.start_date = today + timedelta(days=2)
        self.challenge.end_date = today + timedelta(days=5)
        self.challenge.save()
        self.assertEqual(self.api().post(self.url(self.todos[0])).status_code, 400)

        self.challenge.start_date = today - timedelta(days=5)
        self.challenge.end_date = today - timedelta(days=1)
        self.challenge.save()
        self.assertEqual(self.api().post(self.url(self.todos[0])).status_code, 400)

    def test_finishing_every_step_completes_the_challenge_and_awards_the_badge(
        self,
    ):
        participation = self.join()
        self.api().post(self.url(self.todos[0]))
        self.api().post(self.url(self.todos[1]))

        response = self.api().post(self.url(self.todos[2]))

        data = response.json()
        self.assertTrue(data["challenge_completed"])
        self.assertEqual(data["newly_earned_badge"]["name"], "Pahlawan Plastik")
        self.assertEqual(data["progress"]["percent"], 100)
        participation.refresh_from_db()
        self.assertIsNotNone(participation.completed_at)
        self.assertTrue(UserBadge.objects.filter(user=self.user).exists())

    def test_the_badge_is_given_only_once(self):
        self.join()
        for todo in self.todos:
            self.api().post(self.url(todo))
        self.api().delete(self.url(self.todos[2]))

        again = self.api().post(self.url(self.todos[2])).json()

        self.assertIsNone(again["newly_earned_badge"])
        self.assertEqual(UserBadge.objects.filter(user=self.user).count(), 1)

    def test_a_challenge_without_a_badge_still_completes(self):
        self.challenge.badge = None
        self.challenge.save()
        participation = self.join()
        for todo in self.todos:
            response = self.api().post(self.url(todo))

        self.assertTrue(response.json()["challenge_completed"])
        self.assertIsNone(response.json()["newly_earned_badge"])
        participation.refresh_from_db()
        self.assertIsNotNone(participation.completed_at)


class MyTodosTests(TodoBase):
    def test_lists_each_joined_challenge_with_its_progress(self):
        mine = self.join()
        TodoCompletion.objects.create(participation=mine, todo=self.todos[0])
        quiet = Challenge.objects.create(
            title="Tanpa langkah",
            description="x",
            start_date=self.challenge.start_date,
            end_date=self.challenge.end_date,
            is_published=True,
        )
        ChallengeParticipation.objects.create(challenge=quiet, user=self.user)
        self.join(self.other)

        response = self.api().get(reverse("challenges_drf:my-todos"))

        self.assertEqual(response.status_code, 200)
        rows = response.json()["results"]
        # Only challenges that have steps
        self.assertEqual([r["slug"] for r in rows], [self.challenge.slug])
        self.assertEqual(rows[0]["progress"], {"done": 1, "total": 3, "percent": 33})
        self.assertEqual(rows[0]["next_todo"], "Tolak sedotan")
        self.assertFalse(rows[0]["completed"])

    def test_needs_sign_in(self):
        response = self.api(token=False).get(reverse("challenges_drf:my-todos"))
        self.assertEqual(response.status_code, 401)


class AdminFormTests(TodoBase):
    def data(self, **extra):
        today = timezone.localdate()
        return {
            "title": "Tantangan Baru",
            "description": "Deskripsi",
            "start_date": today,
            "end_date": today + timedelta(days=3),
            "goal_type": Challenge.GoalType.CHECK_IN,
            **extra,
        }

    def test_one_step_per_line_creates_them_in_order(self):
        form = ChallengeForm(self.data(todos="Satu\n\n  Dua  \nTiga\n"))
        self.assertTrue(form.is_valid(), form.errors)

        challenge = form.save()

        self.assertEqual(
            list(challenge.todos.values_list("title", flat=True)),
            ["Satu", "Dua", "Tiga"],
        )

    def test_editing_keeps_ticks_of_steps_that_remain(self):
        participation = self.join()
        TodoCompletion.objects.create(participation=participation, todo=self.todos[0])
        form = ChallengeForm(
            self.data(todos="Bawa tumbler\nLangkah baru"), instance=self.challenge
        )
        self.assertTrue(form.is_valid(), form.errors)

        form.save()

        self.assertEqual(
            list(self.challenge.todos.values_list("title", flat=True)),
            ["Bawa tumbler", "Langkah baru"],
        )
        self.assertEqual(TodoCompletion.objects.count(), 1)

    def test_the_form_shows_the_current_steps(self):
        form = ChallengeForm(instance=self.challenge)

        self.assertEqual(form.initial["todos"], "Bawa tumbler\nTolak sedotan\nBawa tas")

    def test_limits_the_count_and_the_length(self):
        many = "\n".join(f"Langkah {i}" for i in range(21))
        self.assertFalse(ChallengeForm(self.data(todos=many)).is_valid())
        self.assertFalse(ChallengeForm(self.data(todos="x" * 121)).is_valid())

    def test_repeated_lines_count_once(self):
        form = ChallengeForm(self.data(todos="Sama\nsama\nSama"))
        self.assertTrue(form.is_valid(), form.errors)

        self.assertEqual(form.save().todos.count(), 1)

    def test_steps_are_optional(self):
        form = ChallengeForm(self.data())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().todos.count(), 0)
