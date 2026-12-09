from django.contrib import admin

from .models import Tag


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    """Tick "is interest" to offer a tag in the sign-up personalisation steps."""

    list_display = ("name", "slug", "is_interest")
    list_editable = ("is_interest",)
    list_filter = ("is_interest",)
    search_fields = ("name",)
