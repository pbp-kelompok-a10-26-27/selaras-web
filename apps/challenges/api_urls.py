from django.urls import path

from .api_views import (
    ChallengeDetailAPIView,
    ChallengeHistoryAPIView,
    ChallengeJoinAPIView,
    ChallengeLeaveAPIView,
    ChallengeListAPIView,
    ChallengeProgressAPIView,
    ChallengeTodoAPIView,
    ChallengeTodoListAPIView,
    CommunityGoalListAPIView,
    FeaturedBadgeAPIView,
    MyTodoChallengesAPIView,
    WeatherAdviceAPIView,
)

app_name = "challenges_drf"

urlpatterns = [
    path("", ChallengeListAPIView.as_view(), name="challenge-list"),
    path("history/", ChallengeHistoryAPIView.as_view(), name="challenge-history"),
    path("badges/feature/", FeaturedBadgeAPIView.as_view(), name="featured-badge"),
    path(
        "community-goals/",
        CommunityGoalListAPIView.as_view(),
        name="community-goal-list",
    ),
    path("my-todos/", MyTodoChallengesAPIView.as_view(), name="my-todos"),
    path("weather/", WeatherAdviceAPIView.as_view(), name="weather"),
    path("<slug:slug>/", ChallengeDetailAPIView.as_view(), name="challenge-detail"),
    path("<slug:slug>/join/", ChallengeJoinAPIView.as_view(), name="challenge-join"),
    path("<slug:slug>/leave/", ChallengeLeaveAPIView.as_view(), name="challenge-leave"),
    path(
        "<slug:slug>/todos/",
        ChallengeTodoListAPIView.as_view(),
        name="challenge-todos",
    ),
    path(
        "<slug:slug>/todos/<int:todo_id>/",
        ChallengeTodoAPIView.as_view(),
        name="challenge-todo",
    ),
    path(
        "<slug:slug>/progress/",
        ChallengeProgressAPIView.as_view(),
        name="challenge-progress",
    ),
]
