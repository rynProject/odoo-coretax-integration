import logging
import math
import re
from datetime import date, timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..tools.client import TRANSIENT_CODES, AksaTaxError
from .account_move_line import UNIT_DEFAULT_XMLID, UNIT_FOR_BOTH_XMLID, _unit_fits
from ..tools.konkurensi import DB_CONCURRENCY_ERRORS
from ..tools.counts import SyncCount

_logger = logging.getLogger(__name__)

# Konstanta berikut disalin dari paket shared PajakMu (dokumen-lain.ts); uji kontrak di PajakMu mengunci kesamaannya.
DL_DETAIL = (
    [("TD.00301", "TD.00301 Penyerahan yang PPN/PPnBM-nya dipungut oleh PKP penjual (selain kode 02–10)"),
     ("TD.00302", "TD.00302 Kepada Pemungut PPN Instansi Pemerintah"),
     ("TD.00303", "TD.00303 Kepada Pemungut PPN selain Instansi Pemerintah"),
     ("TD.00304", "TD.00304 Penyerahan yang menggunakan Dasar Pengenaan Pajak (DPP) Nilai Lain"),
     ("TD.00305", "TD.00305 Penyerahan yang PPN-nya dipungut dengan besaran tertentu"),
     ("TD.00306", "TD.00306 Kepada pemegang paspor luar negeri dalam rangka VAT Refund for Tourist"),
     ("TD.00307", "TD.00307 Penyerahan yang mendapat fasilitas PPN dan/atau PPnBM Tidak Dipungut atau Ditanggung Pemerintah"),
     ("TD.00308", "TD.00308 Penyerahan yang mendapat fasilitas dibebaskan dari pengenaan PPN dan/atau PPnBM"),
     ("TD.00309", "TD.00309 Penyerahan aktiva yang menurut tujuan semula tidak untuk diperjualbelikan"),
     ("TD.00310", "TD.00310 Untuk penyerahan lainnya")]
    + [("TD.00311", "TD.00311 Ekspor BKP berwujud"), ("TD.00312", "TD.00312 Ekspor BKP tidak berwujud"),
       ("TD.00313", "TD.00313 Ekspor JKP")]
    + [("TD.00314", "TD.00314 Impor BKP"),
       ("TD.00315", "TD.00315 Pemanfaatan BKP tidak berwujud dari luar daerah pabean"),
       ("TD.00316", "TD.00316 Pemanfaatan JKP dari luar daerah pabean")]
)
DL_KD_BY_DETAIL = {code: ("DELIVERY" if code < "TD.00311" else "EXPORT" if code <= "TD.00313" else "IMPORT")
                   for code, _label in DL_DETAIL}
DL_KD_TRANSAKSI = [("EXPORT", "Ekspor"), ("DELIVERY", "Penyerahan"), ("IMPORT", "Impor")]
DL_KODE_DOKUMEN = [
    ("OSD.00701", "OSD.00701 Dokumen yang dipersamakan"), ("OSD.00702", "OSD.00702 Cukai rokok"),
    ("OSD.00703", "OSD.00703 Dokumen kawasan berikat"), ("OSD.00704", "OSD.00704 PEB"),
    ("OSD.00705", "OSD.00705 Pemberitahuan ekspor BKP/JKP"),
]
DL_KODE_BY_KD = {"DELIVERY": ("OSD.00701", "OSD.00702", "OSD.00703"), "EXPORT": ("OSD.00704", "OSD.00705")}
# Aturan DJP per detail transaksi yang menggantikan aturan umum di atas (uji DJP sandbox, 12 Des 2026):
# - TD.00313 (ekspor JKP): dokumen transaksi OSD.00601-00604 dan 00606-00608 ditolak ("tidak berlaku untuk jenis
#   transaksi EXPORT detil TD.00313"); OSD.00605 diterima, lalu "Kode dokumen untuk detil transaksi TD.00313 harus
#   OSD.00701" (bukan OSD.00704/OSD.00705 seperti dokumentasi PajakExpress).
# - TD.00301: "KodeDokumen harus kosong".
# Nilai False = kode harus kosong.
DL_ATURAN_DETAIL = {
    "TD.00313": {"dokumen_transaksi": "OSD.00605", "kode_dokumen": "OSD.00701"},
    "TD.00301": {"kode_dokumen": False},
}
# Awalan referensi otomatis lama (sebelum 1.20.0): dipakai mengenali draf yatim dokumen lama.
DL_REFERENSI_LAMA = "odoo-dokumen-lain-%s"
# Isian bertahap seperti dialog "Buat dokumen lain" di PajakMu: pilihan detail dan kode dokumen mengikuti jenis transaksi.
DL_KD_KELUARAN = [("EXPORT", "Ekspor"), ("DELIVERY", "Penyerahan")]
DL_DETAIL_EKSPOR = [(code, label) for code, label in DL_DETAIL if DL_KD_BY_DETAIL[code] == "EXPORT"]
DL_DETAIL_PENYERAHAN = [(code, label) for code, label in DL_DETAIL if DL_KD_BY_DETAIL[code] == "DELIVERY"]
DL_DETAIL_IMPOR = [(code, label) for code, label in DL_DETAIL if DL_KD_BY_DETAIL[code] == "IMPORT"]
# Pilihan kode dokumen ekspor: OSD.00704/705. TD.00313 memakai kode tetap dari DL_ATURAN_DETAIL (OSD.00701, tampil
# baca-saja), jadi OSD.00701 tidak ditawarkan untuk detail ekspor lain.
DL_KODE_EKSPOR = [(code, label) for code, label in DL_KODE_DOKUMEN if code in DL_KODE_BY_KD["EXPORT"]]
DL_KODE_PENYERAHAN = [(code, label) for code, label in DL_KODE_DOKUMEN if code in DL_KODE_BY_KD["DELIVERY"]]
# Pilihan awal tiap jenis transaksi (sama dengan PajakMu); penyerahan boleh tanpa kode dokumen dan itu bawaannya.
DL_DETAIL_AWAL = {"EXPORT": "TD.00311", "DELIVERY": "TD.00301", "IMPORT": "TD.00314"}
DL_KODE_AWAL = {"EXPORT": "OSD.00704"}
DL_FG_PENGGANTI = [("TD.00400", "Normal"), ("TD.00401", "Pengganti")]
# Awal Coretax: dokumen bertanggal sebelum ini ditolak.
DL_TANGGAL_MIN = date(2025, 1, 1)
DL_BULAN = ("Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober",
            "November", "Desember")
DL_DETAIL_WAJIB_OBJEK = ("TD.00312", "TD.00313")
DL_DETAIL_WAJIB_KETERANGAN = ("TD.00307", "TD.00308")
DL_SISI_BY_KD = {"DELIVERY": "keluaran", "EXPORT": "keluaran", "IMPORT": "masukan"}
DL_STATE_LABELS = [
    ("draft", "Draft"), ("submitted", "Diproses"), ("approved", "Disetujui DJP"), ("rejected", "Ditolak DJP"),
    ("cancel_requested", "Proses batal"), ("cancelled", "Dibatalkan"),
]
# Status PajakMu -> status Odoo.
DL_STATES = {"DRAFT": "draft", "SUBMITTED": "submitted", "APPROVED": "approved", "REJECTED": "rejected",
             "CANCEL_REQUESTED": "cancel_requested", "CANCELLED": "cancelled"}
NPWP_FOREIGN = "0" * 16


def ppn_otomatis(dpp):
    """PPN otomatis 12% x DPP nilai lain (11/12), dibulatkan seperti PajakMu; pengguna boleh mengubahnya."""
    return int(math.floor(math.floor((dpp or 0) * 11 / 12) * 0.12 + 0.5))

OLD_PAJAKMU_MESSAGE = ("Dokumen Lain butuh PajakMu versi terbaru. Hubungi pengelola PajakMu atau perbarui PajakMu "
                       "lebih dulu.")
NOT_FOUND_MESSAGE = "Dokumen lain tidak ditemukan di PajakMu. Kirim ulang dari Odoo."
# PajakMu hanya membaca dokumen milik entitasnya: 404 untuk dokumen yang sudah dikirim berarti koneksi/NPWP entitas
# berbeda, bukan dokumennya hilang di DJP. Status dan ID PajakMu tetap; hanya Administrator Coretax yang bisa melepasnya.
NOT_FOUND_SENT_MESSAGE = ("Dokumen lain tidak ditemukan di PajakMu. Periksa koneksi PajakMu dan NPWP entitas perusahaan: "
                          "dokumennya mungkin masih ada di DJP. Status dan ID PajakMu tidak diubah; bila dokumen memang "
                          "tidak ada di PajakMu, Administrator Coretax dapat memakai Lepas tautan PajakMu.")
MANAGER_GROUP = "coretax_integration.group_coretax_manager"
# Tarik dokumen lain masukan yang sudah ada di PajakMu: halaman terbesar yang diizinkan dan batas halaman per putaran.
PULL_PAGE = 200
PULL_MAX_PAGES = 25
# Kirim massal dari daftar ("Kirim terpilih"): satu permintaan Odoo dibatasi waktunya, dan PajakMu membatasi 120
# permintaan per menit (2 per dokumen). Sisanya tetap draf dan dikirim dari daftar. Impor "Langsung kirim" memakai cron.
SEND_BATCH = 25
MAX_CONSECUTIVE_FAILURES = 3
# Sisa waktu cron (detik) minimal untuk mulai mengirim dokumen antrean berikutnya: satu kiriman 2-3 permintaan PajakMu.
SEND_CRON_MIN_TIME = 60
# Jawaban "nomor sudah dipakai" / "kunci idempotensi beda" pada buat bisa berarti draf yatim dari jawaban buat yang hilang.
ORPHAN_CODES = ("DL_DUPLIKAT", "IDEMPOTENCY_CONFLICT")
# Isian yang dikunci setelah dokumen dikirim ke DJP (status dan data PajakMu tetap bisa ditulis sistem).
CONTENT_FIELDS = frozenset({
    "sisi", "detail_transaksi", "kode_dokumen", "dokumen_transaksi", "keterangan_tambahan", "ref_doc", "fg_pengganti",
    "nomor_dokumen", "nomor_dokumen_diganti", "tanggal_dokumen", "tanggal_dokumen_diganti", "masa_pajak",
    "tahun_pajak", "referensi", "partner_id", "npwp_lawan", "nama_lawan", "alamat_lawan", "jumlah_dpp", "jumlah_ppn",
    "jumlah_ppnbm", "objek_ids",
})


