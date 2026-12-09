from django.db import migrations

NEW = [("Penghijauan", "penghijauan")]


def title_case(name):
    return " ".join(word[:1].upper() + word[1:].lower() for word in name.split())


def retitle(apps, schema_editor):
    Tag = apps.get_model("articles", "Tag")
    for tag in Tag.objects.filter(is_interest=True):
        name = title_case(tag.name)
        if name != tag.name:
            tag.name = name
            tag.save(update_fields=["name"])
    for name, slug in NEW:
        tag = Tag.objects.filter(name__iexact=name).first()
        if tag is None:
            Tag.objects.create(name=name, slug=slug, is_interest=True)
        elif not tag.is_interest:
            tag.is_interest = True
            tag.save(update_fields=["is_interest"])


class Migration(migrations.Migration):
    dependencies = [("articles", "0007_seed_interest_tags")]
    operations = [migrations.RunPython(retitle, migrations.RunPython.noop)]
