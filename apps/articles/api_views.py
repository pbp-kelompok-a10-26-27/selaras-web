from django.db.models import Q
from rest_framework import generics
from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny

from apps.core.permissions import is_admin
from apps.core.utils import get_query_params

from .models import Article, ArticleCategory, Tag
from .serializers import (
    ArticleCategorySerializer,
    ArticleDetailSerializer,
    ArticleListSerializer,
    TagSerializer,
)


class ArticleReadAPIView(generics.GenericAPIView):
    authentication_classes = [TokenAuthentication, SessionAuthentication]
    permission_classes = [AllowAny]
    http_method_names = ["get", "head", "options"]
    pagination_class = None

    def get_list_status(self, filters):
        if not is_admin(self.request.user):
            return Article.Status.PUBLISHED
        status = filters.get("status", Article.Status.PUBLISHED)
        if status not in Article.Status.values:
            raise ValidationError({"status": "Status artikel tidak dikenal."})
        return status


class ArticleListAPIView(ArticleReadAPIView, generics.ListAPIView):
    queryset = Article.objects.select_related("category", "author").prefetch_related(
        "tags"
    )
    serializer_class = ArticleListSerializer

    def get_queryset(self):
        filters = get_query_params(
            self.request, ("search", "category", "tag", "status")
        )["filters"]
        status = self.get_list_status(filters)
        articles = super().get_queryset().filter(status=status)

        if tag := filters.get("tag"):
            articles = articles.filter(tags__slug=tag)
            if not articles.exists():
                raise ValidationError(
                    {"tag": "Tag tidak ditemukan pada artikel yang tersedia."}
                )
        if search := filters.get("search"):
            articles = articles.filter(
                Q(title__icontains=search)
                | Q(summary__icontains=search)
                | Q(content__icontains=search)
                | Q(category__name__icontains=search)
            )
        if category := filters.get("category"):
            articles = articles.filter(
                Q(category__slug__iexact=category) | Q(category__name__iexact=category)
            )

        if status == Article.Status.PENDING:
            return articles.order_by("submitted_at", "id")
        return articles.order_by("-published_at", "-created_at", "-id")


class ArticleDetailAPIView(ArticleReadAPIView, generics.RetrieveAPIView):
    queryset = ArticleListAPIView.queryset
    serializer_class = ArticleDetailSerializer
    lookup_field = "slug"

    def get_queryset(self):
        articles = super().get_queryset()
        user = self.request.user
        if is_admin(user):
            return articles
        visible = Q(status=Article.Status.PUBLISHED)
        if user.is_authenticated:
            visible |= Q(author=user)
        return articles.filter(visible)


class ArticleTaxonomyListAPIView(ArticleReadAPIView, generics.ListAPIView):
    def get_queryset(self):
        filters = get_query_params(self.request, ("status",))["filters"]
        return (
            super()
            .get_queryset()
            .filter(articles__status=self.get_list_status(filters))
            .distinct()
            .order_by("name", "id")
        )


class ArticleCategoryListAPIView(ArticleTaxonomyListAPIView):
    queryset = ArticleCategory.objects.all()
    serializer_class = ArticleCategorySerializer


class ArticleTagListAPIView(ArticleTaxonomyListAPIView):
    queryset = Tag.objects.all()
    serializer_class = TagSerializer
