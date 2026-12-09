import json
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from PIL import Image
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from apps.accounts.models import User
from apps.articles.models import Article, ArticleCategory, ArticleRead, Tag
from apps.challenges.models import Challenge, ChallengeParticipation


class ArticleAPITests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="article-admin",
            email="article-admin@example.com",
            password="test-password",
            role=User.Role.ADMIN,
        )
        cls.user = User.objects.create_user(
            username="article-user",
            email="article-user@example.com",
            password="test-password",
            role=User.Role.USER,
        )
        # Start without the starter categories seeded by migration 0004
        ArticleCategory.objects.all().delete()
        cls.category = ArticleCategory.objects.create(name="Lingkungan")
        cls.published = Article.objects.create(
            title="Published article",
            slug="published-article",
            content="Published content",
            category=cls.category,
            author=cls.admin,
            status=Article.Status.PUBLISHED,
        )
        cls.draft = Article.objects.create(
            title="Draft article",
            slug="draft-article",
            content="Draft content",
            category=cls.category,
            author=cls.admin,
            status=Article.Status.DRAFT,
        )

    def api_detail(self, slug):
        return f"/api/articles/{slug}/"

    def category_detail(self, slug):
        return f"/api/categories/{slug}/"

    def create_article(self, **overrides):
        data = {
            "title": "Reduce household waste",
            "content": "Practical ways to reduce household waste.",
            "category_id": self.category.pk,
            "status": Article.Status.DRAFT,
            "tags": [],
            "new_tags": [],
        }
        data.update(overrides)
        return self.client.post(
            "/api/articles/",
            data=json.dumps(data),
            content_type="application/json",
        )

    def test_public_list_and_detail_only_expose_published_articles(self):
        listing = self.client.get("/api/articles/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(
            [item["slug"] for item in listing.json()["results"]],
            [self.published.slug],
        )
        published_response = self.client.get(self.api_detail(self.published.slug))
        self.assertEqual(published_response.status_code, 200)
        draft_response = self.client.get(self.api_detail(self.draft.slug))
        self.assertEqual(draft_response.status_code, 404)
        self.assertEqual(draft_response.json()["error"]["code"], "ARTICLE_NOT_FOUND")

    def test_admin_can_read_drafts_and_filter_status(self):
        self.client.force_login(self.admin)
        detail = self.client.get(self.api_detail(self.draft.slug))
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["status"], Article.Status.DRAFT)

        listing = self.client.get("/api/articles/?status=DRAFT")
        self.assertEqual(
            [item["slug"] for item in listing.json()["results"]], [self.draft.slug]
        )

    def test_anonymous_and_regular_user_cannot_mutate_articles(self):
        anonymous_responses = [
            self.create_article(),
            self.client.patch(
                self.api_detail(self.published.slug),
                data=json.dumps({"title": "Changed"}),
                content_type="application/json",
            ),
            self.client.delete(self.api_detail(self.published.slug)),
        ]
        for response in anonymous_responses:
            self.assertEqual(response.status_code, 401)
            self.assertEqual(
                response.json()["error"]["code"], "AUTHENTICATION_REQUIRED"
            )

        self.client.force_login(self.user)
        user_responses = [
            self.create_article(),
            self.client.patch(
                self.api_detail(self.published.slug),
                data=json.dumps({"title": "Changed"}),
                content_type="application/json",
            ),
            self.client.delete(self.api_detail(self.published.slug)),
        ]
        for response in user_responses:
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()["error"]["code"], "PERMISSION_DENIED")

    def test_admin_can_create_article_and_publication_timestamp_is_managed(self):
        self.client.force_login(self.admin)
        response = self.create_article(status=Article.Status.PUBLISHED)
        self.assertEqual(response.status_code, 201)
        article = Article.objects.get(pk=response.json()["article"]["id"])
        self.assertEqual(article.slug, "reduce-household-waste")
        first_published_at = article.published_at
        self.assertIsNotNone(first_published_at)

        draft_response = self.client.patch(
            self.api_detail(article.slug),
            data=json.dumps({"status": Article.Status.DRAFT}),
            content_type="application/json",
        )
        self.assertEqual(draft_response.status_code, 200)
        article.refresh_from_db()
        self.assertIsNone(article.published_at)

        republish_response = self.client.patch(
            self.api_detail(article.slug),
            data=json.dumps({"status": Article.Status.PUBLISHED}),
            content_type="application/json",
        )
        self.assertEqual(republish_response.status_code, 200)
        article.refresh_from_db()
        self.assertGreaterEqual(article.published_at, first_published_at)

    def test_admin_can_assign_existing_and_new_tags_on_create_and_update(self):
        self.client.force_login(self.admin)
        existing = Tag.objects.create(name="Climate Action")
        response = self.create_article(tags=[existing.slug], new_tags=["Zero Waste"])
        self.assertEqual(response.status_code, 201)
        article = Article.objects.get(pk=response.json()["article"]["id"])
        self.assertEqual(
            {tag.slug for tag in article.tags.all()},
            {"climate-action", "zero-waste"},
        )
        self.assertEqual(
            {tag["slug"] for tag in response.json()["article"]["tags"]},
            {"climate-action", "zero-waste"},
        )

        replacement = Tag.objects.create(name="Circular Economy")
        update = self.client.patch(
            self.api_detail(article.slug),
            data=json.dumps({"tags": [replacement.slug], "new_tags": ["Regeneration"]}),
            content_type="application/json",
        )
        self.assertEqual(update.status_code, 200)
        article.refresh_from_db()
        self.assertEqual(
            set(article.tags.values_list("slug", flat=True)),
            {replacement.slug, "regeneration"},
        )
        detail = self.client.get(self.api_detail(article.slug))
        self.assertEqual(
            {tag["slug"] for tag in detail.json()["tags"]},
            {replacement.slug, "regeneration"},
        )

    def test_new_tag_names_are_case_insensitively_reused_and_slugs_are_unique(self):
        self.client.force_login(self.admin)
        first = self.create_article(new_tags=["Low Waste"])
        second = self.create_article(
            title="Another waste guide", new_tags=["LOW WASTE"]
        )
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertEqual(Tag.objects.filter(name__iexact="low waste").count(), 1)

        collision = self.create_article(
            title="Low waste naming collision",
            new_tags=["Circular Economy", "Circular-Economy"],
        )
        self.assertEqual(collision.status_code, 201)
        self.assertTrue(Tag.objects.filter(slug="circular-economy").exists())
        self.assertTrue(Tag.objects.filter(slug="circular-economy-2").exists())

        duplicate_names = self.create_article(new_tags=["Reuse", "reuse"])
        self.assertEqual(duplicate_names.status_code, 400)
        self.assertEqual(Tag.objects.filter(name__iexact="reuse").count(), 0)

    def test_tag_filter_combines_with_search_category_admin_status_and_pagination(self):
        self.client.force_login(self.admin)
        tag = Tag.objects.create(name="Repair")
        published = Article.objects.create(
            title="Repair old furniture",
            slug="repair-old-furniture",
            summary="repair guide",
            content="Searchable furniture repair",
            category=self.category,
            author=self.admin,
            status=Article.Status.PUBLISHED,
        )
        published.tags.add(tag)
        other = Article.objects.create(
            title="Repair bicycles",
            slug="repair-bicycles",
            content="Repair guide",
            category=self.category,
            author=self.admin,
            status=Article.Status.PUBLISHED,
        )
        other.tags.add(tag)
        draft = Article.objects.create(
            title="Repair draft",
            slug="repair-draft",
            content="Searchable draft repair",
            category=self.category,
            author=self.admin,
            status=Article.Status.DRAFT,
        )
        draft.tags.add(tag)

        response = self.client.get(
            "/api/articles/",
            {
                "tag": tag.slug,
                "search": "repair",
                "category": self.category.slug,
                "status": Article.Status.PUBLISHED,
                "page": 1,
                "page_size": 1,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["pagination"]["total_items"], 2)
        self.assertEqual(response.json()["pagination"]["total_pages"], 2)
        self.assertEqual(len(response.json()["results"]), 1)

        self.client.logout()
        public_results = self.client.get(
            "/api/articles/", {"tag": tag.slug, "search": "repair"}
        ).json()["results"]
        self.assertEqual(
            {item["slug"] for item in public_results}, {published.slug, other.slug}
        )
        self.assertNotIn(draft.slug, {item["slug"] for item in public_results})

        self.client.force_login(self.admin)
        draft_results = self.client.get(
            "/api/articles/", {"tag": tag.slug, "status": Article.Status.DRAFT}
        ).json()["results"]
        self.assertEqual([item["slug"] for item in draft_results], [draft.slug])

    def test_unknown_and_invalid_tag_references_return_validation_errors(self):
        self.client.force_login(self.admin)
        unknown_assignment = self.create_article(tags=["no-such-tag"])
        self.assertEqual(unknown_assignment.status_code, 400)
        self.assertEqual(
            unknown_assignment.json()["error"]["details"]["tags"],
            ["Slug tag tidak dikenal: no-such-tag."],
        )
        invalid_array = self.create_article(tags="not-an-array")
        self.assertEqual(invalid_array.status_code, 400)
        unknown_filter = self.client.get("/api/articles/?tag=no-such-tag")
        self.assertEqual(unknown_filter.status_code, 400)
        self.assertEqual(
            unknown_filter.json()["error"]["code"], "INVALID_QUERY_PARAMETER"
        )

    def test_non_admin_cannot_create_tags_or_change_article_tag_associations(self):
        before = Tag.objects.count()
        anonymous = self.create_article(new_tags=["Must Not Be Created"])
        self.assertEqual(anonymous.status_code, 401)

        self.client.force_login(self.user)
        denied_create = self.create_article(new_tags=["Must Not Be Created"])
        denied_update = self.client.patch(
            self.api_detail(self.published.slug),
            data=json.dumps({"new_tags": ["Must Not Be Created"]}),
            content_type="application/json",
        )
        self.assertEqual(denied_create.status_code, 403)
        self.assertEqual(denied_update.status_code, 403)
        self.assertEqual(Tag.objects.count(), before)

    def test_legacy_mutation_routes_return_json_auth_errors_and_method_errors(self):
        anonymous = self.client.post(
            "/articles/create/",
            data="{",
            content_type="application/json",
        )
        self.assertEqual(anonymous.status_code, 401)
        self.assertEqual(anonymous.json()["error"]["code"], "AUTHENTICATION_REQUIRED")

        self.client.force_login(self.user)
        forbidden = self.client.patch(
            f"/articles/{self.published.slug}/edit/",
            data=json.dumps({"title": "Denied"}),
            content_type="application/json",
        )
        self.assertEqual(forbidden.status_code, 403)
        self.assertEqual(forbidden.json()["error"]["code"], "PERMISSION_DENIED")

        self.client.force_login(self.admin)
        legacy_method = self.client.post("/articles/api/articles/", data={})
        self.assertEqual(legacy_method.status_code, 405)
        self.assertEqual(legacy_method.json()["error"]["code"], "METHOD_NOT_ALLOWED")

    def test_unexpected_api_errors_are_logged_and_return_generic_json(self):
        self.client.force_login(self.admin)
        with patch(
            "apps.articles.views.Article.objects.create",
            side_effect=RuntimeError("private database detail"),
        ):
            response = self.create_article(title="Trigger failure")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["error"]["code"], "INTERNAL_ERROR")
        self.assertNotIn("private database detail", response.content.decode())

    def test_csrf_rejection_for_mutations_uses_json_api_error(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.admin)
        response = csrf_client.post(
            "/api/articles/",
            data=json.dumps(
                {
                    "title": "CSRF protected article",
                    "content": "Body",
                    "category_id": self.category.pk,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "PERMISSION_DENIED")

    def test_model_slug_generation_handles_collisions_and_renames(self):
        self.client.force_login(self.admin)
        first_category = ArticleCategory.objects.create(name="Clean Energy")
        second_category = ArticleCategory.objects.create(name="Clean-Energy")
        self.assertEqual(first_category.slug, "clean-energy")
        self.assertEqual(second_category.slug, "clean-energy-2")

        second_category.name = "Circular Energy"
        second_category.save(update_fields={"name"})
        self.assertEqual(second_category.slug, "circular-energy")

        first_tag = Tag.objects.create(name="Low Waste")
        second_tag = Tag.objects.create(name="Low-Waste")
        self.assertEqual(first_tag.slug, "low-waste")
        self.assertEqual(second_tag.slug, "low-waste-2")
        second_tag.name = "Reuse More"
        second_tag.save(update_fields={"name"})
        self.assertEqual(second_tag.slug, "reuse-more")

        first_article = Article.objects.create(
            title="Reuse Guide",
            content="First article.",
            category=self.category,
            author=self.admin,
        )
        second_article = Article.objects.create(
            title="Reuse-Guide",
            content="Second article.",
            category=self.category,
            author=self.admin,
        )
        self.assertEqual(first_article.slug, "reuse-guide")
        self.assertEqual(second_article.slug, "reuse-guide-2")
        second_article.title = "Repair Guide"
        second_article.save(update_fields={"title"})
        self.assertEqual(second_article.slug, "repair-guide")

    def test_image_file_upload_is_validated_and_returned_as_a_media_url(self):
        self.client.force_login(self.admin)
        image_bytes = BytesIO()
        Image.new("RGB", (2, 2), color="green").save(image_bytes, format="PNG")
        valid_image = image_bytes.getvalue()

        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                response = self.client.post(
                    "/api/articles/",
                    {
                        "title": "Image article",
                        "content": "Article with an uploaded image.",
                        "category_id": str(self.category.pk),
                        "status": Article.Status.DRAFT,
                        "tags": "[]",
                        "new_tags": "[]",
                        "image": SimpleUploadedFile(
                            "cover.png", valid_image, content_type="image/png"
                        ),
                    },
                )
                self.assertEqual(response.status_code, 201)
                article = Article.objects.get(pk=response.json()["article"]["id"])
                self.assertTrue(article.image.name.startswith("articles/"))
                self.assertTrue(article.image.storage.exists(article.image.name))
                self.assertTrue(
                    response.json()["article"]["image"].endswith(article.image.name)
                )

                previous_image_path = article.image.path
                replacement_bytes = BytesIO()
                Image.new("RGB", (3, 3), color="blue").save(
                    replacement_bytes, format="JPEG"
                )
                replacement_body = encode_multipart(
                    BOUNDARY,
                    {
                        "image": SimpleUploadedFile(
                            "replacement.jpg",
                            replacement_bytes.getvalue(),
                            content_type="image/jpeg",
                        )
                    },
                )
                replacement = self.client.generic(
                    "PATCH",
                    self.api_detail(article.slug),
                    data=replacement_body,
                    content_type=MULTIPART_CONTENT,
                )
                self.assertEqual(replacement.status_code, 200)
                article.refresh_from_db()
                self.assertTrue(article.image.name.endswith(".jpg"), article.image.name)
                self.assertFalse(Path(previous_image_path).exists())

                invalid = self.client.post(
                    "/api/articles/",
                    {
                        "title": "Invalid image article",
                        "content": "Invalid image.",
                        "category_id": str(self.category.pk),
                        "image": SimpleUploadedFile(
                            "fake.png", b"not an image", content_type="image/png"
                        ),
                    },
                )
                self.assertEqual(invalid.status_code, 400)

                current_image_path = article.image.path
                deleted = self.client.delete(self.api_detail(article.slug))
                self.assertEqual(deleted.status_code, 204)
                self.assertFalse(Path(current_image_path).exists())

    def test_validation_errors_and_full_put_requirements(self):
        self.client.force_login(self.admin)
        invalid_create = self.create_article(title=" ")
        self.assertEqual(invalid_create.status_code, 400)
        self.assertEqual(invalid_create.json()["error"]["code"], "VALIDATION_ERROR")

        invalid_put = self.client.put(
            self.api_detail(self.published.slug),
            data=json.dumps({"title": "Incomplete replacement"}),
            content_type="application/json",
        )
        self.assertEqual(invalid_put.status_code, 400)
        self.assertEqual(invalid_put.json()["error"]["code"], "VALIDATION_ERROR")

        full_put = self.client.put(
            self.api_detail(self.published.slug),
            data=json.dumps(
                {
                    "title": self.published.title,
                    "content": self.published.content,
                    "category_id": self.category.pk,
                    "status": Article.Status.PUBLISHED,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(full_put.status_code, 200)
        self.published.refresh_from_db()
        self.assertEqual(self.published.summary, "")

    def test_title_update_changes_slug_and_category_search_pagination_work(self):
        self.client.force_login(self.admin)
        update = self.client.patch(
            self.api_detail(self.published.slug),
            data=json.dumps({"title": "A new article title"}),
            content_type="application/json",
        )
        self.assertEqual(update.status_code, 200)
        self.assertEqual(update.json()["article"]["slug"], "a-new-article-title")

        self.client.logout()
        Article.objects.create(
            title="Second published article",
            slug="second-published-article",
            summary="Searchable summary phrase",
            content="Additional ideas for living sustainably",
            category=self.category,
            author=self.admin,
            status=Article.Status.PUBLISHED,
        )
        for search_term, expected_slug in (
            ("second published", "second-published-article"),
            ("searchable summary", "second-published-article"),
            ("published content", "a-new-article-title"),
        ):
            search_response = self.client.get("/api/articles/", {"search": search_term})
            self.assertEqual(search_response.status_code, 200)
            self.assertEqual(
                [item["slug"] for item in search_response.json()["results"]],
                [expected_slug],
            )

        response = self.client.get(
            "/api/articles/?category=lingkungan&page=1&page_size=1"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["pagination"]["page_size"], 1)
        self.assertEqual(response.json()["pagination"]["total_items"], 2)
        self.assertEqual(response.json()["pagination"]["total_pages"], 2)

    def test_missing_article_and_wrong_method_return_json_errors(self):
        self.client.force_login(self.admin)
        missing = self.client.delete(self.api_detail("missing-article"))
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["error"]["code"], "ARTICLE_NOT_FOUND")

        wrong_method = self.client.generic(
            "POST", self.api_detail(self.published.slug), data="{}"
        )
        self.assertEqual(wrong_method.status_code, 405)
        self.assertEqual(wrong_method["Allow"], "GET, PATCH, PUT, DELETE")

    def test_admin_can_delete_article_but_delete_requires_delete_method(self):
        self.client.force_login(self.admin)
        wrong_method = self.client.get(f"/articles/{self.draft.slug}/delete/")
        self.assertEqual(wrong_method.status_code, 405)
        self.assertEqual(wrong_method["Allow"], "DELETE")

        response = self.client.delete(self.api_detail(self.draft.slug))
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        self.assertFalse(Article.objects.filter(pk=self.draft.pk).exists())

    def test_category_list_access_and_admin_category_crud(self):
        anonymous = self.client.get("/api/categories/")
        self.assertEqual(anonymous.status_code, 401)

        self.client.force_login(self.user)
        listing = self.client.get("/api/categories/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()["results"][0]["slug"], "lingkungan")
        denied = self.client.post(
            "/api/categories/",
            data=json.dumps({"name": "Konsumsi"}),
            content_type="application/json",
        )
        self.assertEqual(denied.status_code, 403)

        self.client.force_login(self.admin)
        created = self.client.post(
            "/api/categories/",
            data=json.dumps({"name": "Konsumsi"}),
            content_type="application/json",
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["slug"], "konsumsi")

        duplicate = self.client.post(
            "/api/categories/",
            data=json.dumps({"name": "konsumsi"}),
            content_type="application/json",
        )
        self.assertEqual(duplicate.status_code, 400)

        renamed = self.client.patch(
            self.category_detail("konsumsi"),
            data=json.dumps({"name": "Konsumsi Berkelanjutan"}),
            content_type="application/json",
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()["slug"], "konsumsi-berkelanjutan")

    def test_category_delete_protects_used_categories_and_deletes_unused(self):
        self.client.force_login(self.admin)
        used = self.client.delete(self.category_detail(self.category.slug))
        self.assertEqual(used.status_code, 409)
        self.assertEqual(used.json()["error"]["code"], "CATEGORY_IN_USE")

        unused = ArticleCategory.objects.create(name="Unused")
        deleted = self.client.delete(self.category_detail(unused.slug))
        self.assertEqual(deleted.status_code, 204)
        self.assertFalse(ArticleCategory.objects.filter(pk=unused.pk).exists())


class ArticleReadAPITests(APITestCase):
    base_url = "/api/v1/articles/"

    @classmethod
    def setUpTestData(cls):
        cls.member = User.objects.create_user(
            username="reader", email="reader@example.com"
        )
        cls.admin = User.objects.create_user(
            username="editor", email="editor@example.com", role=User.Role.ADMIN
        )
        cls.category = ArticleCategory.objects.create(name="Urban Gardening")
        cls.private_category = ArticleCategory.objects.create(name="Draft Topic")
        cls.tag = Tag.objects.create(name="Compost")
        cls.private_tag = Tag.objects.create(name="Draft Tag")
        cls.published = Article.objects.create(
            title="Plant a balcony garden",
            summary="Grow food in small spaces",
            content=" ".join(["soil"] * 400),
            author=cls.admin,
            category=cls.category,
            status=Article.Status.PUBLISHED,
            published_at=timezone.now(),
        )
        cls.published.tags.add(cls.tag)
        cls.private_articles = {
            status: Article.objects.create(
                title=f"Private {status}",
                content="Private soil notes",
                author=cls.member,
                category=cls.private_category,
                status=status,
            )
            for status in (
                Article.Status.DRAFT,
                Article.Status.PENDING,
                Article.Status.REJECTED,
            )
        }
        cls.private_articles[Article.Status.DRAFT].tags.add(cls.private_tag)
        cls.other_draft = Article.objects.create(
            title="Other draft",
            author=cls.admin,
            category=cls.category,
        )

    def authenticate(self, user):
        token, _ = Token.objects.get_or_create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

    def detail(self, article):
        return self.client.get(f"{self.base_url}{article.slug}/")

    def finish(self, article):
        return self.client.post(f"{self.base_url}{article.slug}/finished/")

    def article_payload(self, **overrides):
        return {
            "title": "My new article",
            "content": "A new article body",
            "category": self.category.pk,
            **overrides,
        }

    def test_mine_lists_only_owned_articles_and_counts_all_statuses_when_filtered(self):
        url = f"{self.base_url}mine/"
        self.assertEqual(self.client.get(url).status_code, 401)
        self.authenticate(self.member)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {item["id"] for item in response.json()["results"]},
            {article.pk for article in self.private_articles.values()},
        )
        counts = {"DRAFT": 1, "PENDING": 1, "REJECTED": 1, "PUBLISHED": 0}
        self.assertEqual(response.json()["counts"], counts)
        filtered = self.client.get(url, {"status": "REJECTED"}).json()
        self.assertEqual([item["status"] for item in filtered["results"]], ["REJECTED"])
        self.assertEqual(filtered["counts"], counts)
        self.assertEqual(self.client.get(url, {"status": "invalid"}).status_code, 400)
        self.authenticate(self.admin)
        self.assertEqual(
            {item["id"] for item in self.client.get(url).json()["results"]},
            {self.other_draft.pk, self.published.pk},
        )

    def test_member_creates_edits_and_deletes_own_article(self):
        self.authenticate(self.member)
        response = self.client.post(
            self.base_url,
            self.article_payload(
                summary="Intro",
                tags=[self.tag.pk],
                new_tags="compost, Soil Care",
                author=self.admin.pk,
            ),
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        article = Article.objects.get(pk=response.json()["id"])
        self.assertEqual(article.author, self.member)
        self.assertEqual(article.status, Article.Status.DRAFT)
        self.assertEqual(
            set(article.tags.values_list("slug", flat=True)), {"compost", "soil-care"}
        )
        url = f"{self.base_url}{article.slug}/"
        response = self.client.patch(url, {"title": "Renamed article"}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.json()["slug"], "renamed-article")
        self.assertEqual(response.json()["summary"], "Intro")
        self.assertEqual(len(response.json()["tags"]), 2)
        self.assertEqual(self.client.get(url).status_code, 404)

        url = f"{self.base_url}renamed-article/"
        response = self.client.put(
            url, self.article_payload(title="Renamed article"), format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.json()["summary"], "")
        self.assertEqual(response.json()["tags"], [])
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertFalse(Article.objects.filter(pk=article.pk).exists())

    def test_write_permissions_for_guest_and_member(self):
        self.assertEqual(self.client.post(self.base_url, {}).status_code, 401)
        for method in (self.client.put, self.client.patch, self.client.delete):
            self.assertEqual(
                method(f"{self.base_url}{self.published.slug}/").status_code, 401
            )
        self.authenticate(self.member)
        for article in (self.published, self.other_draft):
            url = f"{self.base_url}{article.slug}/"
            self.assertEqual(
                self.client.patch(url, {"title": "Forbidden"}).status_code, 403
            )
            self.assertEqual(self.client.delete(url).status_code, 403)
        owned = self.private_articles[Article.Status.DRAFT]
        Article.objects.filter(pk=owned.pk).update(status=Article.Status.PUBLISHED)
        url = f"{self.base_url}{owned.slug}/"
        self.assertEqual(
            self.client.patch(url, {"title": "Forbidden"}).status_code, 403
        )
        self.assertEqual(self.client.delete(url).status_code, 403)

    def test_member_submission_records_timestamp_and_never_publishes_directly(self):
        self.authenticate(self.member)
        response = self.client.post(
            self.base_url, self.article_payload(status="PUBLISHED"), format="json"
        )
        self.assertEqual(response.status_code, 201, response.data)
        article = Article.objects.get(pk=response.json()["id"])
        self.assertEqual(article.status, Article.Status.PENDING)
        self.assertIsNone(article.published_at)
        self.assertIsNotNone(article.submitted_at)
        submitted_at = article.submitted_at
        url = f"{self.base_url}{article.slug}/"
        self.assertEqual(self.client.patch(url, {"status": "PENDING"}).status_code, 200)
        article.refresh_from_db()
        self.assertEqual(article.submitted_at, submitted_at)
        rejected = self.private_articles[Article.Status.REJECTED]
        response = self.client.patch(
            f"{self.base_url}{rejected.slug}/", {"status": "PUBLISHED"}
        )
        self.assertEqual(response.json()["status"], "PENDING")
        self.assertIsNotNone(response.json()["submitted_at"])
        self.assertIsNone(response.json()["published_at"])

    def test_admin_can_publish_draft_and_manage_articles_of_other_users(self):
        self.authenticate(self.admin)
        created = self.client.post(
            self.base_url, self.article_payload(status="PUBLISHED"), format="json"
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.json()["status"], "PUBLISHED")
        self.assertIsNotNone(created.json()["published_at"])
        draft = self.private_articles[Article.Status.DRAFT]
        url = f"{self.base_url}{draft.slug}/"
        published = self.client.patch(url, {"status": "PUBLISHED"})
        self.assertEqual(published.status_code, 200, published.data)
        published_at = published.json()["published_at"]
        self.assertIsNotNone(published_at)
        self.assertEqual(published.json()["status"], "PUBLISHED")
        edited = self.client.patch(url, {"summary": "Updated"}).json()
        self.assertEqual(edited["published_at"], published_at)
        drafted = self.client.patch(url, {"status": "DRAFT"}).json()
        self.assertEqual(drafted["status"], "DRAFT")
        self.assertIsNone(drafted["published_at"])
        draft.refresh_from_db()
        self.assertEqual(draft.author, self.member)
        self.assertEqual(self.client.delete(url).status_code, 204)

    def test_write_validation_rejects_invalid_fields_and_image(self):
        self.authenticate(self.member)
        for overrides, field in (
            ({"title": " "}, "title"),
            ({"title": "a" * 201}, "title"),
            ({"content": ""}, "content"),
            ({"category": 99999}, "category"),
            ({"tags": [99999]}, "tags"),
            ({"new_tags": "Soil, soil"}, "new_tags"),
            ({"status": "invalid"}, "status"),
        ):
            with self.subTest(field=field):
                response = self.client.post(
                    self.base_url, self.article_payload(**overrides), format="json"
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json())
        response = self.client.post(
            self.base_url,
            self.article_payload(image=SimpleUploadedFile("bad.png", b"not an image")),
            format="multipart",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("image", response.json())
        self.assertFalse(Article.objects.filter(title="My new article").exists())

    def test_multipart_image_replacement_clear_and_delete_clean_storage(self):
        self.authenticate(self.member)
        image_data = BytesIO()
        Image.new("RGB", (3, 3)).save(image_data, format="PNG")

        def upload(name):
            return SimpleUploadedFile(
                name, image_data.getvalue(), content_type="image/png"
            )

        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            bad = self.client.post(
                self.base_url,
                self.article_payload(image=upload("wrong.jpg")),
                format="multipart",
            )
            self.assertEqual(bad.status_code, 400)
            created = self.client.post(
                self.base_url,
                self.article_payload(image=upload("first.png"), tags=[self.tag.pk]),
                format="multipart",
            )
            self.assertEqual(created.status_code, 201, created.data)
            article = Article.objects.get(pk=created.json()["id"])
            self.assertEqual(list(article.tags.all()), [self.tag])
            original_path = Path(article.image.path)
            self.assertTrue(original_path.exists())
            url = f"{self.base_url}{article.slug}/"
            with patch(
                "apps.articles.serializers.add_new_tags",
                side_effect=RuntimeError("Simulated failure saving tags"),
            ):
                with self.assertRaisesMessage(
                    RuntimeError, "Simulated failure saving tags"
                ):
                    self.client.patch(
                        url,
                        {"image": upload("rolled-back.png"), "summary": "Unsaved"},
                        format="multipart",
                    )
            article.refresh_from_db()
            self.assertEqual(article.summary, "")
            self.assertEqual(Path(article.image.path), original_path)
            self.assertTrue(original_path.exists())
            self.assertFalse((original_path.parent / "rolled-back.png").exists())

            with self.captureOnCommitCallbacks(execute=True):
                changed = self.client.patch(
                    url, {"image": upload("replacement.png")}, format="multipart"
                )
            self.assertEqual(changed.status_code, 200, changed.data)
            article.refresh_from_db()
            replacement_path = Path(article.image.path)
            self.assertTrue(replacement_path.exists())
            self.assertFalse(original_path.exists())

            with self.captureOnCommitCallbacks(execute=True):
                cleared = self.client.patch(
                    url, {"clear_image": True}, format="multipart"
                )
            self.assertEqual(cleared.status_code, 200, cleared.data)
            self.assertIsNone(cleared.json()["image_url"])
            self.assertFalse(replacement_path.exists())

            self.assertEqual(
                self.client.patch(
                    url, {"image": upload("last.png")}, format="multipart"
                ).status_code,
                200,
            )
            article.refresh_from_db()
            last_path = Path(article.image.path)
            self.assertTrue(last_path.exists())
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.client.delete(url).status_code, 204)
            self.assertFalse(last_path.exists())

    def test_guest_cannot_finish_article_or_access_reader_stats(self):
        self.assertEqual(self.finish(self.published).status_code, 401)
        self.assertEqual(self.client.get(f"{self.base_url}stats/").status_code, 401)
        self.assertFalse(ArticleRead.objects.exists())

    def test_finish_records_read_once_and_updates_challenge(self):
        today = timezone.localdate()
        challenge = Challenge.objects.create(
            title="Finish an article",
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=1),
            is_published=True,
            goal_type=Challenge.GoalType.ARTICLES_READ,
            goal_target=1,
        )
        participation = ChallengeParticipation.objects.create(
            challenge=challenge, user=self.member
        )
        self.authenticate(self.member)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.finish(self.published)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.json(), {"read": True, "created": True, "total_read": 1}
        )
        participation.refresh_from_db()
        self.assertIsNotNone(participation.completed_at)

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            repeated = self.finish(self.published)
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(
            repeated.json(), {"read": True, "created": False, "total_read": 1}
        )
        self.assertEqual(
            list(ArticleRead.objects.values_list("user_id", "article_id")),
            [(self.member.pk, self.published.pk)],
        )
        self.assertEqual(callbacks, [])

    def test_unpublished_articles_cannot_be_finished_by_author_or_admin(self):
        for user in (self.member, self.admin):
            self.authenticate(user)
            for article in self.private_articles.values():
                with self.subTest(user=user, status=article.status):
                    self.assertEqual(self.finish(article).status_code, 404)
        self.assertFalse(ArticleRead.objects.exists())

    def test_finished_route_preserves_explicit_detail_url(self):
        Article.objects.filter(pk=self.published.pk).update(slug="finished")
        trackable = Article.objects.create(
            title="Detail",
            category=self.category,
            author=self.member,
            status=Article.Status.PUBLISHED,
        )
        url = f"{self.base_url}detail/finished/"
        self.assertEqual(self.client.get(url).json()["id"], self.published.pk)
        self.assertEqual(self.client.post(url).status_code, 401)
        self.authenticate(self.member)
        self.assertEqual(self.client.post(url).status_code, 201)
        self.assertEqual(ArticleRead.objects.get(user=self.member).article, trackable)

    def test_read_by_me_depends_on_request_user_in_list_and_detail(self):
        ArticleRead.objects.create(user=self.member, article=self.published)
        for user in (None, self.member, self.admin):
            with self.subTest(user=user):
                if user:
                    self.authenticate(user)
                expected = user == self.member
                listed = self.client.get(self.base_url).json()
                self.assertIs(listed[0]["read_by_me"], expected)
                self.assertIs(
                    self.detail(self.published).json()["read_by_me"], expected
                )

    def test_read_status_query_count_does_not_grow_with_article_count(self):
        self.authenticate(self.member)
        with CaptureQueriesContext(connection) as single_article:
            response = self.client.get(self.base_url)
        self.assertEqual(len(response.json()), 1)

        second = Article.objects.create(
            title="Another published article",
            category=self.category,
            author=self.member,
            status=Article.Status.PUBLISHED,
        )
        ArticleRead.objects.create(user=self.member, article=second)
        with CaptureQueriesContext(connection) as two_articles:
            response = self.client.get(self.base_url)
        self.assertEqual(
            {item["id"]: item["read_by_me"] for item in response.json()},
            {self.published.pk: False, second.pk: True},
        )
        self.assertEqual(len(two_articles), len(single_article))
        related = self.detail(self.published).json()["related_articles"]
        self.assertIs(related[0]["read_by_me"], True)

    def test_reader_stats_count_only_current_users_reads_and_articles(self):
        ArticleRead.objects.create(user=self.member, article=self.published)
        owned = Article.objects.create(
            title="Members published article",
            category=self.category,
            author=self.member,
            status=Article.Status.PUBLISHED,
        )
        ArticleRead.objects.create(user=self.admin, article=self.published)
        ArticleRead.objects.create(user=self.admin, article=owned)
        self.authenticate(self.member)
        response = self.client.get(f"{self.base_url}stats/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"read": 1, "mine": 4})

    def test_list_preserves_response_shape_and_searches_all_fields(self):
        for term in ("BALCONY", " small spaces ", "soil", "urban gardening"):
            with self.subTest(term=term):
                response = self.client.get(
                    self.base_url, {"search": term, "page_size": 1}
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response.json(),
                    [
                        {
                            "id": self.published.id,
                            "title": self.published.title,
                            "slug": self.published.slug,
                            "summary": self.published.summary,
                            "category": {
                                "id": self.category.id,
                                "name": self.category.name,
                                "slug": self.category.slug,
                            },
                            "tags": [
                                {
                                    "id": self.tag.id,
                                    "name": self.tag.name,
                                    "slug": self.tag.slug,
                                }
                            ],
                            "age_category": "all",
                            "author_name": self.admin.display_name,
                            "image_url": None,
                            "read_by_me": False,
                            "published_at": timezone.localtime(
                                self.published.published_at
                            ).isoformat(),
                        }
                    ],
                )

    def test_filters_combine_and_hidden_tags_are_unavailable(self):
        for category in (self.category.slug, self.category.name.upper()):
            with self.subTest(category=category):
                params = {"category": category, "tag": self.tag.slug, "search": "soil"}
                response = self.client.get(self.base_url, params)
                self.assertEqual(
                    [item["id"] for item in response.json()], [self.published.pk]
                )
        self.assertEqual(
            self.client.get(self.base_url, {"category": "missing"}).json(), []
        )
        response = self.client.get(self.base_url, {"tag": self.private_tag.slug})
        self.assertEqual(response.status_code, 400)
        self.assertIn("tag", response.json())

    def test_status_filter_matches_website_roles(self):
        for user in (None, self.member):
            if user:
                self.authenticate(user)
            response = self.client.get(self.base_url, {"status": Article.Status.DRAFT})
            self.assertEqual(
                [item["id"] for item in response.json()], [self.published.pk]
            )

        self.authenticate(self.admin)
        self.assertEqual(
            [item["id"] for item in self.client.get(self.base_url).json()],
            [self.published.pk],
        )
        for status, article in self.private_articles.items():
            with self.subTest(status=status):
                response = self.client.get(
                    self.base_url,
                    {"status": status, "category": self.private_category.slug},
                )
                self.assertEqual([item["id"] for item in response.json()], [article.pk])
        self.assertEqual(
            self.client.get(self.base_url, {"status": "unknown"}).status_code, 400
        )

    def test_detail_visibility_with_accounts_tokens(self):
        for article in self.private_articles.values():
            self.assertEqual(self.detail(article).status_code, 404)
        self.authenticate(self.member)
        for article in self.private_articles.values():
            self.assertEqual(self.detail(article).status_code, 200)
        self.assertEqual(self.detail(self.other_draft).status_code, 404)
        self.authenticate(self.admin)
        self.assertEqual(self.detail(self.other_draft).status_code, 200)
        self.assertEqual(self.client.get(f"{self.base_url}missing/").status_code, 404)
        self.client.credentials(HTTP_AUTHORIZATION="Token invalid")
        self.assertEqual(self.detail(self.published).status_code, 401)

    def test_admin_pending_list_orders_oldest_submission_first(self):
        recent = self.private_articles[Article.Status.PENDING]
        recent.submitted_at = timezone.now()
        recent.save(update_fields=["submitted_at"])
        older = Article.objects.create(
            title="Earlier submission",
            author=self.member,
            category=self.category,
            status=Article.Status.PENDING,
            submitted_at=recent.submitted_at - timedelta(days=1),
        )
        self.authenticate(self.admin)
        response = self.client.get(self.base_url, {"status": Article.Status.PENDING})
        self.assertEqual(
            [item["id"] for item in response.json()], [older.pk, recent.pk]
        )

    def test_detail_returns_reader_count_and_three_latest_published_related(self):
        related = [
            Article.objects.create(
                title=f"Related {index}",
                author=self.admin,
                category=self.category,
                status=Article.Status.PUBLISHED,
                published_at=timezone.now(),
            )
            for index in range(4)
        ]
        Article.objects.create(
            title="Different category",
            author=self.admin,
            category=self.private_category,
            status=Article.Status.PUBLISHED,
            published_at=timezone.now(),
        )
        ArticleRead.objects.create(user=self.member, article=self.published)
        response = self.detail(self.published)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["content"], self.published.content)
        self.assertEqual(response.json()["reading_minutes"], 2)
        self.assertEqual(response.json()["reads_count"], 1)
        self.assertEqual(
            [item["id"] for item in response.json()["related_articles"]],
            [article.pk for article in reversed(related[-3:])],
        )
        self.assertEqual(ArticleRead.objects.filter(article=self.published).count(), 1)

    def test_taxonomy_lists_follow_status_visibility(self):
        for route, public_item, private_item in (
            ("categories", self.category, self.private_category),
            ("tags", self.tag, self.private_tag),
        ):
            with self.subTest(route=route):
                url = f"{self.base_url}{route}/"
                params = {"status": Article.Status.DRAFT}
                self.client.credentials()
                response = self.client.get(url, params)
                self.assertEqual(
                    response.json(),
                    [
                        {
                            "id": public_item.pk,
                            "name": public_item.name,
                            "slug": public_item.slug,
                        }
                    ],
                )
                self.authenticate(self.member)
                self.assertEqual(self.client.get(url, params).json(), response.json())
                self.authenticate(self.admin)
                self.assertIn(
                    private_item.slug,
                    [item["slug"] for item in self.client.get(url, params).json()],
                )
                if route == "tags":
                    self.assertEqual(self.client.post(url, {}).status_code, 405)

    def test_admin_manages_categories_by_id_and_model_generates_slug(self):
        self.authenticate(self.admin)
        url = f"{self.base_url}categories/"
        created = self.client.post(
            url, {"name": "  Rain Garden  ", "slug": "ignored"}, format="json"
        )
        self.assertEqual(created.status_code, 201, created.data)
        pk = created.json()["id"]
        self.assertEqual(
            created.json(), {"id": pk, "name": "Rain Garden", "slug": "rain-garden"}
        )
        detail_url = f"{url}{pk}/"
        renamed = self.client.put(detail_url, {"name": "Water Garden"}, format="json")
        self.assertEqual(renamed.status_code, 200, renamed.data)
        self.assertEqual(renamed.json()["slug"], "water-garden")
        patched = self.client.patch(detail_url, {"name": "WATER GARDEN"}, format="json")
        self.assertEqual(patched.status_code, 200, patched.data)
        self.assertEqual(patched.json()["slug"], "water-garden")
        self.assertEqual(self.client.delete(detail_url).status_code, 204)
        self.assertFalse(ArticleCategory.objects.filter(pk=pk).exists())

    def test_category_write_requires_admin_token(self):
        url = f"{self.base_url}categories/"
        detail_url = f"{url}{self.category.pk}/"
        for user, expected in ((None, 401), (self.member, 403)):
            with self.subTest(user=user):
                if user:
                    self.authenticate(user)
                self.assertEqual(
                    self.client.post(url, {"name": "New category"}).status_code,
                    expected,
                )
                self.assertEqual(
                    self.client.put(detail_url, {"name": "Renamed"}).status_code,
                    expected,
                )
                self.assertEqual(
                    self.client.patch(detail_url, {"name": "Renamed"}).status_code,
                    expected,
                )
                self.assertEqual(self.client.delete(detail_url).status_code, expected)
        self.category.refresh_from_db()
        self.assertEqual(self.category.name, "Urban Gardening")
        self.assertFalse(ArticleCategory.objects.filter(name="New category").exists())

    def test_category_validation_matches_website(self):
        self.authenticate(self.admin)
        url = f"{self.base_url}categories/"
        for payload in (
            {},
            {"name": "   "},
            {"name": "a" * 101},
            {"name": " urban GARDENING "},
        ):
            with self.subTest(payload=payload):
                response = self.client.post(url, payload, format="json")
                self.assertEqual(response.status_code, 400)
                self.assertIn("name", response.json())
        detail_url = f"{url}{self.category.pk}/"
        for name in ("", "a" * 101, self.private_category.name.upper()):
            with self.subTest(name=name):
                response = self.client.patch(detail_url, {"name": name}, format="json")
                self.assertEqual(response.status_code, 400)
                self.assertIn("name", response.json())
        self.assertEqual(
            self.client.put(detail_url, {}, format="json").status_code, 400
        )

    def test_category_used_only_by_unpublished_articles_is_protected(self):
        self.authenticate(self.admin)
        url = f"{self.base_url}categories/{self.private_category.pk}/"
        response = self.client.delete(url)
        self.assertEqual(response.status_code, 409)
        self.assertIn("masih dipakai artikel", response.json()["detail"])
        self.assertTrue(
            ArticleCategory.objects.filter(pk=self.private_category.pk).exists()
        )
        self.assertEqual(
            Article.objects.filter(category=self.private_category).count(), 3
        )

    def test_category_management_counts_and_form_options_have_separate_visibility(self):
        url = f"{self.base_url}categories/"
        management = {"scope": "management"}
        form = {"scope": "form"}
        self.assertEqual(self.client.get(url, management).status_code, 401)
        self.assertEqual(self.client.get(url, form).status_code, 401)
        empty = ArticleCategory.objects.create(name="Unused API Category")
        self.authenticate(self.member)
        self.assertEqual(self.client.get(url, management).status_code, 403)
        form_response = self.client.get(url, form)
        self.assertEqual(form_response.status_code, 200)
        form_options = {item["id"]: item for item in form_response.json()}
        self.assertEqual(
            form_options[empty.pk],
            {"id": empty.pk, "name": empty.name, "slug": empty.slug},
        )
        self.assertEqual(
            set(form_options[self.private_category.pk]), {"id", "name", "slug"}
        )
        self.assertEqual(
            [item["id"] for item in self.client.get(url).json()], [self.category.pk]
        )

        self.authenticate(self.admin)
        with CaptureQueriesContext(connection) as initial_queries:
            response = self.client.get(url, management)
        self.assertEqual(response.status_code, 200)
        counts = {
            item["id"]: (item["total"], item["published"]) for item in response.json()
        }
        self.assertEqual(counts[self.category.pk], (2, 1))
        self.assertEqual(counts[self.private_category.pk], (3, 0))
        self.assertEqual(counts[empty.pk], (0, 0))
        added = ArticleCategory.objects.create(name="Another unused API category")
        with CaptureQueriesContext(connection) as more_queries:
            response = self.client.get(url, management)
        self.assertIn(added.pk, [item["id"] for item in response.json()])
        self.assertEqual(len(more_queries), len(initial_queries))

    def test_article_slug_matching_taxonomy_route_has_detail_url(self):
        Article.objects.filter(pk=self.published.pk).update(slug="tags")
        response = self.client.get(f"{self.base_url}detail/tags/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], self.published.pk)
        self.assertEqual(
            self.client.post(f"{self.base_url}detail/tags/", {}).status_code, 405
        )
