from django.urls import path
from django.views.decorators.csrf import csrf_exempt

from .api_views import (
    ArticleCategoryDetailAPIView,
    ArticleCategoryListAPIView,
    ArticleDetailAPIView,
    ArticleFinishedAPIView,
    ArticleListAPIView,
    ArticleMineAPIView,
    ArticleReaderStatsAPIView,
    ArticleReviewAPIView,
    ArticleTagListAPIView,
)

app_name = "articles_drf"


@csrf_exempt
def detail_finished_route(request):
    # The detail URL for "finished" overlaps the tracker URL for "detail".
    if request.method == "POST":
        return ArticleFinishedAPIView.as_view()(request, slug="detail")
    return ArticleDetailAPIView.as_view()(request, slug="finished")


@csrf_exempt
def detail_review_route(request):
    # The detail URL for "review" overlaps the review URL for "detail".
    if request.method == "POST":
        return ArticleReviewAPIView.as_view()(request, slug="detail")
    return ArticleDetailAPIView.as_view()(request, slug="review")


urlpatterns = [
    path("", ArticleListAPIView.as_view(), name="article-list"),
    path("categories/", ArticleCategoryListAPIView.as_view(), name="category-list"),
    path(
        "categories/<int:pk>/",
        ArticleCategoryDetailAPIView.as_view(),
        name="category-detail",
    ),
    path("tags/", ArticleTagListAPIView.as_view(), name="tag-list"),
    path("stats/", ArticleReaderStatsAPIView.as_view(), name="reader-stats"),
    path("mine/", ArticleMineAPIView.as_view(), name="article-mine"),
    path("detail/finished/", detail_finished_route),
    path("detail/review/", detail_review_route),
    path(
        "<slug:slug>/finished/",
        ArticleFinishedAPIView.as_view(),
        name="article-finished",
    ),
    path("<slug:slug>/review/", ArticleReviewAPIView.as_view(), name="article-review"),
    # This path also resolves articles whose slug matches a reserved list route.
    path("detail/<slug:slug>/", ArticleDetailAPIView.as_view(), name="article-detail"),
    path("<slug:slug>/", ArticleDetailAPIView.as_view(), name="article-detail-short"),
]
