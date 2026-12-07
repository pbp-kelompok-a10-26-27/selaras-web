import logging

from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.urls import reverse
from django.utils import timezone

from apps.core.permissions import is_admin, is_authenticated_user
from apps.notifications.services import Kind, display_name, notify, notify_admins

from .models import Article, ArticleRead, Tag

logger = logging.getLogger(__name__)
Status = Article.Status
AUTHOR_EDITABLE = (Status.DRAFT, Status.PENDING, Status.REJECTED)
REVIEW_DECISIONS = ("approve", "reject")
REVIEW_NOTE_MAX_LENGTH = 1000


def with_reads(articles, user):
    if not is_authenticated_user(user):
        return articles
    return articles.annotate(
        read_by_me=Exists(ArticleRead.objects.filter(article=OuterRef("pk"), user=user))
    )


def with_category_counts(categories):
    return categories.annotate(
        total=Count("articles", distinct=True),
        published=Count(
            "articles", filter=Q(articles__status=Status.PUBLISHED), distinct=True
        ),
    )


def can_edit(user, article):
    if is_admin(user):
        return True
    return (
        user.is_authenticated
        and article.author_id == user.pk
        and article.status in AUTHOR_EDITABLE
    )


def chosen_status(user, wanted):
    """What the submit button asked for, limited to what this user may do.

    Admins publish directly; everyone else saves a draft or sends it for review.
    """
    if is_admin(user):
        return wanted if wanted in (Status.DRAFT, Status.PUBLISHED) else Status.DRAFT
    return (
        Status.PENDING
        if wanted in (Status.PENDING, Status.PUBLISHED)
        else (Status.DRAFT)
    )


def apply_status(article, old_status=None):
    """Set publish/review timestamps for the new status; returns what happened."""
    now = timezone.now()
    if article.status == Status.PUBLISHED:
        if old_status != Status.PUBLISHED or not article.published_at:
            article.published_at = now
        return "published"
    article.published_at = None
    if article.status == Status.PENDING:
        if old_status != Status.PENDING:
            article.submitted_at = now
            return "submitted"
        return "pending"
    return "draft"


def notify_submission(article, actor):
    notify_admins(
        Kind.ARTICLE_SUBMITTED,
        "Artikel baru menunggu review",
        f"“{article.title}” oleh {display_name(actor)}.",
        url=reverse("articles:html-detail", args=[article.slug]),
        actor=actor,
    )


@transaction.atomic
def review_article(article, reviewer, decision, note):
    now = timezone.now()
    approved = decision == "approve"
    # Only one request can update this pending submission and send its notification.
    updated = Article.objects.filter(
        pk=article.pk, status=Status.PENDING, submitted_at=article.submitted_at
    ).update(
        status=Status.PUBLISHED if approved else Status.REJECTED,
        published_at=now if approved else None,
        reviewed_at=now,
        reviewed_by=reviewer,
        review_note=note,
        updated_at=now,
    )
    if not updated:
        return False

    article.refresh_from_db()
    if approved:
        kind, title, message = (
            Kind.ARTICLE_APPROVED,
            "Artikelmu terbit!",
            f"“{article.title}” kini bisa dibaca semua orang.",
        )
    else:
        kind, title, message = (
            Kind.ARTICLE_REJECTED,
            "Artikelmu perlu sedikit perubahan",
            note,
        )
    notify(
        article.author,
        kind,
        title,
        message,
        url=reverse("articles:html-detail", args=[article.slug]),
        actor=reviewer,
    )
    return True


def add_new_tags(article, names):
    for name in names:
        tag, _ = Tag.objects.get_or_create(name__iexact=name, defaults={"name": name})
        article.tags.add(tag)


def delete_image(image):
    if image:
        try:
            image.delete(save=False)
        except Exception:
            logger.exception("Failed to remove article image %s", image.name)
