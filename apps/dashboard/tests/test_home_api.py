from datetime import timedelta
from decimal import Decimal

from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from apps.accounts.models import User
from apps.articles.models import Article, ArticleCategory, ArticleRead
from apps.challenges.models import (
    Badge,
    Challenge,
    ChallengeParticipation,
    ChallengeProgress,
    CommunityGoal,
    UserBadge,
)
from apps.donations.models import Campaign, Donation
from apps.helpdesk.models import Ticket

URL = "/api/v1/dashboard/home/"
PASSWORD = "Strong-password-123"


class HomeApiTestBase(APITestCase):
    def setUp(self):
        self.member = User.objects.create_user(
            "alya", "alya@example.com", PASSWORD, first_name="Alya"
        )
        self.other = User.objects.create_user("budi", "budi@example.com", PASSWORD)
        self.category = ArticleCategory.objects.create(name="Kompos")
        self.today = timezone.localdate()

    def login(self, user):
        token, _ = Token.objects.get_or_create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

    def article(self, title, status=Article.Status.PUBLISHED, days_ago=1):
        return Article.objects.create(
            title=title,
            summary=f"Ringkasan {title}",
            content="kata " * 400,
            category=self.category,
            author=self.other,
            status=status,
            published_at=timezone.now() - timedelta(days=days_ago),
        )

    def read(self, user, article, days_ago):
        read = ArticleRead.objects.create(user=user, article=article)
        ArticleRead.objects.filter(pk=read.pk).update(
            created_at=timezone.now() - timedelta(days=days_ago)
        )

    def challenge(self, title, start=-3, end=3, published=True, **fields):
        return Challenge.objects.create(
            title=title,
            description="x",
            start_date=self.today + timedelta(days=start),
            end_date=self.today + timedelta(days=end),
            is_published=published,
            **fields,
        )

    def campaign(self, title, status=Campaign.Status.PUBLISHED, **fields):
        return Campaign.objects.create(
            title=title,
            description="x",
            target_amount=Decimal("1000.00"),
            status=status,
            **fields,
        )


class GuestHomeTests(HomeApiTestBase):
    def test_guests_get_only_public_sections(self):
        self.article("Terbit")
        self.article("Draf", status=Article.Status.DRAFT)
        self.campaign("Sungai")

        response = self.client.get(URL)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIsNone(data["profile"])
        self.assertIsNone(data["todo"])
        self.assertEqual(data["challenges"], [])
        self.assertEqual(data["recent_reads"], [])
        self.assertEqual([a["title"] for a in data["articles"]], ["Terbit"])
        self.assertEqual([c["title"] for c in data["campaigns"]], ["Sungai"])

    def test_a_bad_token_is_rejected_rather_than_treated_as_a_guest(self):
        self.client.credentials(HTTP_AUTHORIZATION="Token nope")

        self.assertEqual(self.client.get(URL).status_code, 401)

    def test_writes_are_not_allowed(self):
        self.assertEqual(self.client.post(URL, {}).status_code, 405)


