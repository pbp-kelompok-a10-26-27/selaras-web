from rest_framework import serializers

from .models import Article, ArticleCategory, Tag
from .services import with_reads


class ArticleCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ArticleCategory
        fields = ["id", "name", "slug"]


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


class ArticleDetailSerializer(ArticleListSerializer):
    reading_minutes = serializers.IntegerField(read_only=True)
    reads_count = serializers.IntegerField(source="reads.count", read_only=True)
    related_articles = serializers.SerializerMethodField()

    class Meta(ArticleListSerializer.Meta):
        fields = ArticleListSerializer.Meta.fields + [
            "content",
            "reading_minutes",
            "reads_count",
            "related_articles",
        ]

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
