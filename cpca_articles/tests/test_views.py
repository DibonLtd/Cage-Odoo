from odoo.tests import Form, tagged

from .common import CpcaCommon


@tagged("post_install", "-at_install", "cpca_articles")
class TestViews(CpcaCommon):
    def test_form_view_opens_for_writer(self):
        Form(self.env["cpca.article"].with_user(self.writer))  # loads default form without error

    def test_form_hides_type_for_insights(self):
        with Form(self.env["cpca.article"].with_context(default_kind="insight")) as f:
            f.name = "I"
            f.summary = "S"
            f.category_id = self.cat_business
        self.assertFalse(f.record.type_id)

    def test_menus_exist(self):
        self.assertTrue(self.env.ref("cpca_articles.menu_cpca_root"))
        self.assertTrue(self.env.ref("cpca_articles.menu_cpca_configuration"))