class DokumenLainThrottled(UserError):
    """PajakMu membatasi permintaan: pengiriman massal berhenti, sisanya dicoba lagi nanti."""


def _digits(value):
    return re.sub(r"\D", "", value or "")


def npwp16(value):
    """NPWP lawan 16 digit: NPWP 15 digit (format lama) diberi nol di depan."""
    digits = _digits(value)
    return "0" + digits if len(digits) == 15 else digits


class CoretaxDokumenLain(models.Model):
    """Dokumen lain (dipersamakan faktur pajak): ekspor, penyerahan, dan impor.

    Isiannya dibuat dan dikirim dari Odoo; PajakMu menyimpan drafnya, memeriksa aturan Coretax, dan mengirimnya ke DJP.
    Status kembali otomatis lewat event, webhook, dan putaran sinkron."""

    _name = "coretax.dokumen.lain"
    _description = "Dokumen Lain Coretax"
    _inherit = ["mail.thread"]
    _order = "tanggal_dokumen desc, id desc"
    _check_company_auto = True

    name = fields.Char(string="Dokumen", compute="_compute_name", store=True)
    company_id = fields.Many2one("res.company", string="Perusahaan", required=True, index=True,
                                 default=lambda self: self.env.company)
    currency_id = fields.Many2one("res.currency", string="Mata uang", compute="_compute_currency_id")
    sisi = fields.Selection([("keluaran", "Keluaran"), ("masukan", "Masukan")], string="Sisi", required=True,
                            default="keluaran", tracking=True)
    detail_transaksi = fields.Selection(DL_DETAIL, string="Detail transaksi", required=True)
    kd_transaksi = fields.Selection(DL_KD_TRANSAKSI, string="Jenis transaksi", compute="_compute_kd_transaksi",
                                    store=True, readonly=False)
    kode_dokumen = fields.Selection(DL_KODE_DOKUMEN, string="Kode dokumen",
                                    help="Keluaran: PEB atau dokumen pendukung. Boleh kosong untuk penyerahan.")
    dokumen_transaksi = fields.Char(string="Dokumen transaksi", default="OSD.00601",
                                    help="Kode dokumen transaksi berformat OSD.006xx (keluaran).")
    keterangan_tambahan = fields.Char(string="Keterangan tambahan", help="TD.005xx, hanya untuk TD.00307 dan TD.00308.")
    ref_doc = fields.Char(string="Dokumen referensi", help="Dokumen asal impor (masukan), mis. nomor BL/AWB.")
    fg_pengganti = fields.Selection(DL_FG_PENGGANTI, string="Dokumen pengganti", default="TD.00400", required=True)
    nomor_dokumen = fields.Char(string="Nomor dokumen", required=True)
    nomor_dokumen_diganti = fields.Char(string="Nomor dokumen yang diganti")
    tanggal_dokumen = fields.Date(string="Tanggal dokumen", required=True, default=fields.Date.context_today)
    tanggal_dokumen_diganti = fields.Date(string="Tanggal dokumen yang diganti")
    masa_pajak = fields.Integer(string="Masa pajak", compute="_compute_masa_pajak", store=True, readonly=False)
    tahun_pajak = fields.Integer(string="Tahun pajak", compute="_compute_tahun_pajak", store=True, readonly=False)
    referensi = fields.Char(string="Referensi")

    partner_id = fields.Many2one("res.partner", string="Kontak", check_company=True,
                                 help="Opsional: mengisi data lawan transaksi dari kontak Odoo.")
    npwp_lawan = fields.Char(string="NPWP lawan", help="16 digit; 0000000000000000 untuk luar negeri.")
    nama_lawan = fields.Char(string="Nama lawan transaksi")
    alamat_lawan = fields.Char(string="Alamat lawan transaksi")
    jumlah_dpp = fields.Monetary(string="Jumlah DPP", compute="_compute_totals", store=True, readonly=False)
    jumlah_ppn = fields.Monetary(string="Jumlah PPN", compute="_compute_totals", store=True, readonly=False)
    jumlah_ppnbm = fields.Monetary(string="Jumlah PPnBM", compute="_compute_totals", store=True, readonly=False)
    objek_ids = fields.One2many("coretax.dokumen.lain.objek", "dokumen_id", string="Barang/jasa", copy=True)

    state = fields.Selection(DL_STATE_LABELS, string="Status", default="draft", required=True, index=True,
                             tracking=True, copy=False)
    aksatax_id = fields.Char(string="ID PajakMu", readonly=True, copy=False, index=True)
    last_error = fields.Text(string="Keterangan dari PajakMu/DJP", readonly=True, copy=False)
    error_code = fields.Char(string="Kode galat", readonly=True, copy=False,
                             help="NOT_FOUND: dokumen yang sudah dikirim tidak ditemukan di PajakMu; tidak dicek ulang "
                                  "otomatis sampai ditemukan lagi (Perbarui status) atau tautannya dilepas.")
    send_queued = fields.Boolean(string="Antre kirim ke DJP", readonly=True, copy=False, index=True,
                                 help="Draf hasil impor dengan Langsung kirim ke DJP: dikirim di latar belakang.")
    version = fields.Integer(string="Versi", default=1, readonly=True, copy=False)
    send_attempt = fields.Integer(string="Percobaan kirim", default=0, readonly=True, copy=False)
    cancel_attempt = fields.Integer(string="Percobaan batal", default=0, readonly=True, copy=False)
    last_sync = fields.Datetime(string="Diperbarui dari PajakMu", readonly=True, copy=False)
    last_event_seq = fields.Integer(string="Urutan event PajakMu terakhir", readonly=True, copy=False,
                                    help="Event PajakMu dengan urutan ini atau lebih lama sudah diterapkan dan diabaikan.")
    submitted_at = fields.Datetime(string="Dikirim ke DJP", readonly=True, copy=False)
    kode_approval = fields.Char(string="Kode persetujuan", readonly=True, copy=False)
    alasan_batal = fields.Char(string="Alasan batal", readonly=True, copy=False)
    asal_dokumen = fields.Selection(
        [("rekam", "Rekaman sendiri"), ("prepopulated", "Hasil tarik prepopulated DJP")], string="Asal dokumen",
        readonly=True, copy=False,
        help="Hanya dokumen masukan hasil tarik prepopulated DJP yang pengkreditannya dikonfirmasi lewat API. Kosong: "
             "belum diketahui (PajakMu lama), PajakMu yang memutuskan saat Pengkreditan.")
    status_kredit = fields.Selection([("CREDITED", "Dikreditkan"), ("UNCREDITED", "Tidak dikreditkan"),
                                      ("INVALID", "Invalid")], string="Pengkreditan", readonly=True, copy=False)
    kredit_proses = fields.Selection([("PROSES", "Dikonfirmasi ke DJP"), ("GAGAL", "Gagal dikonfirmasi")],
                                     string="Konfirmasi pengkreditan", readonly=True, copy=False)
    alasan_kredit = fields.Char(string="Alasan tidak dikreditkan", readonly=True, copy=False)
    masa_kredit = fields.Integer(string="Masa kredit", readonly=True, copy=False)
    tahun_kredit = fields.Integer(string="Tahun kredit", readonly=True, copy=False)
    pdf_attachment_id = fields.Many2one("ir.attachment", string="PDF Coretax", readonly=True, copy=False,
                                        ondelete="set null")

    # ── isian formulir (bentuk dialog PajakMu) ─────────────────────────
    # Kolom di atas tetap sumber datanya. Kolom berikut hanya cara mengisinya: Odoo tidak bisa menyaring pilihan
    # selection menurut kolom lain, jadi tiap jenis transaksi punya pilihan sendiri yang tampil bergantian di formulir.
    kd_keluaran = fields.Selection(DL_KD_KELUARAN, string="Jenis transaksi (keluaran)", compute="_compute_form_helpers",
                                   inverse="_inverse_kd_keluaran")
    detail_ekspor = fields.Selection(DL_DETAIL_EKSPOR, string="Detail transaksi (ekspor)", compute="_compute_form_helpers",
                                     inverse="_inverse_detail_ekspor")
    detail_penyerahan = fields.Selection(DL_DETAIL_PENYERAHAN, string="Detail transaksi (penyerahan)",
                                         compute="_compute_form_helpers", inverse="_inverse_detail_penyerahan")
    detail_impor = fields.Selection(DL_DETAIL_IMPOR, string="Detail transaksi (impor)", compute="_compute_form_helpers",
                                    inverse="_inverse_detail_impor")
    kode_dokumen_ekspor = fields.Selection(DL_KODE_EKSPOR, string="Kode dokumen (ekspor)", compute="_compute_form_helpers",
                                           inverse="_inverse_kode_dokumen_ekspor")
    kode_dokumen_penyerahan = fields.Selection(DL_KODE_PENYERAHAN, string="Kode dokumen (penyerahan)",
                                               compute="_compute_form_helpers",
                                               inverse="_inverse_kode_dokumen_penyerahan")
    keterangan_07 = fields.Selection(selection="_selection_keterangan_07", string="Keterangan tambahan (TD.00307)",
                                     compute="_compute_form_helpers", inverse="_inverse_keterangan_07")
    keterangan_08 = fields.Selection(selection="_selection_keterangan_08", string="Keterangan tambahan (TD.00308)",
                                     compute="_compute_form_helpers", inverse="_inverse_keterangan_08")
    luar_negeri = fields.Boolean(string="Lawan transaksi di luar negeri (NPWP 0000000000000000)",
                                 compute="_compute_form_helpers", inverse="_inverse_luar_negeri")
    pengganti = fields.Boolean(string="Dokumen pengganti (TD.00401)", compute="_compute_form_helpers",
                               inverse="_inverse_pengganti")
    masa_label = fields.Char(string="Masa pajak (teks)", compute="_compute_form_helpers")
    ppn_diubah = fields.Boolean(string="PPN diubah pengguna", default=False, copy=False,
                                help="PPN terisi otomatis dari DPP sampai pengguna mengubahnya.")

    def _compute_currency_id(self):
        # Nilai dari PajakMu/Coretax selalu Rupiah, apa pun mata uang perusahaan Odoo.
        self.currency_id = self.env.ref("base.IDR")

    @api.model
    def _selection_keterangan_07(self):
        # Keterangan tambahan TD.00307 = daftar faktur kode transaksi 07 (Reference Data Coretax, sama dengan PajakMu).
        return self.env["account.move"]._fields["l10n_id_coretax_add_info_07"]._description_selection(self.env)

    @api.model
    def _selection_keterangan_08(self):
        return self.env["account.move"]._fields["l10n_id_coretax_add_info_08"]._description_selection(self.env)

    @api.depends("detail_transaksi", "kd_transaksi", "kode_dokumen", "npwp_lawan", "fg_pengganti", "tanggal_dokumen",
                 "keterangan_tambahan")
    def _compute_form_helpers(self):
        ket07 = dict(self._selection_keterangan_07())
        ket08 = dict(self._selection_keterangan_08())
        for rec in self:
            # Kode di luar daftar (mis. diimpor dari PajakMu yang lebih baru) tetap tersimpan di keterangan_tambahan.
            ket = rec.keterangan_tambahan
            rec.keterangan_07 = ket if rec.detail_transaksi == "TD.00307" and ket in ket07 else False
            rec.keterangan_08 = ket if rec.detail_transaksi == "TD.00308" and ket in ket08 else False
            kd, detail, kode = rec.kd_transaksi, rec.detail_transaksi, rec.kode_dokumen
            rec.kd_keluaran = kd if kd in ("EXPORT", "DELIVERY") else False
            rec.detail_ekspor = detail if detail in dict(DL_DETAIL_EKSPOR) else False
            rec.detail_penyerahan = detail if detail in dict(DL_DETAIL_PENYERAHAN) else False
            rec.detail_impor = detail if detail in dict(DL_DETAIL_IMPOR) else False
            rec.kode_dokumen_ekspor = kode if kode in dict(DL_KODE_EKSPOR) else False
            rec.kode_dokumen_penyerahan = kode if kode in dict(DL_KODE_PENYERAHAN) else False
            rec.luar_negeri = npwp16(rec.npwp_lawan) == NPWP_FOREIGN
            rec.pengganti = rec.fg_pengganti == "TD.00401"
            day = rec.tanggal_dokumen
            rec.masa_label = f"{DL_BULAN[day.month - 1]} {day.year}" if day else "–"

    def _inverse_kd_keluaran(self):
        for rec in self.filtered("kd_keluaran"):
            rec.kd_transaksi = rec.kd_keluaran

    def _inverse_detail_ekspor(self):
        for rec in self.filtered("detail_ekspor"):
            rec.detail_transaksi = rec.detail_ekspor

    def _inverse_detail_penyerahan(self):
        for rec in self.filtered("detail_penyerahan"):
            rec.detail_transaksi = rec.detail_penyerahan

    def _inverse_detail_impor(self):
        for rec in self.filtered("detail_impor"):
            rec.detail_transaksi = rec.detail_impor

    def _inverse_kode_dokumen_ekspor(self):
        for rec in self.filtered("kode_dokumen_ekspor"):
            rec.kode_dokumen = rec.kode_dokumen_ekspor

    def _inverse_kode_dokumen_penyerahan(self):
        for rec in self.filtered("kode_dokumen_penyerahan"):
            rec.kode_dokumen = rec.kode_dokumen_penyerahan

    def _inverse_keterangan_07(self):
        for rec in self.filtered(lambda r: r.detail_transaksi == "TD.00307" and r.keterangan_07):
            rec.keterangan_tambahan = rec.keterangan_07

    def _inverse_keterangan_08(self):
        for rec in self.filtered(lambda r: r.detail_transaksi == "TD.00308" and r.keterangan_08):
            rec.keterangan_tambahan = rec.keterangan_08

    @api.onchange("keterangan_07", "keterangan_08")
    def _onchange_keterangan_form(self):
        ket = {"TD.00307": self.keterangan_07, "TD.00308": self.keterangan_08}.get(self.detail_transaksi)
        if ket:
            self.keterangan_tambahan = ket

    def _inverse_luar_negeri(self):
        for rec in self:
            if rec.luar_negeri:
                rec.npwp_lawan = NPWP_FOREIGN
            elif npwp16(rec.npwp_lawan) == NPWP_FOREIGN:
                rec.npwp_lawan = False

    def _inverse_pengganti(self):
        for rec in self:
            rec.fg_pengganti = "TD.00401" if rec.pengganti else "TD.00400"

    @api.depends("nomor_dokumen")
    def _compute_name(self):
        for rec in self:
            rec.name = rec.nomor_dokumen or _("Dokumen lain")

    @api.depends("detail_transaksi")
    def _compute_kd_transaksi(self):
        # Jenis transaksi dapat dipilih lebih dulu (formulir); setelah detail dipilih, jenisnya selalu mengikuti detail.
        for rec in self:
            rec.kd_transaksi = DL_KD_BY_DETAIL.get(rec.detail_transaksi) or rec.kd_transaksi or False

    # Dua metode terpisah: bila hanya salah satunya diisi saat membuat dokumen, yang lain tetap dihitung dari tanggal.
    @api.depends("tanggal_dokumen")
    def _compute_masa_pajak(self):
        for rec in self:
            rec.masa_pajak = rec.tanggal_dokumen.month if rec.tanggal_dokumen else (rec.masa_pajak or 0)

    @api.depends("tanggal_dokumen")
    def _compute_tahun_pajak(self):
        for rec in self:
            rec.tahun_pajak = rec.tanggal_dokumen.year if rec.tanggal_dokumen else (rec.tahun_pajak or 0)

    @api.depends("objek_ids.dpp", "objek_ids.ppn", "objek_ids.ppnbm", "kd_transaksi")
    def _compute_totals(self):
        for rec in self:
            if rec.kd_transaksi == "EXPORT":
                # Ekspor tidak terutang PPN (PajakMu mengirim jumlahPpn 0); kolomnya baca-saja di formulir.
                rec.jumlah_dpp = sum(rec.objek_ids.mapped("dpp")) if rec.objek_ids else (rec.jumlah_dpp or 0)
                rec.jumlah_ppn = 0
                rec.jumlah_ppnbm = sum(rec.objek_ids.mapped("ppnbm")) if rec.objek_ids else (rec.jumlah_ppnbm or 0)
            elif rec.objek_ids:
                rec.jumlah_dpp = sum(rec.objek_ids.mapped("dpp"))
                rec.jumlah_ppn = sum(rec.objek_ids.mapped("ppn"))
                rec.jumlah_ppnbm = sum(rec.objek_ids.mapped("ppnbm"))
            else:
                rec.jumlah_dpp = rec.jumlah_dpp or 0
                rec.jumlah_ppn = rec.jumlah_ppn or 0
                rec.jumlah_ppnbm = rec.jumlah_ppnbm or 0

    def _apply_jenis(self, kd):
        """Ganti jenis transaksi: detail dan kode dokumen kembali ke pilihan awalnya (seperti PajakMu), barang/jasa dan
        keterangan tambahan dikosongkan, PPN ekspor 0. Kode bawaan aturan DJP detail lama (mis. OSD.00605 TD.00313) tidak
        terbawa ke detail baru."""
        previous = DL_ATURAN_DETAIL.get(self.detail_transaksi, {})
        self.kd_transaksi = kd
        self.detail_transaksi = DL_DETAIL_AWAL[kd]
        self.kode_dokumen = DL_KODE_AWAL.get(kd, False)
        self._apply_detail_codes(previous)
        self.keterangan_tambahan = False
        self.objek_ids = [fields.Command.clear()]
        if kd == "EXPORT":
            self.jumlah_ppn = 0
        elif not (self._origin or self.ppn_diubah):
            self.jumlah_ppn = ppn_otomatis(self.jumlah_dpp)

    @api.onchange("sisi")
    def _onchange_sisi(self):
        kd = DL_KD_BY_DETAIL.get(self.detail_transaksi)
        if not kd or DL_SISI_BY_KD[kd] != self.sisi:
            self._apply_jenis("IMPORT" if self.sisi == "masukan" else "EXPORT")

    @api.onchange("kd_keluaran")
    def _onchange_kd_keluaran(self):
        if self.kd_keluaran and self.kd_keluaran != self.kd_transaksi:
            self._apply_jenis(self.kd_keluaran)

    @api.onchange("detail_ekspor", "detail_penyerahan", "detail_impor")
    def _onchange_detail_form(self):
        detail = {"EXPORT": self.detail_ekspor, "DELIVERY": self.detail_penyerahan,
                  "IMPORT": self.detail_impor}.get(self.kd_transaksi)
        if detail and detail != self.detail_transaksi:
            previous = DL_ATURAN_DETAIL.get(self.detail_transaksi, {})
            self.detail_transaksi = detail
            self.keterangan_tambahan = False
            if detail not in DL_DETAIL_WAJIB_OBJEK:
                self.objek_ids = [fields.Command.clear()]
            self._apply_detail_codes(previous)

    def _apply_detail_codes(self, previous=None):
        """Kode dokumen dan dokumen transaksi mengikuti aturan DJP detail transaksi (DL_ATURAN_DETAIL). Detail tanpa
        aturan: kode yang tidak berlaku kembali ke pilihan awal jenis transaksinya, dan dokumen transaksi bawaan detail
        sebelumnya dikosongkan supaya tidak terbawa."""
        rule = DL_ATURAN_DETAIL.get(self.detail_transaksi, {})
        kd = DL_KD_BY_DETAIL.get(self.detail_transaksi)
        if "kode_dokumen" in rule:
            self.kode_dokumen = rule["kode_dokumen"]
        elif self.kode_dokumen and self.kode_dokumen not in DL_KODE_BY_KD.get(kd, ()):
            self.kode_dokumen = DL_KODE_AWAL.get(kd, False)
        if rule.get("dokumen_transaksi"):
            self.dokumen_transaksi = rule["dokumen_transaksi"]
        elif previous and previous.get("dokumen_transaksi") == self.dokumen_transaksi:
            self.dokumen_transaksi = False

    @api.model
    def _vals_with_detail_codes(self, vals):
        """Isian buat dengan kode bawaan aturan DJP detailnya bila kodenya tidak diberikan."""
        rule = DL_ATURAN_DETAIL.get(vals.get("detail_transaksi"), {})
        defaults = {key: value for key, value in rule.items() if key not in vals}
        return {**vals, **defaults} if defaults else vals

    @api.onchange("kode_dokumen_ekspor", "kode_dokumen_penyerahan")
    def _onchange_kode_dokumen_form(self):
        if "kode_dokumen" in DL_ATURAN_DETAIL.get(self.detail_transaksi, {}):
            return  # kode tetap aturan DJP detail ini (mis. OSD.00701 untuk TD.00313)
        if self.kd_transaksi == "EXPORT":
            self.kode_dokumen = self.kode_dokumen_ekspor or False
        elif self.kd_transaksi == "DELIVERY":
            self.kode_dokumen = self.kode_dokumen_penyerahan or False

    @api.onchange("dokumen_transaksi")
    def _onchange_dokumen_transaksi(self):
        if self.dokumen_transaksi:
            self.dokumen_transaksi = self.dokumen_transaksi.strip().upper()

    @api.onchange("luar_negeri")
    def _onchange_luar_negeri(self):
        # Sakelar terhitung dari NPWP: memilih kontak dalam negeri mematikannya, dan NPWP kontak itu tidak boleh terhapus.
        if self.luar_negeri:
            self.npwp_lawan = NPWP_FOREIGN
        elif npwp16(self.npwp_lawan) == NPWP_FOREIGN:
            self.npwp_lawan = False

    @api.onchange("pengganti")
    def _onchange_pengganti(self):
        self.fg_pengganti = "TD.00401" if self.pengganti else "TD.00400"
        if not self.pengganti:
            self.nomor_dokumen_diganti = False
            self.tanggal_dokumen_diganti = False

    @api.onchange("jumlah_dpp")
    def _onchange_jumlah_dpp(self):
        if self.kd_transaksi == "EXPORT":
            self.jumlah_ppn = 0
        elif not (self._origin or self.ppn_diubah):
            self.jumlah_ppn = ppn_otomatis(self.jumlah_dpp)

    @api.onchange("jumlah_ppn")
    def _onchange_jumlah_ppn(self):
        # Hanya nilai yang berbeda dari hitungan otomatis yang dianggap diubah pengguna (PPN ekspor selalu 0, bukan ubahan).
        if self.kd_transaksi != "EXPORT":
            self.ppn_diubah = bool(self.jumlah_ppn != ppn_otomatis(self.jumlah_dpp))

    @api.onchange("partner_id")
    def _onchange_partner_id(self):
        """Isi data lawan transaksi dari kontak: NPWP 16 digit (luar negeri tanpa NPWP = 16 nol), nama, dan alamat."""
        for rec in self:
            partner = rec.partner_id
            if not partner:
                continue
            connection = self.env["coretax.connection"]._for_company(rec.company_id, raise_if_missing=False)
            identity = _digits(partner._coretax_identity(connection))
            foreign = partner.country_id and partner.country_id.code != "ID"
            rec.npwp_lawan = npwp16(identity) or (NPWP_FOREIGN if foreign else False)
            rec.nama_lawan = partner.name
            rec.alamat_lawan = partner._coretax_value("address", connection)

    def _assert_editable(self):
        for rec in self:
            if rec.state != "draft":
                raise UserError(_("Dokumen lain %s sudah dikirim ke DJP sehingga isiannya tidak bisa diubah. "
                                  "Batalkan dokumennya bila perlu.", rec.name))

    @api.model_create_multi
    def create(self, vals_list):
        # Dokumen yang dibuat di Odoo (formulir, impor) direkam sendiri; dokumen tarikan PajakMu membawa asalnya sendiri.
        return super().create([{"asal_dokumen": "rekam", **self._vals_with_detail_codes(vals)} for vals in vals_list])

    def write(self, vals):
        if CONTENT_FIELDS & vals.keys():
            self._assert_editable()
        remote = self.filtered("aksatax_id")
        if remote and (("sisi" in vals and any(rec.sisi != vals["sisi"] for rec in remote))
                       or ("company_id" in vals and any(rec.company_id.id != vals["company_id"] for rec in remote))):
            raise UserError(_("Sisi dan entitas pencatat dokumen yang sudah ada di PajakMu tidak bisa diubah. "
                              "Buat dokumen baru bila perlu."))
        return super().write(vals)

    def unlink(self):
        for rec in self:
            if rec.state != "draft":
                raise UserError(_("Dokumen lain %s sudah dikirim ke DJP sehingga tidak bisa dihapus. "
                                  "Batalkan dokumennya bila perlu.", rec.name))
        for rec in self.filtered("aksatax_id"):
            # Draf yang sudah dibuat di PajakMu ikut dihapus; yang sudah tidak ada di sana tidak menghalangi.
            client = self.env["coretax.connection"]._for_company(rec.company_id)._client(rec)
            try:
                client.delete_dokumen_lain(rec.aksatax_id)
            except AksaTaxError as exc:
                if exc.code != "NOT_FOUND":
                    raise UserError(_("Draf %(name)s tidak bisa dihapus di PajakMu, jadi tidak dihapus dari Odoo: %(message)s",
                                      name=rec.name, message=exc.full_message())) from exc
        return super().unlink()

    # ── isian ke PajakMu ──────────────────────────────────────────────
    def _idempotency_base(self):
        uuid = self.env["ir.config_parameter"].sudo().get_param("database.uuid", "odoo")
        return f"odoo-{uuid}-dokumen-lain-{self.id}-v{self.version}"

    def _payload(self):
        """Isi POST/PUT /dokumen-lain: kunci camelCase persis skema PajakMu (dokumenLainSchema)."""
        self.ensure_one()
        keluaran = self.sisi == "keluaran"
        payload = {
            "sisi": "KELUARAN" if keluaran else "MASUKAN",
            "kdTransaksi": self.kd_transaksi,
            "detailTransaksi": self.detail_transaksi,
        }
        if keluaran:
            payload["kodeDokumen"] = self.kode_dokumen or ""
            payload["dokumenTransaksi"] = (self.dokumen_transaksi or "").strip()
            if self.keterangan_tambahan:
                payload["keteranganTambahan"] = self.keterangan_tambahan.strip()
        payload.update({
            "fgPengganti": self.fg_pengganti or "TD.00400",
            "nomorDokumen": (self.nomor_dokumen or "").strip(),
            "tanggalDokumen": fields.Date.to_string(self.tanggal_dokumen),
            "masaPajak": self.masa_pajak,
            "tahunPajak": self.tahun_pajak,
        })
        # Referensi hanya untuk ekspor dan hanya bila diisi: DJP menolak referensi pada penyerahan dan impor
        # ("Referensi harus kosong."). Tidak pernah diisi otomatis.
        if self.kd_transaksi == "EXPORT" and (self.referensi or "").strip():
            payload["referensi"] = self.referensi.strip()[:100]
        if self.fg_pengganti == "TD.00401":
            payload["nomorDokumenDiganti"] = (self.nomor_dokumen_diganti or "").strip()
            payload["tanggalDokumenDiganti"] = fields.Date.to_string(self.tanggal_dokumen_diganti)
        if not keluaran and self.ref_doc:
            payload["refDoc"] = self.ref_doc.strip()
        payload.update({
            "npwpLawan": npwp16(self.npwp_lawan),
            "namaLawan": (self.nama_lawan or "").strip(),
        })
        if keluaran:
            payload["alamatLawan"] = (self.alamat_lawan or "").strip()
        payload.update({
            "jumlahDpp": round(self.jumlah_dpp, 2),
            "jumlahPpn": 0 if self.kd_transaksi == "EXPORT" else round(self.jumlah_ppn, 2),
            "jumlahPpnbm": round(self.jumlah_ppnbm, 2),
        })
        if keluaran:
            payload["objekFaktur"] = [line._payload() for line in self.objek_ids.sorted("sequence")]
        return payload

    def _check(self):
        """Pemeriksaan sebelum kirim: daftar (tingkat, pesan), tingkat "error" menghalangi kirim.
        Aturan lainnya diperiksa PajakMu dan Coretax; jawabannya ditampilkan apa adanya."""
        self.ensure_one()
        problems = []

        def error(message, *args):
            problems.append(("error", message % args if args else message))

        keluaran = self.sisi == "keluaran"
        if not (self.nomor_dokumen or "").strip():
            error(_("Nomor dokumen wajib diisi."))
        if not self.tanggal_dokumen:
            error(_("Tanggal dokumen wajib diisi."))
        elif self.tanggal_dokumen < DL_TANGGAL_MIN:
            error(_("Tanggal dokumen paling awal 1 Jan 2025 (awal Coretax)."))
        if not 1 <= (self.masa_pajak or 0) <= 12:
            error(_("Masa pajak harus 1 sampai 12."))
        if not 2020 <= (self.tahun_pajak or 0) <= 2100:
            error(_("Tahun pajak harus antara 2020 dan 2100."))
        detail = self.detail_transaksi
        kd = DL_KD_BY_DETAIL.get(detail)
        if not detail:
            error(_("Detail transaksi wajib dipilih."))
        elif kd and DL_SISI_BY_KD[kd] != self.sisi:
            error(_("Detail transaksi %(detail)s tidak berlaku untuk dokumen %(sisi)s.", detail=detail, sisi=self.sisi))
        if len(npwp16(self.npwp_lawan)) != 16:
            error(_("NPWP lawan transaksi harus 16 digit (isi 0000000000000000 untuk luar negeri)."))
        if not (self.nama_lawan or "").strip():
            error(_("Nama lawan transaksi wajib diisi."))
        if min(self.jumlah_dpp, self.jumlah_ppn, self.jumlah_ppnbm) < 0:
            error(_("Jumlah DPP, PPN, dan PPnBM tidak boleh negatif."))
        # DJP: "JumlahDpp tidak boleh memiliki angka di belakang koma atau titik" (uji DJP sandbox, 12 Des 2026).
        # PPN ekspor tidak dikirim (selalu 0), jadi tidak diperiksa.
        amounts = [(_("DPP"), self.jumlah_dpp), (_("PPnBM"), self.jumlah_ppnbm)]
        if self.kd_transaksi != "EXPORT":
            amounts.insert(1, (_("PPN"), self.jumlah_ppn))
        fractional = [label for label, value in amounts if abs((value or 0) - round(value or 0)) > 0.0001]
        if fractional:
            error(_("Jumlah %s harus rupiah bulat: DJP menolak angka di belakang koma. Bulatkan nilainya (atau harga "
                    "barang/jasa) lalu kirim lagi.", ", ".join(fractional)))
        if self.fg_pengganti == "TD.00401":
            if not (self.nomor_dokumen_diganti or "").strip():
                error(_("Nomor dokumen yang diganti wajib diisi untuk dokumen pengganti."))
            if not self.tanggal_dokumen_diganti:
                error(_("Tanggal dokumen yang diganti wajib diisi untuk dokumen pengganti."))
        if keluaran:
            self._check_keluaran(error, kd)
        elif self.objek_ids:
            error(_("Dokumen masukan tidak memakai barang/jasa. Barang/jasa hanya untuk keluaran TD.00312 dan TD.00313."))
        return problems

    # ── kirim ke DJP ──────────────────────────────────────────────────
    @staticmethod
    def _notification(message, kind="success", throttled=False, reload=False):
        action = {"type": "ir.actions.client", "tag": "display_notification",
                  "params": {"title": _("Dokumen Lain"), "message": message, "type": kind, "sticky": kind != "success",
                             "next": {"type": "ir.actions.client", "tag": "soft_reload"} if reload
                             else {"type": "ir.actions.act_window_close"}}}
        if throttled:
            action["throttled"] = True  # penanda untuk pengirim massal; klien web mengabaikannya
        return action

    def action_send(self):
        """Kirim ke DJP lewat PajakMu: buat draf (atau perbarui draf yang sudah ada) lalu kirim. Aturan Coretax
        diperiksa PajakMu; jawaban galatnya ditampilkan apa adanya dan dokumen tetap draft."""
        result = True
        for rec in self:
            if rec.state != "draft":
                raise UserError(_("Dokumen lain %s tidak bisa dikirim pada status ini.", rec.name))
            errors = [message for level, message in rec._check() if level == "error"]
            if errors:
                raise UserError("\n".join(errors))
            result = rec._send_to_pajakmu()
        return result

    def _send_many(self):
        """Kirim draf satu per satu, masing-masing dalam savepoint sendiri (gagal satu tidak menghentikan yang lain).
        Paling banyak SEND_BATCH dokumen sekali jalan; berhenti saat PajakMu membatasi permintaan atau setelah
        MAX_CONSECUTIVE_FAILURES kegagalan beruntun. Hasil: daftar (dokumen, "sent" | "failed" | "waiting", pesan)."""
        results, failures, stop = [], 0, None
        for index, doc in enumerate(self):
            if stop or index >= SEND_BATCH:
                results.append((doc, "waiting", stop or _(
                    "Dikirim paling banyak %s dokumen sekali jalan. Kirim sisanya dari daftar (Kirim terpilih).", SEND_BATCH)))
                continue
            status, message = doc._send_quietly()
            results.append((doc, status, message))
            if status == "sent":
                failures = 0
            elif status == "throttled":
                results[-1] = (doc, "failed", message)
                stop = _("PajakMu sedang membatasi permintaan; pengiriman dihentikan. Kirim sisanya sebentar lagi dari daftar.")
            else:
                failures += 1
                if failures >= MAX_CONSECUTIVE_FAILURES:
                    stop = _("Pengiriman dihentikan setelah %s kegagalan beruntun. Periksa galatnya, lalu kirim sisanya "
                             "dari daftar.", MAX_CONSECUTIVE_FAILURES)
        return results

    def _send_quietly(self):
        """(status, pesan) satu dokumen: "sent", "failed", atau "throttled" (PajakMu membatasi permintaan)."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                result = self.action_send()
        except DokumenLainThrottled as exc:
            return "throttled", exc.args[0]
        except UserError as exc:
            return "failed", exc.args[0] if exc.args else str(exc)
        if result.get("throttled"):
            return "throttled", self.last_error or _("PajakMu sedang membatasi permintaan.")
        if self.state == "draft":
            return "failed", self.last_error or _("tanpa keterangan")
        return "sent", None

    def action_send_selected(self):
        """Kirim draf terpilih dari daftar (paling banyak SEND_BATCH sekali jalan)."""
        drafts = self.filtered(lambda rec: rec.state == "draft")
        if not drafts:
            raise UserError(_("Pilih dokumen lain berstatus Draft untuk dikirim."))
        results = drafts._send_many()
        sent = sum(1 for _doc, status, _message in results if status == "sent")
        message = _("%(sent)s dari %(total)s dokumen dikirim ke DJP.", sent=sent, total=len(drafts))
        problems = [f"{doc.nomor_dokumen}: {text}" for doc, status, text in results if status != "sent"]
        if problems:
            message += "\n" + "\n".join(problems[:5]) + ("\n..." if len(problems) > 5 else "")
        return self._notification(message, "success" if sent == len(drafts) else "warning", reload=True)

    @api.model
    def _cron_send_queued(self):
        """Kirim draf yang diantrekan impor "Langsung kirim ke DJP", satu per satu di luar transaksi impor. Tiap dokumen
        disimpan sendiri (commit), jadi cron yang terhenti tidak mengulang kiriman yang sudah selesai; hasilnya tercatat
        di dokumen (terkirim, atau tetap draf dengan keterangannya). Saat PajakMu membatasi permintaan, sisanya tetap
        antre untuk putaran berikutnya. Setelah MAX_CONSECUTIVE_FAILURES kegagalan beruntun, sisanya dilepas dari antrean
        dan dikirim dari daftar (sama dengan kirim massal)."""
        queued = self.sudo().search([("send_queued", "=", True)], order="id")
        failures, stop = 0, None
        for index, doc in enumerate(queued, 1):
            vals = {"send_queued": False}
            if doc.state == "draft" and stop:
                vals["last_error"] = stop
            elif doc.state == "draft":
                try:
                    status, message = doc._send_quietly()
                except DB_CONCURRENCY_ERRORS:
                    # bentrok database: Odoo mengulang seluruh job; kunci idempotensi yang sama membuat PajakMu memutar
                    # ulang jawabannya, jadi dokumen yang mungkin sudah di DJP tetap tertaut (tidak ditelan sebagai gagal)
                    raise
                except Exception as exc:  # noqa: BLE001 - satu dokumen bermasalah tidak boleh menahan antrean
                    _logger.exception("Mengirim dokumen lain %s dari antrean gagal", doc.id)
                    status, message = "failed", _("Galat tak terduga: %s", exc)
                if status == "throttled":
                    # dokumen ini dan sisanya tetap antre; sisa 0 supaya cron tidak segera diulang selama dibatasi
                    self.env["ir.cron"]._commit_progress(remaining=0)
                    return
                if status == "sent":
                    failures = 0
                else:
                    failures += 1
                    vals["last_error"] = message
                    if failures >= MAX_CONSECUTIVE_FAILURES:
                        stop = _("Belum dikirim: pengiriman dihentikan setelah %s kegagalan beruntun. Periksa galatnya, "
                                 "lalu kirim dari daftar.", MAX_CONSECUTIVE_FAILURES)
            doc.write(vals)
            if self.env["ir.cron"]._commit_progress(1, remaining=len(queued) - index) < SEND_CRON_MIN_TIME:
                break

    def _create_remote(self, client, base):
        """POST draf. Bila PajakMu menjawab nomor sudah dipakai atau kunci idempotensi beda, draf yatim dari jawaban
        buat yang hilang diadopsi (id-nya dipakai; isinya diperbarui lewat PUT). Hasil: True bila diadopsi."""
        try:
            data = client.create_dokumen_lain(self._payload(), f"{base}-buat")
        except AksaTaxError as exc:
            orphan = self._find_orphan(client) if exc.code in ORPHAN_CODES else None
            if not orphan:
                raise
            self.write({"aksatax_id": orphan, "asal_dokumen": "rekam"})
            return True
        # dibuat dari Odoo = rekaman sendiri di PajakMu (juga dokumen tarikan yang tautannya dilepas lalu dikirim ulang)
        self.write({"aksatax_id": data.get("id"), "asal_dokumen": "rekam"})
        return False

    def _find_orphan(self, client):
        """Id draf di PajakMu dengan nomor dan detail transaksi yang sama dengan dokumen ini, atau None. Nomor dokumen unik
        di DJP; referensi tidak lagi diisi otomatis, jadi draf yatim dikenali dari nomornya. Draf dengan referensi lain
        (bukan isian dokumen ini atau referensi otomatis lama) dibuat di tempat lain dan tidak diadopsi."""
        self.ensure_one()
        payload = self._payload()
        own = {"", payload.get("referensi") or "", DL_REFERENSI_LAMA % self.id}
        listing = client.list_dokumen_lain(
            limit=200, status="DRAFT", sisi=payload["sisi"], masa=payload["masaPajak"], tahun=payload["tahunPajak"])
        for row in listing.get("data") or []:
            if (row.get("nomorDokumen") == payload["nomorDokumen"]
                    and row.get("detailTransaksi") in (None, payload["detailTransaksi"])
                    and (row.get("referensi") or "") in own):
                return row.get("id")
        return None

    def _send_to_pajakmu(self):
        self.ensure_one()
        client = self.env["coretax.connection"]._for_company(self.company_id)._client(self)
        base = self._idempotency_base()
        step = "buat" if not self.aksatax_id else "ubah"
        try:
            if not self.aksatax_id:
                if self._create_remote(client, base):
                    step = "ubah"
                    client.update_dokumen_lain(self.aksatax_id, self._payload())
            else:
                client.update_dokumen_lain(self.aksatax_id, self._payload())
            step = "kirim"
            sent = client.send_dokumen_lain(self.aksatax_id, f"{base}-kirim-{self.send_attempt + 1}")
        except AksaTaxError as exc:
            return self._send_failed(exc, step, client)
        now = fields.Datetime.now()
        self.write({"state": DL_STATES.get((sent.get("status") or "").upper(), "submitted"),
                    "send_attempt": self.send_attempt + 1, "last_error": False, "last_sync": now, "submitted_at": now})
        self.message_post(body=_("Dokumen lain %s dikirim ke DJP.", self.nomor_dokumen))
        return self._notification(_("Dokumen lain %s dikirim ke DJP. Statusnya diperbarui otomatis.", self.nomor_dokumen))

    def _send_failed(self, exc, step, client):
        self.ensure_one()
        if step == "buat" and exc.code in ("NOT_SUPPORTED", "NOT_FOUND"):
            raise UserError(_(OLD_PAJAKMU_MESSAGE)) from exc
        if step == "buat" and exc.code == "RATE_LIMITED":
            raise DokumenLainThrottled(_("PajakMu sedang membatasi permintaan. Coba lagi sebentar lagi. %s", exc.user_message)) from exc
        if exc.code == "NOT_FOUND":
            self._mark_not_found()
            return self._notification(_(NOT_FOUND_MESSAGE), "danger")
        if step == "ubah" and exc.status == 409:
            # Draf di PajakMu sudah bukan draft (mis. jawaban kirim sebelumnya hilang): ikuti status sebenarnya.
            try:
                self._apply_remote(client.get_dokumen_lain(self.aksatax_id))
                return self._notification(_("Dokumen lain %s sudah diproses PajakMu; statusnya diperbarui.", self.nomor_dokumen))
            except AksaTaxError:
                pass
        vals = {"last_error": exc.full_message(), "last_sync": fields.Datetime.now()}
        if exc.code not in TRANSIENT_CODES:
            # Isi berbeda tidak boleh memakai kunci idempotensi lama.
            vals["version" if step == "buat" else "send_attempt"] = (self.version if step == "buat" else self.send_attempt) + 1
        self.write(vals)
        self.message_post(body=_("Dokumen lain %(nomor)s belum terkirim: %(message)s", nomor=self.nomor_dokumen,
                                 message=exc.user_message))
        return self._notification(exc.full_message(), "danger", throttled=exc.code == "RATE_LIMITED")

    def _mark_not_found(self):
        """PajakMu tidak menemukan dokumen ini. Draf menjadi draf baru tanpa ID PajakMu (dibuat ulang saat dikirim).
        Dokumen yang sudah dikirim tetap pada status dan ID-nya, ditandai NOT_FOUND dan dilewati putaran sinkron sampai
        ditemukan lagi (Perbarui status) atau tautannya dilepas (`action_coretax_release_link`)."""
        self.ensure_one()
        now = fields.Datetime.now()
        if self.state == "draft":
            self.write({"aksatax_id": False, "version": self.version + 1, "send_attempt": 0,
                        "last_error": _(NOT_FOUND_MESSAGE), "error_code": False, "last_sync": now})
            return
        first = self.error_code != "NOT_FOUND"
        self.write({"last_error": _(NOT_FOUND_SENT_MESSAGE), "error_code": "NOT_FOUND", "last_sync": now})
        if first:
            self.message_post(body=_("Dokumen lain %(nomor)s: %(message)s", nomor=self.nomor_dokumen, message=self.last_error))

    def action_coretax_release_link(self):
        """Lepas tautan PajakMu dokumen yang tidak ditemukan di PajakMu (Administrator Coretax saja): dokumen kembali ke
        draft tanpa ID PajakMu sehingga bisa diperbaiki dan dikirim ulang. PajakMu dan DJP tidak dihubungi."""
        if not self.env.user.has_group(MANAGER_GROUP):
            raise AccessError(_("Hanya Administrator Coretax yang boleh melepas tautan PajakMu."))
        for rec in self:
            if rec.error_code != "NOT_FOUND":
                raise UserError(_("Tautan PajakMu dokumen lain %s hanya bisa dilepas bila dokumennya tidak ditemukan di "
                                  "PajakMu.", rec.name))
        labels = dict(DL_STATE_LABELS)
        for rec in self:
            old_id, old_state = rec.aksatax_id, labels[rec.state]
            rec.write({"state": "draft", "aksatax_id": False, "version": rec.version + 1, "send_attempt": 0,
                       "error_code": False, "last_error": False, "last_sync": fields.Datetime.now()})
            rec.message_post(body=_("Tautan PajakMu %(id)s dilepas oleh %(user)s; dokumen kembali ke draft dari status "
                                    "%(state)s. Pastikan dokumen ini tidak ada di DJP sebelum mengirim ulang.",
                                    id=old_id, user=self.env.user.name, state=old_state))
        return True

    # ── pembaruan dari PajakMu ────────────────────────────────────────
    def _remote_get(self, client):
        self.ensure_one()
        return client.get_dokumen_lain(self.aksatax_id)

    def _refresh_interval(self):
        """Jeda sebelum dokumen ini dicek ulang ke PajakMu: rapat saat baru dikirim, merenggang seiring umur."""
        self.ensure_one()
        age = fields.Datetime.now() - (self.submitted_at or self.create_date or fields.Datetime.now())
        if age < timedelta(minutes=10):
            return timedelta(seconds=60)
        if age < timedelta(hours=1):
            return timedelta(minutes=5)
        return timedelta(minutes=15)

    def _refresh_due(self):
        self.ensure_one()
        return not self.last_sync or fields.Datetime.now() - self.last_sync >= self._refresh_interval()

    def _apply_event(self, event, connection):
        """Event dokumen_lain.* (webhook / polling). Isi event ringkas, jadi dokumen dibaca ulang dari PajakMu; bila
        pembacaan gagal, status dari event tetap dicatat dan rinciannya menyusul di putaran sinkron berikutnya."""
        self.ensure_one()
        if event.get("type") == "dokumen_lain.pdf_ready":
            self._apply_pdf_ready(connection)
            return
        data = event.get("data") or {}
        try:
            remote = self._remote_get(connection._client(self))
        except AksaTaxError as exc:
            if exc.code == "NOT_FOUND":
                self._mark_not_found()
                return
            status = (data.get("status") or "").upper() or {
                "dokumen_lain.approved": "APPROVED", "dokumen_lain.rejected": "REJECTED",
                "dokumen_lain.cancelled": "CANCELLED"}.get(event.get("type"), "")
            remote = {"status": status}
            if data.get("alasan"):
                remote["lastError"] = data["alasan"]
        self._apply_remote(remote)

    def _apply_pdf_ready(self, connection):
        """Event dokumen_lain.pdf_ready: PDF Coretax terbit belakangan (bisa berjam-jam sesudah disetujui DJP) dan langsung
        disimpan sebagai lampiran. Dokumen yang di Odoo belum tercatat disetujui dibaca ulang dulu. PDF yang sudah tersimpan
        dibiarkan; gagal mengambil tidak menghentikan sinkron (PDF tetap bisa diunduh lewat tombol Unduh PDF)."""
        self.ensure_one()
        self.write({"last_sync": fields.Datetime.now()})
        if self.pdf_attachment_id.exists() or not self.aksatax_id:
            return
        client = connection._client(self)
        try:
            if self.state != "approved":
                try:
                    self._apply_remote(self._remote_get(client))
                except AksaTaxError as exc:
                    if exc.code != "NOT_FOUND":
                        raise
                    self._mark_not_found()
                    return
            if self.state != "approved":
                return
            self._store_pdf(client)
        except (AksaTaxError, UserError) as exc:
            _logger.warning("PDF dokumen lain %s belum tersimpan: %s", self.id, exc.args[0] if exc.args else exc)
            return
        message = _("PDF dokumen lain %s siap diunduh.", self.nomor_dokumen or self.display_name)
        self.message_post(body=message)
        self._notify_responsible(message)

    def _apply_remote(self, data):
        """Isi dari bentuk `publicDokumenLain` PajakMu."""
        self.ensure_one()
        old = self.state
        vals = {"last_sync": fields.Datetime.now()}
        state = DL_STATES.get((data.get("status") or "").upper())
        if state:
            vals["state"] = state
        if data.get("id"):
            vals["aksatax_id"] = data["id"]
            vals["error_code"] = False  # ditemukan lagi di PajakMu
        if "prepopulated" in data:
            vals["asal_dokumen"] = self._asal_dari(data)
        for key, name in (("kodeApproval", "kode_approval"), ("alasanBatal", "alasan_batal"),
                          ("statusKredit", "status_kredit"), ("masaKredit", "masa_kredit"),
                          ("tahunKredit", "tahun_kredit"), ("kreditProses", "kredit_proses"),
                          ("alasanKredit", "alasan_kredit")):
            if key in data:
                vals[name] = data.get(key) or False
        if "lastError" in data:
            vals["last_error"] = data.get("lastError") or False
        elif state and state != "rejected":
            vals["last_error"] = False
        self.write(vals)
        if state and state != old:
            self._after_state_change(old)

    def _after_state_change(self, old):
        """Catat hasil di chatter dan beri tahu pembuat dokumen."""
        self.ensure_one()
        nomor = self.nomor_dokumen
        reason = re.sub(r"^Pembatalan ditolak:\s*", "", self.last_error or "").strip().rstrip(".")
        kind = "success"
        if self.state == "approved" and old == "cancel_requested":
            body = _("Pembatalan dokumen lain %(nomor)s tidak berhasil: %(reason)s. Dokumen tetap berlaku.",
                     nomor=nomor, reason=reason or _("tanpa keterangan"))
            kind = "warning"
        elif self.state == "approved":
            body = _("Dokumen lain %s disetujui DJP.", nomor)
        elif self.state == "rejected":
            body = _("Dokumen lain %(nomor)s ditolak DJP: %(reason)s.", nomor=nomor, reason=reason or _("tanpa keterangan"))
            kind = "danger"
        elif self.state == "cancelled":
            body = _("Dokumen lain %s dibatalkan.", nomor)
        elif self.state == "draft" and old == "submitted":
            body = _("Dokumen lain %(nomor)s kembali ke draft: %(reason)s. Perbaiki lalu kirim lagi.",
                     nomor=nomor, reason=reason or _("tanpa keterangan"))
            kind = "warning"
        else:
            return
        self.message_post(body=body)
        if self.state in ("approved", "rejected"):
            self._notify_responsible(body, kind)

    def _notify_responsible(self, message, kind="success"):
        """Notifikasi singkat ke pembuat dokumen. Tidak pernah melempar galat."""
        self.ensure_one()
        user = self.create_uid
        if not user or user == self.env.ref("base.user_root"):
            return
        try:
            self.env["bus.bus"]._sendone(user.partner_id, "simple_notification", {
                "title": _("Dokumen Lain %s", self.display_name), "message": message, "type": kind, "sticky": False})
        except Exception:  # noqa: BLE001 - notifikasi tidak boleh menggagalkan sinkronisasi
            _logger.warning("Notifikasi dokumen lain %s gagal dikirim", self.id, exc_info=True)

    # ── tarik masukan dan kredit ──────────────────────────────────────
    @api.model
    def _asal_dari(self, data):
        """Asal dokumen dari kunci `prepopulated` PajakMu; PajakMu lama tanpa kunci itu: belum diketahui (False)."""
        if "prepopulated" not in data or data["prepopulated"] is None:
            return False
        return "prepopulated" if data["prepopulated"] else "rekam"

    @api.model
    def _masukan_vals(self, row, company):
        """Isian dokumen lain masukan (sudah disetujui) dari bentuk `publicDokumenLain` PajakMu."""
        def date(key):
            return fields.Date.to_date((row.get(key) or "")[:10] or False)

        return {
            "company_id": company.id, "aksatax_id": row["id"], "sisi": "masukan", "state": "approved",
            "detail_transaksi": row.get("detailTransaksi"), "nomor_dokumen": row.get("nomorDokumen"),
            "tanggal_dokumen": date("tanggalDokumen"), "masa_pajak": row.get("masaPajak"),
            "tahun_pajak": row.get("tahunPajak"), "fg_pengganti": row.get("fgPengganti") or "TD.00400",
            "nomor_dokumen_diganti": row.get("nomorDokumenDiganti"), "tanggal_dokumen_diganti": date("tanggalDokumenDiganti"),
            "referensi": row.get("referensi"), "ref_doc": row.get("refDoc"), "npwp_lawan": row.get("npwpLawan"),
            "nama_lawan": row.get("namaLawan"), "jumlah_dpp": row.get("jumlahDpp") or 0,
            "jumlah_ppn": row.get("jumlahPpn") or 0, "jumlah_ppnbm": row.get("jumlahPpnbm") or 0,
            "kode_approval": row.get("kodeApproval"), "status_kredit": row.get("statusKredit") or False,
            "masa_kredit": row.get("masaKredit") or 0, "tahun_kredit": row.get("tahunKredit") or 0,
            "kredit_proses": row.get("kreditProses") or False, "alasan_kredit": row.get("alasanKredit"),
            "asal_dokumen": self._asal_dari(row), "last_sync": fields.Datetime.now(),
        }

    @api.model
    def _pull_masukan(self, connection, masa=None, tahun=None):
        """Tarik dokumen lain masukan yang sudah disetujui dari PajakMu (hasil tarikan DJP atau dibuat di PajakMu): yang
        belum ada dibuat di Odoo, yang sudah ada diperbarui (status pengkreditan). Hasil: jumlah dokumen yang dibaca."""
        company = connection.company_id
        client = connection._client()
        filters = {"sisi": "MASUKAN", "status": "APPROVED",
                   **{key: value for key, value in (("masa", masa), ("tahun", tahun)) if value}}
        known = {rec.aksatax_id: rec for rec in self.sudo().search(
            [("company_id", "=", company.id), ("aksatax_id", "!=", False)])}
        count = 0
        for number in range(1, PULL_MAX_PAGES + 1):
            try:
                result = client.list_dokumen_lain(limit=PULL_PAGE, page=number, **filters)
            except AksaTaxError as exc:
                if exc.code in ("NOT_SUPPORTED", "NOT_FOUND"):
                    raise UserError(_(OLD_PAJAKMU_MESSAGE)) from exc
                raise UserError(exc.full_message()) from exc
            rows = result.get("data") or []
            for row in rows:
                if (row.get("sisi") or "").upper() != "MASUKAN" or not row.get("id"):
                    continue
                rec = known.get(row["id"])
                if rec:
                    rec._apply_remote(row)
                else:
                    known[row["id"]] = self.sudo().create(self._masukan_vals(row, company))
                count += 1
            if len(rows) < PULL_PAGE:
                break
        else:
            return SyncCount(count, truncated=True)  # halaman terakhir masih penuh: daftarnya mungkin lebih panjang
        return SyncCount(count)

    def _kredit_rekam_message(self):
        return _("Dokumen lain masukan %s direkam sendiri, bukan hasil tarik prepopulated DJP, jadi pengkreditannya tidak "
                 "perlu dikonfirmasi lewat API: PajakMu menghitungnya di SPT Masa PPN masa pajak dokumen ini.",
                 self.nomor_dokumen)

    def action_open_credit_wizard(self):
        self.ensure_one()
        if self.sisi != "masukan" or self.state != "approved":
            raise UserError(_("Pengkreditan hanya untuk dokumen lain masukan yang sudah disetujui DJP."))
        if self.asal_dokumen == "rekam":
            raise UserError(self._kredit_rekam_message())
        return {
            "type": "ir.actions.act_window", "name": _("Pengkreditan dokumen lain"),
            "res_model": "coretax.dokumen.lain.credit.wizard", "view_mode": "form", "target": "new",
            "context": {"default_dokumen_id": self.id},
        }

    # ── batalkan dan PDF ──────────────────────────────────────────────
    def action_open_cancel_wizard(self):
        self.ensure_one()
        if self.state != "approved":
            raise UserError(_("Hanya dokumen lain yang sudah disetujui DJP yang bisa dibatalkan."))
        return {
            "type": "ir.actions.act_window", "name": _("Batalkan dokumen lain"),
            "res_model": "coretax.dokumen.lain.cancel.wizard", "view_mode": "form", "target": "new",
            "context": {"default_dokumen_id": self.id},
        }

    def _store_pdf(self, client):
        """Ambil PDF resmi dari PajakMu dan simpan sebagai satu lampiran dokumen (ditimpa bila diambil ulang)."""
        self.ensure_one()
        try:
            content = client.dokumen_lain_pdf(self.aksatax_id)
        except AksaTaxError as exc:
            if exc.code == "PDF_NOT_AVAILABLE":
                raise UserError(_("PDF belum tersedia dari Coretax, coba lagi sebentar lagi.")) from exc
            raise UserError(exc.full_message()) from exc
        if not content:
            raise UserError(_("PDF dari PajakMu kosong. Coba lagi nanti atau periksa dokumennya di PajakMu."))
        if not content.startswith(b"%PDF-"):
            raise UserError(_("Berkas dari PajakMu bukan PDF. Coba lagi nanti atau unduh dari PajakMu."))
        name = f"Dokumen Lain {self.nomor_dokumen or self.aksatax_id}.pdf"
        # Pengguna sudah lolos hak akses dokumen ini; lampiran milik dokumen, jadi ditulis sebagai sudo.
        Attachment = self.env["ir.attachment"].sudo()
        attachment = self.pdf_attachment_id.sudo() if self.pdf_attachment_id.exists() else Attachment.search([
            ("res_model", "=", self._name), ("res_id", "=", self.id), ("name", "=", name)], limit=1)
        if attachment:
            attachment.write({"name": name, "raw": content, "mimetype": "application/pdf"})
        else:
            attachment = Attachment.create({"name": name, "raw": content, "mimetype": "application/pdf",
                                            "res_model": self._name, "res_id": self.id})
        self.write({"pdf_attachment_id": attachment.id})
        return attachment

    def action_download_pdf(self):
        """Unduh PDF dokumen lain dari Coretax (hanya setelah disetujui DJP); selalu diambil ulang dari PajakMu."""
        self.ensure_one()
        if self.state != "approved" or not self.aksatax_id:
            raise UserError(_("PDF dokumen lain baru tersedia setelah disetujui DJP. Perbarui status lalu coba lagi."))
        client = self.env["coretax.connection"]._for_company(self.company_id)._client(self)
        attachment = self._store_pdf(client)
        return {"type": "ir.actions.act_url", "url": f"/web/content/{attachment.id}?download=true", "target": "self"}

    def action_refresh(self):
        """Perbarui status dari PajakMu. Dokumen yang menunggu DJP "disenggol" (periksa ke DJP sekarang); dokumen Ditolak juga,
        karena PajakMu memeriksa ulang ke Coretax: penolakan kiriman ulang bisa tercatat Ditolak padahal DJP menyetujui
        kiriman pertama (uji staging 14 Des 2026, INV.001)."""
        not_found = []
        for rec in self.filtered("aksatax_id"):
            client = self.env["coretax.connection"]._for_company(rec.company_id)._client(rec)
            try:
                if rec.state in ("submitted", "cancel_requested", "rejected"):
                    data = client.refresh_dokumen_lain(rec.aksatax_id)
                else:
                    data = rec._remote_get(client)
            except AksaTaxError as exc:
                if exc.code == "NOT_FOUND":
                    rec._mark_not_found()
                    not_found.append(rec.last_error)
                    continue
                raise UserError(exc.full_message()) from exc
            rec._apply_remote(data)
        if not_found:
            return self._notification("\n".join(dict.fromkeys(not_found)), "danger")
        return self._notification(_("Status dokumen lain diperbarui dari PajakMu."))

    def _check_keluaran(self, error, kd):
        detail = self.detail_transaksi
        if not (self.alamat_lawan or "").strip():
            error(_("Alamat lawan transaksi wajib diisi untuk dokumen keluaran."))
        if not re.fullmatch(r"OSD\.006\d{2}", (self.dokumen_transaksi or "").strip()):
            error(_("Dokumen transaksi harus berformat OSD.006xx, mis. OSD.00601."))
        rule = DL_ATURAN_DETAIL.get(detail, {})
        required_doc = rule.get("dokumen_transaksi")
        if required_doc and (self.dokumen_transaksi or "").strip() != required_doc:
            error(_("Dokumen transaksi untuk %(detail)s harus %(kode)s: DJP menolak kode lain.",
                    detail=detail, kode=required_doc))
        if "kode_dokumen" in rule:
            required = rule["kode_dokumen"]
            if not required and self.kode_dokumen:
                error(_("Kode dokumen untuk %(detail)s harus kosong: DJP menolaknya. Kosongkan Kode dokumen.",
                        detail=detail))
            elif required and self.kode_dokumen != required:
                error(_("Kode dokumen untuk %(detail)s harus %(kode)s.", detail=detail, kode=required))
        else:
            allowed = DL_KODE_BY_KD.get(kd, ())
            if self.kode_dokumen and self.kode_dokumen not in allowed:
                error(_("Kode dokumen %(kode)s tidak berlaku untuk transaksi %(kd)s.", kode=self.kode_dokumen, kd=kd))
            elif not self.kode_dokumen and kd == "EXPORT":
                error(_("Kode dokumen wajib diisi untuk ekspor (mis. OSD.00704 PEB)."))
        if detail in DL_DETAIL_WAJIB_KETERANGAN:
            if not self.keterangan_tambahan:
                error(_("Keterangan tambahan wajib diisi untuk %s.", detail))
        elif self.keterangan_tambahan:
            error(_("Keterangan tambahan hanya diisi untuk TD.00307 dan TD.00308."))
        if detail in DL_DETAIL_WAJIB_OBJEK and not self.objek_ids:
            error(_("Barang/jasa wajib diisi (minimal satu) untuk %s.", detail))
        elif detail not in DL_DETAIL_WAJIB_OBJEK and self.objek_ids:
            error(_("Barang/jasa hanya diisi untuk TD.00312 dan TD.00313."))
        for number, line in enumerate(self.objek_ids.sorted("sequence"), start=1):
            for message in line._check():
                error(_("Barang/jasa %(no)s: %(message)s", no=number, message=message))


class CoretaxDokumenLainObjek(models.Model):
    """Barang/jasa dokumen lain keluaran (TD.00312 dan TD.00313)."""

    _name = "coretax.dokumen.lain.objek"
    _description = "Barang/jasa Dokumen Lain Coretax"
    _order = "sequence, id"

    dokumen_id = fields.Many2one("coretax.dokumen.lain", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    currency_id = fields.Many2one(related="dokumen_id.currency_id")
    brg_jasa = fields.Selection([("goods", "Barang"), ("services", "Jasa")], string="Barang/Jasa", required=True,
                                default="goods")
    kd_brg_jasa_id = fields.Many2one("l10n_id_efaktur_coretax.product.code", string="Kode barang/jasa")
    nama = fields.Char(string="Nama barang/jasa")
    satuan_id = fields.Many2one("l10n_id_efaktur_coretax.uom.code", string="Satuan")
    harga_satuan = fields.Float(string="Harga satuan", digits=(16, 2))
    jumlah = fields.Float(string="Jumlah", digits=(16, 2), default=1)
    diskon = fields.Float(string="Diskon", digits=(16, 2))
    tarif_ppn = fields.Float(string="Tarif PPN (%)", digits=(16, 2))
    ppn = fields.Float(string="PPN", digits=(16, 2))
    tarif_ppnbm = fields.Float(string="Tarif PPnBM (%)", digits=(16, 2))
    ppnbm = fields.Float(string="PPnBM", digits=(16, 2))
    dpp = fields.Float(string="DPP", digits=(16, 2), compute="_compute_dpp", store=True)

    @api.depends("harga_satuan", "jumlah", "diskon")
    def _compute_dpp(self):
        for line in self:
            line.dpp = round(line.harga_satuan * line.jumlah - line.diskon, 2)

    @api.model_create_multi
    def create(self, vals_list):
        self.env["coretax.dokumen.lain"].browse([v["dokumen_id"] for v in vals_list if v.get("dokumen_id")])._assert_editable()
        for vals in vals_list:
            # Tanpa satuan (mis. impor dengan kolom Satuan kosong): satuan bawaan jenisnya, bukan Unit untuk semua.
            if "satuan_id" not in vals:
                vals["satuan_id"] = self._satuan_bawaan(vals.get("brg_jasa") or self._fields["brg_jasa"].default(self)).id
        return super().create(vals_list)

    def copy_data(self, default=None):
        # duplikat (mis. dokumen yang ditolak DJP karena satuan): satuan yang tidak cocok dengan jenisnya diganti
        vals_list = super().copy_data(default)
        for line, vals in zip(self, vals_list):
            if line.satuan_id and not _unit_fits(line.satuan_id.code, line.brg_jasa == "services"):
                vals["satuan_id"] = line._satuan_bawaan(line.brg_jasa).id
        return vals_list

    def write(self, vals):
        if vals.keys() - {"sequence"}:
            self.dokumen_id._assert_editable()
        result = super().write(vals)
        if "brg_jasa" in vals and "satuan_id" not in vals:
            self._fit_satuan_to_type()
        return result

    def unlink(self):
        self.dokumen_id._assert_editable()
        return super().unlink()

    @api.onchange("harga_satuan", "jumlah", "diskon", "tarif_ppn")
    def _onchange_ppn(self):
        for line in self:
            line.ppn = round((line.harga_satuan * line.jumlah - line.diskon) * line.tarif_ppn / 100, 2)

    @api.model
    def _kode_umum(self, brg_jasa):
        """Kode barang/jasa 000000 (umum) sesuai jenisnya."""
        xmlid = "product_code_000000_service" if brg_jasa == "services" else "product_code_000000_goods"
        return self.env.ref(f"l10n_id_efaktur_coretax.{xmlid}", raise_if_not_found=False)

    @api.model
    def _satuan_bawaan(self, brg_jasa):
        """Satuan baris baru menurut jenisnya, sama dengan baris faktur: barang Unit (UM.0018), jasa Lainnya (UM.0033)."""
        xmlid = UNIT_FOR_BOTH_XMLID if brg_jasa == "services" else UNIT_DEFAULT_XMLID
        return self.env.ref(xmlid, raise_if_not_found=False) or self.env["l10n_id_efaktur_coretax.uom.code"]

    def _fit_satuan_to_type(self):
        """Sesudah jenis berganti: satuan yang tidak cocok dengan jenis baru diganti satuan bawaannya; yang masih cocok
        (mis. Lainnya, UM.0033) tetap. Sama dengan baris faktur (account.move.line._coretax_fit_unit_to_type)."""
        for line in self:
            if line.satuan_id and not _unit_fits(line.satuan_id.code, line.brg_jasa == "services"):
                line.satuan_id = line._satuan_bawaan(line.brg_jasa)

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        brg_jasa = values.get("brg_jasa") or "goods"
        if "kd_brg_jasa_id" in fields_list and not values.get("kd_brg_jasa_id"):
            values["kd_brg_jasa_id"] = self._kode_umum(brg_jasa).id or False
        if "satuan_id" in fields_list and not values.get("satuan_id"):
            values["satuan_id"] = self._satuan_bawaan(brg_jasa).id or False
        return values

    @api.onchange("brg_jasa")
    def _onchange_brg_jasa(self):
        for line in self:
            # Kode umum 000000 ikut jenisnya; kode lain dibiarkan (pengguna memilihnya sendiri).
            if line.kd_brg_jasa_id.code == "000000":
                line.kd_brg_jasa_id = line._kode_umum(line.brg_jasa)
        self._fit_satuan_to_type()

    @api.onchange("kd_brg_jasa_id")
    def _onchange_kode(self):
        for line in self:
            kind = line.kd_brg_jasa_id.coretax_kind
            if kind:
                # kode produk memakai "service", baris dokumen lain "services"
                line.brg_jasa = "services" if kind == "service" else "goods"
        self._fit_satuan_to_type()

    def _check(self):
        """Pesan masalah satu baris (kalimat Indonesia)."""
        self.ensure_one()
        problems = []
        if not self.kd_brg_jasa_id or not re.fullmatch(r"\d{6}", self.kd_brg_jasa_id.code or ""):
            problems.append(_("Kode barang/jasa 6 digit wajib dipilih."))
        if not (self.nama or "").strip():
            problems.append(_("Nama barang/jasa wajib diisi."))
        if not self.satuan_id:
            problems.append(_("Satuan wajib dipilih."))
        elif not _unit_fits(self.satuan_id.code, self.brg_jasa == "services"):
            values = {"nama": self.satuan_id.name, "kode": self.satuan_id.code}
            if self.brg_jasa == "services":
                problems.append(_("Barang/Jasa berjenis jasa, tetapi satuannya %(nama)s (%(kode)s) hanya untuk barang: "
                                  "DJP menolaknya. Pilih satuan jasa, mis. Jam (UM.0027), Hari (UM.0026), Kegiatan "
                                  "(UM.0030) atau Lainnya (UM.0033).", **values))
            else:
                problems.append(_("Barang/Jasa berjenis barang, tetapi satuannya %(nama)s (%(kode)s) khusus jasa: DJP "
                                  "menolaknya. Pilih satuan barang, mis. Unit (UM.0018) atau Lainnya (UM.0033), atau "
                                  "ubah jenisnya bila ini memang jasa.", **values))
        if self.jumlah <= 0:
            problems.append(_("Jumlah harus lebih dari 0."))
        if min(self.harga_satuan, self.diskon, self.tarif_ppn, self.ppn, self.tarif_ppnbm, self.ppnbm) < 0:
            problems.append(_("Harga, diskon, tarif, dan pajak tidak boleh negatif."))
        return problems

    def _payload(self):
        self.ensure_one()
        return {
            "brgJasa": "GOODS" if self.brg_jasa == "goods" else "SERVICES",
            "kdBrgJasa": self.kd_brg_jasa_id.code or "",
            "namaBrgJasa": (self.nama or "").strip(),
            "satuanBrgJasa": self.satuan_id.code or "",
            "hargaSatuan": round(self.harga_satuan, 2),
            "jmlBrgJasa": round(self.jumlah, 2),
            "diskon": round(self.diskon, 2),
            "tarifPpn": round(self.tarif_ppn, 2),
            "ppn": round(self.ppn, 2),
            "tarifPpnbm": round(self.tarif_ppnbm, 2),
            "ppnbm": round(self.ppnbm, 2),
        }
