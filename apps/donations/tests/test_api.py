from datetime import timedelta
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from apps.donations.models import Campaign, Donation
from apps.notifications.models import Notification


class DonationsAPITests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.donor = users.create_user("river", "river@example.invalid")
        cls.admin = users.create_user(
            "reviewer", "reviewer@example.invalid", role="admin"
        )
        cls.token = Token.objects.create(user=cls.donor)
        cls.campaign = Campaign.objects.create(
            title="River restoration",
            target_amount=100,
            status=Campaign.Status.PUBLISHED,
        )

    def setUp(self):
        storage = self.enterContext(TemporaryDirectory())
        self.enterContext(
            override_settings(
                PRIVATE_MEDIA_ROOT=storage, MEDIA_ROOT=storage + "/public"
            )
        )
        self.list_url = reverse("donations_drf:campaign-list")
        self.detail_url = reverse(
            "donations_drf:campaign-detail", args=[self.campaign.slug]
        )
        self.create_url = reverse("donations_drf:donation-create")
        self.history_url = reverse("donations_drf:donation-history")

    def authenticate(self, token=None):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {(token or self.token).key}")

    def upload(self, name="receipt.png", content=b"\x89PNG\r\n\x1a\nexample"):
        return SimpleUploadedFile(name, content)

    def submit(self, **fields):
        return self.client.post(
            self.create_url,
            {"campaign": self.campaign.pk, "amount": "25.00", **fields},
            format="multipart",
        )

    def donation(self, **fields):
        return Donation.objects.create(
            **{"campaign": self.campaign, "donor": self.donor, "amount": 20, **fields}
        )

    def test_public_campaign_progress_visibility_and_availability(self):
        draft = Campaign.objects.create(title="Draft", target_amount=50)
        closed = Campaign.objects.create(
            title="Closed", target_amount=50, status="CLOSED"
        )
        self.donation(amount=125, status="APPROVED")
        self.donation(amount=250, status="PENDING")
        self.donation(amount=250, status="REJECTED")
        with self.assertNumQueries(1):
            listing = self.client.get(self.list_url)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(len(listing.json()), 1)
        item = listing.json()[0]
        self.assertEqual(item["current_amount"], "125.00")
        self.assertEqual(item["progress_percent"], 100.0)
        self.assertTrue(item["accepts_donations"])
        self.assertNotIn("recent_donors", item)
        for hidden in (draft, closed):
            response = self.client.get(
                reverse("donations_drf:campaign-detail", args=[hidden.slug])
            )
            self.assertEqual(response.status_code, 404)
        self.campaign.ends_at = timezone.now() - timedelta(days=1)
        self.campaign.save(update_fields=["ends_at"])
        detail = self.client.get(self.detail_url)
        self.assertEqual(detail.status_code, 200)
        self.assertFalse(detail.json()["accepts_donations"])

    def test_donor_wall_limits_orders_and_masks_entries(self):
        now = timezone.now()
        for index in range(9):
            self.donation(
                status="APPROVED",
                verified_at=now - timedelta(days=index),
                is_anonymous=index == 0,
                message=f"Message {index}",
            )
        self.donation(status="PENDING", message="Pending")
        self.donation(status="REJECTED", message="Rejected")
        entries = self.client.get(self.detail_url).json()["recent_donors"]
        self.assertEqual(len(entries), 8)
        self.assertEqual(
            [entry["message"] for entry in entries], [f"Message {i}" for i in range(8)]
        )
        self.assertEqual(
            set(entries[0]), {"display_name", "amount", "message", "verified_at"}
        )
        self.assertEqual(entries[0]["display_name"], "Orang baik")
        self.assertEqual(entries[1]["display_name"], self.donor.display_name)

    def test_protected_routes_reject_missing_invalid_and_revoked_tokens(self):
        for auth in (None, "Token invalid-example", f"Token {self.token.key}"):
            if auth == f"Token {self.token.key}":
                self.token.delete()
            self.client.credentials(**({"HTTP_AUTHORIZATION": auth} if auth else {}))
            for response in (self.client.get(self.history_url), self.submit()):
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response["WWW-Authenticate"], "Token")

    def test_multipart_submission_and_website_verification(self):
        self.authenticate()
        response = self.submit(
            proof=self.upload(),
            message="For the river",
            is_anonymous="true",
            donor=self.admin.pk,
            status="APPROVED",
            verified_by=self.admin.pk,
            verified_at=timezone.now().isoformat(),
            rejection_reason="Injected",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertNotIn("proof", response.json())
        self.assertTrue(response.json()["has_proof"])
        donation = Donation.objects.get()
        self.assertEqual(donation.donor, self.donor)
        self.assertEqual(donation.status, "PENDING")
        self.assertIsNone(donation.verified_by)
        self.assertIsNone(donation.verified_at)
        self.assertEqual(donation.rejection_reason, "")
        self.assertEqual(donation.message, "For the river")
        self.assertTrue(donation.is_anonymous)
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.admin, kind=Notification.Kind.DONATION_SUBMITTED
            ).count(),
            1,
        )
        self.assertEqual(
            self.client.get(self.detail_url).json()["current_amount"], "0.00"
        )
        self.client.credentials()
        self.client.force_login(self.admin)
        with self.captureOnCommitCallbacks(execute=True):
            verified = self.client.post(
                reverse("donations:verify", args=[donation.pk]), {"status": "APPROVED"}
            )
        self.assertEqual(verified.status_code, 302)
        donation.refresh_from_db()
        self.assertEqual(donation.status, "APPROVED")
        self.assertEqual(
            self.client.get(self.detail_url).json()["current_amount"], "25.00"
        )

    def test_multipart_validation(self):
        self.authenticate()
        for field, fields in (
            ("proof", {}),
            ("proof", {"proof": self.upload(content=b"")}),
            ("proof", {"proof": self.upload(name="receipt.txt")}),
            ("proof", {"proof": self.upload(content=b"wrong signature")}),
            ("proof", {"proof": self.upload(content=b"x" * (5 * 1024 * 1024 + 1))}),
            ("amount", {"amount": "0", "proof": self.upload()}),
            ("amount", {"amount": "-1", "proof": self.upload()}),
            ("amount", {"amount": "1.001", "proof": self.upload()}),
            ("amount", {"amount": "10000000000.00", "proof": self.upload()}),
            ("message", {"message": "x" * 281, "proof": self.upload()}),
        ):
            with self.subTest(field=field):
                response = self.submit(**fields)
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json())
        self.assertFalse(Donation.objects.exists())
        self.assertFalse(
            Notification.objects.filter(
                kind=Notification.Kind.DONATION_SUBMITTED
            ).exists()
        )

    def test_unavailable_campaigns_reject_submission(self):
        self.authenticate()
        now = timezone.now()
        for status, starts_at, ends_at in (
            ("DRAFT", None, None),
            ("CLOSED", None, None),
            ("PUBLISHED", now + timedelta(days=1), None),
            ("PUBLISHED", None, now - timedelta(days=1)),
        ):
            with self.subTest(status=status, starts_at=starts_at, ends_at=ends_at):
                Campaign.objects.filter(pk=self.campaign.pk).update(
                    status=status, starts_at=starts_at, ends_at=ends_at
                )
                response = self.submit(proof=self.upload())
                self.assertEqual(response.status_code, 400)
                self.assertIn("campaign", response.json())
        self.assertFalse(Donation.objects.exists())

    def test_history_is_owner_only_and_reports_proof_presence(self):
        legacy = self.donation(status="REJECTED", rejection_reason="Fictional reason")
        with_proof = self.donation(
            proof=self.upload(), message="My message", is_anonymous=True
        )
        admin_donation = self.donation(donor=self.admin)
        self.authenticate()
        history = self.client.get(self.history_url)
        self.assertEqual(history.status_code, 200)
        entries = {item["id"]: item for item in history.json()}
        self.assertEqual(set(entries), {str(legacy.pk), str(with_proof.pk)})
        self.assertEqual(
            entries[str(legacy.pk)]["rejection_reason"], "Fictional reason"
        )
        self.assertFalse(entries[str(legacy.pk)]["has_proof"])
        self.assertTrue(entries[str(with_proof.pk)]["has_proof"])
        self.assertTrue(entries[str(with_proof.pk)]["is_anonymous"])
        self.assertEqual(entries[str(with_proof.pk)]["message"], "My message")
        for item in entries.values():
            self.assertNotIn("proof", item)
            self.assertNotIn("donor", item)
        self.assertNotIn(with_proof.proof.name, history.content.decode())
        self.authenticate(Token.objects.create(user=self.admin))
        self.assertEqual(
            [item["id"] for item in self.client.get(self.history_url).json()],
            [str(admin_donation.pk)],
        )
