from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from apps.accounts.models import User
from apps.articles.models import Article, Tag
from apps.challenges.models import ChallengeParticipation
from apps.donations.models import Campaign, Donation
from apps.feeds.models import Comment, Like, Post

from .test_home_api import PASSWORD, HomeApiTestBase

SEARCH = "/api/v1/dashboard/search/"
TRENDING = "/api/v1/dashboard/trending/"
HOME = "/api/v1/dashboard/home/"


class SearchTests(HomeApiTestBase):
    def search(self, q):
        return self.client.get(SEARCH, {"q": q})

    def test_finds_articles_by_title_and_challenges_by_name(self):
        self.article("Kompos dari dapur")
        self.article("Hemat air mandi")
        self.challenge("Seminggu tanpa plastik")
        self.challenge("Jalan kaki ke kampus")

        data = self.search("kompos").json()

        self.assertEqual([a["title"] for a in data["articles"]], ["Kompos dari dapur"])
        self.assertEqual(data["challenges"], [])
        data = self.search("PLASTIK").json()
        self.assertEqual(
            [c["title"] for c in data["challenges"]], ["Seminggu tanpa plastik"]
        )

    def test_results_carry_what_is_needed_to_open_them(self):
        article = self.article("Kompos dari dapur")
        challenge = self.challenge("Tanpa plastik")

        data = self.search("kompos").json()
        self.assertEqual(
            data["articles"][0],
            {"slug": article.slug, "title": article.title, "category": "Kompos"},
        )
        data = self.search("plastik").json()
        self.assertEqual(
            data["challenges"][0],
            {"slug": challenge.slug, "title": challenge.title, "days_left": 3},
        )

    def test_only_titles_count_not_the_body(self):
        Article.objects.create(
            title="Lain",
            content="membahas kompos panjang",
            summary="kompos",
            category=self.category,
            author=self.other,
            status=Article.Status.PUBLISHED,
        )

        self.assertEqual(self.search("kompos").json()["articles"], [])

    def test_hides_unpublished_and_finished_things(self):
        self.article("Kompos draf", status=Article.Status.DRAFT)
        self.article("Kompos menunggu", status=Article.Status.PENDING)
        self.challenge("Plastik rahasia", published=False)
        self.challenge("Plastik lama", start=-20, end=-10)

        self.assertEqual(self.search("kompos").json()["articles"], [])
        self.assertEqual(self.search("plastik").json()["challenges"], [])

    def test_a_query_that_is_too_short_finds_nothing(self):
        self.article("Kompos")

        for q in ("", " ", "k"):
            self.assertEqual(
                self.search(q).json(), {"articles": [], "challenges": []}, repr(q)
            )

    def test_results_are_capped(self):
        for i in range(8):
            self.article(f"Kompos {i}")

        self.assertEqual(len(self.search("kompos").json()["articles"]), 5)

    def test_guests_may_search_but_a_bad_token_is_refused(self):
        self.assertEqual(self.search("kompos").status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION="Token nope")
        self.assertEqual(self.search("kompos").status_code, 401)


