from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.articles.forms import ArticleForm
from apps.articles.models import Article, ArticleCategory, Tag


class AgeCategoryFormTests(TestCase):
    def setUp(self):
        self.category = ArticleCategory.objects.create(name="Umum uji")

    def form(self, **extra):
        data = {
            "title": "Judul",
            "summary": "Ringkas",
            "content": "Isi " * 50,
            "category": self.category.pk,
            **extra,
        }
        return ArticleForm(data)

    def test_left_out_means_for_everyone(self):
        form = self.form()

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["age_category"], "all")

    def test_a_chosen_age_is_kept(self):
        form = self.form(age_category="under_18")

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["age_category"], "under_18")

    def test_an_unknown_age_is_refused(self):
        self.assertFalse(self.form(age_category="nope").is_valid())

    def test_the_dropdown_offers_every_age_in_words(self):
        options = self.form().age_category_options()

        self.assertEqual(options["Semua usia"], "all")
        self.assertEqual(options["35 tahun ke atas"], "35_plus")

    def test_the_editor_page_shows_the_choice(self):
        admin = User.objects.create_user(
            "ed", "ed@example.com", "pw-12345-abc", role=User.Role.ADMIN
        )
        self.client.force_login(admin)

        response = self.client.get(reverse("articles:html-create"))

        self.assertContains(response, "Cocok untuk usia")
        self.assertEqual(Article.AgeCategory.ALL, "all")


class InterestTagNameTests(TestCase):
    def test_an_interest_is_saved_with_each_word_capitalised(self):
        tag = Tag.objects.create(name="pengelolaan limbah rumah", is_interest=True)

        tag.refresh_from_db()
        self.assertEqual(tag.name, "Pengelolaan Limbah Rumah")

    def test_extra_spaces_and_shouting_are_tidied(self):
        tag = Tag.objects.create(name="  PENGHIJAUAN   kota ", is_interest=True)

        self.assertEqual(tag.name, "Penghijauan Kota")

    def test_a_name_made_interest_later_is_fixed_when_saved(self):
        tag = Tag.objects.create(name="hemat air rumah")
        self.assertEqual(tag.name, "hemat air rumah")

        tag.is_interest = True
        tag.save()

        self.assertEqual(tag.name, "Hemat Air Rumah")

    def test_ordinary_tags_keep_their_name(self):
        tag = Tag.objects.create(name="kompos rumahan")

        self.assertEqual(tag.name, "kompos rumahan")

    def test_the_offered_interests_are_all_in_that_format(self):
        names = list(
            Tag.objects.filter(is_interest=True).values_list("name", flat=True)
        )

        self.assertIn("Makanan Berkelanjutan", names)
        self.assertIn("Penghijauan", names)
        self.assertIn("Daur Ulang", names)
        for name in names:
            self.assertEqual(
                name, " ".join(w[:1].upper() + w[1:] for w in name.split()), name
            )
