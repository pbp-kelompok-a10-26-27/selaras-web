from rest_framework import serializers

from .models import (
    Badge,
    Challenge,
    ChallengeParticipation,
    ChallengeProgress,
    CommunityGoal,
    UserBadge,
)


class BadgeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Badge
        fields = ["id", "name", "slug", "description", "icon", "tone"]


class ChallengeCompactSerializer(serializers.ModelSerializer):
    class Meta:
        model = Challenge
        fields = ["id", "title", "slug"]


class ChallengeListSerializer(serializers.ModelSerializer):
    badge = BadgeSerializer(read_only=True)
    status = serializers.ReadOnlyField()
    duration_days = serializers.ReadOnlyField()
    participants_count = serializers.SerializerMethodField()
    is_joined = serializers.SerializerMethodField()

    class Meta:
        model = Challenge
        fields = [
            "id",
            "title",
            "slug",
            "description",
            "start_date",
            "end_date",
            "goal_type",
            "goal_target",
            "badge",
            "status",
            "duration_days",
            "participants_count",
            "is_joined",
        ]

    def get_participants_count(self, obj):
        annotated = getattr(obj, "participants_count", None)
        if annotated is not None:
            return annotated
        return obj.participations.count()

    def get_is_joined(self, obj):
        joined_ids = self.context.get("joined_challenge_ids")
        if joined_ids is not None:
            return obj.id in joined_ids
        request = self.context.get("request")
        if request is not None and request.user.is_authenticated:
            return obj.participations.filter(user=request.user).exists()
        return False


class ChallengeParticipationSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChallengeParticipation
        fields = ["id", "created_at", "completed_at"]


class ChallengeProgressRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChallengeProgress
        fields = ["id", "progress_date", "notes", "is_completed"]


class ChallengeProgressSummarySerializer(serializers.Serializer):
    current = serializers.IntegerField(read_only=True)
    target = serializers.IntegerField(read_only=True)
    remaining = serializers.IntegerField(read_only=True)
    percent = serializers.IntegerField(read_only=True)
    reached = serializers.BooleanField(read_only=True)
    completed = serializers.BooleanField(read_only=True)
    unit = serializers.CharField(read_only=True)
    is_money = serializers.BooleanField(read_only=True)
    action_label = serializers.CharField(read_only=True)


class LeaderboardUserSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    username = serializers.CharField(read_only=True)
    display_name = serializers.CharField(read_only=True)
    avatar_url = serializers.SerializerMethodField()
    featured_badge = BadgeSerializer(read_only=True)

    def get_avatar_url(self, obj):
        url = obj.avatar_url
        if not url:
            return ""
        request = self.context.get("request")
        return request.build_absolute_uri(url) if request is not None else url


class LeaderboardEntrySerializer(serializers.Serializer):
    rank = serializers.IntegerField(read_only=True)
    user = LeaderboardUserSerializer(read_only=True)
    value = serializers.IntegerField(read_only=True)
    percent = serializers.IntegerField(read_only=True)
    completed = serializers.BooleanField(read_only=True)
    is_me = serializers.BooleanField(read_only=True)


class UserBadgeSerializer(serializers.ModelSerializer):
    badge = BadgeSerializer(read_only=True)
    challenge = ChallengeCompactSerializer(read_only=True)

    class Meta:
        model = UserBadge
        fields = ["id", "badge", "challenge", "awarded_at", "is_featured"]


class CommunityGoalSerializer(serializers.ModelSerializer):
    class Meta:
        model = CommunityGoal
        fields = [
            "id",
            "title",
            "description",
            "goal_type",
            "target",
            "start_date",
            "end_date",
        ]


class CommunityGoalProgressSerializer(serializers.Serializer):
    goal = CommunityGoalSerializer(read_only=True)
    current = serializers.IntegerField(read_only=True)
    target = serializers.IntegerField(read_only=True)
    percent = serializers.IntegerField(read_only=True)
    reached = serializers.BooleanField(read_only=True)
    mine = serializers.IntegerField(read_only=True, allow_null=True)
    unit = serializers.CharField(read_only=True)
    is_money = serializers.BooleanField(read_only=True)
    days_left = serializers.IntegerField(read_only=True)
    action_label = serializers.CharField(read_only=True)


class CheckInInputSerializer(serializers.Serializer):
    notes = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=500,
    )


class FeaturedBadgeInputSerializer(serializers.Serializer):
    user_badge_id = serializers.IntegerField(required=False, allow_null=True)
