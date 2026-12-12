import re

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_round

from ..tools.client import TRANSIENT_CODES, AksaTaxError
from .coretax_faktur import REMOTE_STATES

BUPOT_STATES = [
    ("new", "Belum dikirim ke PajakMu"),
    ("draft", "Draft di PajakMu"),
    ("pending_approval", "Menunggu persetujuan di PajakMu"),
    ("validated", "Siap dikirim ke DJP"),
    ("submitted", "Dikirim ke DJP"),
    ("processing", "Diproses DJP"),
    ("approved", "Disetujui DJP"),
    ("rejected", "Ditolak DJP"),
    ("cancel_requested", "Pembatalan diajukan"),
    ("cancelled", "Dibatalkan"),
    ("replaced", "Diganti pembetulan"),
    ("error", "Gagal - perlu tindakan"),
]
DOK_DASAR = [
    ("01", "Faktur Pajak"), ("02", "Invoice"), ("03", "Pengumuman"), ("04", "Surat Perjanjian"),
    ("05", "Bukti Pembayaran"), ("06", "Akta Perikatan"), ("07", "Akta RUPS"), ("08", "Surat Pernyataan"),
]
# Kode jenis dokumen dasar Odoo (DOK_DASAR, tersimpan 01-08) -> `dokumenDasar[].jenisDok` PajakMu (enum dokReferensi
# PajakExpress). Server menolak kode angka dengan 422 "Pilih jenis dokumen referensi".
DOK_DASAR_PAJAKMU = {
    "01": "TAXINVOICE", "02": "COMMERCIALINVOICE", "03": "ANNOUNCEMENT", "04": "CONTRACT",
    "05": "PAYMENTPROOF", "06": "DEEDOFENGAGEMENT", "07": "DEEDOFGENERAL", "08": "STATEMENTLETTER",
}
# Fasilitas Odoo (FASILITAS) -> `sertifikatInsentif` PajakMu (kode sertifikat Coretax). SKB mengikuti pasal kode objek.
# Server mengabaikan kunci `fasilitas`/`nomorFasilitas`/`tarifFasilitas` tanpa galat, sehingga fasilitas hilang diam-diam.
SERTIFIKAT_PAJAKMU = {"NONE": "9", "DTP": "4", "PP23": "6", "SKD": "7", "LAINNYA": "8"}
SKB_PER_PASAL = {"22": "1", "23": "2"}
EDITABLE_STATES = ("new", "error")
INACTIVE_STATES = ("rejected", "cancelled")
# Isi bukti potong (yang dikirim ke PajakMu atau menentukan isinya). Bupot yang sudah punya ID PajakMu tidak boleh diubah
# isinya dari Odoo (PajakMu tidak menerima pembaruan bupot lewat API): status dan sinkron tetap boleh ditulis.
CONTENT_FIELDS = frozenset({
    "partner_id", "jenis", "tax_object_id", "tarif", "tanggal_pemotongan", "jumlah_bruto", "kurs_pajak", "kira_netto",
    "fasilitas", "nomor_fasilitas", "tarif_fasilitas", "dok_jenis", "dok_nomor", "dok_tanggal", "ajukan",
})
# Journal item PPh tagihan dan nota kreditnya (tax_line_ids, pph_gl, pph_selisih dihitung dari sini).
TAX_LINE_DEPENDS = (
    "origin", "move_id", "tax_object_id", "move_id.line_ids.balance", "move_id.line_ids.coretax_tax_object_id",
    "move_id.line_ids.tax_line_id", "move_id.reversal_move_ids.state", "move_id.reversal_move_ids.line_ids.balance",
    "move_id.reversal_move_ids.line_ids.coretax_tax_object_id",
)
# Kunci idempotensi sama dengan isi berbeda: PajakMu hanya menyimpan kiriman yang berhasil, jadi kiriman sebelumnya dengan
# kunci ini sudah membuat bukti potong di sana. Versi (kunci) tidak dinaikkan supaya tidak terbentuk bukti potong ganda.
CONFLICT_MESSAGE = ("Bukti potong ini mungkin sudah ada di PajakMu: kiriman sebelumnya sudah diterima PajakMu dengan isi "
                    "yang berbeda. Periksa di PajakMu › Bukti Potong Unifikasi sebelum mengirim ulang, supaya tidak "
                    "terbentuk bukti potong ganda. Bila belum ada di PajakMu, Administrator Coretax dapat memakai Lepas "
                    "tautan PajakMu supaya bukti potong ini bisa dikirim ulang.")
