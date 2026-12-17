import math

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import html2plaintext

from .slug import slugify


class CpcaArticle(models.Model):
    _name = "cpca.article"
    _description = "CPCA Article"
    _inherit = ["mail.thread"]
    _order = "publish_date desc, id desc"

    kind = fields.Selection(
        [("resource", "Resource"), ("insight", "Insight")], required=True, default="resource", tracking=True
    )
    name = fields.Char(string="Title", required=True, tracking=True)
    slug = fields.Char(tracking=True)
    summary = fields.Text(required=True)
    body = fields.Html(sanitize=True)
    category_id = fields.Many2one("cpca.article.category", required=True, ondelete="restrict")
    type_id = fields.Many2one("cpca.resource.type", ondelete="restrict")
    author_id = fields.Many2one("res.users", default=lambda self: self.env.user)
    byline = fields.Char()
    publish_date = fields.Date()
    read_minutes = fields.Integer(compute="_compute_read_minutes", store=True, readonly=False)
    featured = fields.Boolean()
    cover_image = fields.Image(max_width=1920)
    download_file = fields.Binary(attachment=True)
    download_filename = fields.Char()
    state = fields.Selection(
        [("draft", "Draft"), ("published", "Published")], default="draft", required=True, tracking=True
    )
    ever_published = fields.Boolean(readonly=True)
    is_manager = fields.Boolean(compute="_compute_is_manager")

    _kind_slug_unique = models.Constraint(
        "unique(kind, slug)", "Another article of this kind already uses this web address."
    )

    @api.depends_context("uid")
    def _compute_is_manager(self):
        is_manager = self.env.user.has_group("cpca_articles.group_cpca_articles_manager")
        for article in self:
            article.is_manager = is_manager

    @api.depends("body")
    def _compute_read_minutes(self):
        for article in self:
            words = len((html2plaintext(article.body or "") or "").split())
            article.read_minutes = max(1, math.ceil(words / 200))

    @api.constrains("kind", "type_id")
    def _check_resource_type(self):
        for article in self:
            if article.kind == "resource" and not article.type_id:
                raise ValidationError(self.env._("Choose a resource type."))

    def _unique_slug(self, base, kind, exclude_ids=()):
        slug = base
        n = 1
        while self.sudo().search_count(
            [("kind", "=", kind), ("slug", "=", slug), ("id", "not in", list(exclude_ids))]
        ):
            n += 1
            slug = f"{base}-{n}"
        return slug

    @api.model_create_multi
    def create(self, vals_list):
        records = self.browse()
        for vals in vals_list:
            vals = dict(vals)
            kind = vals.get("kind") or "resource"
            base = slugify(vals.get("slug") or vals.get("name"))
            if base:
                vals["slug"] = self._unique_slug(base, kind)
            else:
                vals["slug"] = False
            record = super().create([vals])
            if not base:
                record.slug = self._unique_slug(f"article-{record.id}", record.kind, record.ids)
            records += record
        return records

    def write(self, vals):
        is_manager = self.env.user.has_group("cpca_articles.group_cpca_articles_manager")
        if "kind" in vals and not is_manager:
            for record in self:
                if record.ever_published and vals["kind"] != record.kind:
                    raise UserError(
                        self.env._(
                            "The kind (Resource or Insight) is part of the web address and is locked "
                            "once an article has been published. Ask an Articles manager to change it."
                        )
                    )
        if "slug" not in vals:
            return super().write(vals)
        for record in self:
            record_vals = dict(vals)
            if not record_vals["slug"]:
                base = slugify(record_vals.get("name") or record.name) or f"article-{record.id}"
            else:
                base = slugify(record_vals["slug"]) or f"article-{record.id}"
            kind = record_vals.get("kind") or record.kind
            record_vals["slug"] = self._unique_slug(base, kind, record.ids)
            if record.ever_published and record_vals["slug"] != record.slug and not is_manager:
                raise UserError(
                    self.env._(
                        "The web address is locked once an article has been published. "
                        "Ask an Articles manager to change it."
                    )
                )
            super(CpcaArticle, record).write(record_vals)
        return True

    def action_publish(self):
        for article in self:
            vals = {"state": "published", "ever_published": True}
            if not article.publish_date:
                vals["publish_date"] = fields.Date.context_today(article)
            article.write(vals)
        return True

    def action_unpublish(self):
        self.write({"state": "draft"})
        return True
