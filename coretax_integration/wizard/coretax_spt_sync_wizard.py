from odoo import _, api, fields, models

from ..models.coretax_spt import BULAN


class CoretaxSptSyncWizard(models.TransientModel):
    """Baca ringkasan SPT Masa (PPN, PPh 21/26, PPh Unifikasi) satu masa dari PajakMu. Bawaan: masa sebelumnya, yang
    biasanya sedang dilaporkan."""

    _name = "coretax.spt.sync.wizard"
    _description = "Baca SPT Masa dari PajakMu"

    masa = fields.Selection([(str(i + 1), name) for i, name in enumerate(BULAN)], string="Masa pajak", required=True)
    tahun = fields.Integer(string="Tahun pajak", required=True)

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        today = fields.Date.context_today(self)
        month, year = (today.month - 1, today.year) if today.month > 1 else (12, today.year - 1)
        values.setdefault("masa", str(month))
        values.setdefault("tahun", year)
        return values

    def action_sync(self):
        self.ensure_one()
        masa, tahun = int(self.masa), self.tahun
        connection = self.env["coretax.connection"]._for_company(self.env.company)
        count = self.env["coretax.spt"]._sync_period(connection, masa, tahun)
        action = self.env["ir.actions.act_window"]._for_xml_id("coretax_integration.action_coretax_spt")
        action["domain"] = [("masa", "=", masa), ("tahun", "=", tahun)]
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"title": _("SPT Masa"), "type": "success", "next": action,
                           "message": _("%s SPT dibaca dari PajakMu.", count)}}
