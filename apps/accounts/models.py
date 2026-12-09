import uuid

from django.contrib.auth.models import AbstractUser
from django.contrib.auth.models import UserManager as DjangoUserManager
from django.db import models
from django.db.models.functions import Lower
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _

from apps.core.models import TimeStamp


class UserManager(DjangoUserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("role", self.model.Role.ADMIN)
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser, TimeStamp):
    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        USER = "user", "Pengguna"

    class Gender(models.TextChoices):
        FEMALE = "female", "Perempuan"
        MALE = "male", "Laki-laki"
        PRIVATE = "private", "Pilih tidak menyebutkan"

    class AgeGroup(models.TextChoices):
        UNDER_18 = "under_18", "Di bawah 18"
        AGE_18_24 = "18_24", "18–24"
        AGE_25_34 = "25_34", "25–34"
        AGE_35_PLUS = "35_plus", "35 ke atas"

    class Profession(models.TextChoices):
        SCHOOL = "school", "Pelajar"
        COLLEGE = "college", "Mahasiswa"
        EMPLOYEE = "employee", "Karyawan"
        ENTREPRENEUR = "entrepreneur", "Wirausaha"
        HOMEMAKER = "homemaker", "Ibu/Bapak rumah tangga"
        OTHER = "other", "Lainnya"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    role = models.CharField(
        max_length=10, choices=Role.choices, default=Role.USER, db_index=True
    )
    email = models.EmailField(_("email"), unique=True)
    bio = models.CharField(_("bio"), max_length=200, blank=True, null=True)  # noqa: DJ001
    avatar = models.FileField(_("avatar"), upload_to="avatars/", blank=True)
    # Personalisation, all optional: asked once after sign-up, used to tailor Beranda
    gender = models.CharField(max_length=10, choices=Gender.choices, blank=True)
    age_group = models.CharField(max_length=10, choices=AgeGroup.choices, blank=True)
    profession = models.CharField(max_length=15, choices=Profession.choices, blank=True)
    interests = models.ManyToManyField(
        "articles.Tag", related_name="interested_users", blank=True
    )
    # Set when they finish or skip the personalisation steps
    personalized_at = models.DateTimeField(null=True, blank=True)

    objects = UserManager()

    class Meta(AbstractUser.Meta):
        constraints = [
            models.UniqueConstraint(
                Lower("email"), name="accounts_user_email_ci_unique"
            ),
        ]

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    @property
    def avatar_url(self) -> str:
        return self.avatar.url if self.avatar else ""

    @property
    def is_admin(self) -> bool:
        return self.role == self.Role.ADMIN

    @property
    def display_name(self) -> str:
        return self.get_full_name().strip() or self.get_username()

    @cached_property
    def featured_badge(self):
        """The badge this user chose to show beside their name, if any.

        Lists of users should prefetch it into ``featured_badges`` (see
        ``apps.challenges.queries.featured_badge_prefetch``) to avoid a query per row.
        """
        prefetched = getattr(self, "featured_badges", None)
        if prefetched is not None:
            return prefetched[0].badge if prefetched else None
        user_badge = (
            self.badges.filter(is_featured=True).select_related("badge").first()
        )
        return user_badge.badge if user_badge else None
