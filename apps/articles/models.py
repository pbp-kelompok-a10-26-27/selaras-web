from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from apps.core.models import TimeStamp
from apps.core.utils import include_slug_in_update_fields, set_unique_slug


def interest_name(name: str) -> str:
    """Each word capitalised, single-spaced: "makanan  BERKELANJUTAN" becomes
    "Makanan Berkelanjutan"."""
    return " ".join(word[:1].upper() + word[1:].lower() for word in name.split())


class ArticleCategory(TimeStamp):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=120, unique=True, blank=True)

    def save(self, *args, **kwargs):
        if set_unique_slug(self, self.name, "name", 120, "category"):
            include_slug_in_update_fields(kwargs)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Tag(TimeStamp):
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=120, unique=True, blank=True)
    # Curated tags people can pick as an interest when they personalise their account
    is_interest = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(Lower("name"), name="articles_tag_name_ci_unique")
        ]

    def save(self, *args, **kwargs):
        if self.is_interest:
            # Shown as a choice in the app: "Makanan Berkelanjutan"
            self.name = interest_name(self.name)
        if set_unique_slug(self, self.name, "name", 120, "tag"):
            include_slug_in_update_fields(kwargs)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Article(TimeStamp):
    class AgeCategory(models.TextChoices):
        ALL = "all", "Semua usia"
        UNDER_18 = "under_18", "Di bawah 18 tahun"
        AGE_18_24 = "18_24", "18–24 tahun"
        AGE_25_34 = "25_34", "25–34 tahun"
        AGE_35_PLUS = "35_plus", "35 tahun ke atas"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draf"
        # Tulisan pengguna yang menunggu ditinjau admin
        PENDING = "PENDING", "Menunggu review"
        PUBLISHED = "PUBLISHED", "Terbit"
        REJECTED = "REJECTED", "Perlu revisi"

    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True, blank=True)
    summary = models.TextField(blank=True)
    content = models.TextField()
    image = models.ImageField(upload_to="articles/", blank=True)
    category = models.ForeignKey(
        ArticleCategory,
        on_delete=models.PROTECT,
        related_name="articles",
    )
    tags = models.ManyToManyField(Tag, related_name="articles", blank=True)
    age_category = models.CharField(
        max_length=10,
        choices=AgeCategory.choices,
        default=AgeCategory.ALL,
        db_index=True,
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="articles",
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.DRAFT
    )
    published_at = models.DateTimeField(null=True, blank=True)
    # Jejak review untuk tulisan pengguna
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_articles",
    )
    review_note = models.TextField(blank=True)

    def save(self, *args, **kwargs):
        if set_unique_slug(self, self.title, "title", 220, "article"):
            include_slug_in_update_fields(kwargs)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title

    @property
    def reading_minutes(self):
        return max(round(len(self.content.split()) / 200), 1)


class ArticleRead(TimeStamp):
    """Pembaca yang menyelesaikan artikel (dihitung sekali per pembaca)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="article_reads",
    )
    article = models.ForeignKey(Article, on_delete=models.CASCADE, related_name="reads")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("user", "article"), name="articles_read_once_per_user"
            )
        ]
        indexes = [
            models.Index(fields=("user", "created_at"), name="articles_read_user_idx")
        ]
