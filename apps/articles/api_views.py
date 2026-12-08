from django.db import transaction
from django.db.models import Count, ProtectedError, Q
from django.shortcuts import get_object_or_404
from rest_framework import generics, mixins, status
from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import is_admin
from apps.core.utils import get_query_params

from .models import Article, ArticleCategory, ArticleRead, Tag
from .permissions import IsArticleAdmin
from .serializers import (
    ArticleCategoryManagementSerializer,
    ArticleCategorySerializer,
    ArticleCategoryWriteSerializer,
    ArticleDetailSerializer,
    ArticleListSerializer,
    ArticleMineSerializer,
    ArticleReviewResultSerializer,
    ArticleReviewSerializer,
    ArticleWriteResultSerializer,
    ArticleWriteSerializer,
    TagSerializer,
)
from .services import (
    can_edit,
    delete_image,
    review_article,
    with_category_counts,
    with_reads,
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
    http_method_names = ["get", "post", "head", "options"]
    queryset = Article.objects.select_related("category", "author").prefetch_related(
        "tags"
    )
    serializer_class = ArticleListSerializer

    def get_permissions(self):
        if self.request.method == "POST":
            return [IsAuthenticated()]
        return super().get_permissions()

    def get_serializer_class(self):
        if self.request.method == "POST":
            return ArticleWriteSerializer
        return super().get_serializer_class()

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        article = serializer.save()
        result = ArticleWriteResultSerializer(
            article, context=self.get_serializer_context()
        )
        return Response(result.data, status=status.HTTP_201_CREATED)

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

        articles = with_reads(articles, self.request.user)
        if status == Article.Status.PENDING:
            return articles.order_by("submitted_at", "id")
        return articles.order_by("-published_at", "-created_at", "-id")


class ArticleDetailAPIView(ArticleReadAPIView, generics.RetrieveAPIView):
    http_method_names = ["get", "put", "patch", "delete", "head", "options"]
    queryset = ArticleListAPIView.queryset
    serializer_class = ArticleDetailSerializer
    lookup_field = "slug"

    def get_permissions(self):
        if self.request.method in ("PUT", "PATCH", "DELETE"):
            return [IsAuthenticated()]
        return super().get_permissions()

    def get_serializer_class(self):
        if self.request.method in ("PUT", "PATCH"):
            return ArticleWriteSerializer
        return super().get_serializer_class()

    def get_article_for_write(self, slug):
        article = get_object_or_404(Article.objects.select_for_update(), slug=slug)
        if not can_edit(self.request.user, article):
            raise PermissionDenied()
        return article

    @transaction.atomic
    def put(self, request, slug):
        article = self.get_article_for_write(slug)
        serializer = self.get_serializer(
            article, data=request.data, partial=request.method == "PATCH"
        )
        serializer.is_valid(raise_exception=True)
        article = serializer.save()
        article = with_reads(self.queryset.all(), request.user).get(pk=article.pk)
        return Response(
            ArticleWriteResultSerializer(
                article, context=self.get_serializer_context()
            ).data
        )

    patch = put

    @transaction.atomic
    def delete(self, request, slug):
        article = self.get_article_for_write(slug)
        image = article.image
        article.delete()
        if image:
            transaction.on_commit(lambda: delete_image(image))
        return Response(status=status.HTTP_204_NO_CONTENT)

    def get_queryset(self):
        user = self.request.user
        articles = with_reads(super().get_queryset(), user)
        if is_admin(user):
            return articles
        visible = Q(status=Article.Status.PUBLISHED)
        if user.is_authenticated:
            visible |= Q(author=user)
        return articles.filter(visible)


class ArticleMineAPIView(ArticleReadAPIView, generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    queryset = ArticleListAPIView.queryset
    serializer_class = ArticleMineSerializer

    def list(self, request, *args, **kwargs):
        articles = self.get_queryset().filter(author=request.user)
        article_status = get_query_params(request, ("status",))["filters"].get("status")
        if article_status and article_status not in Article.Status.values:
            raise ValidationError({"status": "Status artikel tidak dikenal."})
        counts = dict.fromkeys(Article.Status.values, 0)
        counts.update(
            articles.order_by().values_list("status").annotate(total=Count("pk"))
        )
        if article_status:
            articles = articles.filter(status=article_status)
        articles = with_reads(articles, request.user).order_by("-updated_at", "-id")
        return Response(
            {"results": self.get_serializer(articles, many=True).data, "counts": counts}
        )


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


class ArticleCategoryListAPIView(ArticleTaxonomyListAPIView, mixins.CreateModelMixin):
    queryset = ArticleCategory.objects.all()
    serializer_class = ArticleCategorySerializer
    http_method_names = ["get", "post", "head", "options"]

    @property
    def scope(self):
        return self.request.query_params.get("scope")

    def get_permissions(self):
        if self.request.method == "POST" or self.scope == "management":
            return [IsArticleAdmin()]
        if self.scope == "form":
            return [IsAuthenticated()]
        return super().get_permissions()

    def get_serializer_class(self):
        if self.request.method == "POST":
            return ArticleCategoryWriteSerializer
        if self.scope == "management":
            return ArticleCategoryManagementSerializer
        return super().get_serializer_class()

    def get_queryset(self):
        if self.scope == "management":
            return with_category_counts(self.queryset.all()).order_by("name", "id")
        if self.scope == "form":
            return self.queryset.order_by("name", "id")
        return super().get_queryset()

    def post(self, request, *args, **kwargs):
        return self.create(request, *args, **kwargs)


class ArticleCategoryDetailAPIView(
    ArticleReadAPIView, generics.RetrieveUpdateDestroyAPIView
):
    queryset = ArticleCategory.objects.all()
    serializer_class = ArticleCategoryWriteSerializer
    permission_classes = [IsArticleAdmin]
    http_method_names = ["put", "patch", "delete", "options"]

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            return Response(
                {"detail": "Kategori masih dipakai artikel dan tidak bisa dihapus."},
                status=status.HTTP_409_CONFLICT,
            )


class ArticleTagListAPIView(ArticleTaxonomyListAPIView):
    queryset = Tag.objects.all()
    serializer_class = TagSerializer


class ArticleReviewAPIView(ArticleReadAPIView):
    permission_classes = [IsArticleAdmin]
    http_method_names = ["post", "options"]
    serializer_class = ArticleReviewSerializer

    def post(self, request, slug):
        article = get_object_or_404(Article, slug=slug)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if not review_article(
            article,
            request.user,
            serializer.validated_data["decision"],
            serializer.validated_data["review_note"],
        ):
            return Response(
                {"detail": "Artikel ini tidak sedang menunggu review."},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(ArticleReviewResultSerializer(article).data)


class ArticleFinishedAPIView(APIView):
    authentication_classes = ArticleReadAPIView.authentication_classes
    permission_classes = [IsAuthenticated]
    http_method_names = ["post", "options"]

    def post(self, request, slug):
        article = get_object_or_404(Article, slug=slug, status=Article.Status.PUBLISHED)
        _, created = ArticleRead.objects.get_or_create(
            user=request.user, article=article
        )
        return Response(
            {
                "read": True,
                "created": created,
                "total_read": request.user.article_reads.count(),
            },
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class ArticleReaderStatsAPIView(APIView):
    authentication_classes = ArticleReadAPIView.authentication_classes
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "head", "options"]

    def get(self, request):
        return Response(
            {
                "read": request.user.article_reads.count(),
                "mine": request.user.articles.count(),
            }
        )
