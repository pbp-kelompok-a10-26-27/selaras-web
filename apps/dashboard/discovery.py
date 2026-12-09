"""What is popular right now, and a quick title search, for the mobile app.

Both are public (guests included) and cheap: a few small capped queries.
"""

from datetime import timedelta

from django.db.models import Count, F, Q
from django.utils import timezone

from apps.articles.models import Article
from apps.challenges.models import Challenge
from apps.donations.models import Campaign
from apps.donations.services import campaign_progress_percent, campaign_queryset
from apps.feeds.models import Post

TRENDING_SIZE = 5
SEARCH_SIZE = 5
MIN_QUERY_LENGTH = 2
# How far back "popular" looks, so old favourites do not stay on top forever
TRENDING_DAYS = 30


def _absolute(request, image):
    return request.build_absolute_uri(image.url) if image else None


def open_campaigns():
    """Published campaigns that take donations right now."""
    now = timezone.now()
    return (
        campaign_queryset()
        .filter(status=Campaign.Status.PUBLISHED)
        .exclude(starts_at__gt=now)
        .exclude(ends_at__lt=now)
    )


def campaign_item(request, campaign):
    return {
        "slug": campaign.slug,
        "title": campaign.title,
        "image_url": _absolute(request, campaign.image),
        "target_amount": str(campaign.target_amount),
        "collected": str(campaign.approved_total),
        "percent": int(campaign_progress_percent(campaign)),
        "ends_at": campaign.ends_at,
    }


def running_challenges():
    return Challenge.objects.filter(
        is_published=True, end_date__gte=timezone.localdate()
    )


def build_trending(request) -> dict:
    since = timezone.now() - timedelta(days=TRENDING_DAYS)
    return {
        "feeds": _feeds(request, since),
        "articles": _articles(since),
        "challenges": _challenges(),
        "campaigns": _campaigns(request),
    }


def _top(popular, newest):
    """The popular ones first. When fewer than [TRENDING_SIZE] qualify (a quiet
    week, a small community) the newest fill the rest, so a list is not left
    with one item."""
    items = list(popular[:TRENDING_SIZE])
    missing = TRENDING_SIZE - len(items)
    if missing > 0:
        items += list(newest.exclude(pk__in=[item.pk for item in items])[:missing])
    return items


def _feeds(request, since):
    everything = (
        Post.objects.select_related("author")
        .prefetch_related("images")
        .annotate(
            like_count=Count("likes", distinct=True),
            comment_count=Count("comments", distinct=True),
        )
        .annotate(score=F("like_count") + F("comment_count"))
    )
    posts = _top(
        everything.filter(created_at__gte=since, score__gt=0).order_by(
            "-score", "-created_at", "-id"
        ),
        everything.order_by("-created_at", "-id"),
    )
    result = []
    for post in posts:
        images = list(post.images.all())
        author = post.author
        result.append(
            {
                "id": str(post.pk),
                "excerpt": post.content,
                "author": {
                    "name": author.display_name,
                    "username": author.get_username(),
                    "avatar_url": _absolute(request, author.avatar) or "",
                },
                "like_count": post.like_count,
                "comment_count": post.comment_count,
                "image_url": _absolute(request, images[0].image) if images else None,
            }
        )
    return result


def _articles(since):
    everything = (
        Article.objects.filter(status=Article.Status.PUBLISHED)
        .select_related("category")
        .annotate(reads_count=Count("reads", filter=Q(reads__created_at__gte=since)))
    )
    articles = _top(
        everything.filter(reads_count__gt=0).order_by(
            "-reads_count", "-published_at", "-id"
        ),
        everything.order_by("-published_at", "-id"),
    )
    return [
        {
            "slug": article.slug,
            "title": article.title,
            "category": article.category.name,
            "reads": article.reads_count,
        }
        for article in articles
    ]


def _challenges():
    today = timezone.localdate()
    everything = running_challenges().annotate(
        participants_count=Count("participations")
    )
    challenges = _top(
        everything.filter(participants_count__gt=0).order_by(
            "-participants_count", "end_date", "-id"
        ),
        everything.order_by("-created_at", "-id"),
    )
    return [
        {
            "slug": challenge.slug,
            "title": challenge.title,
            "participants": challenge.participants_count,
            "days_left": max((challenge.end_date - today).days, 0),
        }
        for challenge in challenges
    ]


def _campaigns(request):
    campaigns = _top(
        open_campaigns()
        .filter(approved_total__gt=0)
        .order_by("-approved_total", "-created_at"),
        open_campaigns().order_by("-created_at", "-id"),
    )
    return [campaign_item(request, campaign) for campaign in campaigns]


def search(query: str) -> dict:
    """Articles by title and challenges by name. Too short a query finds nothing."""
    query = (query or "").strip()
    if len(query) < MIN_QUERY_LENGTH:
        return {"articles": [], "challenges": []}
    today = timezone.localdate()
    articles = (
        Article.objects.filter(status=Article.Status.PUBLISHED, title__icontains=query)
        .select_related("category")
        .order_by("-published_at", "-id")[:SEARCH_SIZE]
    )
    challenges = running_challenges().filter(title__icontains=query)
    challenges = challenges.order_by("end_date", "-id")[:SEARCH_SIZE]
    return {
        "articles": [
            {"slug": a.slug, "title": a.title, "category": a.category.name}
            for a in articles
        ],
        "challenges": [
            {
                "slug": c.slug,
                "title": c.title,
                "days_left": max((c.end_date - today).days, 0),
            }
            for c in challenges
        ],
    }
