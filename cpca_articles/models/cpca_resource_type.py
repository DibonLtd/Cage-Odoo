from odoo import api, fields, models
from odoo.exceptions import UserError


class CpcaResourceType(models.Model):
    _name = "cpca.resource.type"
    _description = "Resource Type"
    _inherit = ["cpca.taxonomy.slug.mixin"]
    _order = "sequence, name"
    _cpca_slug_prefix = "type"

    name = fields.Char(required=True, translate=False)
    slug = fields.Char(help="Web address part. Left empty, it is built from the name.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    icon = fields.Selection(
        [
            ("file-text", "Document"),
            ("download", "Download"),
            ("newspaper", "News"),
            ("book-open", "Guide"),
            ("scale", "Scales"),
        ],
        default="file-text",
    )

    _slug_unique = models.Constraint("unique(slug)", "The slug must be unique.")

    @api.ondelete(at_uninstall=False)
    def _unlink_except_used(self):
        for record in self:
            count = self.env["cpca.article"].sudo().search_count([("type_id", "=", record.id)])
            if count:
                raise UserError(
                    self.env._(
                        "“%(name)s” is used by %(count)s article(s). Archive it or move its articles first.",
                        name=record.name,
                        count=count,
                    )
                )
