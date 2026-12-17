from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import CpcaCommon


@tagged("post_install", "-at_install", "cpca_articles")
class TestArticle(CpcaCommon):
    def _article(self, **vals):
        values = {
            "name": "Title",
            "summary": "S",
            "kind": "resource",
            "category_id": self.cat_business.id,
            "type_id": self.type_brief.id,
        }
        values.update(vals)
        return self.env["cpca.article"].create(values)

    def test_slug_from_title_and_unique_suffix(self):
        a = self._article(name="Shareholder agreements")
        b = self._article(name="Shareholder agreements")
        self.assertEqual(a.slug, "shareholder-agreements")
        self.assertEqual(b.slug, "shareholder-agreements-2")

    def test_slug_fallback_for_symbol_only_title(self):
        a = self._article(name="???")
        self.assertEqual(a.slug, f"article-{a.id}")

    def test_same_slug_allowed_across_kinds(self):
        self._article(name="Tax update")
        i = self._article(name="Tax update", kind="insight", type_id=False)
        self.assertEqual(i.slug, "tax-update")

    def test_resource_requires_type(self):
        with self.assertRaises(ValidationError):
            self._article(name="No type", type_id=False)

    def test_publish_sets_date_and_flag(self):
        a = self._article(name="A")
        a.with_user(self.writer).action_publish()
        self.assertEqual(a.state, "published")
        self.assertEqual(a.publish_date, fields.Date.context_today(a))
        self.assertTrue(a.ever_published)
        a.action_unpublish()
        self.assertEqual(a.state, "draft")

    def test_publish_keeps_existing_date(self):
        a = self._article(name="A", publish_date="2026-01-05")
        a.action_publish()
        self.assertEqual(str(a.publish_date), "2026-01-05")

    def test_slug_locked_after_publish_for_writer(self):
        a = self._article(name="A")
        a.action_publish()
        with self.assertRaises(UserError):
            a.with_user(self.writer).write({"slug": "new"})
        a.with_user(self.writer).write({"name": "Renamed"})
        self.assertEqual(a.slug, "a")
        a.with_user(self.manager).write({"slug": "new"})
        self.assertEqual(a.slug, "new")

    def test_reading_time(self):
        a = self._article(name="A", body="<p>" + "word " * 401 + "</p>")
        self.assertEqual(a.read_minutes, 3)
        a.read_minutes = 10
        self.assertEqual(a.read_minutes, 10)

    def test_cannot_delete_used_category_or_type(self):
        self._article(name="A")
        with self.assertRaisesRegex(UserError, "Archive it or move its articles first"):
            self.cat_business.with_user(self.manager).unlink()
        with self.assertRaisesRegex(UserError, "Archive it or move its articles first"):
            self.type_brief.with_user(self.manager).unlink()

    def test_unused_category_can_be_deleted(self):
        cat = self.env["cpca.article.category"].create({"name": "Spare"})
        cat.with_user(self.manager).unlink()
        self.assertFalse(cat.exists())

    def test_author_defaults_to_current_user(self):
        a = self.env["cpca.article"].with_user(self.writer).create({
            "name": "Mine", "summary": "S", "category_id": self.cat_business.id, "type_id": self.type_brief.id})
        self.assertEqual(a.author_id, self.writer)

    def test_kind_locked_after_publish_for_writer(self):
        a = self._article(name="Locked kind")
        a.with_user(self.writer).write({"kind": "insight", "type_id": False})  # still a draft: allowed
        a.with_user(self.writer).write({"kind": "resource", "type_id": self.type_brief.id})
        a.action_publish()
        with self.assertRaisesRegex(UserError, "locked once an article has been published"):
            a.with_user(self.writer).write({"kind": "insight"})
        a.with_user(self.writer).write({"kind": "resource", "name": "Same kind"})  # unchanged kind is fine
        a.action_unpublish()
        with self.assertRaises(UserError):
            a.with_user(self.writer).write({"kind": "insight"})  # ever published, even when unpublished
        a.with_user(self.manager).write({"kind": "insight"})
        self.assertEqual(a.kind, "insight")