NOT_FOUND_DRAFT_MESSAGE = ("Draft bukti potong tidak ditemukan di PajakMu (mungkin dihapus di sana). Tautan PajakMu "
                           "dilepas; periksa isinya lalu kirim ulang dari Odoo.")
# PajakMu hanya membaca bukti potong milik entitasnya: 404 untuk bukti potong yang sudah lewat draft bisa berarti
# koneksi/NPWP entitas berbeda. Status dan ID PajakMu tetap; hanya Administrator Coretax yang bisa melepasnya.
NOT_FOUND_SENT_MESSAGE = ("Bukti potong tidak ditemukan di PajakMu. Periksa koneksi PajakMu dan NPWP entitas perusahaan: "
                          "bukti potongnya mungkin masih ada di DJP. Status dan ID PajakMu tidak diubah; bila bukti potong "
                          "memang tidak ada di PajakMu, Administrator Coretax dapat memakai Lepas tautan PajakMu.")
MANAGER_GROUP = "coretax_integration.group_coretax_manager"
FASILITAS = [
    ("NONE", "Tanpa fasilitas"), ("SKB", "Surat Keterangan Bebas (SKB)"), ("SKD", "Surat Keterangan Domisili (SKD/P3B)"),
    ("DTP", "Ditanggung Pemerintah (DTP)"), ("PP23", "PP 23 / PP 55 (UMKM)"), ("LAINNYA", "Fasilitas lainnya"),
]


class CoretaxTaxObject(models.Model):
    """Kode objek pajak PPh untuk Bukti Potong Unifikasi (format 99-999-99)."""

    _name = "coretax.tax.object"
    _description = "Kode Objek Pajak PPh"
    _order = "code"
    _rec_names_search = ["code", "name"]

    code = fields.Char(string="Kode objek", required=True)
    name = fields.Char(string="Uraian", required=True)
    jenis = fields.Selection([("BPPU", "Penerima dalam negeri (BPPU)"), ("BPNR", "Penerima luar negeri (BPNR)")],
                             string="Jenis bukti potong", required=True, default="BPPU")
    pasal = fields.Char(string="Pasal PPh", help="Mis. 23, 4(2), 22, 26")
    tarif = fields.Float(string="Tarif (%)", digits=(5, 2))
    active = fields.Boolean(default=True)

    _sql_constraints = [("code_uniq", "unique(code)", "Kode objek pajak sudah ada.")]

    @api.depends("code", "name")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = f"{rec.code} – {rec.name}"

    @api.constrains("code")
    def _check_code(self):
        for rec in self:
            if not re.fullmatch(r"\d{2}-\d{3}-\d{2}", rec.code or ""):
                raise ValidationError(_("Format kode objek pajak harus 99-999-99, mis. 24-104-01."))


