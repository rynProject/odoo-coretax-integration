from odoo import models

from .coretax_faktur import RECREATE_STATES


class UomUom(models.Model):
    _inherit = "uom.uom"

    def write(self, vals):
        """Kode E-Faktur satuan diisi atau diganti: baris faktur pelanggan yang belum punya e-Faktur aktif ikut kode
        barunya (sebelum ada Satuan (Coretax) per baris, kode ini dibaca saat kirim). Satuan (Coretax) yang dipilih
        sendiri (beda dengan bawaan lamanya) tetap."""
        if "l10n_id_uom_code" not in vals:
            return super().write(vals)
        # Satuan (Coretax) yang masih menunggu dihitung dihitung dengan kode lama dulu: faktur yang e-Fakturnya sudah ada
        # tidak boleh berubah diam-diam
        self.env["account.move.line"].flush_model(["coretax_uom_code_id"])
        lines = self.env["account.move.line"].sudo().search([
            ("product_uom_id", "in", self.ids), ("display_type", "=", "product"),
            ("move_id.move_type", "=", "out_invoice"), ("move_id.state", "!=", "cancel"),
            "|", ("move_id.coretax_faktur_id", "=", False), ("move_id.coretax_state", "in", list(RECREATE_STATES)),
        ])
        before = {line.id: line._coretax_default_uom_code() for line in lines}
        result = super().write(vals)
        updates = {}
        for line in lines.filtered(lambda l: l.coretax_uom_code_id == before[l.id]):
            default = line._coretax_default_uom_code()
            if default != line.coretax_uom_code_id:
                updates.setdefault(default, line.browse())
                updates[default] |= line
        for unit, unit_lines in updates.items():
            unit_lines.write({"coretax_uom_code_id": unit.id})
        return result
