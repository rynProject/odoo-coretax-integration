import uuid

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.coretax_spt import BULAN
from ..models.coretax_spt_tahunan import JNS_SPT
from ..tools.client import AksaTaxError

MAX_BYTES = 10 * 1024 * 1024  # sama dengan batas unggah di PajakMu


class CoretaxSptTahunanCreateWizard(models.TransientModel):
    """Buat SPT Tahunan PPh Badan di PajakMu untuk satu tahun buku yang sudah berakhir."""

    _name = "coretax.spt.tahunan.create.wizard"
    _description = "Buat SPT Tahunan Badan"

    jns_spt = fields.Selection(JNS_SPT, string="Jenis SPT", required=True, default="ICT_RCITR",
                               help="Pembukuan Rupiah (kebanyakan perusahaan), Dolar, dan masing-masing untuk migas.")
    bulan_awal = fields.Selection([(str(i + 1), name) for i, name in enumerate(BULAN)], string="Tahun buku mulai bulan",
                                  required=True, default="1")
    tahun_mulai = fields.Integer(string="Tahun mulai", required=True)
    fg_but = fields.Boolean(string="Bentuk Usaha Tetap (BUT)")

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        values.setdefault("tahun_mulai", fields.Date.context_today(self).year - 1)
        return values

    def action_create(self):
        self.ensure_one()
        connection = self.env["coretax.connection"]._for_company(self.env.company)
        payload = {"jnsSpt": self.jns_spt, "bulanAwal": int(self.bulan_awal), "tahunMulai": self.tahun_mulai,
                   "fgBut": bool(self.fg_but)}
        Spt = self.env["coretax.spt.tahunan"]
        try:
            result = connection._client().create_spt_tahunan(payload, f"odoo-spt-tahunan-buat-{uuid.uuid4().hex}")
        except AksaTaxError as exc:
            raise UserError(Spt._friendly(exc)) from exc
        spt = Spt._upsert(connection.company_id, result.get("spt") or {})
        message = _("%s dibuat di PajakMu. DJP menyiapkan konsepnya; segarkan sampai tahapnya siap dimuat.", spt.name)
        if result.get("ditautkan"):
            message = _("%s sudah ada di PajakMu dan ditautkan, bukan dibuat ulang.", spt.name)
        if result.get("butBeda"):
            message += " " + _("Status BUT SPT yang ada berbeda dari pilihanmu; periksa di PajakMu.")
        form = {"type": "ir.actions.act_window", "res_model": "coretax.spt.tahunan", "res_id": spt.id,
                "view_mode": "form", "views": [(False, "form")]}
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"title": _("SPT Tahunan Badan"), "message": message, "type": "success", "next": form}}


