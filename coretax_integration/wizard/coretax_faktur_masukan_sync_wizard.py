from odoo import _, api, fields, models

BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober",
         "November", "Desember"]


class CoretaxFakturMasukanSyncWizard(models.TransientModel):
    """Baca ulang daftar faktur masukan dari PajakMu untuk satu masa (atau semua masa bila masa dikosongkan).

    PajakMu menarik faktur masukan dari DJP sendiri (terjadwal pukul 06.00 WIB atau dari aplikasinya); wizard ini hanya
    membaca hasilnya yang sudah tersimpan di PajakMu."""

    _name = "coretax.faktur.masukan.sync.wizard"
    _description = "Segarkan faktur masukan dari PajakMu"

    masa = fields.Selection([(str(i + 1), name) for i, name in enumerate(BULAN)], string="Masa pajak")
    tahun = fields.Integer(string="Tahun pajak")

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        today = fields.Date.context_today(self)
        values.setdefault("masa", str(today.month))
        values.setdefault("tahun", today.year)
        return values

    def action_sync(self):
        self.ensure_one()
        connection = self.env["coretax.connection"]._for_company(self.env.company)
        count = self.env["coretax.faktur.masukan"]._sync_period(
            connection, int(self.masa) if self.masa else None, self.tahun or None)
        action = self.env["ir.actions.act_window"]._for_xml_id("coretax_integration.action_coretax_faktur_masukan")
        message = _("%s faktur masukan dibaca dari PajakMu.", count)
        if count.truncated:
            message += " " + _("Daftarnya lebih panjang dari batas baca, jadi baru sebagian yang tampil. "
                               "Segarkan per masa (isi masanya) untuk melihat sisanya.")
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"title": _("Faktur Masukan"), "type": "warning" if count.truncated else "success",
                           "sticky": bool(count.truncated), "next": action, "message": message}}
