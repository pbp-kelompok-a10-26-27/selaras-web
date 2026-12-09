"""Data for the mobile app's home screen (the user's own dashboard): shortcuts into
what they were doing, plus what is worth doing next.

Guests get the public sections only; ``profile`` and ``todo`` are ``None``.
"""

from django.db.models import Count, Q
from django.utils import timezone

from apps.accounts.services import (
    get_impact_summary,
    get_profile_completion,
    get_profile_stats,
)
from apps.articles.models import Article, ArticleRead
from apps.challenges.models import ChallengeProgress
from apps.challenges.services import active_progress, community_goals
from apps.donations.models import Donation
from apps.helpdesk.models import Ticket

from .discovery import build_trending, campaign_item, open_campaigns

SECTION_SIZE = 5
GOAL_SIZE = 3


def build_home(request) -> dict:
    user = request.user
    signed_in = user.is_authenticated
    return {
        "profile": _profile(user) if signed_in else None,
        "todo": _todo(user) if signed_in else None,
        "challenges": _challenges(user) if signed_in else [],
        "recent_reads": _recent_reads(request) if signed_in else [],
        "articles": _suggestions(request),
        "campaigns": _campaigns(request),
        "goals": _goals(user),
        "trending": build_trending(request),
        # Articles above are picked for this user's age and interests
        "personalized": signed_in and user.personalized_at is not None,
    }


def _profile(user):
    badge = user.featured_badge
    return {
        "completion": get_profile_completion(user)["percent"],
        "featured_badge": (
            {"name": badge.name, "icon": badge.icon, "tone": badge.tone}
            if badge
            else None
        ),
        "stats": [
            {key: stat[key] for key in ("label", "value", "icon")}
            for stat in get_profile_stats(user)
        ],
        "impact": get_impact_summary(user),
    }


def _todo(user):
    return {
        "open_tickets": Ticket.objects.filter(
            requester=user,
            status__in=[Ticket.Status.OPEN, Ticket.Status.IN_PROGRESS],
        ).count(),
        "pending_donations": Donation.objects.filter(
            donor=user, status=Donation.Status.PENDING
        ).count(),
    }


def _challenges(user):
    items = active_progress(user, limit=SECTION_SIZE)
    checked_in = set(
        ChallengeProgress.objects.filter(
            participation__in=[item["participation"] for item in items],
            progress_date=timezone.localdate(),
            is_completed=True,
        ).values_list("participation_id", flat=True)
    )
    today = timezone.localdate()
    result = []
    for item in items:
        challenge = item["challenge"]
        result.append(
            {
                "slug": challenge.slug,
                "title": challenge.title,
                "goal_type": item["goal_type"],
                "current": item["current"],
                "target": item["target"],
                "percent": item["percent"],
                "completed": item["completed"],
                "unit": item["unit"],
                "days_left": max((challenge.end_date - today).days, 0),
                # Only daily check-in challenges have something to do each day
                "checked_in_today": (
                    None
                    if challenge.is_tracked
                    else item["participation"].pk in checked_in
                ),
            }
        )
    return result


def _absolute(request, image):
    return request.build_absolute_uri(image.url) if image else None


def _article(request, article, read_at=None):
    return {
        "slug": article.slug,
        "title": article.title,
        "summary": article.summary,
        "category": article.category.name,
        "image_url": _absolute(request, article.image),
        "reading_minutes": article.reading_minutes,
        "read_at": read_at,
    }


def _recent_reads(request):
    reads = (
        ArticleRead.objects.filter(
            user=request.user, article__status=Article.Status.PUBLISHED
        )
        .select_related("article__category")
        .order_by("-created_at")[:SECTION_SIZE]
    )
    return [_article(request, read.article, read.created_at) for read in reads]


def _suggestions(request):
    """Articles the user has not read yet. Members who shared their age only get
    articles for it, and their interests come first, then the newest."""
    articles = Article.objects.filter(status=Article.Status.PUBLISHED)
    user = request.user
    interests = []
    if user.is_authenticated:
        articles = articles.exclude(reads__user=user)
        if user.age_group:
            articles = articles.filter(
                Q(age_category=Article.AgeCategory.ALL) | Q(age_category=user.age_group)
            )
        interests = list(user.interests.values_list("pk", flat=True))
    articles = articles.select_related("category")
    order = ["-published_at", "-created_at"]
    if interests:
        articles = articles.annotate(
            matches=Count("tags", filter=Q(tags__in=interests), distinct=True)
        )
        order.insert(0, "-matches")
    return [
        _article(request, article)
        for article in articles.order_by(*order)[:SECTION_SIZE]
    ]


def _campaigns(request):
    """Campaigns that take donations right now, the ones ending soonest first."""
    campaigns = open_campaigns().order_by("ends_at", "-created_at")[:SECTION_SIZE]
    return [campaign_item(request, campaign) for campaign in campaigns]


def _goals(user):
    return [
        {
            "id": item["goal"].pk,
            "title": item["goal"].title,
            "current": item["current"],
            "target": item["target"],
            "percent": item["percent"],
            "mine": item["mine"],
            "unit": item["unit"],
            "is_money": item["is_money"],
            "days_left": item["days_left"],
        }
        for item in community_goals(user, limit=GOAL_SIZE)
    ]
