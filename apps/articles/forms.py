from pathlib import Path

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from PIL import Image, UnidentifiedImageError

from .models import Article, ArticleCategory, Tag


def parse_new_tags(raw_names):
    names = [name.strip() for name in raw_names.split(",") if name.strip()]
    if any(len(name) > 100 for name in names):
        raise ValidationError("Setiap nama tag maksimal 100 karakter.")
    if len({name.casefold() for name in names}) != len(names):
        raise ValidationError("Nama tag baru tidak boleh berulang.")
    return names


def validate_article_image(upload):
    if not isinstance(upload, UploadedFile):
        return upload

    if upload.size > 5 * 1024 * 1024:
        raise ValidationError("Ukuran gambar maksimal 5 MB.")

    allowed_extensions = {
        "JPEG": {".jpg", ".jpeg"},
        "PNG": {".png"},
        "WEBP": {".webp"},
        "GIF": {".gif"},
    }
    try:
        upload.seek(0)
        with Image.open(upload) as image:
            image_format = image.format
            width, height = image.size
            image.verify()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
    ) as error:
        raise ValidationError(
            "Unggah gambar JPEG, PNG, WEBP, atau GIF yang valid."
        ) from error
    finally:
        upload.seek(0)

    extension = Path(upload.name).suffix.lower()
    if (
        image_format not in allowed_extensions
        or extension not in allowed_extensions[image_format]
        or width * height > 20_000_000
    ):
        raise ValidationError(
            "Gunakan JPEG, PNG, WEBP, atau GIF maksimal 20 megapiksel."
        )
    return upload


class ArticleForm(forms.ModelForm):
    image = forms.ImageField(
        required=False,
        error_messages={
            "invalid_image": "Unggah gambar JPEG, PNG, WEBP, atau GIF yang valid."
        },
    )
    new_tags = forms.CharField(
        required=False,
        label="Tambah tag baru",
        help_text="Pisahkan beberapa nama tag dengan koma.",
        widget=forms.TextInput(
            attrs={"placeholder": "contoh: kompos, berkebun", "autocomplete": "off"}
        ),
    )

    class Meta:
        model = Article
        fields = (
            "title",
            "summary",
            "content",
            "category",
            "age_category",
            "tags",
            "image",
        )
        widgets = {
            "title": forms.TextInput(
                attrs={"placeholder": "Judul yang mengundang pembaca"}
            ),
            "summary": forms.TextInput(
                attrs={"placeholder": "Ringkasan singkat untuk kartu artikel"}
            ),
            "content": forms.Textarea(
                attrs={"rows": 12, "placeholder": "Tulis isi artikel..."}
            ),
            "category": forms.Select(),
            "tags": forms.CheckboxSelectMultiple(),
            "image": forms.ClearableFileInput(
                attrs={"accept": ".jpg,.jpeg,.png,.webp,.gif"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = ArticleCategory.objects.order_by("name")
        self.fields["tags"].queryset = Tag.objects.order_by("name")
        self.fields["tags"].required = False
        self.fields["image"].required = False
        # Left out means for everyone
        self.fields["age_category"].required = False

    def clean_age_category(self):
        return self.cleaned_data.get("age_category") or Article.AgeCategory.ALL

    def age_category_options(self):
        return {str(label): value for value, label in Article.AgeCategory.choices}

    @property
    def selected_age_category_label(self):
        chosen = self["age_category"].value() or Article.AgeCategory.ALL
        return str(Article.AgeCategory(chosen).label)

    def category_options(self):
        """Label -> value pairs for the dropdown component (the value is a string)."""
        return {
            category.name: str(category.pk)
            for category in self.fields["category"].queryset
        }

    @property
    def selected_category_label(self):
        chosen = str(self["category"].value() or "")
        for label, value in self.category_options().items():
            if value == chosen:
                return label
        return ""

    def clean_new_tags(self):
        return parse_new_tags(self.cleaned_data.get("new_tags", ""))

    def clean_image(self):
        return validate_article_image(self.cleaned_data.get("image"))


def validate_category_name(name, category_id=None):
    name = name.strip()
    if not name:
        raise ValidationError("Nama kategori wajib diisi.")
    duplicate = ArticleCategory.objects.filter(name__iexact=name)
    if category_id is not None:
        duplicate = duplicate.exclude(pk=category_id)
    if duplicate.exists():
        raise ValidationError("Kategori dengan nama ini sudah ada.")
    return name


class CategoryForm(forms.ModelForm):
    class Meta:
        model = ArticleCategory
        fields = ("name",)
        error_messages = {
            "name": {"unique": "Kategori dengan nama ini sudah ada."},
        }

    def clean_name(self):
        return validate_category_name(self.cleaned_data["name"], self.instance.pk)
