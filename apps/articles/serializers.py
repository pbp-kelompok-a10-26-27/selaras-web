from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import serializers

from apps.core.permissions import is_admin, is_authenticated_user

from .forms import parse_new_tags, validate_article_image, validate_category_name
from .models import Article, ArticleCategory, Tag
from .services import (
    REVIEW_DECISIONS,
    REVIEW_NOTE_MAX_LENGTH,
    add_new_tags,
    apply_status,
    chosen_status,
    delete_image,
    notify_submission,
    with_reads,
)


class ArticleCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ArticleCategory
        fields = ["id", "name", "slug"]


class ArticleCategoryWriteSerializer(ArticleCategorySerializer):
    name = serializers.CharField(
        max_length=ArticleCategory._meta.get_field("name").max_length
    )

    class Meta(ArticleCategorySerializer.Meta):
        read_only_fields = ["slug"]

    def validate_name(self, value):
        try:
            return validate_category_name(value, getattr(self.instance, "pk", None))
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.messages) from error


class ArticleCategoryManagementSerializer(ArticleCategorySerializer):
    total = serializers.IntegerField(read_only=True)
    published = serializers.IntegerField(read_only=True)

    class Meta(ArticleCategorySerializer.Meta):
        fields = ArticleCategorySerializer.Meta.fields + ["total", "published"]


class TagSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tag
        fields = ["id", "name", "slug"]


class ArticleListSerializer(serializers.ModelSerializer):
    category = ArticleCategorySerializer(read_only=True)
    tags = TagSerializer(many=True, read_only=True)
    author_name = serializers.CharField(source="author.display_name", read_only=True)
    image_url = serializers.SerializerMethodField()
    read_by_me = serializers.BooleanField(read_only=True, default=False)

    class Meta:
        model = Article
        fields = [
            "id",
            "title",
            "slug",
            "summary",
            "category",
            "tags",
            "age_category",
            "author_name",
            "image_url",
            "published_at",
            "read_by_me",
        ]

    def get_image_url(self, obj):
        if obj.image:
            request = self.context.get("request")
            if request:
                return request.build_absolute_uri(obj.image.url)
            return obj.image.url
        return None


class PrivateReviewNoteMixin:
    def to_representation(self, instance):
        data = super().to_representation(instance)
        user = getattr(self.context.get("request"), "user", None)
        if not (
            is_admin(user)
            or (is_authenticated_user(user) and user.pk == instance.author_id)
        ):
            data.pop("review_note", None)
        return data


class ArticleDetailSerializer(PrivateReviewNoteMixin, ArticleListSerializer):
    reading_minutes = serializers.IntegerField(read_only=True)
    reads_count = serializers.IntegerField(source="reads.count", read_only=True)
    related_articles = serializers.SerializerMethodField()

    class Meta(ArticleListSerializer.Meta):
        fields = ArticleListSerializer.Meta.fields + [
            "content",
            "reading_minutes",
            "reads_count",
            "related_articles",
            "review_note",
        ]
        read_only_fields = ["review_note"]

    def get_related_articles(self, article):
        related = (
            Article.objects.filter(
                status=Article.Status.PUBLISHED, category_id=article.category_id
            )
            .exclude(pk=article.pk)
            .select_related("category", "author")
            .prefetch_related("tags")
            .order_by("-published_at", "-id")[:3]
        )
        user = getattr(self.context.get("request"), "user", None)
        return ArticleListSerializer(
            with_reads(related, user), many=True, context=self.context
        ).data


class ArticleMineSerializer(PrivateReviewNoteMixin, ArticleListSerializer):
    class Meta(ArticleListSerializer.Meta):
        fields = ArticleListSerializer.Meta.fields + [
            "status",
            "submitted_at",
            "updated_at",
            "review_note",
        ]
        read_only_fields = ["review_note"]


class ArticleWriteSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200)
    summary = serializers.CharField(allow_blank=True, default="")
    content = serializers.CharField()
    category = serializers.PrimaryKeyRelatedField(
        queryset=ArticleCategory.objects.all()
    )
    tags = serializers.ListField(
        child=serializers.PrimaryKeyRelatedField(queryset=Tag.objects.all()),
        default=list,
    )
    new_tags = serializers.CharField(allow_blank=True, required=False)
    image = serializers.ImageField(allow_null=True, required=False)
    clear_image = serializers.BooleanField(required=False)
    status = serializers.ChoiceField(choices=Article.Status.choices, required=False)

    def validate_new_tags(self, value):
        try:
            return parse_new_tags(value)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.messages) from error

    def validate_image(self, value):
        try:
            return validate_article_image(value)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.messages) from error

    def validate(self, attrs):
        if attrs.get("clear_image") and attrs.get("image"):
            raise serializers.ValidationError(
                {"image": "Pilih unggah atau hapus gambar."}
            )
        return attrs

    def create(self, validated_data):
        return self._save_article(
            Article(author=self.context["request"].user), validated_data
        )

    def update(self, instance, validated_data):
        return self._save_article(instance, validated_data)

    def _save_article(self, article, data):
        user = self.context["request"].user
        old_status, old_image = article.status, article.image
        wanted = data.pop("status", None)
        tags = data.pop("tags", None)
        new_tags = data.pop("new_tags", [])
        if data.pop("clear_image", False) or (
            "image" in data and data["image"] is None
        ):
            data["image"] = ""
        for field, value in data.items():
            setattr(article, field, value)
        outcome = None
        if wanted is not None:
            article.status = chosen_status(user, wanted)
            outcome = apply_status(article, old_status)

        try:
            with transaction.atomic():
                article.save()
                if tags is not None:
                    article.tags.set(tags)
                add_new_tags(article, new_tags)
                if outcome == "submitted":
                    notify_submission(article, user)
        except Exception:
            image = article.image
            if image and image != old_image and image._committed:
                delete_image(image)
            raise
        if old_image and old_image != article.image:
            transaction.on_commit(lambda: delete_image(old_image))
        return article


class ArticleWriteResultSerializer(ArticleListSerializer):
    class Meta(ArticleMineSerializer.Meta):
        fields = [
            field
            for field in ArticleMineSerializer.Meta.fields
            if field != "review_note"
        ] + ["content"]
        read_only_fields = []


class ArticleReviewSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=REVIEW_DECISIONS)
    review_note = serializers.CharField(
        max_length=REVIEW_NOTE_MAX_LENGTH, allow_blank=True, default=""
    )

    def validate(self, attrs):
        if attrs["decision"] == "reject" and not attrs["review_note"]:
            raise serializers.ValidationError(
                {"review_note": "Tulis catatan agar penulis tahu apa yang diubah."}
            )
        return attrs


class ArticleReviewResultSerializer(serializers.ModelSerializer):
    class Meta:
        model = Article
        fields = [
            "id",
            "slug",
            "status",
            "published_at",
            "reviewed_at",
            "reviewed_by",
            "review_note",
        ]
        read_only_fields = fields
