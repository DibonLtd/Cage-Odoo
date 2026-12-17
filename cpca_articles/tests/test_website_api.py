import base64

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import CpcaCommon


@tagged("post_install", "-at_install", "cpca_articles")
class TestWebsiteApi(CpcaCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Article = cls.env["cpca.article"].with_user(cls.manager)
        cls.pub = Article.create(
            {
                "kind": "resource",
                "name": "Published Resource",
                "summary": "S",
                "category_id": cls.cat_business.id,
                "type_id": cls.type_brief.id,
            }
        )
        cls.att = cls.env["ir.attachment"].create(
            {"name": "x.png", "raw": b"PNGDATA", "mimetype": "image/png", "res_model": "cpca.article", "res_id": cls.pub.id}
        )
        cls.pub.body = f'<p>Hi</p><img src="/web/image/{cls.att.id}-abc123/x.png?access_token=t">'
        cls.pub.action_publish()
        cls.draft = Article.create(
            {
                "kind": "resource",
                "name": "Draft Resource",
                "summary": "S",
                "category_id": cls.cat_business.id,
                "type_id": cls.type_brief.id,
            }
        )
        cls.insight = Article.create(
            {
                "kind": "insight",
                "name": "Published Insight",
                "summary": "S",
                "category_id": cls.cat_business.id,
                "byline": "CPCA Commercial Team",
            }
        )
        cls.insight.action_publish()

    def test_list_only_published_for_website_user(self):
        A = self.env["cpca.article"].with_user(self.website_user)
        slugs = [x["slug"] for x in A.cpca_published_list()]
        self.assertIn(self.pub.slug, slugs)
        self.assertNotIn(self.draft.slug, slugs)
        self.assertEqual(A.search([]), self.pub | self.insight)  # record rule hides drafts

    def test_list_filters_kind_and_featured(self):
        A = self.env["cpca.article"].with_user(self.website_user)
        self.assertEqual({x["kind"] for x in A.cpca_published_list(kind="insight")}, {"insight"})
        self.pub.featured = True
        self.assertEqual([x["slug"] for x in A.cpca_published_list(featured=True)], [self.pub.slug])

    def test_payload_shape_and_byline(self):
        item = self.env["cpca.article"].with_user(self.website_user).cpca_published_get("insight", self.insight.slug)
        self.assertEqual(item["author"], "CPCA Commercial Team")
        self.assertIsNone(item["type"])
        self.assertEqual(item["category"], {"slug": "business-law", "name": "Business Law"})

    def test_body_images_rewritten(self):
        item = self.env["cpca.article"].with_user(self.website_user).cpca_published_get("resource", self.pub.slug)
        self.assertIn(f'src="/api/content/articles/resource/{self.pub.slug}/files/img-{self.att.id}"', item["body_html"])
        self.assertNotIn("/web/image", item["body_html"])

    def test_draft_not_returned(self):
        self.assertFalse(self.env["cpca.article"].with_user(self.website_user).cpca_published_get("resource", self.draft.slug))

    def test_file_rules(self):
        A = self.env["cpca.article"].with_user(self.website_user)
        self.assertEqual(base64.b64decode(A.cpca_published_file("resource", self.pub.slug, f"img-{self.att.id}")["data_b64"]), b"PNGDATA")
        foreign = self.env["ir.attachment"].create({"name": "f.png", "raw": b"x", "res_model": "cpca.article", "res_id": self.draft.id})
        self.assertFalse(A.cpca_published_file("resource", self.pub.slug, f"img-{foreign.id}"))
        self.assertFalse(A.cpca_published_file("resource", self.pub.slug, "../etc"))
        self.pub.action_unpublish()
        self.assertFalse(A.cpca_published_file("resource", self.pub.slug, f"img-{self.att.id}"))

    def test_chatter_attachment_not_served(self):
        att2 = self.env["ir.attachment"].create({"name": "s.png", "raw": b"SECRET", "mimetype": "image/png"})
        self.pub.message_post(body="note", attachment_ids=[att2.id])
        A = self.env["cpca.article"].with_user(self.website_user)
        self.assertFalse(A.cpca_published_file("resource", self.pub.slug, f"img-{att2.id}"))

    def test_unreferenced_attachment_not_served(self):
        att3 = self.env["ir.attachment"].create(
            {"name": "u.png", "raw": b"x", "mimetype": "image/png", "res_model": "cpca.article", "res_id": self.pub.id}
        )
        A = self.env["cpca.article"].with_user(self.website_user)
        self.assertFalse(A.cpca_published_file("resource", self.pub.slug, f"img-{att3.id}"))

    def test_non_raster_not_served(self):
        svg = self.env["ir.attachment"].create(
            {"name": "v.svg", "raw": b"<svg/>", "mimetype": "image/svg+xml", "res_model": "cpca.article", "res_id": self.pub.id}
        )
        self.pub.body = f'<img src="/web/image/{svg.id}">'
        A = self.env["cpca.article"].with_user(self.website_user)
        self.assertFalse(A.cpca_published_file("resource", self.pub.slug, f"img-{svg.id}"))

    def test_download_file(self):
        self.pub.write({"download_file": base64.b64encode(b"DOCX").decode(), "download_filename": "template.docx"})
        f = self.env["cpca.article"].with_user(self.website_user).cpca_published_file("resource", self.pub.slug, "download")
        self.assertEqual(f["filename"], "template.docx")
        self.assertEqual(base64.b64decode(f["data_b64"]), b"DOCX")

    def test_website_user_cannot_write(self):
        with self.assertRaises(AccessError):
            self.pub.with_user(self.website_user).write({"name": "x"})

    def test_taxonomy_lists(self):
        cats = self.env["cpca.article.category"].with_user(self.website_user).cpca_active_list()
        self.assertEqual(cats[0], {"slug": "business-law", "name": "Business Law"})
        types = self.env["cpca.resource.type"].with_user(self.website_user).cpca_active_list()
        self.assertIn({"slug": "free-template", "name": "Free Template", "icon": "download"}, types)

    def test_blank_type_icon_defaults(self):
        self.type_brief.icon = False
        types = self.env["cpca.resource.type"].with_user(self.website_user).cpca_active_list()
        self.assertIn({"slug": self.type_brief.slug, "name": self.type_brief.name, "icon": "file-text"}, types)
        item = self.env["cpca.article"].with_user(self.website_user).cpca_published_get("resource", self.pub.slug)
        self.assertEqual(item["type"]["icon"], "file-text")
        listed = self.env["cpca.article"].with_user(self.website_user).cpca_published_list(kind="resource")
        self.assertTrue(all(x["type"]["icon"] == "file-text" for x in listed if x["slug"] == self.pub.slug))

    def test_absolute_image_url_rewritten_to_relative(self):
        self.pub.body = (
            f'<img src="https://odoo.example.com/web/image/{self.att.id}-abc123/x.png">'
            '<img src="/files/web/image/5"><img src="https://cdn.example.com/a.png">'
        )
        item = self.env["cpca.article"].with_user(self.website_user).cpca_published_get("resource", self.pub.slug)
        self.assertIn(f'src="/api/content/articles/resource/{self.pub.slug}/files/img-{self.att.id}"', item["body_html"])
        self.assertNotIn("odoo.example.com", item["body_html"])
        self.assertIn('src="/files/web/image/5"', item["body_html"])
        self.assertIn('src="https://cdn.example.com/a.png"', item["body_html"])
        A = self.env["cpca.article"].with_user(self.website_user)
        self.assertTrue(A.cpca_published_file("resource", self.pub.slug, f"img-{self.att.id}"))
