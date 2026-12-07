from django.urls import path

from .api_views import (
    ArticleCategoryListAPIView,
    ArticleDetailAPIView,
    ArticleListAPIView,
    ArticleTagListAPIView,
)

app_name = "articles_drf"

urlpatterns = [
    path("", ArticleListAPIView.as_view(), name="article-list"),
    path("categories/", ArticleCategoryListAPIView.as_view(), name="category-list"),
    path("tags/", ArticleTagListAPIView.as_view(), name="tag-list"),
    # This path also resolves articles whose slug matches a taxonomy route.
    path("detail/<slug:slug>/", ArticleDetailAPIView.as_view(), name="article-detail"),
    path("<slug:slug>/", ArticleDetailAPIView.as_view(), name="article-detail-short"),
]
