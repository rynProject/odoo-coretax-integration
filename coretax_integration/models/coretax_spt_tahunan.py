import logging
import uuid

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..tools.client import XLSX_MIME, AksaTaxError
from .coretax_spt import _timestamp

_logger = logging.getLogger(__name__)

JNS_SPT = [("ICT_RCITR", "Rupiah"), ("ICT_ROGCITR", "Rupiah, migas"), ("ICT_DCITR", "Dolar"), ("ICT_DOGCITR", "Dolar, migas")]
# Sama dengan STAGE_SPT_TAHUNAN_LABEL di paket shared PajakMu.
TAHUNAN_STAGES = [
    ("KONSEP_PROSES", "Menyiapkan konsep"), ("KONSEP_GAGAL", "Konsep gagal"), ("KONSEP_SIAP", "Konsep siap dimuat"),
    ("DRAF", "Draf"), ("TERKIRIM", "Terkirim"), ("BAYAR", "Menunggu pembayaran"), ("LAPOR", "Dilaporkan"),
    ("TOLAK", "Ditolak DJP"),
]
KONSEP_STAGES = ("KONSEP_PROSES", "KONSEP_GAGAL", "KONSEP_SIAP")
LOCKED_STAGES = ("TERKIRIM", "BAYAR", "LAPOR")
OLD_PAJAKMU_MESSAGE = "SPT Tahunan butuh PajakMu versi terbaru. Hubungi pengelola PajakMu atau perbarui PajakMu lebih dulu."
READ_ONLY_REASONS = {
    "BERKAS_BELUM_SIAP": "berkas DJP belum siap",
    "KEPUTUSAN_DASAR": "data DJP berubah dan sumber datanya belum dipilih di PajakMu",
}


