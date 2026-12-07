from django.db.models import Exists, OuterRef

from apps.core.permissions import is_authenticated_user

from .models import ArticleRead


def with_reads(articles, user):
    if not is_authenticated_user(user):
        return articles
    return articles.annotate(
        read_by_me=Exists(ArticleRead.objects.filter(article=OuterRef("pk"), user=user))
    )
