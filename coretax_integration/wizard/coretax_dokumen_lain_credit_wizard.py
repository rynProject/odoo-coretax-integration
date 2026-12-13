from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..tools.client import AksaTaxError
from ..tools.kunci import ringkas
from .coretax_faktur_masukan_sync_wizard import BULAN

MIN_ALASAN = 3


class CoretaxDokumenLainCreditWizard(models.TransientModel):
    """Keputusan pengkreditan dokumen lain masukan yang sudah disetujui DJP. PajakMu menyimpan keputusannya lalu
    mengonfirmasinya ke DJP lewat antrean; hanya dokumen hasil tarikan DJP yang bisa dikreditkan."""

    _name = "coretax.dokumen.lain.credit.wizard"
    _description = "Pengkreditan dokumen lain masukan"

    dokumen_id = fields.Many2one("coretax.dokumen.lain", string="Dokumen lain", required=True, ondelete="cascade")
    status = fields.Selection([("CREDITED", "Kreditkan"), ("UNCREDITED", "Tidak dikreditkan"), ("INVALID", "Tidak valid")],
                              string="Keputusan", required=True, default="CREDITED")
    masa_kredit = fields.Selection([(str(i + 1), name) for i, name in enumerate(BULAN)], string="Masa kredit",
                                   compute="_compute_period", store=True, readonly=False)
    tahun_kredit = fields.Integer(string="Tahun kredit", compute="_compute_period", store=True, readonly=False)
    alasan = fields.Char(string="Alasan")

    @api.depends("dokumen_id")
    def _compute_period(self):
        for wiz in self:
            doc = wiz.dokumen_id
            wiz.masa_kredit = str(doc.masa_kredit or doc.masa_pajak) if (doc.masa_kredit or doc.masa_pajak) else False
            wiz.tahun_kredit = doc.tahun_kredit or doc.tahun_pajak or fields.Date.context_today(wiz).year

    def action_confirm(self):
        self.ensure_one()
        doc = self.dokumen_id
        if doc.sisi != "masukan":
            raise UserError(_("Pengkreditan hanya untuk dokumen lain masukan."))
        if doc.state != "approved" or not doc.aksatax_id:
            raise UserError(_("Dokumen lain masukan harus sudah disetujui DJP sebelum dikreditkan."))
        if doc.asal_dokumen == "rekam":
            raise UserError(doc._kredit_rekam_message())
        if not self.masa_kredit:
            raise UserError(_("Pilih masa kredit."))
        if not 2020 <= (self.tahun_kredit or 0) <= 2100:
            raise UserError(_("Tahun kredit harus antara 2020 dan 2100."))
        alasan = (self.alasan or "").strip()
        if self.status == "UNCREDITED" and len(alasan) < MIN_ALASAN:
            raise UserError(_("Alasan minimal %s karakter, agar keputusan tercatat di log audit.", MIN_ALASAN))
        payload = {"status": self.status, "masaKredit": int(self.masa_kredit), "tahunKredit": self.tahun_kredit}
        if self.status == "UNCREDITED":
            payload["alasan"] = alasan
        client = self.env["coretax.connection"]._for_company(doc.company_id)._client(doc)
        try:
            # Kunci per wizard dan keputusan: klik ulang sesudah waktu habis tidak diproses dua kali; keputusan yang sama di
            # wizard baru (mis. siklus dikreditkan -> tidak -> dikreditkan) diproses lagi, bukan jawaban lama yang diputar.
            result = client.credit_dokumen_lain(doc.aksatax_id, payload,
                                                f"{doc._idempotency_base()}-kredit-{self.id}-{ringkas(payload)}")
        except AksaTaxError as exc:
            if exc.code == "DL_KREDIT_HANYA_PREPOPULATED":
                # Asal dokumen baru diketahui dari penolakan ini (PajakMu lama tidak memberi tahu): dicatat, jadi tombol
                # Pengkreditan hilang. Bukan galat, supaya catatannya tidak ikut dibatalkan.
                message = doc._kredit_rekam_message()
                doc.asal_dokumen = "rekam"
                doc.message_post(body=message)
                return {"type": "ir.actions.client", "tag": "display_notification",
                        "params": {"title": _("Pengkreditan"), "type": "info", "sticky": True, "message": message,
                                   "next": {"type": "ir.actions.act_window_close"}}}
            message = exc.full_message()
            if exc.code == "TIMEOUT" or exc.status in (502, 503, 504):
                message += " " + _("Keputusan mungkin sudah diterima PajakMu. Ulangi dengan tombol yang sama dari "
                                   "jendela ini (bukan jendela baru), supaya tidak diproses dua kali.")
            raise UserError(message) from exc
        doc._apply_remote(result)
        doc.message_post(body=_("Keputusan pengkreditan diajukan ke DJP: %s.", dict(self._fields["status"].selection)[self.status]))
        return {"type": "ir.actions.act_window_close"}


class CoretaxDokumenLainPullWizard(models.TransientModel):
    """Baca dokumen lain masukan yang sudah ada di PajakMu (hasil tarikan DJP) untuk satu masa."""

    _name = "coretax.dokumen.lain.pull.wizard"
    _description = "Tarik dokumen lain masukan dari PajakMu"

    masa = fields.Selection([(str(i + 1), name) for i, name in enumerate(BULAN)], string="Masa pajak")
    tahun = fields.Integer(string="Tahun pajak")

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        today = fields.Date.context_today(self)
        values.setdefault("masa", str(today.month))
        values.setdefault("tahun", today.year)
        return values

    def action_pull(self):
        self.ensure_one()
        connection = self.env["coretax.connection"]._for_company(self.env.company)
        count = self.env["coretax.dokumen.lain"]._pull_masukan(
            connection, int(self.masa) if self.masa else None, self.tahun or None)
        action = self.env["ir.actions.act_window"]._for_xml_id("coretax_integration.action_coretax_dokumen_lain")
        message = _("%s dokumen lain masukan dibaca dari PajakMu.", count)
        if count.truncated:
            message += " " + _("Daftarnya lebih panjang dari batas baca, jadi baru sebagian yang tampil. "
                               "Tarik per masa (isi masanya) untuk melihat sisanya.")
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"title": _("Dokumen Lain"), "type": "warning" if count.truncated else "success",
                           "sticky": bool(count.truncated), "next": action, "message": message}}