class MemberHomeTests(HomeApiTestBase):
    def setUp(self):
        super().setUp()
        self.login(self.member)

    def test_recent_reads_are_your_own_newest_first(self):
        old = self.article("Lama")
        new = self.article("Baru")
        hidden = self.article("Ditarik", status=Article.Status.DRAFT)
        theirs = self.article("Punya Budi")
        self.read(self.member, old, days_ago=5)
        self.read(self.member, new, days_ago=1)
        self.read(self.member, hidden, days_ago=0)
        self.read(self.other, theirs, days_ago=0)

        data = self.client.get(URL).json()

        self.assertEqual([a["title"] for a in data["recent_reads"]], ["Baru", "Lama"])
        first = data["recent_reads"][0]
        self.assertEqual(first["category"], "Kompos")
        self.assertEqual(first["reading_minutes"], 2)
        self.assertIsNone(first["image_url"])
        self.assertIsNotNone(first["read_at"])

    def test_suggestions_skip_what_you_already_read(self):
        read = self.article("Sudah", days_ago=1)
        self.article("Belum", days_ago=2)
        self.read(self.member, read, days_ago=0)

        data = self.client.get(URL).json()

        self.assertEqual([a["title"] for a in data["articles"]], ["Belum"])

    def test_lists_are_capped(self):
        for index in range(8):
            self.read(self.member, self.article(f"Baca {index}"), days_ago=index)
            self.article(f"Saran {index}")
            self.campaign(f"Kampanye {index}")

        data = self.client.get(URL).json()

        self.assertEqual(len(data["recent_reads"]), 5)
        self.assertEqual(len(data["articles"]), 5)
        self.assertEqual(len(data["campaigns"]), 5)

    def test_shows_running_challenges_you_joined(self):
        daily = self.challenge("Bawa botol")
        reading = self.challenge(
            "Rajin baca",
            goal_type=Challenge.GoalType.ARTICLES_READ,
            goal_target=4,
        )
        ended = self.challenge("Sudah lewat", start=-9, end=-1)
        draft = self.challenge("Draf", published=False)
        self.challenge("Tidak diikuti")
        joined = {
            c: ChallengeParticipation.objects.create(challenge=c, user=self.member)
            for c in (daily, reading, ended, draft)
        }
        ChallengeProgress.objects.create(
            participation=joined[daily], progress_date=self.today, is_completed=True
        )
        self.read(self.member, self.article("Satu"), days_ago=0)

        data = self.client.get(URL).json()

        challenges = {c["title"]: c for c in data["challenges"]}
        self.assertEqual(set(challenges), {"Bawa botol", "Rajin baca"})
        botol = challenges["Bawa botol"]
        self.assertEqual((botol["current"], botol["target"]), (1, 7))
        self.assertTrue(botol["checked_in_today"])
        self.assertEqual(botol["days_left"], 3)
        baca = challenges["Rajin baca"]
        self.assertEqual((baca["current"], baca["target"]), (1, 4))
        self.assertEqual(baca["percent"], 25)
        self.assertEqual(baca["unit"], "artikel")
        self.assertIsNone(baca["checked_in_today"])
        self.assertFalse(baca["completed"])

    def test_profile_has_completion_stats_and_featured_badge(self):
        badge = Badge.objects.create(name="Pejuang", icon="bike", tone="gold")
        UserBadge.objects.create(user=self.member, badge=badge, is_featured=True)

        profile = self.client.get(URL).json()["profile"]

        self.assertEqual(profile["completion"], 50)
        self.assertEqual(
            profile["featured_badge"],
            {"name": "Pejuang", "icon": "bike", "tone": "gold"},
        )
        self.assertEqual(len(profile["stats"]), 3)
        self.assertNotIn("href", profile["stats"][0])
        self.assertEqual(profile["impact"]["badges"], 1)

    def test_todo_counts_your_open_tickets_and_pending_donations(self):
        for status in (Ticket.Status.OPEN, Ticket.Status.CLOSED):
            Ticket.objects.create(
                subject="a", description="b", requester=self.member, status=status
            )
        Ticket.objects.create(subject="a", description="b", requester=self.other)
        campaign = self.campaign("Sungai")
        Donation.objects.create(
            campaign=campaign, donor=self.member, amount=Decimal("100")
        )
        Donation.objects.create(
            campaign=campaign, donor=self.other, amount=Decimal("100")
        )

        data = self.client.get(URL).json()

        self.assertEqual(data["todo"], {"open_tickets": 1, "pending_donations": 1})


class SharedSectionTests(HomeApiTestBase):
    def test_only_campaigns_accepting_donations_with_progress(self):
        open_one = self.campaign("Buka")
        self.campaign("Draf", status=Campaign.Status.DRAFT)
        self.campaign("Selesai", ends_at=timezone.now() - timedelta(days=1))
        self.campaign("Belum mulai", starts_at=timezone.now() + timedelta(days=1))
        Donation.objects.create(
            campaign=open_one,
            donor=self.other,
            amount=Decimal("250"),
            status=Donation.Status.APPROVED,
        )

        campaigns = self.client.get(URL).json()["campaigns"]

        self.assertEqual([c["title"] for c in campaigns], ["Buka"])
        self.assertEqual(campaigns[0]["percent"], 25)
        self.assertEqual(Decimal(campaigns[0]["collected"]), Decimal("250"))

    def test_running_community_goals_with_your_share(self):
        CommunityGoal.objects.create(
            title="Baca bareng",
            goal_type=Challenge.GoalType.ARTICLES_READ,
            target=10,
            start_date=self.today - timedelta(days=1),
            end_date=self.today + timedelta(days=4),
        )
        self.read(self.member, self.article("Satu"), days_ago=0)
        self.login(self.member)

        goals = self.client.get(URL).json()["goals"]

        self.assertEqual(len(goals), 1)
        self.assertEqual(goals[0]["current"], 1)
        self.assertEqual(goals[0]["mine"], 1)
        self.assertEqual(goals[0]["percent"], 10)
        self.assertEqual(goals[0]["days_left"], 4)

    def test_images_are_absolute_urls(self):
        article = self.article("Bergambar")
        Article.objects.filter(pk=article.pk).update(image="articles/a.png")

        data = self.client.get(URL).json()

        self.assertEqual(
            data["articles"][0]["image_url"],
            "http://testserver/media/articles/a.png",
        )
