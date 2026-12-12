import logging
import uuid
from datetime import datetime, timezone

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..tools.client import AksaTaxError
from ..tools.kunci import db_uuid

_logger = logging.getLogger(__name__)

SPT_JENIS = [("ppn", "SPT Masa PPN"), ("pph21", "SPT Masa PPh 21/26"), ("unifikasi", "SPT Masa PPh Unifikasi")]
# Sama dengan SPT_STAGE_LABEL di paket shared PajakMu (spt.ts).
SPT_STAGES = [
    ("BELUM", "Belum dibuat"), ("DRAFT", "Konsep disiapkan DJP"), ("POSTED", "Konsep siap dikirim"),
    ("SIGNED", "Siap kirim"), ("SUBMITTED", "Diproses DJP"), ("REPORTED", "Dilaporkan"), ("FAILED", "Gagal diproses DJP"),
]
SPT_OLD_PAJAKMU_MESSAGE = "SPT Masa butuh PajakMu versi terbaru. Hubungi pengelola PajakMu atau perbarui PajakMu lebih dulu."
# Dokumen SPT (PDF cetak PJAP) baru tersedia sesudah konsep siap kirim: pada konsep siap (POSTED) DJP menjawab "Dokumen
# SPT belum tersedia dari DJP" (sandbox, 12 Des 2026). BPE hanya setelah SPT dilaporkan.
SPT_PDF_STAGES = ("SIGNED", "SUBMITTED", "REPORTED")
ID_TZ = "Asia/Jakarta"
BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober",
         "November", "Desember"]


def _next_masa_label(masa, tahun):
    masa, tahun = (1, tahun + 1) if masa == 12 else (masa + 1, tahun)
    return f"{BULAN[masa - 1]} {tahun}"


def _timestamp(text):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)
    except ValueError:
        return False


