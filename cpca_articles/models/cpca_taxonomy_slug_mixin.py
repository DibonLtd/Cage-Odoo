from odoo import api, models

from .slug import slugify


class CpcaTaxonomySlugMixin(models.AbstractModel):
    """Keeps taxonomy slugs URL-safe whatever a manager types.

    Any slug written is slugified; an empty slug is rebuilt from the name, and
    a name without usable characters falls back to ``<prefix>-<id>``.
    """

    _name = "cpca.taxonomy.slug.mixin"
    _description = "CPCA Taxonomy Slug"

    _cpca_slug_prefix = "item"

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [dict(vals) for vals in vals_list]
        for vals in vals_list:
            vals["slug"] = slugify(vals.get("slug")) or slugify(vals.get("name")) or False
        records = super().create(vals_list)
        for record in records:
            if not record.slug:
                record.slug = f"{self._cpca_slug_prefix}-{record.id}"
        return records

    def write(self, vals):
        if "slug" not in vals and "name" not in vals:
            return super().write(vals)
        for record in self:
            record_vals = dict(vals)
            if "slug" in vals or not record.slug:
                record_vals["slug"] = (
                    slugify(vals.get("slug"))
                    or slugify(vals.get("name") or record.name)
                    or f"{self._cpca_slug_prefix}-{record.id}"
                )
            super(CpcaTaxonomySlugMixin, record).write(record_vals)
        return True