class CoretaxSptTahunanImportWizard(models.TransientModel):
    """Impor isian SPT Tahunan dari templat Excel PajakMu. Tiap lembar berisi data dikirim berurutan ke PajakMu."""

    _name = "coretax.spt.tahunan.import.wizard"
    _description = "Impor isian SPT Tahunan dari Excel"

    spt_id = fields.Many2one("coretax.spt.tahunan", string="SPT", required=True, ondelete="cascade")
    file = fields.Binary(string="Berkas Excel (xlsx)")
    filename = fields.Char(string="Nama berkas")

    def _read_file(self):
        self.ensure_one()
        if not self.file:
            raise UserError(_("Pilih berkas Excel isian (xlsx) dulu."))
        raw = bytes(self.file)  # Odoo 20: nilai Binary berupa BinaryValue, bukan base64
        if not raw.strip():
            raise UserError(_("Berkas kosong. Unduh templat, isi, lalu unggah lagi."))
        if not (self.filename or "").lower().endswith(".xlsx"):
            raise UserError(_("Berkas harus berformat xlsx. Unduh templat dari SPT ini, isi, lalu unggah lagi."))
        if len(raw) > MAX_BYTES:
            raise UserError(_("Berkas lebih dari 10 MB. Kurangi isinya atau pecah menjadi beberapa berkas."))
        if raw[:2] != b"PK":
            raise UserError(_("Isi berkas bukan berkas Excel (xlsx). Simpan dari Excel sebagai xlsx lalu unggah lagi."))
        return raw

    def action_import(self):
        self.ensure_one()
        spt = self.spt_id
        reason = spt._read_only_reason()
        if reason:
            raise UserError(_("Isian SPT ini belum bisa diubah: %s.", reason))
        raw = self._read_file()
        result = spt._call(
            "import_spt_tahunan", spt.aksatax_id, self.filename, raw, spt.versi_spt or 0,
            f"odoo-spt-tahunan-impor-{uuid.uuid4().hex}",
            timeout_message=_("PajakMu belum menjawab. Impor mungkin masih berjalan di PajakMu. Periksa isian SPT di "
                              "PajakMu dulu: mengimpor ulang berkas yang sama menambah baris tabelnya dua kali."))
        # Versi isian berganti oleh impor: baca ulang supaya impor berikutnya tidak memakai versi usang.
        try:
            spt._apply_spt((spt._call("get_spt_tahunan", spt.aksatax_id) or {}).get("spt") or {})
        except UserError:
            pass
        failed = result.get("gagal")
        sent_count = result.get("kiriman", 0)
        unreadable = sum(item.get("sel", 0) for item in result.get("tidakTerbaca") or [])
        lines = result.get("ringkasan") or []
        # Catatan "sel tidak terbaca" dihitung dari `tidakTerbaca`; sisanya yang berisi "dilewati" adalah lembar yang tidak dikirim.
        skipped = [line for line in lines if "dilewati" in line and "sel tidak terbaca" not in line]
        sent = [line for line in lines if "dilewati" not in line]
        message = _("%s lembar dikirim ke PajakMu", sent_count) + (f" ({'; '.join(sent)})" if sent else "") + "."
        if not sent_count and not failed:
            message += " " + _("Tidak ada lembar yang berisi data. Pakai templat dari SPT ini dan jangan ubah nama lembarnya.")
        if skipped:
            message += " " + _("Tidak dikirim: %s.", "; ".join(skipped))
        if failed:
            message += " " + _("Berhenti di lembar %s: %s. Lembar sebelumnya sudah tersimpan di PajakMu. Mengimpor ulang "
                               "berkas yang sama menambah baris tabelnya dua kali: kosongkan lembar yang sudah tersimpan "
                               "di berkas, lalu impor lagi.", failed.get("lembar"), failed.get("pesan"))
        if unreadable:
            message += " " + _("%s sel dilewati karena tidak terbaca sesuai jenis kolomnya.", unreadable)
        warn = bool(failed or unreadable or skipped or not sent_count)
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"title": _("Impor isian SPT Tahunan"), "message": message,
                           "type": "warning" if warn else "success", "sticky": warn,
                           "next": {"type": "ir.actions.client", "tag": "soft_reload"}}}


class CoretaxSptTahunanSyncWizard(models.TransientModel):
    """Baca daftar SPT Tahunan PPh Badan dari PajakMu. Bawaan: tahun pajak yang baru berakhir."""

    _name = "coretax.spt.tahunan.sync.wizard"
    _description = "Baca SPT Tahunan dari PajakMu"

    tahun = fields.Integer(string="Tahun pajak", required=True, help="Isi 0 untuk membaca semua tahun pajak.")

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        values.setdefault("tahun", fields.Date.context_today(self).year - 1)
        return values

    def action_sync(self):
        self.ensure_one()
        connection = self.env["coretax.connection"]._for_company(self.env.company)
        count = self.env["coretax.spt.tahunan"]._sync_year(connection, self.tahun or None)
        action = self.env["ir.actions.act_window"]._for_xml_id("coretax_integration.action_coretax_spt_tahunan")
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"title": _("SPT Tahunan Badan"), "type": "success", "next": action,
                           "message": _("%s SPT dibaca dari PajakMu.", count)}}
