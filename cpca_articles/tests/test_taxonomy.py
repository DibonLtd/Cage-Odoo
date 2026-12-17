from odoo.exceptions import AccessError
from odoo.tests import Form, tagged

from ..models.slug import slugify
from .common import CpcaCommon


@tagged("post_install", "-at_install", "cpca_articles")
class TestTaxonomy(CpcaCommon):
    def test_slugify(self):
        self.assertEqual(slugify("Trade & Enterprise"), "trade-enterprise")
        self.assertEqual(slugify("Ūtafiti — 2026’s guide"), "utafiti-2026s-guide")
        self.assertEqual(slugify("???"), "")

    def test_seeded_categories_in_order(self):
        names = self.env["cpca.article.category"].search([]).mapped("name")
        self.assertEqual(
            names,
            [
                "Business Law", "Family Law", "Immigration Law", "Conveyancing Law", "Trade Law",
                "Trade & Enterprise", "Private Client", "Crisis Advisory", "Intellectual Property",
            ],
        )

    def test_seeded_types_have_icons(self):
        self.assertEqual(self.env.ref("cpca_articles.type_free_template").icon, "download")

    def test_category_slug_from_name(self):
        cat = self.env["cpca.article.category"].create({"name": "Employment Law"})
        self.assertEqual(cat.slug, "employment-law")

    def test_writer_cannot_manage_categories_manager_can(self):
        with self.assertRaises(AccessError):
            self.env["cpca.article.category"].with_user(self.writer).create({"name": "X"})
        self.env["cpca.article.category"].with_user(self.manager).create({"name": "Tax Law"})

    def test_typed_slug_is_normalised(self):
        cat = self.env["cpca.article.category"].with_user(self.manager).create({"name": "Tax Law", "slug": "Tax Law"})
        self.assertEqual(cat.slug, "tax-law")
        cat.write({"slug": "  Tax & VAT Law "})
        self.assertEqual(cat.slug, "tax-vat-law")
        rtype = self.env["cpca.resource.type"].create({"name": "Fact Sheet", "slug": "Fact Sheet!"})
        self.assertEqual(rtype.slug, "fact-sheet")

    def test_empty_slug_regenerated_from_name(self):
        cat = self.env["cpca.article.category"].create({"name": "Employment Law", "slug": "custom"})
        cat.write({"slug": ""})
        self.assertEqual(cat.slug, "employment-law")
        cat.write({"name": "Labour Law", "slug": False})
        self.assertEqual(cat.slug, "labour-law")
        cat.write({"name": "Work Law"})
        self.assertEqual(cat.slug, "labour-law")  # renaming keeps the published slug

    def test_symbol_only_name_falls_back_to_id(self):
        cat = self.env["cpca.article.category"].create({"name": "???"})
        self.assertEqual(cat.slug, f"category-{cat.id}")
        rtype = self.env["cpca.resource.type"].create({"name": "!!!", "slug": "***"})
        self.assertEqual(rtype.slug, f"type-{rtype.id}")
        cat.write({"slug": ""})
        self.assertEqual(cat.slug, f"category-{cat.id}")

    def test_taxonomy_list_accepts_blank_slug(self):
        with Form(self.env["cpca.article.category"].with_user(self.manager)) as f:
            f.name = "Banking Law"
        self.assertEqual(f.record.slug, "banking-law")
        with Form(self.env["cpca.resource.type"].with_user(self.manager)) as f:
            f.name = "Checklist"
        self.assertEqual(f.record.slug, "checklist")
        for model, xmlid in [
            ("cpca.article.category", "cpca_articles.view_cpca_article_category_list"),
            ("cpca.resource.type", "cpca_articles.view_cpca_resource_type_list"),
        ]:
            views = self.env[model].with_user(self.manager).get_views([(self.env.ref(xmlid).id, "list")])
            self.assertFalse(views["models"][model]["fields"]["slug"].get("required"))