class CoretaxSptTahunan(models.Model):
    """SPT Tahunan PPh Badan satu tahun pajak di PajakMu: status, isian lewat Excel, dan dokumennya.

    Cermin yang diisi dari PajakMu. Odoo bisa membuat SPT, memuat data awal, mengisi lewat templat Excel, mengecek
    konsep, dan mengunduh SPT/BPE. Mengirim ke DJP (penandatangan dan pembayaran), keputusan data dasar DJP, dan
    menghapus tidak ada di Odoo: lakukan di PajakMu."""

    _name = "coretax.spt.tahunan"
    _description = "SPT Tahunan PPh Badan Coretax"
    _order = "tahun_pajak desc, pembetulan desc, id desc"
    _check_company_auto = True

    name = fields.Char(string="SPT", compute="_compute_name")
    company_id = fields.Many2one("res.company", string="Perusahaan", required=True, index=True,
                                 default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id", string="Mata uang")
    aksatax_id = fields.Char(string="ID PajakMu", required=True, copy=False, index=True)
    jns_spt = fields.Selection(JNS_SPT, string="Jenis", required=True)
    masa_pajak = fields.Char(string="Masa pajak")
    tahun_pajak = fields.Integer(string="Tahun pajak", group_operator=None)
    bulan_awal = fields.Integer(string="Bulan awal", group_operator=None)
    tahun_mulai = fields.Integer(string="Tahun mulai", group_operator=None)
    fg_but = fields.Boolean(string="BUT")
    batas_lapor = fields.Date(string="Batas lapor")
    pembetulan = fields.Integer(string="Pembetulan ke", group_operator=None)
    stage = fields.Selection(TAHUNAN_STAGES, string="Tahap", default="KONSEP_PROSES", required=True, index=True)
    status_spt = fields.Char(string="Status DJP")
    versi_spt = fields.Integer(string="Versi isian", group_operator=None)
    boleh_edit = fields.Boolean(string="Isian bisa diubah")
    alasan_baca_saja = fields.Char(string="Alasan baca saja")
    perlu_keputusan_dasar = fields.Boolean(string="Perlu keputusan data DJP")
    isian_tersedia = fields.Boolean(string="Form isian tersedia", default=True)
    dasar_status = fields.Char(string="Data dasar DJP")
    kurang_bayar = fields.Monetary(string="Kurang bayar", currency_field="currency_id")
    ntte = fields.Char(string="NTTE (BPE)")
    tanggal_bpe = fields.Char(string="Tanggal BPE")
    ada_bpe = fields.Boolean(string="BPE tersedia")
    ada_spt = fields.Boolean(string="SPT tersedia")
    pesan = fields.Text(string="Keterangan")
    submitted_at = fields.Datetime(string="Dikirim")
    reported_at = fields.Datetime(string="Dilaporkan")
    remote_updated_at = fields.Datetime(string="Diperbarui di PajakMu")
    last_sync = fields.Datetime(string="Terakhir dibaca")

    _sql_constraints = [("remote_uniq", "unique(company_id, aksatax_id)", "SPT ini sudah ada di Odoo.")]

    @api.depends("tahun_pajak", "pembetulan", "masa_pajak")
    def _compute_name(self):
        for rec in self:
            label = f"SPT Tahunan Badan {rec.tahun_pajak}"
            if rec.masa_pajak and rec.masa_pajak != "0112":
                label += f" ({rec.masa_pajak[:2]}–{rec.masa_pajak[2:]})"
            rec.name = label + (f" pembetulan {rec.pembetulan}" if rec.pembetulan else "")

    # ── baca dari PajakMu ─────────────────────────────────────────────
    def _apply_spt(self, row):
        """Isi dari objek `spt` (daftar atau detail) PajakMu; bidang yang tidak ada dibiarkan."""
        self.ensure_one()
        vals = {"last_sync": fields.Datetime.now()}
        plain = {"jnsSpt": "jns_spt", "masaPajak": "masa_pajak", "tahunPajak": "tahun_pajak", "bulanAwal": "bulan_awal",
                 "tahunMulai": "tahun_mulai", "fgBut": "fg_but", "pembetulan": "pembetulan", "statusSpt": "status_spt",
                 "versiSpt": "versi_spt", "bolehEdit": "boleh_edit", "alasanBacaSaja": "alasan_baca_saja",
                 "perluKeputusanDasar": "perlu_keputusan_dasar", "isianTersedia": "isian_tersedia",
                 "dasarStatus": "dasar_status", "ntte": "ntte", "tanggalBpe": "tanggal_bpe", "adaBpe": "ada_bpe",
                 "adaSpt": "ada_spt", "pesan": "pesan"}
        for key, name in plain.items():
            if key in row:
                value = row[key]
                vals[name] = value if value is not None else (0 if self._fields[name].type in ("integer",) else False)
        if row.get("stage") in dict(TAHUNAN_STAGES):
            vals["stage"] = row["stage"]
        if "kurangBayar" in row:
            vals["kurang_bayar"] = row["kurangBayar"] or 0
        if row.get("batasLapor"):
            try:
                vals["batas_lapor"] = fields.Date.to_date(row["batasLapor"])
            except (ValueError, TypeError):
                pass
        for key, name in (("submittedAt", "submitted_at"), ("reportedAt", "reported_at"), ("updatedAt", "remote_updated_at")):
            if key in row:
                vals[name] = _timestamp(row[key]) if row.get(key) else False
        self.sudo().write(vals)

    @api.model
    def _upsert(self, company, row):
        rec = self.sudo().search([("company_id", "=", company.id), ("aksatax_id", "=", row["id"])], limit=1)
        if not rec:
            rec = self.sudo().create({"company_id": company.id, "aksatax_id": row["id"], "jns_spt": row.get("jnsSpt") or "ICT_RCITR"})
        rec._apply_spt(row)
        return rec

    @api.model
    def _sync_year(self, connection, tahun=None):
        """Baca daftar SPT Tahunan dari PajakMu (satu tahun pajak, atau semua) dan simpan per ID PajakMu. Baris yang
        tidak ada lagi di PajakMu tidak dihapus. Hasil: jumlah SPT yang dibaca."""
        try:
            result = connection._client().list_spt_tahunan(tahun)
        except AksaTaxError as exc:
            raise UserError(self._friendly(exc)) from exc
        count = 0
        for row in result.get("data") or []:
            if row.get("id"):
                self._upsert(connection.company_id, row)
                count += 1
        return count

    @staticmethod
    def _friendly(exc):
        return _(OLD_PAJAKMU_MESSAGE) if exc.code in ("NOT_SUPPORTED",) else exc.full_message()

    # ── aksi ──────────────────────────────────────────────────────────
    def _client(self):
        self.ensure_one()
        return self.env["coretax.connection"]._for_company(self.company_id)._client(self)

    def _notify(self, message, kind="success", sticky=False):
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"title": _("SPT Tahunan Badan"), "message": message, "type": kind, "sticky": sticky,
                           "next": {"type": "ir.actions.client", "tag": "soft_reload"}}}

    def _call(self, method, *args, timeout_message=None):
        """Panggil PajakMu; galatnya (mis. penolakan 409/422) ditampilkan apa adanya. `timeout_message` menggantikan teks
        waktu habis untuk panggilan yang mungkin masih berjalan di PajakMu."""
        try:
            return getattr(self._client(), method)(*args)
        except AksaTaxError as exc:
            if exc.code == "TIMEOUT" and timeout_message:
                raise UserError(timeout_message) from exc
            raise UserError(self._friendly(exc)) from exc

    def action_refresh(self):
        """Konsep: cek konsep ke DJP (inquiry). Sesudahnya: baca status dari PajakMu saja."""
        self.ensure_one()
        if self.stage in KONSEP_STAGES:
            result = self._call("check_spt_tahunan", self.aksatax_id, f"odoo-spt-tahunan-cek-{uuid.uuid4().hex}")
        else:
            result = self._call("get_spt_tahunan", self.aksatax_id)
        self._apply_spt(result.get("spt") or {})
        return self._notify(_("Status %s diperbarui.", self.name))

    def action_load(self):
        """Muat data awal: PajakExpress menyalin konsep DJP ke form isian."""
        self.ensure_one()
        if self.stage != "KONSEP_SIAP":
            raise UserError(_("Data awal hanya bisa dimuat saat konsep siap dimuat. Segarkan statusnya dulu."))
        result = self._call("load_spt_tahunan", self.aksatax_id, f"odoo-spt-tahunan-muat-{uuid.uuid4().hex}")
        self._apply_spt(result.get("spt") or {})
        return self._notify(_("Data awal %s dimuat. Unduh templat Excel untuk mengisinya.", self.name))

    def _read_only_reason(self):
        self.ensure_one()
        if self.stage == "KONSEP_SIAP":
            return _("muat data awal dulu")
        if self.stage in KONSEP_STAGES:
            return _("konsep belum siap")
        if self.stage in LOCKED_STAGES:
            return _("SPT sudah dikirim ke DJP")
        if not self.boleh_edit:
            return _(READ_ONLY_REASONS.get(self.alasan_baca_saja or "", "") or "tidak bisa diubah saat ini")
        return False

    def action_open_import(self):
        self.ensure_one()
        reason = self._read_only_reason()
        if reason:
            raise UserError(_("Isian SPT ini belum bisa diubah: %s.", reason))
        return {"type": "ir.actions.act_window", "name": _("Impor isian dari Excel"),
                "res_model": "coretax.spt.tahunan.import.wizard", "view_mode": "form", "target": "new",
                "context": {"default_spt_id": self.id}}

    def _store(self, content, name, mimetype):
        """Simpan berkas dari PajakMu sebagai lampiran SPT ini (ditimpa bila diunduh ulang) dan buka unduhannya."""
        Attachment = self.env["ir.attachment"].sudo()
        attachment = Attachment.search([("res_model", "=", self._name), ("res_id", "=", self.id), ("name", "=", name)], limit=1)
        if attachment:
            attachment.write({"raw": content, "mimetype": mimetype})
        else:
            attachment = Attachment.create({"name": name, "raw": content, "mimetype": mimetype,
                                            "res_model": self._name, "res_id": self.id})
        return {"type": "ir.actions.act_url", "url": f"/web/content/{attachment.id}?download=true", "target": "self"}

    def action_download_template(self):
        self.ensure_one()
        content = self._call("spt_tahunan_template", self.aksatax_id)
        if not content[:2] == b"PK":
            raise UserError(_("Berkas dari PajakMu bukan berkas Excel. Coba lagi nanti atau unduh dari PajakMu."))
        return self._store(content, f"Templat {self.name}.xlsx", XLSX_MIME)

    def _download_pdf(self, kind, label):
        content = self._call("spt_tahunan_document", self.aksatax_id, kind)
        if not content:
            raise UserError(_("PDF dari PajakMu kosong. Coba lagi nanti atau unduh dari PajakMu."))
        if not content.startswith(b"%PDF-"):
            raise UserError(_("Berkas dari PajakMu bukan PDF. Coba lagi nanti atau unduh dari PajakMu."))
        return self._store(content, f"{label} {self.name}.pdf", "application/pdf")

    def action_download_spt(self):
        self.ensure_one()
        return self._download_pdf("spt", "SPT")

    def action_download_bpe(self):
        self.ensure_one()
        if not (self.ada_bpe or self.stage == "LAPOR"):
            raise UserError(_("BPE baru tersedia setelah SPT Tahunan dilaporkan ke DJP. Segarkan statusnya dulu."))
        return self._download_pdf("bpe", "BPE")
