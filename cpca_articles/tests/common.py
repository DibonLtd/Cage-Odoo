from odoo.tests import TransactionCase, new_test_user


class CpcaCommon(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.writer = new_test_user(
            cls.env, login="cpca_writer", groups="base.group_user,cpca_articles.group_cpca_articles_user"
        )
        cls.manager = new_test_user(
            cls.env, login="cpca_manager", groups="base.group_user,cpca_articles.group_cpca_articles_manager"
        )
        cls.website_user = new_test_user(
            cls.env, login="cpca_website", groups="base.group_user,cpca_articles.group_cpca_articles_website"
        )
        cls.cat_business = cls.env.ref("cpca_articles.category_business_law")
        cls.type_brief = cls.env.ref("cpca_articles.type_legal_brief")
