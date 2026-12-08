from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from apps.articles.models import Article, ArticleCategory, ArticleRead
from apps.articles.services import review_article
from apps.notifications.models import Notification


class ArticleReviewAPITests(APITestCase):
    base_url = "/api/v1/articles/"

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.author = user_model.objects.create_user("writer", "writer@example.com")
        cls.admin = user_model.objects.create_user(
            "editor", "editor@example.com", role="admin"
        )
        cls.category = ArticleCategory.objects.create(name="Review API")
        cls.article = Article.objects.create(
            title="Artikel untuk direview",
            content="Isi artikel",
            category=cls.category,
            author=cls.author,
            status=Article.Status.PENDING,
        )

    def authenticate(self, user):
        token, _ = Token.objects.get_or_create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

    def review(self, **data):
        return self.client.post(
            f"{self.base_url}{self.article.slug}/review/", data, format="json"
        )

    def test_queue_and_review_permissions(self):
        queue = f"{self.base_url}?status=PENDING"
        self.assertEqual(self.review(decision="approve").status_code, 401)
        self.assertEqual(self.client.get(queue).json(), [])
        self.authenticate(self.author)
        self.assertEqual(self.review(decision="approve").status_code, 403)
        self.assertEqual(self.client.get(queue).json(), [])
        self.authenticate(self.admin)
        self.assertEqual(
            [item["id"] for item in self.client.get(queue).json()], [self.article.pk]
        )
        self.assertFalse(Notification.objects.exists())

    def test_approve_sets_review_metadata_and_notifies_author_once(self):
        self.authenticate(self.admin)
        response = self.review(decision="approve", review_note="  Siap terbit.  ")
        self.assertEqual(response.status_code, 200, response.data)
        self.article.refresh_from_db()
        self.assertEqual(self.article.status, Article.Status.PUBLISHED)
        self.assertEqual(self.article.reviewed_by, self.admin)
        self.assertEqual(self.article.review_note, "Siap terbit.")
        self.assertIsNotNone(self.article.reviewed_at)
        self.assertEqual(self.article.published_at, self.article.reviewed_at)
        payload = response.json()
        self.assertEqual(payload["reviewed_by"], str(self.admin.pk))
        self.assertEqual(payload["status"], "PUBLISHED")
        self.assertEqual(payload["reviewed_at"], payload["published_at"])
        self.assertEqual(self.review(decision="approve").status_code, 409)
        self.assertEqual(
            self.review(decision="reject", review_note="Terlambat").status_code, 409
        )
        notification = Notification.objects.get(recipient=self.author)
        self.assertEqual(notification.kind, Notification.Kind.ARTICLE_APPROVED)
        self.assertEqual(notification.actor, self.admin)
        self.assertEqual(
            notification.url, reverse("articles:html-detail", args=[self.article.slug])
        )

    def test_reject_clears_published_at_and_notifies_author(self):
        self.authenticate(self.admin)
        note = "a" * 1000
        Article.objects.filter(pk=self.article.pk).update(
            published_at=self.article.created_at
        )
        response = self.review(decision="reject", review_note=note)
        self.assertEqual(response.status_code, 200, response.data)
        self.article.refresh_from_db()
        self.assertEqual(self.article.status, Article.Status.REJECTED)
        self.assertIsNone(self.article.published_at)
        self.assertEqual(self.article.review_note, note)
        self.assertIsNotNone(self.article.reviewed_at)
        self.assertEqual(self.article.reviewed_by, self.admin)
        notification = Notification.objects.get(recipient=self.author)
        self.assertEqual(notification.kind, Notification.Kind.ARTICLE_REJECTED)
        self.assertEqual(notification.message, note[:300])

    def test_invalid_review_input_leaves_submission_untouched(self):
        self.authenticate(self.admin)
        for data, field in (
            ({}, "decision"),
            ({"decision": "publish"}, "decision"),
            ({"decision": "reject"}, "review_note"),
            ({"decision": "reject", "review_note": "   "}, "review_note"),
            ({"decision": "approve", "review_note": "a" * 1001}, "review_note"),
        ):
            with self.subTest(field=field, data=data):
                response = self.review(**data)
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json())
        self.article.refresh_from_db()
        self.assertEqual(self.article.status, Article.Status.PENDING)
        self.assertIsNone(self.article.reviewed_at)
        self.assertFalse(Notification.objects.exists())

    def test_rejected_note_is_visible_to_owner_and_admin(self):
        note = "Tambahkan sumber untuk klaim utama."
        self.authenticate(self.admin)
        self.assertEqual(
            self.review(decision="reject", review_note=note).status_code, 200
        )
        url = f"{self.base_url}detail/{self.article.slug}/"
        for user in (self.author, self.admin):
            with self.subTest(user=user):
                self.authenticate(user)
                detail = self.client.get(url)
                self.assertEqual(detail.status_code, 200)
                self.assertEqual(detail.json()["review_note"], note)

        self.authenticate(self.author)
        mine = self.client.get(f"{self.base_url}mine/?status=REJECTED")
        self.assertEqual(mine.status_code, 200)
        self.assertEqual(mine.json()["counts"]["REJECTED"], 1)
        self.assertEqual(mine.json()["results"][0]["review_note"], note)

        self.authenticate(self.admin)
        self.assertEqual(self.client.get(f"{self.base_url}mine/").json()["results"], [])

    def test_review_note_stays_private_on_public_detail_and_related_articles(self):
        outsider = get_user_model().objects.create_user("reader", "reader@example.com")
        self.authenticate(self.admin)
        note = "Catatan internal untuk penulis."
        self.assertEqual(
            self.review(decision="approve", review_note=note).status_code, 200
        )
        related = Article.objects.create(
            title="Artikel lain",
            content="Isi artikel lain",
            category=self.category,
            author=outsider,
            status=Article.Status.PUBLISHED,
        )
        url = f"{self.base_url}{self.article.slug}/"
        related_url = f"{self.base_url}detail/{related.slug}/"
        for user in (None, outsider):
            with self.subTest(user=user):
                if user is None:
                    self.client.credentials()
                else:
                    self.authenticate(user)
                detail = self.client.get(url)
                self.assertEqual(detail.status_code, 200)
                self.assertNotIn("review_note", detail.json())
                listing = self.client.get(self.base_url).json()
                self.assertTrue(listing)
                self.assertTrue(all("review_note" not in item for item in listing))
                related_items = self.client.get(related_url).json()["related_articles"]
                self.assertEqual(
                    [item["id"] for item in related_items], [self.article.pk]
                )
                self.assertNotIn("review_note", related_items[0])

    def test_rejected_note_does_not_change_private_article_permissions(self):
        outsider = get_user_model().objects.create_user("reader", "reader@example.com")
        self.authenticate(self.admin)
        self.assertEqual(
            self.review(decision="reject", review_note="Perbarui isi.").status_code,
            200,
        )
        self.client.credentials()
        url = f"{self.base_url}detail/{self.article.slug}/"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(f"{self.base_url}mine/").status_code, 401)

        self.authenticate(outsider)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(f"{self.base_url}mine/").json()["results"], [])

    def test_review_rejects_every_non_pending_status(self):
        self.authenticate(self.admin)
        for article_status in (
            Article.Status.DRAFT,
            Article.Status.PUBLISHED,
            Article.Status.REJECTED,
        ):
            with self.subTest(status=article_status):
                Article.objects.filter(pk=self.article.pk).update(status=article_status)
                self.assertEqual(self.review(decision="approve").status_code, 409)
        self.assertFalse(Notification.objects.exists())

    def test_second_reviewer_with_stale_pending_snapshot_cannot_overwrite_review(self):
        other_snapshot = Article.objects.get(pk=self.article.pk)
        self.assertTrue(review_article(self.article, self.admin, "approve", "Accepted"))
        self.assertFalse(review_article(other_snapshot, self.admin, "reject", "Stale"))
        self.article.refresh_from_db()
        self.assertEqual(self.article.review_note, "Accepted")
        self.assertEqual(Notification.objects.count(), 1)

    def test_notification_failure_rolls_back_review(self):
        self.authenticate(self.admin)
        with patch(
            "apps.articles.services.notify", side_effect=RuntimeError("Notify failed")
        ):
            with self.assertRaisesMessage(RuntimeError, "Notify failed"):
                self.review(decision="approve")
        self.article.refresh_from_db()
        self.assertEqual(self.article.status, Article.Status.PENDING)
        self.assertIsNone(self.article.reviewed_at)
        self.assertEqual(self.review(decision="approve").status_code, 200)
        self.assertEqual(Notification.objects.count(), 1)

    def test_review_route_preserves_detail_for_article_with_review_slug(self):
        Article.objects.filter(pk=self.article.pk).update(slug="detail")
        public_article = Article.objects.create(
            title="Review",
            category=self.category,
            author=self.admin,
            status=Article.Status.PUBLISHED,
        )
        url = f"{self.base_url}detail/review/"
        self.assertEqual(self.client.get(url).json()["id"], public_article.pk)
        self.authenticate(self.admin)
        self.assertEqual(
            self.client.post(url, {"decision": "approve"}).json()["id"], self.article.pk
        )

    def test_api_notifies_admins_once_per_submission_cycle(self):
        self.authenticate(self.author)
        response = self.client.post(
            self.base_url,
            {
                "title": "Draf baru",
                "content": "Isi draf",
                "category": self.category.pk,
                "status": "DRAFT",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertFalse(Notification.objects.exists())
        url = f"{self.base_url}{response.json()['slug']}/"
        submissions = Notification.objects.filter(
            kind=Notification.Kind.ARTICLE_SUBMITTED
        )
        submitted = self.client.patch(url, {"status": "PUBLISHED"}, format="json")
        self.assertEqual(submitted.json()["status"], "PENDING")
        self.assertEqual(submissions.count(), 1)
        self.assertEqual(submissions.get().recipient, self.admin)
        self.assertEqual(submissions.get().actor, self.author)
        self.assertEqual(self.client.patch(url, {"status": "PENDING"}).status_code, 200)
        updated = self.client.patch(url, {"summary": "Ringkasan baru"})
        self.assertEqual(
            updated.json()["submitted_at"], submitted.json()["submitted_at"]
        )
        self.assertEqual(submissions.count(), 1)

        self.authenticate(self.admin)
        rejected = self.client.post(
            f"{url}review/", {"decision": "reject", "review_note": "Perbaiki"}
        )
        self.assertEqual(rejected.status_code, 200)
        self.authenticate(self.author)
        self.assertEqual(
            self.client.patch(url, {"status": "PENDING"}).json()["status"], "PENDING"
        )
        self.assertEqual(submissions.count(), 2)

    def test_create_pending_article_sends_submission_notification(self):
        self.authenticate(self.author)
        response = self.client.post(
            self.base_url,
            {
                "title": "Pengajuan baru",
                "content": "Isi pengajuan",
                "category": self.category.pk,
                "status": "PENDING",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNotNone(response.json()["submitted_at"])
        notification = Notification.objects.get(
            kind=Notification.Kind.ARTICLE_SUBMITTED
        )
        self.assertEqual(notification.recipient, self.admin)


class ArticleReviewTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.writer = User.objects.create_user("sari", "sari@example.com", "pw")
        self.reader = User.objects.create_user("budi", "budi@example.com", "pw")
        self.admin = User.objects.create_user(
            "admin", "admin@example.com", "pw", role="admin"
        )
        self.category = ArticleCategory.objects.create(name="Uji review")

    def submit(self, status="PENDING", title="Kebun kecil"):
        self.client.force_login(self.writer)
        return self.client.post(
            reverse("articles:html-create"),
            {
                "title": title,
                "summary": "Ringkas",
                "content": "Isi artikel yang cukup panjang.",
                "category": self.category.pk,
                "status": status,
            },
        )

    def test_starter_categories_exist_so_the_editor_works(self):
        self.client.force_login(self.writer)
        response = self.client.get(reverse("articles:html-create"))
        self.assertContains(response, "Lingkungan")
        self.assertNotContains(response, "Belum ada kategori.")

    def test_user_submission_goes_to_review_and_notifies_admins(self):
        self.submit()
        article = Article.objects.get(title="Kebun kecil")
        self.assertEqual(article.status, Article.Status.PENDING)
        self.assertIsNotNone(article.submitted_at)
        self.assertIsNone(article.published_at)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.admin, kind=Notification.Kind.ARTICLE_SUBMITTED
            ).exists()
        )
        # Pending work is visible to its writer only
        self.assertEqual(
            self.client.get(
                reverse("articles:html-detail", args=[article.slug])
            ).status_code,
            200,
        )
        self.client.force_login(self.reader)
        self.assertEqual(
            self.client.get(
                reverse("articles:html-detail", args=[article.slug])
            ).status_code,
            404,
        )

    def test_users_cannot_publish_directly(self):
        self.submit(status="PUBLISHED")
        self.assertEqual(
            Article.objects.get(title="Kebun kecil").status, Article.Status.PENDING
        )

    def test_admin_approves_or_returns_with_a_note(self):
        self.submit()
        article = Article.objects.get(title="Kebun kecil")
        self.client.force_login(self.admin)
        review_url = reverse("articles:review", args=[article.slug])

        # A rejection needs a note
        self.client.post(review_url, {"decision": "reject"})
        article.refresh_from_db()
        self.assertEqual(article.status, Article.Status.PENDING)

        self.client.post(
            review_url, {"decision": "reject", "review_note": "Tambah foto"}
        )
        article.refresh_from_db()
        self.assertEqual(article.status, Article.Status.REJECTED)
        self.assertEqual(article.reviewed_by, self.admin)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.writer, kind=Notification.Kind.ARTICLE_REJECTED
            ).exists()
        )

        # The writer fixes it and sends it again
        self.client.force_login(self.writer)
        editor = self.client.get(reverse("articles:html-update", args=[article.slug]))
        self.assertContains(editor, "Tambah foto")
        self.client.post(
            reverse("articles:html-update", args=[article.slug]),
            {
                "title": article.title,
                "summary": "Ringkas",
                "content": "Isi yang sudah diperbaiki.",
                "category": self.category.pk,
                "status": "PENDING",
            },
        )
        article.refresh_from_db()
        self.assertEqual(article.status, Article.Status.PENDING)

        self.client.force_login(self.admin)
        self.client.post(review_url, {"decision": "approve"})
        article.refresh_from_db()
        self.assertEqual(article.status, Article.Status.PUBLISHED)
        self.assertIsNotNone(article.published_at)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.writer, kind=Notification.Kind.ARTICLE_APPROVED
            ).exists()
        )

        # Published articles are locked for their (non-admin) writer
        self.client.force_login(self.writer)
        self.assertEqual(
            self.client.get(
                reverse("articles:html-update", args=[article.slug])
            ).status_code,
            403,
        )

    def test_admin_sees_pending_queue_and_review_is_admin_only(self):
        self.submit()
        article = Article.objects.get(title="Kebun kecil")
        self.client.force_login(self.writer)
        forbidden = self.client.post(
            reverse("articles:review", args=[article.slug]), {"decision": "approve"}
        )
        self.assertEqual(forbidden.status_code, 403)

        self.client.force_login(self.admin)
        queue = self.client.get(reverse("articles:html-list") + "?status=PENDING")
        self.assertContains(queue, "Kebun kecil")
        self.assertContains(queue, "Menunggu review · 1")

    def test_my_articles_page(self):
        self.submit(status="DRAFT", title="Draf saya")
        self.submit(title="Kiriman saya")
        response = self.client.get(reverse("articles:mine"))
        self.assertContains(response, "Draf saya")
        self.assertContains(response, "Kiriman saya")
        self.assertContains(response, "Semua · 2")
        filtered = self.client.get(reverse("articles:mine") + "?status=DRAFT")
        self.assertNotContains(filtered, "Kiriman saya")


class ArticleReadTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.reader = User.objects.create_user("budi", "budi@example.com", "pw")
        admin = User.objects.create_user(
            "admin", "admin@example.com", "pw", role="admin"
        )
        category = ArticleCategory.objects.create(name="Baca")
        self.article = Article.objects.create(
            title="Hemat air",
            content="Isi",
            category=category,
            author=admin,
            status=Article.Status.PUBLISHED,
        )

    def test_a_read_counts_once_and_shows_on_cards(self):
        url = reverse("articles:mark-read", args=[self.article.slug])
        self.assertEqual(self.client.post(url).status_code, 302)  # login first

        self.client.force_login(self.reader)
        first = self.client.post(url)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(first.json()["total_read"], 1)
        again = self.client.post(url)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(ArticleRead.objects.count(), 1)

        listing = self.client.get(reverse("articles:html-list"))
        self.assertContains(listing, "Sudah dibaca")
        detail = self.client.get(
            reverse("articles:html-detail", args=[self.article.slug])
        )
        self.assertContains(detail, "Sudah tercatat sebagai bacaanmu")


class CategoryManagementTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user(
            "admin", "admin@example.com", "pw", role="admin"
        )
        self.client.force_login(self.admin)
        self.url = reverse("articles:categories")

    def test_add_rename_and_protected_delete(self):
        self.client.post(self.url, {"action": "create", "name": "Laut"})
        category = ArticleCategory.objects.get(name="Laut")
        duplicate = self.client.post(self.url, {"action": "create", "name": "laut"})
        self.assertContains(duplicate, "sudah ada")

        self.client.post(
            self.url, {"action": "rename", "id": category.pk, "name": "Laut & Pesisir"}
        )
        category.refresh_from_db()
        self.assertEqual(category.name, "Laut & Pesisir")

        Article.objects.create(
            title="Pantai", content="x", category=category, author=self.admin
        )
        self.client.post(self.url, {"action": "delete", "id": category.pk})
        self.assertTrue(ArticleCategory.objects.filter(pk=category.pk).exists())

    def test_regular_users_cannot_manage_categories(self):
        user = get_user_model().objects.create_user("u", "u@example.com", "pw")
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