class TrendingTests(HomeApiTestBase):
    def post(self, text, likes=0, comments=0, days_ago=1):
        post = Post.objects.create(author=self.other, content=text)
        Post.objects.filter(pk=post.pk).update(
            created_at=timezone.now() - timedelta(days=days_ago)
        )
        for i in range(likes):
            Like.objects.create(
                post=post,
                user=User.objects.create_user(
                    f"liker{text}{i}", f"l{text}{i}@example.com", PASSWORD
                ),
            )
        for _ in range(comments):
            Comment.objects.create(post=post, author=self.member, content="halo")
        return post

    def trending(self):
        return self.client.get(TRENDING).json()

    def test_feeds_rank_by_likes_and_comments_in_the_last_weeks(self):
        self.post("sepi", likes=0, comments=0)
        self.post("ramai", likes=3, comments=2)
        self.post("lumayan", likes=2, comments=0)
        self.post("lama sekali", likes=9, comments=9, days_ago=40)

        feeds = self.trending()["feeds"]

        # The popular ones first; an old favourite is not "right now"
        self.assertEqual([f["excerpt"] for f in feeds][:2], ["ramai", "lumayan"])
        self.assertEqual(feeds[0]["like_count"], 3)
        self.assertEqual(feeds[0]["comment_count"], 2)
        self.assertEqual(feeds[0]["author"]["username"], "budi")
        self.assertEqual(
            set(feeds[0]),
            {
                "id",
                "excerpt",
                "author",
                "like_count",
                "comment_count",
                "image_url",
            },
        )

    def test_articles_rank_by_how_many_finished_reading(self):
        quiet = self.article("Sepi")
        popular = self.article("Populer")
        middle = self.article("Tengah")
        self.article("Draf populer", status=Article.Status.DRAFT)
        for user in (self.member, self.other):
            self.read(user, popular, 1)
        self.read(self.member, middle, 1)

        articles = self.trending()["articles"]

        # Drafts never show; unread ones only fill what is left
        self.assertEqual(
            [a["title"] for a in articles], ["Populer", "Tengah", quiet.title]
        )
        self.assertEqual(articles[0]["reads"], 2)
        self.assertEqual(articles[2]["reads"], 0)
        self.assertEqual(articles[0]["slug"], popular.slug)

    def test_challenges_rank_by_participants_and_skip_finished_ones(self):
        busy = self.challenge("Ramai")
        few = self.challenge("Sedikit")
        empty = self.challenge("Kosong")
        old = self.challenge("Lama", start=-20, end=-10)
        for user in (self.member, self.other):
            ChallengeParticipation.objects.create(challenge=busy, user=user)
            ChallengeParticipation.objects.create(challenge=old, user=user)
        ChallengeParticipation.objects.create(challenge=few, user=self.member)

        challenges = self.trending()["challenges"]

        # A finished challenge never shows; one nobody joined only fills up
        self.assertEqual(
            [c["title"] for c in challenges], ["Ramai", "Sedikit", empty.title]
        )
        self.assertEqual(challenges[0]["participants"], 2)
        self.assertEqual(challenges[2]["participants"], 0)
        self.assertNotIn(old.title, [c["title"] for c in challenges])

    def test_campaigns_rank_by_approved_donations_among_open_ones(self):
        big = self.campaign("Besar")
        small = self.campaign("Kecil")
        self.campaign("Kosong")
        draft = self.campaign("Draf", status=Campaign.Status.DRAFT)
        for campaign, amount in ((big, "900"), (small, "100"), (draft, "5000")):
            Donation.objects.create(
                campaign=campaign,
                donor=self.member,
                amount=Decimal(amount),
                status=Donation.Status.APPROVED,
            )
        Donation.objects.create(
            campaign=small,
            donor=self.member,
            amount=Decimal("9999"),
            status=Donation.Status.PENDING,
        )

        campaigns = self.trending()["campaigns"]

        # A draft is not open; an open one without donations only fills up
        self.assertEqual([c["title"] for c in campaigns], ["Besar", "Kecil", "Kosong"])
        self.assertEqual(Decimal(campaigns[0]["collected"]), Decimal("900"))
        self.assertEqual(campaigns[0]["percent"], 90)

    def test_each_list_is_capped_at_five(self):
        for i in range(8):
            self.post(f"p{i}", likes=1)
        self.assertEqual(len(self.trending()["feeds"]), 5)

    def test_lists_are_empty_only_when_there_is_nothing_at_all(self):
        data = self.trending()
        self.assertEqual(
            data, {"feeds": [], "articles": [], "challenges": [], "campaigns": []}
        )

    def test_quiet_times_still_fill_the_lists_with_the_newest(self):
        for i in range(4):
            self.post(f"baru{i}", days_ago=i + 1)
            self.article(f"Artikel {i}", days_ago=i + 1)
            self.challenge(f"Challenge {i}")
            self.campaign(f"Kampanye {i}")

        data = self.trending()

        self.assertEqual(
            [f["excerpt"] for f in data["feeds"]],
            ["baru0", "baru1", "baru2", "baru3"],
        )
        self.assertEqual(len(data["articles"]), 4)
        self.assertEqual(len(data["challenges"]), 4)
        self.assertEqual(len(data["campaigns"]), 4)

    def test_popular_ones_come_first_and_are_not_repeated_in_the_fill(self):
        for i in range(6):
            self.post(f"biasa{i}", days_ago=1)
        hit = self.post("hit", likes=2, days_ago=20)

        feeds = self.trending()["feeds"]

        self.assertEqual(len(feeds), 5)
        self.assertEqual(feeds[0]["excerpt"], "hit")
        self.assertEqual(feeds[0]["id"], str(hit.pk))
        self.assertEqual(len({f["id"] for f in feeds}), 5)

    def test_guests_can_see_trending_and_home_carries_it_too(self):
        self.post("ramai", likes=1)

        self.assertEqual(self.client.get(TRENDING).status_code, 200)
        self.assertEqual(
            [f["excerpt"] for f in self.client.get(HOME).json()["trending"]["feeds"]],
            ["ramai"],
        )

    def test_a_bad_token_is_refused(self):
        self.client.credentials(HTTP_AUTHORIZATION="Token nope")
        self.assertEqual(self.client.get(TRENDING).status_code, 401)