class CoretaxSpt(models.Model):
    """SPT Masa (PPN, PPh 21/26, PPh Unifikasi) satu masa di PajakMu: status, konsep, dan dokumennya.

    Cermin yang diisi dari PajakMu. Odoo bisa membuat konsep, menyegarkan statusnya, dan mengunduh SPT/BPE. Mengirim SPT ke
    DJP tidak ada di Odoo: butuh passphrase penandatangan, dan klien web Odoo menyimpan isian wizard ke database sebelum
    tombolnya dipanggil. Kirim dari PajakMu."""

    _name = "coretax.spt"
    _description = "SPT Masa Coretax"
    _order = "tahun desc, masa desc, jenis"
    _check_company_auto = True

    name = fields.Char(string="SPT", compute="_compute_name")
    company_id = fields.Many2one("res.company", string="Perusahaan", required=True, index=True,
                                 default=lambda self: self.env.company)
    currency_id = fields.Many2one("res.currency", string="Mata uang", compute="_compute_currency_id")
    jenis = fields.Selection(SPT_JENIS, string="Jenis", required=True)
    masa = fields.Integer(string="Masa", required=True)
    tahun = fields.Integer(string="Tahun", required=True, group_operator=None)
    aksatax_id = fields.Char(string="ID PajakMu", copy=False)
    stage = fields.Selection(SPT_STAGES, string="Tahap", default="BELUM", required=True, index=True)
    pembetulan = fields.Integer(string="Pembetulan ke", group_operator=None)
    nominal = fields.Monetary(string="Kurang bayar", currency_field="currency_id")
    jumlah_dokumen = fields.Integer(string="Jumlah dokumen", group_operator=None)
    bpe_nomor = fields.Char(string="Nomor BPE")
    reported_at = fields.Datetime(string="Dilaporkan")
    pesan = fields.Text(string="Keterangan")
    remote_updated_at = fields.Datetime(string="Diperbarui di PajakMu")
    last_sync = fields.Datetime(string="Terakhir dibaca")

    _sql_constraints = [("period_uniq", "unique(company_id, jenis, masa, tahun)", "SPT ini sudah ada untuk masa tersebut.")]

    def _compute_currency_id(self):
        # Nilai dari PajakMu/Coretax selalu Rupiah, apa pun mata uang perusahaan Odoo.
        self.currency_id = self.env.ref("base.IDR")

    @api.depends("jenis", "masa", "tahun")
    def _compute_name(self):
        labels = dict(SPT_JENIS)
        for rec in self:
            month = BULAN[rec.masa - 1] if 1 <= (rec.masa or 0) <= 12 else rec.masa
            rec.name = f"{labels.get(rec.jenis, rec.jenis)} {month} {rec.tahun}"

    def _apply_spt(self, row):
        """Isi dari baris `GET /spt` atau `spt` pada jawaban buat/segarkan (bidang yang tak ada dibiarkan)."""
        self.ensure_one()
        vals = {"last_sync": fields.Datetime.now()}
        if row.get("id"):
            vals["aksatax_id"] = row["id"]
        if row.get("stage") in dict(SPT_STAGES):
            vals["stage"] = row["stage"]
        for key, name in (("pembetulan", "pembetulan"), ("nominal", "nominal"), ("jumlahDokumen", "jumlah_dokumen")):
            if key in row:
                vals[name] = row.get(key) or 0
        for key, name in (("bpeNomor", "bpe_nomor"), ("pesan", "pesan")):
            if key in row:
                vals[name] = row.get(key) or False
        for key, name in (("reportedAt", "reported_at"), ("updatedAt", "remote_updated_at")):
            if key in row:
                vals[name] = _timestamp(row[key]) if row.get(key) else False
        self.sudo().write(vals)

    @api.model
    def _sync_period(self, connection, masa, tahun, jenis=None):
        """Baca ringkasan SPT Masa satu masa dari PajakMu (ketiga jenis, atau satu `jenis`) dan simpan per jenis.
        Hasil: jumlah SPT yang dibaca."""
        company = connection.company_id
        params = {"masa": masa, "tahun": tahun, **({"jenis": jenis} if jenis else {})}
        try:
            result = connection._client().list_spt(**params)
        except AksaTaxError as exc:
            if exc.code in ("NOT_SUPPORTED", "NOT_FOUND"):
                raise UserError(_(SPT_OLD_PAJAKMU_MESSAGE)) from exc
            raise UserError(exc.full_message()) from exc
        count = 0
        for row in result.get("data") or []:
            kind = (row.get("jenis") or "").lower()
            if kind not in dict(SPT_JENIS):
                continue
            rec = self.sudo().search([("company_id", "=", company.id), ("jenis", "=", kind), ("masa", "=", masa),
                                      ("tahun", "=", tahun)], limit=1)
            if not rec:
                rec = self.sudo().create({"company_id": company.id, "jenis": kind, "masa": masa, "tahun": tahun})
            rec._apply_spt(row)
            count += 1
        return count

    def _notify(self, message, kind="success"):
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"title": _("SPT Masa"), "message": message, "type": kind,
                           "next": {"type": "ir.actions.client", "tag": "soft_reload"}}}

    def _client(self):
        self.ensure_one()
        return self.env["coretax.connection"]._for_company(self.company_id)._client(self)

    def _djp_create_message(self, message):
        """Pesan DJP umum saat membuat konsep SPT Masa ("Tidak dapat membuat SPT dengan kode periode = ... Silakan hubungi
        admin.") diterjemahkan; pesan aslinya tetap disertakan."""
        text = message or ""
        if "tidak dapat membuat spt" in text.lower() or "hubungi admin" in text.lower():
            return _("DJP belum bisa membuat konsep SPT Masa ini. Biasanya karena masa pajaknya belum berakhir atau SPT "
                     "masa sebelumnya masih konsep/belum dilaporkan; laporkan masa sebelumnya dulu lalu coba lagi. "
                     "Pesan DJP: %s", text)
        return text

    def action_create(self):
        """Buat konsep SPT di PajakMu (DJP menyiapkan konsepnya secara asinkron; segarkan sampai siap)."""
        self.ensure_one()
        if self.aksatax_id:
            raise UserError(_("SPT ini sudah dibuat di PajakMu. Segarkan untuk memperbarui statusnya."))
        # DJP menolak konsep untuk masa yang belum berakhir ("Tidak dapat membuat SPT dengan kode periode ...").
        today = fields.Date.context_today(self.with_context(tz=ID_TZ))
        if (self.tahun, self.masa) >= (today.year, today.month):
            raise UserError(_("SPT Masa baru bisa dibuat setelah masa pajaknya berakhir. %s bisa dibuat mulai 1 %s.",
                              self.name, _next_masa_label(self.masa, self.tahun)))
        try:
            # Kunci per SPT Odoo: membuat ulang sesudah waktu habis tidak membuat konsep kedua; SPT yang dihapus lalu dibuat
            # lagi di Odoo mendapat konsep baru, bukan jawaban lama (konsep yang mungkin sudah dihapus) yang diputar ulang.
            key = f"odoo-{db_uuid(self.env)}-spt-{self.id}-{self.company_id.id}-{self.jenis}-{self.masa}-{self.tahun}"
            result = self._client().create_spt(self.jenis, self.masa, self.tahun, key)
        except AksaTaxError as exc:
            if exc.code in ("NOT_SUPPORTED", "NOT_FOUND"):
                raise UserError(_(SPT_OLD_PAJAKMU_MESSAGE)) from exc
            raise UserError(self._djp_create_message(exc.full_message())) from exc
        self._apply_spt(result.get("spt") or {})
        return self._notify(_("Konsep %s dibuat di PajakMu. Segarkan sampai tahapnya siap dikirim.", self.name))

    def action_refresh(self):
        """Baca ulang SPT dari DJP lewat PajakMu (konsep: inquiry; terkirim: verifikasi)."""
        self.ensure_one()
        if not self.aksatax_id:
            self._sync_period(self.env["coretax.connection"]._for_company(self.company_id), self.masa, self.tahun, self.jenis)
            return self._notify(_("Status %s dibaca dari PajakMu.", self.name))
        try:
            result = self._client().refresh_spt(self.jenis, self.aksatax_id, f"odoo-spt-segarkan-{uuid.uuid4().hex}")
        except AksaTaxError as exc:
            raise UserError(exc.full_message()) from exc
        self._apply_spt(result.get("spt") or {})
        return self._notify(_("Status %s diperbarui dari DJP.", self.name))

    def _download(self, kind):
        self.ensure_one()
        if kind == "bpe" and self.stage != "REPORTED":
            raise UserError(_("BPE baru tersedia setelah SPT dilaporkan ke DJP. Segarkan statusnya dulu."))
        if kind == "spt" and (self.stage not in SPT_PDF_STAGES or not self.aksatax_id):
            raise UserError(_("Dokumen SPT baru tersedia dari DJP setelah konsep siap kirim. Segarkan statusnya dulu."))
        try:
            content = self._client().spt_document(self.jenis, self.aksatax_id, kind)
        except AksaTaxError as exc:
            raise UserError(exc.full_message()) from exc
        if not content:
            raise UserError(_("PDF dari PajakMu kosong. Coba lagi nanti atau unduh dari PajakMu."))
        if not content.startswith(b"%PDF-"):
            raise UserError(_("Berkas dari PajakMu bukan PDF. Coba lagi nanti atau unduh dari PajakMu."))
        label = "BPE" if kind == "bpe" else "SPT"
        name = f"{label} {self.name}.pdf"
        Attachment = self.env["ir.attachment"].sudo()
        attachment = Attachment.search([("res_model", "=", self._name), ("res_id", "=", self.id), ("name", "=", name)], limit=1)
        if attachment:
            attachment.write({"raw": content, "mimetype": "application/pdf"})
        else:
            attachment = Attachment.create({"name": name, "raw": content, "mimetype": "application/pdf",
                                            "res_model": self._name, "res_id": self.id})
        return {"type": "ir.actions.act_url", "url": f"/web/content/{attachment.id}?download=true", "target": "self"}

    def action_download_bpe(self):
        return self._download("bpe")

    def action_download_spt(self):
        return self._download("spt")
