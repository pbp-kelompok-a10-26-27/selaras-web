from rest_framework import serializers

from .forms import validate_donation_amount, validate_proof_file
from .models import Campaign, Donation
from .services import (
    campaign_accepts_donations,
    campaign_progress_percent,
    recent_donors,
    submit_donation,
)


class CampaignListSerializer(serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField()
    current_amount = serializers.DecimalField(
        source="approved_total", max_digits=None, decimal_places=2, read_only=True
    )
    progress_percent = serializers.SerializerMethodField()
    accepts_donations = serializers.SerializerMethodField()

    class Meta:
        model = Campaign
        fields = [
            "id",
            "title",
            "slug",
            "description",
            "image_url",
            "target_amount",
            "current_amount",
            "progress_percent",
            "accepts_donations",
            "status",
            "starts_at",
            "ends_at",
        ]

    def get_progress_percent(self, obj):
        return float(campaign_progress_percent(obj))

    def get_accepts_donations(self, obj):
        return campaign_accepts_donations(obj)

    def get_image_url(self, obj):
        if obj.image:
            request = self.context.get("request")
            if request:
                return request.build_absolute_uri(obj.image.url)
            return obj.image.url
        return None


class RecentDonorSerializer(serializers.ModelSerializer):
    display_name = serializers.SerializerMethodField()

    class Meta:
        model = Donation
        fields = ["display_name", "amount", "message", "verified_at"]

    def get_display_name(self, obj):
        return "Orang baik" if obj.is_anonymous else obj.donor.display_name


class CampaignDetailSerializer(CampaignListSerializer):
    recent_donors = serializers.SerializerMethodField()

    class Meta(CampaignListSerializer.Meta):
        fields = [*CampaignListSerializer.Meta.fields, "recent_donors"]

    def get_recent_donors(self, obj):
        return RecentDonorSerializer(recent_donors(obj), many=True).data


class DonationCreateSerializer(serializers.ModelSerializer):
    proof = serializers.FileField(write_only=True, validators=[validate_proof_file])
    has_proof = serializers.SerializerMethodField()

    def get_has_proof(self, obj):
        return bool(obj.proof)

    is_anonymous = serializers.BooleanField(default=False)

    class Meta:
        model = Donation
        fields = [
            "id",
            "campaign",
            "amount",
            "proof",
            "message",
            "is_anonymous",
            "has_proof",
            "status",
            "created_at",
        ]
        read_only_fields = ["id", "status", "created_at"]
        extra_kwargs = {"amount": {"validators": [validate_donation_amount]}}

    def create(self, validated_data):
        campaign = validated_data.pop("campaign")
        donor = validated_data.pop("donor")
        return submit_donation(
            Donation(**validated_data), campaign=campaign, donor=donor
        )

    def validate_campaign(self, campaign):
        if not campaign_accepts_donations(campaign):
            raise serializers.ValidationError(
                "Kampanye ini sedang tidak menerima donasi."
            )
        return campaign


class DonationHistorySerializer(serializers.ModelSerializer):
    has_proof = serializers.SerializerMethodField()

    def get_has_proof(self, obj):
        return bool(obj.proof)

    campaign_title = serializers.CharField(
        source="campaign.title",
        read_only=True,
    )
    campaign_slug = serializers.CharField(
        source="campaign.slug",
        read_only=True,
    )

    class Meta:
        model = Donation
        fields = [
            "id",
            "campaign",
            "campaign_title",
            "campaign_slug",
            "amount",
            "has_proof",
            "message",
            "is_anonymous",
            "rejection_reason",
            "status",
            "created_at",
            "verified_at",
        ]
        read_only_fields = fields