class PersonalisedSuggestionsTests(HomeApiTestBase):
    def setUp(self):
        super().setUp()
        self.daur = Tag.objects.get(slug="daur-ulang")
        self.air = Tag.objects.get(slug="hemat-air")

    def titles(self):
        return [a["title"] for a in self.client.get(HOME).json()["articles"]]

    def test_an_unpersonalised_member_sees_the_newest_first_as_before(self):
        self.article("Lama", days_ago=5)
        self.article("Baru", days_ago=1)
        self.login(self.member)

        self.assertEqual(self.titles(), ["Baru", "Lama"])
        self.assertFalse(self.client.get(HOME).json()["personalized"])

    def test_interests_come_first_then_the_newest(self):
        newest = self.article("Terbaru", days_ago=1)
        match = self.article("Tentang daur ulang", days_ago=5)
        both = self.article("Daur ulang dan air", days_ago=9)
        match.tags.add(self.daur)
        both.tags.add(self.daur, self.air)
        self.member.interests.set([self.daur, self.air])
        self.member.personalized_at = timezone.now()
        self.member.save()
        self.login(self.member)

        self.assertEqual(self.titles(), [both.title, match.title, newest.title])
        self.assertTrue(self.client.get(HOME).json()["personalized"])

    def test_articles_for_another_age_are_left_out(self):
        self.article("Untuk semua")
        teen = self.article("Untuk remaja")
        teen.age_category = Article.AgeCategory.UNDER_18
        teen.save()
        mine = self.article("Untuk seusiaku")
        mine.age_category = Article.AgeCategory.AGE_18_24
        mine.save()
        self.member.age_group = User.AgeGroup.AGE_18_24
        self.member.save()
        self.login(self.member)

        self.assertCountEqual(self.titles(), ["Untuk semua", "Untuk seusiaku"])

    def test_without_an_age_every_article_is_shown(self):
        teen = self.article("Untuk remaja")
        teen.age_category = Article.AgeCategory.UNDER_18
        teen.save()
        self.login(self.member)

        self.assertEqual(self.titles(), ["Untuk remaja"])

    def test_guests_see_everything_published(self):
        teen = self.article("Untuk remaja")
        teen.age_category = Article.AgeCategory.UNDER_18
        teen.save()

        self.assertEqual(self.titles(), ["Untuk remaja"])
        self.assertFalse(self.client.get(HOME).json()["personalized"])

    def test_the_article_api_tells_its_age_category(self):
        article = self.article("Untuk remaja")
        article.age_category = Article.AgeCategory.UNDER_18
        article.save()

        data = self.client.get("/api/v1/articles/").json()
        item = data[0] if isinstance(data, list) else data["data"][0]

        self.assertEqual(item["age_category"], "under_18")
