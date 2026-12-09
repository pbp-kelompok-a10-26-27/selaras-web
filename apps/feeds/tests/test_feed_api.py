import json
from datetime import date
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.test.client import BOUNDARY, RequestFactory, encode_multipart
from django.urls import reverse
from rest_framework.test import APIClient

from apps.challenges.models import Challenge, ChallengeParticipation
from apps.feeds import views
from apps.feeds.models import Comment, Like, Post


class FeedApiTests(TestCase):
    def setUp(self):
        media_directory = TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        media_settings = override_settings(MEDIA_ROOT=media_directory.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username="feed-user",
            email="feed-user@example.com",
            password="test-password",
        )
        self.other_user = user_model.objects.create_user(
            username="other-user",
            email="other-user@example.com",
            password="test-password",
        )
        self.admin = user_model.objects.create_user(
            username="feed-admin",
            email="feed-admin@example.com",
            password="test-password",
            role="admin",
        )
        self.challenge = Challenge.objects.create(
            title="Zero Waste Week",
            description="Reduce waste.",
            start_date=date(2026, 10, 1),
            end_date=date(2026, 10, 31),
            is_published=True,
        )
        ChallengeParticipation.objects.create(challenge=self.challenge, user=self.user)
        self.post = Post.objects.create(
            author=self.other_user,
            challenge=self.challenge,
            content="Progress update",
        )
        self.client.force_login(self.user)

    def test_create_requires_participation_and_trims_content(self):
        path = "/api/v1/posts"
        data = {"content": "  My progress  ", "challenge_id": str(self.challenge.pk)}
        body = encode_multipart(BOUNDARY, data)
        response = self.client.post(
            path,
            body,
            content_type=f"multipart/form-data; boundary={BOUNDARY}",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["data"]["content"], "My progress")
        self.assertEqual(Post.objects.filter(author=self.user).count(), 1)

        self.client.force_login(self.other_user)
        response = self.client.post(
            path,
            body,
            content_type=f"multipart/form-data; boundary={BOUNDARY}",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "NOT_CHALLENGE_PARTICIPANT")

    def test_api_rejects_images_larger_than_10_mb(self):
        image = SimpleUploadedFile(
            "large.png",
            b"\x89PNG\r\n\x1a\n" + b"\x00" * (10 * 1024 * 1024),
            content_type="image/png",
        )
        response = self.client.post(
            "/api/v1/posts",
            {
                "content": "Large photo",
                "challenge_id": str(self.challenge.pk),
                "image": image,
            },
        )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["error"]["code"], "PAYLOAD_TOO_LARGE")

    def test_feed_form_rejects_images_larger_than_10_mb(self):
        image = SimpleUploadedFile(
            "large.png",
            b"\x89PNG\r\n\x1a\n" + b"\x00" * (10 * 1024 * 1024),
            content_type="image/png",
        )
        response = self.client.post(
            reverse("feeds:create"),
            {
                "content": "Large photo",
                "images": image,
            },
        )
        self.assertEqual(response.status_code, 422)
        self.assertContains(response, "Ukuran foto maksimal 10 MB.", status_code=422)

    def test_create_without_challenge_is_allowed(self):
        body = encode_multipart(BOUNDARY, {"content": "Standalone post"})
        response = self.client.post(
            "/api/v1/posts",
            body,
            content_type=f"multipart/form-data; boundary={BOUNDARY}",
        )
        self.assertEqual(response.status_code, 201)
        self.assertIsNone(response.json()["data"]["challenge"])
        self.assertIsNone(Post.objects.get(author=self.user).challenge)

    @override_settings(ROOT_URLCONF="apps.feeds.tests.media_test_urls")
    def test_feed_page_button_opens_post_form_and_accepts_upload(self):
        response = self.client.get(reverse("feeds:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Buat postingan")
        self.assertContains(response, "feed-create-link")
        self.assertContains(response, reverse("feeds:create"))

        response = self.client.get(reverse("feeds:create"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Challenge (opsional)")
        self.assertContains(response, 'type="file"')
        self.assertContains(response, "feed-image-input")
        self.assertContains(response, "total maksimal 10 MB")
        self.assertContains(response, "multiple")
        self.assertContains(response, "Bagikan postingan")
        self.assertContains(response, "feed-submit-button")

        image = SimpleUploadedFile(
            "progress.png",
            b"\x89PNG\r\n\x1a\n" + b"\x00" * 24,
            content_type="image/png",
        )
        response = self.client.post(
            reverse("feeds:create"),
            {
                "challenge": str(self.challenge.pk),
                "content": "  Progress from the page  ",
                "images": image,
            },
        )
        self.assertRedirects(response, reverse("feeds:list"))
        created = Post.objects.get(author=self.user)
        self.assertEqual(created.content, "Progress from the page")
        photo = created.images.get()
        self.assertTrue(photo.image.name.startswith("posts/"))

        image_response = self.client.get(photo.image.url)
        image_content = b"".join(image_response.streaming_content)
        image_response.close()
        self.assertEqual(
            image_response.status_code,
            200,
        )
        self.assertEqual(image_content, b"\x89PNG\r\n\x1a\n" + b"\x00" * 24)

    def test_feed_form_allows_post_without_challenge(self):
        self.client.force_login(self.other_user)
        response = self.client.post(
            reverse("feeds:create"),
            {"content": "Standalone from the feed"},
        )
        self.assertRedirects(response, reverse("feeds:list"))
        created = Post.objects.get(
            author=self.other_user, content="Standalone from the feed"
        )
        self.assertIsNone(created.challenge)

    def test_post_content_box_links_to_post_detail(self):
        another_post = Post.objects.create(
            author=self.other_user,
            challenge=self.challenge,
            content="Another progress update",
        )
        response = self.client.get(reverse("feeds:list"))
        detail_url = reverse("feeds:detail", args=(self.post.pk,))
        another_detail_url = reverse("feeds:detail", args=(another_post.pk,))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'href="{detail_url}"')
        self.assertContains(response, f'href="{detail_url}#comments"')
        self.assertContains(response, f'href="{another_detail_url}#comments"')
        self.assertContains(
            response,
            f'aria-label="Buka detail postingan: {self.post.content}"',
        )
        self.assertNotContains(response, "Lihat detail")

    def test_feed_card_has_like_button_and_like_unlike_toggle(self):
        response = self.client.get(reverse("feeds:list"))
        self.assertContains(response, "data-like-label>Suka<")
        self.assertContains(response, "feed-like-button")

        response = self.client.post(
            reverse("feeds:like", args=(self.post.pk,)),
            {"action": "like", "return_to": "feed"},
        )
        self.assertRedirects(response, f"{reverse('feeds:list')}#post-{self.post.pk}")
        self.assertTrue(Like.objects.filter(post=self.post, user=self.user).exists())

        response = self.client.get(reverse("feeds:list"))
        self.assertContains(response, "data-like-label>Disukai<")

        response = self.client.post(
            reverse("feeds:like", args=(self.post.pk,)),
            {"action": "unlike", "return_to": "feed"},
        )
        self.assertRedirects(response, f"{reverse('feeds:list')}#post-{self.post.pk}")
        self.assertFalse(Like.objects.filter(post=self.post, user=self.user).exists())

    def test_like_button_is_available_to_admin(self):
        response = self.client.get(reverse("feeds:detail", args=(self.post.pk,)))
        self.assertContains(response, "data-like-label>Suka<")
        self.assertContains(response, 'name="return_to" value="detail"')

        self.client.force_login(self.admin)
        response = self.client.get(reverse("feeds:list"))
        self.assertContains(response, "data-like-label>Suka<")

    def test_admin_can_create_post_from_feed_page(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("feeds:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Buat postingan")
        response = self.client.get(reverse("feeds:create"))
        self.assertEqual(response.status_code, 200)
        response = self.client.post(
            reverse("feeds:create"),
            {"content": "Admin post"},
        )
        self.assertRedirects(response, reverse("feeds:list"))
        self.assertTrue(
            Post.objects.filter(author=self.admin, content="Admin post").exists()
        )
        api_response = self.client.post(
            "/api/v1/posts",
            encode_multipart(BOUNDARY, {"content": "Admin API post"}),
            content_type=f"multipart/form-data; boundary={BOUNDARY}",
        )
        self.assertEqual(api_response.status_code, 201)
        self.assertEqual(
            api_response.json()["data"]["author"]["id"], str(self.admin.pk)
        )

    def test_comment_reply_depth_and_owner_rules(self):
        root_response = self.client.post(
            f"/api/v1/posts/{self.post.pk}/comments",
            data=json.dumps({"content": " Nice work! "}),
            content_type="application/json",
        )
        self.assertEqual(root_response.status_code, 201)
        root_id = root_response.json()["data"]["id"]

        reply_response = self.client.post(
            f"/api/v1/comments/{root_id}/replies",
            data=json.dumps({"content": "Thank you!"}),
            content_type="application/json",
        )
        self.assertEqual(reply_response.status_code, 201)
        reply_id = reply_response.json()["data"]["id"]

        nested_response = self.client.post(
            f"/api/v1/comments/{reply_id}/replies",
            data=json.dumps({"content": "Nested reply"}),
            content_type="application/json",
        )
        self.assertEqual(nested_response.status_code, 422)
        self.assertEqual(
            nested_response.json()["error"]["code"], "REPLY_DEPTH_EXCEEDED"
        )

        self.client.force_login(self.other_user)
        edit_response = self.client.patch(
            f"/api/v1/comments/{root_id}",
            data=json.dumps({"content": "Changed"}),
            content_type="application/json",
        )
        self.assertEqual(edit_response.status_code, 403)
        self.assertEqual(edit_response.json()["error"]["code"], "NOT_OWNER")

    def test_comment_list_returns_root_comments_with_one_reply_level(self):
        root = Comment.objects.create(
            post=self.post, author=self.user, content="Root comment"
        )
        Comment.objects.create(
            post=self.post,
            author=self.other_user,
            parent=root,
            content="Reply",
        )
        response = self.client.get(f"/api/v1/posts/{self.post.pk}/comments")
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["id"], str(root.pk))
        self.assertEqual(data[0]["replies"][0]["content"], "Reply")
        self.assertNotIn("replies", data[0]["replies"][0])

    def test_comment_and_post_authors_carry_username_and_photo(self):
        self.other_user.first_name = "Budi"
        self.other_user.avatar = SimpleUploadedFile(
            "me.png", b"png", content_type="image/png"
        )
        self.other_user.save()
        post = Post.objects.create(author=self.other_user, content="Hello")
        root = Comment.objects.create(post=post, author=self.other_user, content="Hi")
        Comment.objects.create(
            post=post, author=self.user, parent=root, content="Reply"
        )

        comments = self.client.get(f"/api/v1/feed/posts/{post.pk}/comments/").json()[
            "data"
        ]
        author = comments[0]["author"]
        self.assertEqual(author["name"], "Budi")
        self.assertEqual(author["username"], "other-user")
        self.assertTrue(author["avatar_url"].startswith("http://testserver/media/"))
        # A reply from someone without a photo still has an (empty) one
        reply_author = comments[0]["replies"][0]["author"]
        self.assertEqual(reply_author["username"], "feed-user")
        self.assertEqual(reply_author["avatar_url"], "")

        listing = self.client.get("/api/v1/feed/posts/").json()["data"]
        mine = next(item for item in listing if item["id"] == str(post.pk))
        self.assertEqual(mine["author"]["username"], "other-user")
        self.assertTrue(mine["author"]["avatar_url"].endswith(".png"))

    def test_get_comment_json_returns_serialized_comments(self):
        comment = Comment.objects.create(
            post=self.post,
            author=self.other_user,
            content="Serialized comment",
        )
        request = RequestFactory().get("/comments.json")
        request.user = self.user

        response = views.get_comment_json(request)

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(len(payload["data"]), 1)
        self.assertEqual(
            payload["data"][0],
            {
                "id": str(comment.pk),
                "post_id": str(self.post.pk),
                "parent_id": None,
                "content": "Serialized comment",
                "author": {
                    "id": str(self.other_user.pk),
                    "name": self.other_user.get_username(),
                    "avatar_url": "",
                    "badge": None,
                },
                "created_at": comment.created_at.isoformat(),
                "updated_at": comment.updated_at.isoformat(),
            },
        )

    def test_post_detail_displays_comment_form_and_existing_comments(self):
        Comment.objects.create(
            post=self.post,
            author=self.other_user,
            content="Existing comment",
        )
        response = self.client.get(reverse("feeds:detail", args=(self.post.pk,)))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tambahkan komentar")
        self.assertContains(response, "Kirim komentar")
        self.assertContains(response, "Existing comment")
        self.assertContains(response, '<textarea name="content"')
        self.assertContains(response, 'rows="4"')
        self.assertContains(response, "feed-comment-textarea")
        self.assertContains(response, "feed-comments-heading")
        self.assertContains(response, "feed-comment-count")

    def test_web_comment_form_creates_comment_and_redirects_to_detail(self):
        response = self.client.post(
            reverse("feeds:comment_create", args=(self.post.pk,)),
            {"content": "  A comment from the page  "},
        )
        self.assertRedirects(response, reverse("feeds:detail", args=(self.post.pk,)))
        comment = Comment.objects.get(post=self.post, author=self.user)
        self.assertEqual(comment.content, "A comment from the page")

    def test_web_comment_form_shows_validation_error(self):
        response = self.client.post(
            reverse("feeds:comment_create", args=(self.post.pk,)),
            {"content": "   "},
        )
        self.assertEqual(response.status_code, 422)
        self.assertContains(response, "Komentar tidak boleh kosong.", status_code=422)
        self.assertFalse(
            Comment.objects.filter(post=self.post, author=self.user).exists()
        )

    def test_admin_can_comment_from_post_detail(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("feeds:detail", args=(self.post.pk,)))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Kirim komentar")
        response = self.client.post(
            reverse("feeds:comment_create", args=(self.post.pk,)),
            {"content": "Admin comment"},
        )
        self.assertRedirects(response, reverse("feeds:detail", args=(self.post.pk,)))
        self.assertTrue(
            Comment.objects.filter(
                post=self.post, author=self.admin, content="Admin comment"
            ).exists()
        )

    def test_admin_can_reply_edit_own_content_and_delete_others_content(self):
        self.client.force_login(self.admin)
        post = Post.objects.create(
            author=self.admin,
            challenge=None,
            content="Admin-owned post",
        )
        post_update = self.client.generic(
            "PATCH",
            f"/api/v1/posts/{post.pk}",
            encode_multipart(BOUNDARY, {"content": "Updated admin post"}),
            content_type=f"multipart/form-data; boundary={BOUNDARY}",
        )
        self.assertEqual(post_update.status_code, 200)
        post.refresh_from_db()
        self.assertEqual(post.content, "Updated admin post")

        root = Comment.objects.create(
            post=self.post,
            author=self.other_user,
            content="Root comment",
        )
        reply_response = self.client.post(
            f"/api/v1/comments/{root.pk}/replies",
            data=json.dumps({"content": "Admin reply"}),
            content_type="application/json",
        )
        self.assertEqual(reply_response.status_code, 201)
        reply = Comment.objects.get(author=self.admin, parent=root)
        edit_response = self.client.patch(
            f"/api/v1/comments/{reply.pk}",
            data=json.dumps({"content": "Edited admin reply"}),
            content_type="application/json",
        )
        self.assertEqual(edit_response.status_code, 200)
        reply.refresh_from_db()
        self.assertEqual(reply.content, "Edited admin reply")

        delete_comment_response = self.client.delete(f"/api/v1/comments/{root.pk}")
        self.assertEqual(delete_comment_response.status_code, 204)
        self.assertFalse(Comment.objects.filter(pk=root.pk).exists())
        delete_post_response = self.client.delete(f"/api/v1/posts/{self.post.pk}")
        self.assertEqual(delete_post_response.status_code, 204)
        self.assertFalse(Post.objects.filter(pk=self.post.pk).exists())

    def test_admin_can_delete_any_comment_from_detail_page(self):
        comment = Comment.objects.create(
            post=self.post,
            author=self.other_user,
            content="Remove this comment",
        )
        self.client.force_login(self.admin)
        response = self.client.get(reverse("feeds:detail", args=(self.post.pk,)))
        self.assertContains(
            response, f'data-modal-open="delete-comment-modal-{comment.pk}"'
        )
        self.assertContains(
            response,
            f'action="{reverse("feeds:comment_delete", args=(comment.pk,))}"',
        )
        deleted = self.client.post(reverse("feeds:comment_delete", args=(comment.pk,)))
        self.assertRedirects(deleted, reverse("feeds:detail", args=(self.post.pk,)))
        self.assertFalse(Comment.objects.filter(pk=comment.pk).exists())

    def test_like_is_idempotent_and_count_is_returned(self):
        path = f"/api/v1/posts/{self.post.pk}/like"
        first = self.client.post(path)
        second = self.client.post(path)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["data"]["like_count"], 1)
        self.assertEqual(Like.objects.filter(post=self.post).count(), 1)

        unlike = self.client.delete(path)
        self.assertEqual(unlike.status_code, 200)
        self.assertFalse(unlike.json()["data"]["liked"])
        self.assertEqual(unlike.json()["data"]["like_count"], 0)

    def test_admin_can_moderate_and_like(self):
        self.client.force_login(self.admin)
        liked = self.client.post(f"/api/v1/posts/{self.post.pk}/like")
        self.assertEqual(liked.status_code, 201)
        self.assertTrue(Like.objects.filter(post=self.post, user=self.admin).exists())

        deleted = self.client.delete(f"/api/v1/admin/posts/{self.post.pk}")
        self.assertEqual(deleted.status_code, 204)
        self.assertFalse(Post.objects.filter(pk=self.post.pk).exists())

    def test_post_list_validation_and_owner_filter(self):
        response = self.client.get("/api/v1/posts?page=0")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["details"][0]["field"], "page")

        response = self.client.get("/api/v1/posts?mine=true")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"], [])

    def test_post_list_includes_aggregates_and_owner_edit_delete(self):
        Like.objects.create(post=self.post, user=self.user)
        Comment.objects.create(post=self.post, author=self.user, content="Progress!")
        response = self.client.get("/api/v1/posts")
        post_data = response.json()["data"][0]
        self.assertEqual(post_data["like_count"], 1)
        self.assertEqual(post_data["comment_count"], 1)
        self.assertTrue(post_data["liked_by_me"])
        self.assertFalse(post_data["is_owner"])

        owned_post = Post.objects.create(
            author=self.user, challenge=self.challenge, content="Before"
        )
        body = encode_multipart(BOUNDARY, {"content": "After"})
        update = self.client.generic(
            "PATCH",
            f"/api/v1/posts/{owned_post.pk}",
            body,
            content_type=f"multipart/form-data; boundary={BOUNDARY}",
        )
        self.assertEqual(update.status_code, 200)
        owned_post.refresh_from_db()
        self.assertEqual(owned_post.content, "After")
        unchanged_timestamp = owned_post.updated_at
        unchanged_body = encode_multipart(BOUNDARY, {"content": "After"})
        self.client.generic(
            "PATCH",
            f"/api/v1/posts/{owned_post.pk}",
            unchanged_body,
            content_type=f"multipart/form-data; boundary={BOUNDARY}",
        )
        owned_post.refresh_from_db()
        self.assertEqual(owned_post.updated_at, unchanged_timestamp)

        deleted = self.client.delete(f"/api/v1/posts/{owned_post.pk}")
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(deleted.content, b"")
        self.assertFalse(Post.objects.filter(pk=owned_post.pk).exists())

    def test_owner_can_delete_post_from_feed_and_other_users_cannot(self):
        owned_post = Post.objects.create(
            author=self.user, challenge=self.challenge, content="My post"
        )
        response = self.client.get(reverse("feeds:list"))
        modal_id = f"delete-post-modal-{owned_post.pk}"
        self.assertContains(
            response, f'action="{reverse("feeds:delete", args=(owned_post.pk,))}"'
        )
        self.assertContains(response, f'data-modal-open="{modal_id}"')
        self.assertContains(response, f'id="{modal_id}"')
        self.assertContains(response, 'role="dialog"')
        self.assertContains(response, "Batal")
        self.assertContains(response, "Iya, hapus")
        self.assertContains(response, 'data-variant="neutral"')
        self.assertContains(response, 'data-variant="danger"')
        self.assertContains(
            response,
            "display: flex; align-items: center; justify-content: center;",
        )
        self.assertNotContains(response, "onsubmit=")
        self.assertNotContains(
            response, f'action="{reverse("feeds:delete", args=(self.post.pk,))}"'
        )

        forbidden = self.client.post(reverse("feeds:delete", args=(self.post.pk,)))
        self.assertEqual(forbidden.status_code, 403)
        self.assertTrue(Post.objects.filter(pk=self.post.pk).exists())

        deleted = self.client.post(
            reverse("feeds:delete", args=(owned_post.pk,)),
            {"return_to": "feed"},
        )
        self.assertRedirects(deleted, f"{reverse('feeds:list')}#post-{owned_post.pk}")
        self.assertFalse(Post.objects.filter(pk=owned_post.pk).exists())

    def test_admin_cannot_delete_post_through_owner_action(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("feeds:delete", args=(self.post.pk,)))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Post.objects.filter(pk=self.post.pk).exists())

    def test_admin_can_delete_any_post_from_feed(self):
        owned_by_another_user = Post.objects.create(
            author=self.user,
            challenge=self.challenge,
            content="Post by a different user",
        )
        self.client.force_login(self.admin)

        response = self.client.get(reverse("feeds:list"))
        for post in (self.post, owned_by_another_user):
            self.assertContains(
                response,
                f'action="{reverse("feeds:moderate", args=(post.pk,))}"',
            )
            self.assertContains(
                response, f'data-modal-open="delete-post-modal-{post.pk}"'
            )
            self.assertContains(response, "Batal")
            self.assertContains(response, "Iya, hapus")
            self.assertContains(
                response,
                "display: flex; align-items: center; justify-content: center;",
            )

        deleted = self.client.post(
            reverse("feeds:moderate", args=(self.post.pk,)),
            {"return_to": "feed"},
        )
        self.assertRedirects(deleted, f"{reverse('feeds:list')}#post-{self.post.pk}")
        self.assertFalse(Post.objects.filter(pk=self.post.pk).exists())
        self.assertTrue(Post.objects.filter(pk=owned_by_another_user.pk).exists())

    def test_admin_search_includes_ownership_and_like_state(self):
        self.client.force_login(self.admin)
        own_post = Post.objects.create(author=self.admin, content="Admin progress")
        Like.objects.create(post=own_post, user=self.admin)
        response = self.client.get("/api/v1/admin/posts?q=Progress")
        self.assertEqual(response.status_code, 200)
        items = response.json()["data"]
        self.assertEqual(len(items), 2)
        own_post_data = next(item for item in items if item["id"] == str(own_post.pk))
        self.assertTrue(own_post_data["liked_by_me"])
        self.assertTrue(own_post_data["is_owner"])

    def test_unauthenticated_users_can_read_feed_but_cannot_create_posts(self):
        self.client.logout()
        response = self.client.get("/api/v1/posts")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["data"][0]["content"], "Progress update")
        self.assertFalse(payload["data"][0]["is_owner"])
        self.assertFalse(payload["data"][0]["liked_by_me"])
        self.assertEqual(payload["meta"]["page"], 1)

        own_posts = self.client.get("/api/v1/posts?mine=true")
        self.assertEqual(own_posts.status_code, 200)
        self.assertEqual(own_posts.json()["data"], [])

        response = self.client.post("/api/v1/posts", {"content": "Anonymous post"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "UNAUTHENTICATED")

    def test_drf_feed_api_supports_public_reads_and_authenticated_interactions(self):
        api_client = APIClient()
        response = api_client.get("/api/v1/feed/posts/")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["meta"]["page"], 1)
        existing_post = next(
            item for item in payload["data"] if item["id"] == str(self.post.pk)
        )
        self.assertEqual(existing_post["content"], "Progress update")
        self.assertEqual(existing_post["author"]["name"], "other-user")

        login = api_client.post(
            "/api/v1/feed/auth/",
            data=json.dumps({"username": "feed-user", "password": "test-password"}),
            content_type="application/json",
        )
        self.assertEqual(login.status_code, 200)
        token = login.json()["token"]
        api_client.credentials(HTTP_AUTHORIZATION=f"Token {token}")

        created = api_client.post(
            "/api/v1/feed/posts/",
            {"content": "Created from the mobile feed"},
        )
        self.assertEqual(created.status_code, 201)
        post_id = created.json()["id"]
        self.assertTrue(created.json()["is_owner"])

        liked = api_client.post(f"/api/v1/feed/posts/{post_id}/like/")
        self.assertEqual(liked.status_code, 201)
        self.assertTrue(liked.json()["data"]["liked"])

        comment = api_client.post(
            f"/api/v1/feed/posts/{post_id}/comments/",
            data=json.dumps({"content": "Nice progress"}),
            content_type="application/json",
        )
        self.assertEqual(comment.status_code, 201)
        self.assertEqual(comment.json()["data"]["content"], "Nice progress")

        api_client.credentials()
        comments = api_client.get(f"/api/v1/feed/posts/{post_id}/comments/")
        self.assertEqual(comments.status_code, 200)
        self.assertEqual(comments.json()["data"][0]["content"], "Nice progress")

        api_client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        logged_out = api_client.post("/api/v1/feed/auth/logout/")
        self.assertEqual(logged_out.status_code, 204)
        revoked = api_client.post(f"/api/v1/feed/posts/{post_id}/like/")
        self.assertEqual(revoked.status_code, 401)

    def test_drf_feed_api_stores_and_returns_post_photos(self):
        api_client = APIClient()
        api_client.force_authenticate(self.user)
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24

        for field in ("image", "images"):
            created = api_client.post(
                "/api/v1/feed/posts/",
                {
                    "content": f"Photo sent as {field}",
                    field: SimpleUploadedFile("progress.png", png, "image/png"),
                },
            )
            self.assertEqual(created.status_code, 201, field)
            payload = created.json()
            self.assertEqual(len(payload["images"]), 1, field)
            self.assertEqual(payload["image_url"], payload["images"][0])
            self.assertEqual(Post.objects.get(pk=payload["id"]).images.count(), 1)

    def test_drf_feed_api_delete_is_limited_to_owner_and_admin(self):
        api_client = APIClient()
        path = f"/api/v1/feed/posts/{self.post.pk}/"

        api_client.force_authenticate(self.user)
        self.assertEqual(api_client.delete(path).status_code, 403)
        self.assertTrue(Post.objects.filter(pk=self.post.pk).exists())

        api_client.force_authenticate(self.other_user)
        self.assertEqual(api_client.delete(path).status_code, 204)
        self.assertFalse(Post.objects.filter(pk=self.post.pk).exists())

        post = Post.objects.create(author=self.user, content="To be moderated")
        api_client.force_authenticate(self.admin)
        response = api_client.delete(f"/api/v1/feed/posts/{post.pk}/")
        self.assertEqual(response.status_code, 204)
        self.assertFalse(Post.objects.filter(pk=post.pk).exists())

    def test_htmx_receives_partial_html_and_empty_delete_response(self):
        response = self.client.get("/api/v1/posts", HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"<div"))
        self.assertIn(b"Progress update", response.content)

        self.client.force_login(self.other_user)
        deleted = self.client.delete(
            f"/api/v1/posts/{self.post.pk}",
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.content, b"")
