from django.db import migrations

INTERESTS = [
    ("Daur ulang", "daur-ulang"),
    ("Hemat energi", "hemat-energi"),
    ("Transportasi hijau", "transportasi-hijau"),
    ("Hemat air", "hemat-air"),
    ("Berkebun", "berkebun"),
    ("Minim sampah", "minim-sampah"),
    ("Makanan berkelanjutan", "makanan-berkelanjutan"),
    ("Alam & satwa", "alam-satwa"),
]


def seed(apps, schema_editor):
    Tag = apps.get_model("articles", "Tag")
    for name, slug in INTERESTS:
        tag = Tag.objects.filter(name__iexact=name).first() or Tag.objects.filter(
            slug=slug
        ).first()
        if tag is None:
            Tag.objects.create(name=name, slug=slug, is_interest=True)
        elif not tag.is_interest:
            tag.is_interest = True
            tag.save(update_fields=["is_interest"])


class Migration(migrations.Migration):
    dependencies = [("articles", "0006_personalization")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