class CoretaxBupot(models.Model):
    """Bukti Potong PPh Unifikasi yang dikirim ke PajakMu sebagai DRAFT.
    Penandatanganan dan pengiriman ke DJP dilakukan di PajakMu (Public API
    PajakMu belum menyediakan pengiriman bukti potong)."""

    _name = "coretax.bupot"
    _description = "Bukti Potong PPh (Coretax)"
    _inherit = ["mail.thread"]
    _order = "tanggal_pemotongan desc, id desc"
    _check_company_auto = True


    name = fields.Char(string="Bukti Potong", compute="_compute_name", store=True)
    company_id = fields.Many2one("res.company", string="Perusahaan", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one("res.currency", default=lambda self: self.env.ref("base.IDR"), readonly=True)
    move_id = fields.Many2one("account.move", string="Tagihan vendor", check_company=True,
                              domain="[('move_type', 'in', ('in_invoice', 'in_receipt'))]")
    partner_id = fields.Many2one("res.partner", string="Penerima penghasilan", required=True, tracking=True)
    partner_match_state = fields.Selection(related="partner_id.coretax_match_state", string="Status di PajakMu")

    jenis = fields.Selection([("BPPU", "Penerima dalam negeri (BPPU)"), ("BPNR", "Penerima luar negeri (BPNR)")],
                             string="Jenis", required=True, default="BPPU", tracking=True)
    tax_object_id = fields.Many2one("coretax.tax.object", string="Kode objek pajak", required=True, tracking=True,
                                    domain="[('jenis', '=', jenis)]")
    origin = fields.Selection([("bill", "Dari tagihan"), ("manual", "Manual")], string="Asal", default="manual",
                              readonly=True, required=True)
    tarif = fields.Float(string="Tarif (%)", compute="_compute_tarif", store=True, readonly=False, tracking=True)
    tanggal_pemotongan = fields.Date(string="Tanggal pemotongan", required=True, default=fields.Date.context_today,
                                     tracking=True)
    jumlah_bruto = fields.Monetary(string="Jumlah bruto (DPP)", required=True, tracking=True,
                                   help="Nilai penghasilan sebelum dipotong pajak, dalam Rupiah.")
    is_foreign_currency = fields.Boolean(string="Tagihan valas", compute="_compute_is_foreign_currency")
    kurs_pajak = fields.Float(string="Kurs pajak (KMK)", digits=(16, 6), tracking=True, copy=False,
                              help="Rupiah per 1 unit mata uang tagihan menurut Keputusan Menteri Keuangan (KMK) yang "
                                   "berlaku pada tanggal pemotongan. Awalnya kurs tagihan; DPP dihitung dengan kurs ini.")
    kurs_pajak_checked = fields.Boolean(string="Kurs pajak sudah dicek", tracking=True, copy=False,
                                        help="Tercentang otomatis saat kurs pajak diubah. Centang bila kurs tagihan "
                                             "sudah sama dengan kurs KMK.")
    kira_netto = fields.Float(string="Perkiraan penghasilan neto (%)", default=100.0,
                              help="Untuk PPh 26 (BPNR). Biarkan 100 bila tidak ada ketentuan khusus.")
    pph_estimasi = fields.Monetary(string="Perkiraan PPh dipotong", compute="_compute_pph_estimasi")
    fasilitas = fields.Selection(FASILITAS, string="Fasilitas pajak", default="NONE", required=True, tracking=True)
    nomor_fasilitas = fields.Char(string="Nomor dokumen fasilitas", tracking=True)
    tarif_fasilitas = fields.Float(string="Tarif P3B (%)", help="Wajib untuk fasilitas SKD.")
    dok_jenis = fields.Selection(DOK_DASAR, string="Jenis dokumen dasar", default="02", required=True,
                            tracking=True)
    dok_nomor = fields.Char(string="Nomor dokumen dasar", required=True, tracking=True)
    dok_tanggal = fields.Date(string="Tanggal dokumen dasar", required=True, default=fields.Date.context_today,
                               tracking=True)
    ajukan = fields.Boolean(string="Langsung ajukan persetujuan di PajakMu")

    state = fields.Selection(BUPOT_STATES, string="Status", default="new", required=True, tracking=True, index=True)
    aksatax_id = fields.Char(string="ID PajakMu", readonly=True, copy=False, index=True)
    nomor_bupot = fields.Char(string="Nomor bukti potong", readonly=True, copy=False, tracking=True)
    last_error = fields.Text(string="Keterangan dari PajakMu/DJP", readonly=True, copy=False)
    error_code = fields.Char(string="Kode galat", readonly=True, copy=False,
                             help="NOT_FOUND: bukti potong yang sudah lewat draft tidak ditemukan di PajakMu; tidak dicek "
                                  "ulang otomatis sampai ditemukan lagi (Perbarui status) atau tautannya dilepas. "
                                  "IDEMPOTENCY_CONFLICT: kiriman bentrok dengan kiriman sebelumnya; Administrator "
                                  "Coretax memeriksa PajakMu lalu melepasnya supaya bisa dikirim ulang.")
    version = fields.Integer(default=1, readonly=True, copy=False)
    pembetulan_perlu = fields.Boolean(
        string="Perlu pembetulan", readonly=True, copy=False,
        help="DPP tagihan berbeda dengan bukti potong di PajakMu (sudah dicatat dan diberi aktivitas).")
    pembetulan_dpp = fields.Monetary(
        string="DPP tagihan yang terakhir diperingatkan", readonly=True, copy=False,
        help="DPP tagihan yang terakhir dicatat sebagai perlu pembetulan (bisa 0 setelah nota kredit penuh).")
    last_sync = fields.Datetime(string="Diperbarui dari PajakMu", readonly=True, copy=False)
    last_event_seq = fields.Integer(string="Urutan event PajakMu terakhir", readonly=True, copy=False,
                                    help="Event PajakMu dengan urutan ini atau lebih lama sudah diterapkan dan diabaikan.")
    aksatax_url = fields.Char(compute="_compute_aksatax_url")

    source_line_ids = fields.Many2many("account.move.line", string="Baris sumber", compute="_compute_source_line_ids")
    tax_line_ids = fields.Many2many("account.move.line", string="Journal item PPh", compute="_compute_tax_line_ids")
    pph_gl = fields.Monetary(string="PPh di jurnal", compute="_compute_pph_gl")
    pph_selisih = fields.Monetary(string="Selisih PPh jurnal vs bukti potong", compute="_compute_pph_selisih")

    def init(self):
        # Satu bukti potong aktif per tagihan dan kode objek pajak (Odoo 18 belum punya models.UniqueIndex).
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS coretax_bupot_bill_unique
            ON coretax_bupot (move_id, tax_object_id)
            WHERE origin = 'bill' AND state NOT IN ('rejected', 'cancelled')
        """)

    @api.depends("tax_object_id")
    def _compute_tarif(self):
        for rec in self:
            rec.tarif = rec.tax_object_id.tarif

    @api.depends("origin", "move_id", "tax_object_id", "move_id.line_ids.tax_ids",
                 "move_id.line_ids.coretax_tax_object_id", "move_id.reversal_move_ids.state",
                 "move_id.reversal_move_ids.line_ids.tax_ids",
                 "move_id.reversal_move_ids.line_ids.coretax_tax_object_id")
    def _compute_source_line_ids(self):
        for rec in self:
            if rec.origin == "bill" and rec.move_id:
                rec.source_line_ids = rec.move_id._coretax_pph_groups().get(rec.tax_object_id)
            else:
                rec.source_line_ids = False

    @api.depends(*TAX_LINE_DEPENDS)
    def _compute_tax_line_ids(self):
        for rec in self:
            if rec.origin == "bill" and rec.move_id:
                rec.tax_line_ids = rec.move_id._coretax_pph_family().line_ids.filtered(
                    lambda l: l.tax_line_id.coretax_tax_object_id and l.coretax_tax_object_id == rec.tax_object_id)
            else:
                rec.tax_line_ids = False

    @api.depends(*TAX_LINE_DEPENDS)
    def _compute_pph_gl(self):
        for rec in self:
            rec.pph_gl = -sum(rec.tax_line_ids.mapped("balance"))

    @api.depends("pph_estimasi", *TAX_LINE_DEPENDS)
    def _compute_pph_selisih(self):
        for rec in self:
            # dibulatkan ke sen supaya derau float tidak tampil sebagai selisih
            rec.pph_selisih = float_round(-sum(rec.tax_line_ids.mapped("balance")) - rec.pph_estimasi, precision_digits=2)

    @api.depends("origin", "move_id.currency_id", "move_id.company_currency_id")
    def _compute_is_foreign_currency(self):
        for rec in self:
            rec.is_foreign_currency = rec.origin == "bill" and rec.move_id._coretax_is_foreign_currency()

    @api.onchange("kurs_pajak")
    def _onchange_kurs_pajak(self):
        if self.is_foreign_currency and self.state in EDITABLE_STATES and self.kurs_pajak > 0:
            self.kurs_pajak_checked = True
            self.jumlah_bruto = self.move_id._coretax_bupot_dpp(self.source_line_ids, self.kurs_pajak)

    def write(self, vals):
        if not self.env.context.get("coretax_bupot_sync") and CONTENT_FIELDS.intersection(vals):
            sent = self.filtered("aksatax_id")
            if sent:
                raise UserError(_(
                    "Bukti potong %s sudah ada di PajakMu, jadi isinya tidak bisa diubah dari Odoo. Ubah atau buat "
                    "pembetulannya di PajakMu.", ", ".join(sent.mapped("display_name"))))
        manual_rate = "kurs_pajak" in vals and not self.env.context.get("coretax_bupot_sync")
        if manual_rate:
            # kurs yang diisi pengguna dianggap sudah dicek; DPP tagihan dihitung ulang dengan kurs itu
            vals = {"kurs_pajak_checked": True, **vals}
        result = super().write(vals)
        if manual_rate and "jumlah_bruto" not in vals:
            for rec in self.filtered(lambda b: b.is_foreign_currency and b.state in EDITABLE_STATES and b.kurs_pajak > 0):
                rec.jumlah_bruto = rec.move_id._coretax_bupot_dpp(rec.source_line_ids, rec.kurs_pajak)
        return result

    def unlink(self):
        if not self.env.context.get("coretax_bupot_sync"):
            if self.filtered(lambda b: b.origin == "bill" and b.move_id):
                raise UserError(_("Bukti potong dari tagihan vendor mengikuti tagihannya. "
                                  "Ubah, batalkan, atau hapus tagihannya."))
            # Masih ada di PajakMu (PajakMu tidak menyediakan hapus bupot lewat API): menghapusnya di Odoo meninggalkan
            # bupot PajakMu tanpa pasangan. Yang sudah dibatalkan atau ditolak boleh dihapus.
            live = self.filtered(lambda b: b.aksatax_id and b.state not in INACTIVE_STATES)
            drafts = live.filtered(lambda b: b.state == "draft")
            if drafts:
                raise UserError(_(
                    "Bukti potong %s masih berupa draft di PajakMu. Hapus draft-nya di PajakMu, lalu klik Perbarui "
                    "status supaya tautannya dilepas; setelah itu bukti potong ini bisa dihapus dari Odoo.",
                    ", ".join(drafts.mapped("display_name"))))
            if live:
                raise UserError(_(
                    "Bukti potong %s sudah ada di PajakMu atau DJP. Batalkan di PajakMu; bukti potong yang dibatalkan "
                    "atau ditolak bisa dihapus dari Odoo.", ", ".join(live.mapped("display_name"))))
        return super().unlink()

    def _coretax_is_at_aksatax(self):
        """Bupot yang menahan tagihannya: tertaut ke PajakMu dan masih berlaku. Bupot gagal/baru tidak menahan."""
        self.ensure_one()
        return bool(self.aksatax_id) and self.state not in INACTIVE_STATES + EDITABLE_STATES

    @api.depends("nomor_bupot", "partner_id", "tax_object_id")
    def _compute_name(self):
        for rec in self:
            rec.name = rec.nomor_bupot or _("Draft – %s", rec.partner_id.display_name or _("tanpa penerima"))

    @api.depends("jumlah_bruto", "tarif", "kira_netto", "fasilitas")
    def _compute_pph_estimasi(self):
        for rec in self:
            if rec.fasilitas in ("SKB", "DTP"):
                rec.pph_estimasi = 0
                continue
            neto = rec.kira_netto if rec.jenis == "BPNR" else 100.0
            rate = rec.tarif_fasilitas if rec.fasilitas == "SKD" and rec.tarif_fasilitas else rec.tarif
            # sama dengan hitungPphUnifikasi PajakMu: bruto yang dikirim x neto x tarif dalam basis ratusan, bilangan bulat
            rec.pph_estimasi = rec._bruto_rupiah() * round(neto * 100) * round((rate or 0) * 100) // 100_000_000

    def _bruto_rupiah(self):
        """Jumlah bruto yang dikirim ke PajakMu: Rupiah utuh, dibulatkan setengah ke atas (bukan pembulatan bankir)."""
        self.ensure_one()
        return int(float_round(self.jumlah_bruto or 0, precision_digits=0, rounding_method="HALF-UP"))

    def _compute_aksatax_url(self):
        for rec in self:
            connection = self.env["coretax.connection"]._for_company(rec.company_id, raise_if_missing=False)
            base = (connection.base_url or "").rstrip("/")
            rec.aksatax_url = f"{base}/bupot-unifikasi" if base else False

    @api.onchange("jenis")
    def _onchange_jenis(self):
        if self.tax_object_id and self.tax_object_id.jenis != self.jenis:
            self.tax_object_id = False

    def _pasal_number(self):
        """Angka pasal kode objek ("23", "4(2)" -> "4", "Pasal 22" -> "22"); kosong bila tidak terbaca."""
        match = re.search(r"\d+", self.tax_object_id.pasal or "")
        return match.group(0) if match else ""

    def _sertifikat_insentif(self):
        """Kode sertifikat Coretax untuk fasilitas ini; False bila fasilitas tidak bisa dikirim dari Odoo."""
        self.ensure_one()
        if self.fasilitas == "SKB":
            return SKB_PER_PASAL.get(self._pasal_number(), False)
        return SERTIFIKAT_PAJAKMU[self.fasilitas]

    def _payload(self, counterparty_id):
        self.ensure_one()
        payload = {
            "jenis": self.jenis, "counterpartyId": counterparty_id, "kodeObjek": self.tax_object_id.code,
            "tanggalPemotongan": fields.Date.to_string(self.tanggal_pemotongan),
            "jumlahBruto": self._bruto_rupiah(), "kiraNetto": self.kira_netto if self.jenis == "BPNR" else 100,
            "sertifikatInsentif": self._sertifikat_insentif() or SERTIFIKAT_PAJAKMU["NONE"],
            "dokumenDasar": [{"jenisDok": DOK_DASAR_PAJAKMU.get(self.dok_jenis, "OTHER"),
                              "nomorDok": self.dok_nomor[:100], "tanggalDok": fields.Date.to_string(self.dok_tanggal)}],
            "ajukan": bool(self.ajukan),
        }
        if self.fasilitas != "NONE":
            payload["nomorSertifikat"] = self.nomor_fasilitas or ""
        if self.fasilitas == "SKD":
            payload["tarifSertifikat"] = self.tarif_fasilitas
        return payload

    def _check_before_send(self):
        self.ensure_one()
        problems = []
        if self.origin == "bill" and self.move_id.state != "posted":
            problems.append(_("Tagihan vendor %s belum diposting.", self.move_id.display_name))
        if self.jumlah_bruto <= 0:
            problems.append(_("Jumlah bruto harus lebih dari 0."))
        if self.origin == "bill" and self.tarif == 0 and self.fasilitas == "NONE":
            problems.append(_("Bukti potong dengan tarif 0 wajib memakai fasilitas (mis. SKB). "
                              "Pilih fasilitas dan isi nomor dokumennya."))
        if self.fasilitas != "NONE" and not self.nomor_fasilitas:
            problems.append(_("Isi nomor dokumen fasilitas (%s).", dict(FASILITAS)[self.fasilitas]))
        if self.fasilitas == "SKD" and not self.tarif_fasilitas:
            problems.append(_("Isi tarif P3B untuk fasilitas SKD."))
        if self.fasilitas == "SKB" and not self._sertifikat_insentif():
            problems.append(_("SKB dari Odoo hanya untuk kode objek PPh Pasal 22 atau 23 (kode objek ini Pasal %s). "
                              "Pilih fasilitas lain atau buat bukti potongnya di PajakMu.",
                              self.tax_object_id.pasal or "-"))
        if self.jenis == "BPNR" and not self.tax_object_id.code.startswith("27-"):
            problems.append(_("Penerima luar negeri (BPNR) memakai kode objek PPh 26 (27-xxx-xx)."))
        if self.jenis == "BPPU" and self.tax_object_id.code.startswith("27-"):
            problems.append(_("Kode objek PPh 26 hanya untuk penerima luar negeri (BPNR)."))
        if not self.partner_id._coretax_identity():
            problems.append(_("Penerima %s belum punya NPWP/NIK.", self.partner_id.display_name))
        if self.is_foreign_currency and self.kurs_pajak <= 0:
            problems.append(_("Tagihan %s dalam mata uang asing: isi Kurs pajak (KMK) yang berlaku pada tanggal "
                              "pemotongan.", self.move_id.display_name))
        elif self.is_foreign_currency and not self.kurs_pajak_checked:
            problems.append(_("Tagihan %s dalam mata uang asing. Kurs pajak harus kurs KMK yang berlaku pada tanggal "
                              "pemotongan: isi Kurs pajak (KMK) atau centang Kurs pajak sudah dicek.",
                              self.move_id.display_name))
        if problems:
            raise UserError("\n".join(problems))

    def action_send_draft(self):
        for rec in self:
            if rec.state not in ("new", "error"):
                raise UserError(_("Bukti potong %s sudah ada di PajakMu.", rec.display_name))
            rec._check_before_send()
            connection = self.env["coretax.connection"]._for_company(rec.company_id)
            client = connection._client(rec)
            partner = rec.partner_id.commercial_partner_id.with_company(rec.company_id)
            try:
                counterparty = partner._coretax_counterparty_for(connection)
                if not counterparty:
                    raise AksaTaxError(_("Penerima %s belum terdaftar di PajakMu. Klik 'Daftarkan ke PajakMu' di "
                                         "Coretax › Data Master › Lawan Transaksi, lalu kirim ulang.",
                                         partner.display_name), code="COUNTERPARTY_MISSING")
                uuid = self.env["ir.config_parameter"].sudo().get_param("database.uuid", "odoo")
                data = client.create_bupot_unifikasi(rec._payload(counterparty), f"odoo-{uuid}-bupot-{rec.id}-v{rec.version}")
            except AksaTaxError as exc:
                vals = {"state": "error", "last_error": exc.full_message(), "error_code": False}
                if exc.code == "IDEMPOTENCY_CONFLICT":
                    # kunci baru hanya lewat Lepas tautan PajakMu (Administrator Coretax, setelah memeriksa PajakMu)
                    vals.update(last_error=_(CONFLICT_MESSAGE), error_code=exc.code)
                elif exc.code not in TRANSIENT_CODES:
                    # galat sementara: kiriman belum tentu gagal di PajakMu, jadi kunci idempotensi dipakai ulang
                    vals["version"] = rec.version + 1
                rec.write(vals)
                continue
            rec.write({
                "aksatax_id": data.get("id"), "state": REMOTE_STATES.get((data.get("status") or "").upper(), "draft"),
                "nomor_bupot": data.get("nomorBupot") or False, "last_error": data.get("lastError") or False,
                "error_code": False, "last_sync": fields.Datetime.now(),
            })
            rec.message_post(body=_("Draft bukti potong dibuat di PajakMu. Tanda tangani & kirim ke DJP dari PajakMu."))
        return True

    def action_refresh(self):
        for rec in self.filtered("aksatax_id"):
            connection = self.env["coretax.connection"]._for_company(rec.company_id)
            try:
                data = connection._client(rec).document_status("bupot-unifikasi", rec.aksatax_id)
            except AksaTaxError as exc:
                if exc.code == "NOT_FOUND":
                    rec._mark_not_found()
                    continue
                raise UserError(exc.full_message()) from exc
            rec._apply_status(data)
        return True

    def _mark_not_found(self):
        """PajakMu tidak menemukan bupot ini. Draft PajakMu dianggap dihapus di sana: tautan dilepas (status Gagal, versi
        naik supaya kirim ulang tidak memutar ulang jawaban lama) sehingga tagihannya tidak terkunci. Bupot yang sudah
        lewat draft tetap pada status dan ID-nya, ditandai NOT_FOUND dan dilewati sinkron berkala sampai ditemukan lagi
        (Perbarui status) atau tautannya dilepas (`action_coretax_release_link`)."""
        self.ensure_one()
        now = fields.Datetime.now()
        if self.state == "draft":
            old_id = self.aksatax_id
            self.write({"state": "error", "aksatax_id": False, "version": self.version + 1, "error_code": False,
                        "last_error": _(NOT_FOUND_DRAFT_MESSAGE), "last_sync": now})
            self.message_post(body=_("Draft bukti potong %s tidak ditemukan di PajakMu; tautan PajakMu dilepas.", old_id))
            return
        first = self.error_code != "NOT_FOUND"
        self.write({"last_error": _(NOT_FOUND_SENT_MESSAGE), "error_code": "NOT_FOUND", "last_sync": now})
        if first:
            self.message_post(body=_("Bukti potong %(name)s: %(message)s", name=self.display_name, message=self.last_error))

    def action_coretax_release_link(self):
        """Lepas tautan PajakMu (Administrator Coretax saja) bupot yang tidak ditemukan di PajakMu atau diganti pembetulan
        yang tidak dikenal Odoo: bupot menjadi Gagal tanpa ID PajakMu sehingga tagihannya tidak terkunci lagi. Bupot yang
        kirimannya bentrok (IDEMPOTENCY_CONFLICT) mendapat kunci kirim baru setelah administrator memeriksa PajakMu.
        PajakMu dan DJP tidak dihubungi."""
        if not self.env.user.has_group(MANAGER_GROUP):
            raise AccessError(_("Hanya Administrator Coretax yang boleh melepas tautan PajakMu."))
        for rec in self:
            if rec.error_code not in ("NOT_FOUND", "IDEMPOTENCY_CONFLICT") and rec.state != "replaced":
                raise UserError(_("Tautan PajakMu bukti potong %s hanya bisa dilepas bila bukti potongnya tidak "
                                  "ditemukan di PajakMu, sudah diganti pembetulan, atau kirimannya bentrok dengan "
                                  "kiriman sebelumnya.", rec.display_name))
        labels = dict(BUPOT_STATES)
        for rec in self:
            if rec.error_code == "IDEMPOTENCY_CONFLICT":
                # belum punya ID PajakMu: kunci idempotensi baru, supaya kirim ulang tidak bentrok lagi
                rec.write({"version": rec.version + 1, "error_code": False,
                           "last_error": _("Kunci kirim diperbarui. Kirim ulang membuat bukti potong baru di PajakMu: "
                                           "pastikan bukti potong ini belum ada di PajakMu sebelum mengirim ulang.")})
                rec.message_post(body=_("Kunci kirim bukti potong diperbarui oleh %s setelah kiriman bentrok dengan "
                                        "kiriman sebelumnya. Kirim ulang membuat bukti potong baru di PajakMu; pastikan "
                                        "bukti potong ini belum ada di PajakMu.", self.env.user.name))
                continue
            old_id, old_state = rec.aksatax_id, labels[rec.state]
            rec.write({"state": "error", "aksatax_id": False, "version": rec.version + 1, "error_code": False,
                       "last_error": _("Tautan PajakMu dilepas. Pastikan bukti potong ini tidak ada di PajakMu dan DJP "
                                       "sebelum mengirim ulang."),
                       "last_sync": fields.Datetime.now()})
            rec.message_post(body=_("Tautan PajakMu %(id)s dilepas oleh %(user)s; bukti potong keluar dari status "
                                    "%(state)s. Pastikan bukti potong ini tidak ada di DJP sebelum mengirim ulang.",
                                    id=old_id, user=self.env.user.name, state=old_state))
        return True

    def _apply_status(self, data):
        """Bentuk /public/dokumen/{jenis}/{id}: {status, nomor, lastError}."""
        self.ensure_one()
        vals = {"last_sync": fields.Datetime.now()}
        state = REMOTE_STATES.get((data.get("status") or "").upper())
        if state:
            vals["state"] = state
        if data.get("nomor"):
            vals["nomor_bupot"] = data["nomor"]
        if "lastError" in data:
            vals["last_error"] = data.get("lastError") or False
        vals["error_code"] = False  # ditemukan (lagi) di PajakMu
        self.write(vals)

    def _apply_event(self, event, connection):
        data = event.get("data") or {}
        if event.get("type") == "bupot.amended" and data.get("penggantiId"):
            self._follow_replacement(data, connection)
            return
        state = {"bupot.approved": "APPROVED", "bupot.rejected": "REJECTED", "bupot.cancelled": "CANCELLED",
                 "bupot.amended": "AMENDED"}.get(event.get("type"))
        self._apply_status({"status": data.get("status") or state, "nomor": data.get("nomor"),
                            **({"lastError": data["alasan"]} if data.get("alasan") else {})})

    def _follow_replacement(self, data, connection):
        """`bupot.amended` dengan pembetulan PajakMu (`penggantiId`, `nomorPengganti`): bupot ini mengikuti pembetulannya
        (ID, nomor, status) sehingga event pembetulan berikutnya ikut diterapkan. PajakMu menandai bupot asal Diganti
        setelah pembetulannya disetujui DJP; status pembetulan dibaca ulang dari PajakMu bila bisa."""
        self.ensure_one()
        old = self.nomor_bupot or self.aksatax_id
        self.write({"aksatax_id": data["penggantiId"], "nomor_bupot": data.get("nomorPengganti") or False,
                    "state": "approved", "error_code": False, "last_error": False, "last_sync": fields.Datetime.now()})
        try:
            self._apply_status(connection._client(self).document_status("bupot-unifikasi", self.aksatax_id))
        except AksaTaxError:
            pass  # status pembetulan menyusul lewat event berikutnya
        self.message_post(body=_("Bukti potong %(old)s diganti pembetulan %(new)s di PajakMu. Bukti potong ini sekarang "
                                 "mengikuti pembetulannya.", old=old or "-", new=self.nomor_bupot or self.aksatax_id))

    def action_open_aksatax(self):
        self.ensure_one()
        if not self.aksatax_url:
            raise UserError(_("Koneksi PajakMu belum diatur."))
        return {"type": "ir.actions.act_url", "url": self.aksatax_url, "target": "new"}
