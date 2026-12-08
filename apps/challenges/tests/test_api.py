import json
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.challenges.models import (
    Badge,
    Challenge,
    ChallengeParticipation,
    ChallengeProgress,
    CommunityGoal,
    UserBadge,
)


class ChallengeDRFAPITestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            "fayyad",
            "fayyad@example.com",
            "rahasia-123",
            first_name="Fayyad",
        )
        self.other = User.objects.create_user(
            "budi",
            "budi@example.com",
            "rahasia-123",
            first_name="Budi",
        )
        self.admin = User.objects.create_user(
            "admin",
            "admin@example.com",
            "rahasia-123",
            role="admin",
        )
        self.token = Token.objects.create(user=self.user)
        self.admin_token = Token.objects.create(user=self.admin)

        self.today = timezone.localdate()
        self.badge = Badge.objects.create(
            name="Pejuang Tanpa Plastik",
            description="Selesaikan 1 hari bebas plastik.",
            icon="recycle",
            tone=Badge.Tone.GOLD,
        )
        self.active = Challenge.objects.create(
            title="Bebas Plastik Hari Ini",
            description="Bawa tumbler sendiri.",
            start_date=self.today,
            end_date=self.today,
            is_published=True,
            goal_type=Challenge.GoalType.CHECK_IN,
            badge=self.badge,
        )
        self.upcoming = Challenge.objects.create(
            title="Hemat Listrik Pekan Depan",
            description="Matikan lampu tidak terpakai.",
            start_date=self.today + timedelta(days=3),
            end_date=self.today + timedelta(days=10),
            is_published=True,
            goal_type=Challenge.GoalType.CHECK_IN,
        )
        self.ended = Challenge.objects.create(
            title="Bersepeda Bulan Lalu",
            description="Pergi tanpa kendaraan bermotor.",
            start_date=self.today - timedelta(days=10),
            end_date=self.today - timedelta(days=3),
            is_published=True,
            goal_type=Challenge.GoalType.CHECK_IN,
        )
        self.tracked = Challenge.objects.create(
            title="Baca 3 Artikel Hijau",
            description="Baca artikel pilihan.",
            start_date=self.today - timedelta(days=1),
            end_date=self.today + timedelta(days=5),
            is_published=True,
            goal_type=Challenge.GoalType.ARTICLES_READ,
            goal_target=3,
        )
        self.draft = Challenge.objects.create(
            title="Draf Rahasia",
            description="Belum terbit.",
            start_date=self.today,
            end_date=self.today + timedelta(days=5),
            is_published=False,
        )

    def _client(self, token=None):
        client = APIClient()
        if token is not None:
            client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        return client

    def test_list_filters_search_status_and_membership(self):
        ChallengeParticipation.objects.create(challenge=self.active, user=self.user)
        ChallengeParticipation.objects.create(challenge=self.active, user=self.other)

        guest = self._client()
        response = guest.get(reverse("challenges_drf:challenge-list"))
        self.assertEqual(response.status_code, 200)
        slugs = {item["slug"] for item in response.data}
        self.assertNotIn(self.draft.slug, slugs)
        self.assertEqual(len(response.data), 4)

        active_item = next(
            item for item in response.data if item["slug"] == self.active.slug
        )
        self.assertEqual(active_item["participants_count"], 2)
        self.assertFalse(active_item["is_joined"])

        # Search filter
        search_res = guest.get(
            reverse("challenges_drf:challenge-list"), {"search": "Plastik"}
        )
        self.assertEqual(len(search_res.data), 1)
        self.assertEqual(search_res.data[0]["slug"], self.active.slug)

        # Status filter
        upcoming_res = guest.get(
            reverse("challenges_drf:challenge-list"), {"status": "upcoming"}
        )
        self.assertEqual([i["slug"] for i in upcoming_res.data], [self.upcoming.slug])

        ended_res = guest.get(
            reverse("challenges_drf:challenge-list"), {"status": "ended"}
        )
        self.assertEqual([i["slug"] for i in ended_res.data], [self.ended.slug])

        # Guest requesting "my" returns empty list
        guest_my = guest.get(reverse("challenges_drf:challenge-list"), {"status": "my"})
        self.assertEqual(guest_my.data, [])

        # Authenticated user requesting "my" sees joined challenges
        authed = self._client(self.token)
        my_res = authed.get(reverse("challenges_drf:challenge-list"), {"status": "my"})
        self.assertEqual(len(my_res.data), 1)
        self.assertTrue(my_res.data[0]["is_joined"])

    def test_detail_respects_leaderboard_privacy(self):
        ChallengeParticipation.objects.create(challenge=self.active, user=self.other)
        url = reverse("challenges_drf:challenge-detail", args=[self.active.slug])

        # Guest cannot see leaderboard
        guest_res = self._client().get(url)
        self.assertEqual(guest_res.status_code, 200)
        self.assertIsNone(guest_res.data["participation"])
        self.assertEqual(guest_res.data["leaderboard"], [])

        # Admin non-participant can see leaderboard
        admin_res = self._client(self.admin_token).get(url)
        self.assertEqual(admin_res.status_code, 200)
        self.assertEqual(len(admin_res.data["leaderboard"]), 1)
        self.assertEqual(admin_res.data["ranked_total"], 1)

        # Draft returns 404
        draft_url = reverse("challenges_drf:challenge-detail", args=[self.draft.slug])
        self.assertEqual(self._client().get(draft_url).status_code, 404)

    def test_join_leave_and_checkin_lifecycle(self):
        join_url = reverse("challenges_drf:challenge-join", args=[self.active.slug])
        leave_url = reverse("challenges_drf:challenge-leave", args=[self.active.slug])
        progress_url = reverse(
            "challenges_drf:challenge-progress", args=[self.active.slug]
        )

        # Guest receives 401 on mutations
        self.assertEqual(self._client().post(join_url).status_code, 401)
        self.assertEqual(self._client().post(progress_url).status_code, 401)

        client = self._client(self.token)

        # Cannot join upcoming or ended challenges
        upcoming_join = reverse(
            "challenges_drf:challenge-join", args=[self.upcoming.slug]
        )
        ended_join = reverse("challenges_drf:challenge-join", args=[self.ended.slug])
        self.assertEqual(client.post(upcoming_join).status_code, 400)
        self.assertEqual(client.post(ended_join).status_code, 400)

        # Join active challenge (201), joining again is idempotent (200)
        res_join = client.post(join_url)
        self.assertEqual(res_join.status_code, 201)
        self.assertEqual(client.post(join_url).status_code, 200)

        # Check-in completes the 1-day challenge and awards badge
        res_checkin = client.post(
            progress_url, {"notes": "Bawa tumbler ke kampus"}, format="json"
        )
        self.assertEqual(res_checkin.status_code, 201)
        self.assertTrue(res_checkin.data["completed"])
        self.assertEqual(
            res_checkin.data["newly_earned_badge"]["name"], self.badge.name
        )
        self.assertEqual(res_checkin.data["streak"]["current"], 1)

        # Updating today's notes returns 200
        res_update = client.post(
            progress_url, {"notes": "Bawa tumbler dan kotak makan"}, format="json"
        )
        self.assertEqual(res_update.status_code, 200)
        self.assertEqual(
            res_update.data["record"]["notes"], "Bawa tumbler dan kotak makan"
        )

        # Detail reflects completion, earned badge, check-in record, and leaderboard
        detail_url = reverse("challenges_drf:challenge-detail", args=[self.active.slug])
        detail_res = client.get(detail_url)
        self.assertEqual(detail_res.status_code, 200)
        self.assertTrue(detail_res.data["already_checked_in_today"])
        self.assertTrue(detail_res.data["earned_badge"])
        self.assertEqual(len(detail_res.data["progress_records"]), 1)
        self.assertEqual(len(detail_res.data["leaderboard"]), 1)
        self.assertTrue(detail_res.data["leaderboard"][0]["is_me"])

        # Tracked challenge rejects manual check-in
        ChallengeParticipation.objects.create(challenge=self.tracked, user=self.user)
        tracked_progress_url = reverse(
            "challenges_drf:challenge-progress", args=[self.tracked.slug]
        )
        self.assertEqual(
            client.post(
                tracked_progress_url, {"notes": "hi"}, format="json"
            ).status_code,
            400,
        )

        # Leave removes participation and progress
        self.assertEqual(client.post(leave_url).status_code, 204)
        self.assertEqual(client.post(leave_url).status_code, 404)
        self.assertFalse(
            ChallengeParticipation.objects.filter(
                challenge=self.active, user=self.user
            ).exists()
        )

    def test_history_and_featured_badge(self):
        p_done = ChallengeParticipation.objects.create(
            challenge=self.active, user=self.user
        )
        ChallengeProgress.objects.create(
            participation=p_done,
            progress_date=self.today,
            notes="Berhasil!",
            is_completed=True,
        )
        ChallengeParticipation.objects.create(challenge=self.tracked, user=self.user)

        other_badge = Badge.objects.create(name="Pembaca Tekun", icon="book-open")
        ub_other_user = UserBadge.objects.create(user=self.other, badge=other_badge)

        history_url = reverse("challenges_drf:challenge-history")
        feature_url = reverse("challenges_drf:featured-badge")

        # Guest receives 401
        self.assertEqual(self._client().get(history_url).status_code, 401)
        self.assertEqual(self._client().post(feature_url).status_code, 401)

        client = self._client(self.token)
        res_all = client.get(history_url)
        self.assertEqual(res_all.status_code, 200)
        self.assertEqual(res_all.data["total_joined"], 2)
        self.assertEqual(res_all.data["total_completed"], 1)
        self.assertEqual(res_all.data["total_ongoing"], 1)
        self.assertEqual(res_all.data["total_checkins"], 1)
        self.assertEqual(len(res_all.data["user_badges"]), 1)

        res_ongoing = client.get(history_url, {"tab": "ongoing"})
        self.assertEqual(len(res_ongoing.data["participations"]), 1)
        self.assertEqual(
            res_ongoing.data["participations"][0]["challenge"]["slug"],
            self.tracked.slug,
        )

        res_completed = client.get(history_url, {"tab": "completed"})
        self.assertEqual(len(res_completed.data["participations"]), 1)
        self.assertEqual(
            res_completed.data["participations"][0]["challenge"]["slug"],
            self.active.slug,
        )

        # Feature own badge, then clear it
        own_ub_id = res_all.data["user_badges"][0]["id"]
        res_feature = client.post(
            feature_url, {"user_badge_id": own_ub_id}, format="json"
        )
        self.assertEqual(res_feature.status_code, 200)
        self.assertTrue(UserBadge.objects.get(pk=own_ub_id).is_featured)

        res_clear = client.post(feature_url, {"user_badge_id": None}, format="json")
        self.assertEqual(res_clear.status_code, 200)
        self.assertFalse(UserBadge.objects.get(pk=own_ub_id).is_featured)

        # Cannot feature another user's badge
        res_foreign = client.post(
            feature_url, {"user_badge_id": ub_other_user.id}, format="json"
        )
        self.assertEqual(res_foreign.status_code, 404)

    def test_community_goals_and_weather_endpoints(self):
        CommunityGoal.objects.create(
            title="100 check-in bersama",
            description="Aksi harian seluruh komunitas.",
            goal_type=Challenge.GoalType.CHECK_IN,
            target=100,
            start_date=self.today - timedelta(days=1),
            end_date=self.today + timedelta(days=5),
            is_published=True,
        )
        p = ChallengeParticipation.objects.create(challenge=self.active, user=self.user)
        ChallengeProgress.objects.create(
            participation=p, progress_date=self.today, is_completed=True
        )

        goals_url = reverse("challenges_drf:community-goal-list")
        guest_goals = self._client().get(goals_url)
        self.assertEqual(guest_goals.status_code, 200)
        self.assertEqual(len(guest_goals.data), 1)
        self.assertEqual(guest_goals.data[0]["current"], 1)
        self.assertIsNone(guest_goals.data[0]["mine"])

        authed_goals = self._client(self.token).get(goals_url)
        self.assertEqual(authed_goals.data[0]["mine"], 1)

        weather_url = reverse("challenges_drf:weather")
        fake_response = MagicMock()
        fake_response.status = 200
        fake_response.read.return_value = json.dumps(
            {"current": {"temperature_2m": 31.2, "weather_code": 0}}
        ).encode("utf-8")
        fake_response.__enter__.return_value = fake_response

        with patch("urllib.request.urlopen", return_value=fake_response):
            res_weather = self._client().get(
                weather_url, {"lat": "-6.9175", "lon": "107.6191"}
            )
        self.assertEqual(res_weather.status_code, 200)
        self.assertEqual(res_weather.data["temperature"], 31)
        self.assertEqual(res_weather.data["condition"], "Cerah")
        self.assertTrue(res_weather.data["is_custom_location"])
        self.assertFalse(res_weather.data["is_fallback"])
