from odoo import models

from .account_move_line import UNIT_DEFAULT_XMLID, UNIT_FOR_BOTH_XMLID, _unit_fits
from .coretax_faktur import RECREATE_STATES


class UomUom(models.Model):
    _inherit = "uom.uom"

    def write(self, vals):
        """Kode E-Faktur satuan diisi atau diganti: baris faktur pelanggan yang belum punya e-Faktur aktif ikut kode
        barunya (sebelum ada Satuan (Coretax) per baris, kode ini dibaca saat kirim). Satuan (Coretax) yang dipilih
        sendiri (beda dengan bawaan lamanya) tetap. Hanya baris yang nilainya masih bawaan lama yang dibaca."""
        if "l10n_id_uom_code" not in vals:
            return super().write(vals)
        Line = self.env["account.move.line"].sudo()
        # Satuan (Coretax) yang masih menunggu dihitung dihitung dengan kode lama dulu: faktur yang e-Fakturnya sudah ada
        # tidak boleh berubah diam-diam
        Line.flush_model(["coretax_uom_code_id"])
        unit = self.env.ref(UNIT_DEFAULT_XMLID, raise_if_not_found=False)
        both = self.env.ref(UNIT_FOR_BOTH_XMLID, raise_if_not_found=False)

        def bawaan(code, service):
            """Satuan (Coretax) bawaan untuk kode E-Faktur `code` (kosong: Unit) dan jenis baris (sama dengan
            account.move.line._coretax_default_uom_code)."""
            code = code or unit
            return (both or code) if code and not _unit_fits(code.code, service) else code

        before = {uom.id: uom.l10n_id_uom_code for uom in self}
        result = super().write(vals)
        for uom in self:
            old = {service: bawaan(before[uom.id], service) for service in (False, True)}
            if all(old[service] == bawaan(uom.l10n_id_uom_code, service) for service in (False, True)):
                continue
            lines = Line.search([
                ("product_uom_id", "=", uom.id), ("display_type", "=", "product"),
                ("coretax_uom_code_id", "in", [code.id for code in old.values() if code]),
                ("move_id.move_type", "=", "out_invoice"), ("move_id.state", "!=", "cancel"),
                "|", ("move_id.coretax_faktur_id", "=", False), ("move_id.coretax_state", "in", list(RECREATE_STATES)),
            ])
            updates = {}
            for line in lines.filtered(lambda l: l.coretax_uom_code_id == old[l._coretax_is_service()]):
                default = line._coretax_default_uom_code()
                if default != line.coretax_uom_code_id:
                    updates[default] = updates.get(default, Line.browse()) | line
            for code, code_lines in updates.items():
                code_lines.write({"coretax_uom_code_id": code.id})
        return result
