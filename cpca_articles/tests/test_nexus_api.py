import base64
from datetime import datetime, timedelta

from odoo.tests import HttpCase, new_test_user, tagged

API = "/api/v1.0/cpca"


@tagged("post_install", "-at_install", "cpca_articles")
class TestNexusApi(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        manager = new_test_user(
            cls.env, login="cpca_nx_manager", groups="base.group_user,cpca_articles.group_cpca_articles_manager"
        )
        cls.website_user = new_test_user(
            cls.env, login="cpca_nx_website", groups="base.group_user,cpca_articles.group_cpca_articles_website"
        )
        cat = cls.env.ref("cpca_articles.category_business_law")
        rtype = cls.env.ref("cpca_articles.type_legal_brief")
        Article = cls.env["cpca.article"].with_user(manager)
        values = {"summary": "S", "category_id": cat.id, "type_id": rtype.id}
        cls.pub = Article.create({**values, "kind": "resource", "name": "Nexus Published Resource"})
        cls.att = cls.env["ir.attachment"].create(
            {"name": "x.png", "raw": b"PNGDATA", "mimetype": "image/png", "res_model": "cpca.article", "res_id": cls.pub.id}
        )
        cls.pub.body = f'<p>Hi</p><img src="/web/image/{cls.att.id}-abc123/x.png">'
        cls.pub.action_publish()
        cls.draft = Article.create({**values, "kind": "resource", "name": "Nexus Draft Resource"})
        cls.insight = Article.create(
            {"summary": "S", "category_id": cat.id, "kind": "insight", "name": "Nexus Published Insight"}
        )
        cls.insight.action_publish()

        ApiUser = cls.env["api.user"]
        cls.key_all = ApiUser.create({"name": "Website (all endpoints)", "access_all_endpoints": True}).api_key
        cls.key_none = ApiUser.create({"name": "No endpoints", "access_all_endpoints": False}).api_key
        cls.categories_endpoint = cls.env.ref("cpca_articles.nexus_endpoint_categories")
        cls.key_categories = ApiUser.create(
            {
                "name": "Categories only",
                "access_all_endpoints": False,
                "permissions": [(6, 0, cls.categories_endpoint.ids)],
            }
        ).api_key

    def _get(self, path, key=None):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self.env.flush_all()  # the request reads through the same cursor
        response = self.url_open(API + path, headers=headers)
        self.env.invalidate_all()  # and may have written (request log, key counter)
        return response

    # --- authentication and permissions -------------------------------------------------

    def test_missing_or_bad_key_is_401(self):
        response = self._get("/categories")
        self.assertEqual(response.status_code, 401)
        # Our route answered, not the Nexus catch-all (whose message differs).
        self.assertIn("Authorization: Bearer", response.json()["error"])
        self.assertEqual(self._get("/categories", key="not-a-key").status_code, 401)

    def test_expired_key_is_401(self):
        api_user = self.env["api.user"].create({"name": "Expired", "access_all_endpoints": True})
        api_user.expire_date = datetime.now() - timedelta(days=1)
        self.assertEqual(self._get("/categories", key=api_user.api_key).status_code, 401)

    def test_key_needs_endpoint_permission(self):
        self.assertEqual(self._get("/categories", key=self.key_none).status_code, 403)
        self.assertEqual(self._get("/categories", key=self.key_categories).status_code, 200)
        self.assertEqual(self._get("/articles", key=self.key_categories).status_code, 403)

    def test_archived_endpoint_is_off(self):
        self.categories_endpoint.active = False
        self.assertEqual(self._get("/categories", key=self.key_all).status_code, 404)

    def test_requests_are_logged(self):
        self._get("/categories", key=self.key_all)
        log = self.env["api.endpoint.log"].search([("endpoint_id", "=", self.categories_endpoint.id)], limit=1)
        self.assertEqual(log.response_status, 200)
        self.assertEqual(log.user_id.name, "Website (all endpoints)")

    # --- same data as the JSON-2 methods --------------------------------------------------

    def test_taxonomies_match_json2(self):
        Category = self.env["cpca.article.category"].with_user(self.website_user)
        ResourceType = self.env["cpca.resource.type"].with_user(self.website_user)
        self.assertEqual(self._get("/categories", key=self.key_all).json(), Category.cpca_active_list())
        self.assertEqual(self._get("/resource-types", key=self.key_all).json(), ResourceType.cpca_active_list())

    def test_list_only_published_and_filters(self):
        Article = self.env["cpca.article"].with_user(self.website_user)
        response = self._get("/articles", key=self.key_all)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), Article.cpca_published_list())
        slugs = {item["slug"] for item in response.json()}
        self.assertIn(self.pub.slug, slugs)
        self.assertNotIn(self.draft.slug, slugs)

        insights = self._get("/articles?kind=insight", key=self.key_all).json()
        self.assertEqual({item["kind"] for item in insights}, {"insight"})

        self.pub.featured = True
        featured = self._get("/articles?featured=true", key=self.key_all).json()
        self.assertEqual([item["slug"] for item in featured], [self.pub.slug])
        self.assertEqual(self._get("/articles?featured=1", key=self.key_all).json(), featured)
        not_featured = {item["slug"] for item in self._get("/articles?featured=0", key=self.key_all).json()}
        self.assertNotIn(self.pub.slug, not_featured)
        self.assertEqual(self._get("/articles?kind=&featured=", key=self.key_all).json(), Article.cpca_published_list())

    def test_bad_featured_is_400(self):
        self.assertEqual(self._get("/articles?featured=maybe", key=self.key_all).status_code, 400)

    def test_get_matches_json2(self):
        Article = self.env["cpca.article"].with_user(self.website_user)
        item = self._get(f"/articles/resource/{self.pub.slug}", key=self.key_all).json()
        self.assertEqual(item, Article.cpca_published_get("resource", self.pub.slug))
        self.assertIn(f"/files/img-{self.att.id}", item["body_html"])

    def test_unpublished_is_false(self):
        for path in (
            f"/articles/resource/{self.draft.slug}",
            f"/articles/insight/{self.pub.slug}",  # wrong kind
            f"/articles/resource/{self.draft.slug}/files/cover",
        ):
            response = self._get(path, key=self.key_all)
            self.assertEqual(response.status_code, 200, path)
            self.assertIs(response.json(), False, path)

    def test_file(self):
        Article = self.env["cpca.article"].with_user(self.website_user)
        path = f"/articles/resource/{self.pub.slug}/files/img-{self.att.id}"
        item = self._get(path, key=self.key_all).json()
        self.assertEqual(item, Article.cpca_published_file("resource", self.pub.slug, f"img-{self.att.id}"))
        self.assertEqual(base64.b64decode(item["data_b64"]), b"PNGDATA")
        self.assertIs(self._get(f"/articles/resource/{self.pub.slug}/files/bogus", key=self.key_all).json(), False)

        foreign = self.env["ir.attachment"].create(
            {"name": "f.png", "raw": b"x", "mimetype": "image/png", "res_model": "cpca.article", "res_id": self.draft.id}
        )
        self.assertIs(
            self._get(f"/articles/resource/{self.pub.slug}/files/img-{foreign.id}", key=self.key_all).json(), False
        )
