from odoo import api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    ai_custom_instructions = fields.Text(
        string="Custom AI Instructions",
        help="Add custom instructions for the AI assistant. These will be included in every prompt.",
    )

    @api.model
    def get_values(self):
        res = super().get_values()
        custom_instructions = self.env["ir.config_parameter"].sudo().get_str("odoo_nexus.ai_custom_instructions", "")
        res.update({"ai_custom_instructions": custom_instructions})
        return res

    def set_values(self):
        super().set_values()
        self.env["ir.config_parameter"].sudo().set_str("odoo_nexus.ai_custom_instructions", self.ai_custom_instructions or "")
