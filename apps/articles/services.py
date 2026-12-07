import logging

from django.db.models import Exists, OuterRef
from django.utils import timezone

from apps.core.permissions import is_admin, is_authenticated_user

from .models import Article, ArticleRead, Tag

logger = logging.getLogger(__name__)
Status = Article.Status
AUTHOR_EDITABLE = (Status.DRAFT, Status.PENDING, Status.REJECTED)


def with_reads(articles, user):
    if not is_authenticated_user(user):
        return articles
    return articles.annotate(
        read_by_me=Exists(ArticleRead.objects.filter(article=OuterRef("pk"), user=user))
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
