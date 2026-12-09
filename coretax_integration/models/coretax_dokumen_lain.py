import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Konstanta berikut disalin dari paket shared PajakMu (dokumen-lain.ts); uji kontrak di PajakMu mengunci kesamaannya.
DL_DETAIL = (
    [(f"TD.003{i:02d}", f"TD.003{i:02d} Penyerahan") for i in range(1, 11)]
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
DL_FG_PENGGANTI = [("TD.00400", "Normal"), ("TD.00401", "Pengganti")]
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
    currency_id = fields.Many2one(related="company_id.currency_id", string="Mata uang")
    sisi = fields.Selection([("keluaran", "Keluaran"), ("masukan", "Masukan")], string="Sisi", required=True,
                            default="keluaran", tracking=True)
    detail_transaksi = fields.Selection(DL_DETAIL, string="Detail transaksi", required=True)
    kd_transaksi = fields.Selection(DL_KD_TRANSAKSI, string="Jenis transaksi", compute="_compute_kd_transaksi",
                                    store=True)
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
    masa_pajak = fields.Integer(string="Masa pajak", compute="_compute_masa_tahun", store=True, readonly=False)
    tahun_pajak = fields.Integer(string="Tahun pajak", compute="_compute_masa_tahun", store=True, readonly=False)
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
    version = fields.Integer(string="Versi", default=1, readonly=True, copy=False)
    send_attempt = fields.Integer(string="Percobaan kirim", default=0, readonly=True, copy=False)
    last_sync = fields.Datetime(string="Diperbarui dari PajakMu", readonly=True, copy=False)
    kode_approval = fields.Char(string="Kode persetujuan", readonly=True, copy=False)
    alasan_batal = fields.Char(string="Alasan batal", readonly=True, copy=False)
    status_kredit = fields.Selection([("CREDITED", "Dikreditkan"), ("UNCREDITED", "Tidak dikreditkan"),
                                      ("INVALID", "Invalid")], string="Pengkreditan", readonly=True, copy=False)
    masa_kredit = fields.Integer(string="Masa kredit", readonly=True, copy=False)
    tahun_kredit = fields.Integer(string="Tahun kredit", readonly=True, copy=False)
    pdf_attachment_id = fields.Many2one("ir.attachment", string="PDF Coretax", readonly=True, copy=False,
                                        ondelete="set null")

    @api.depends("nomor_dokumen")
    def _compute_name(self):
        for rec in self:
            rec.name = rec.nomor_dokumen or _("Dokumen lain")

    @api.depends("detail_transaksi")
    def _compute_kd_transaksi(self):
        for rec in self:
            rec.kd_transaksi = DL_KD_BY_DETAIL.get(rec.detail_transaksi)

    @api.depends("tanggal_dokumen")
    def _compute_masa_tahun(self):
        for rec in self:
            if rec.tanggal_dokumen:
                rec.masa_pajak = rec.tanggal_dokumen.month
                rec.tahun_pajak = rec.tanggal_dokumen.year
            else:
                rec.masa_pajak = rec.masa_pajak or 0
                rec.tahun_pajak = rec.tahun_pajak or 0

    @api.depends("objek_ids.dpp", "objek_ids.ppn", "objek_ids.ppnbm")
    def _compute_totals(self):
        for rec in self:
            if rec.objek_ids:
                rec.jumlah_dpp = sum(rec.objek_ids.mapped("dpp"))
                rec.jumlah_ppn = sum(rec.objek_ids.mapped("ppn"))
                rec.jumlah_ppnbm = sum(rec.objek_ids.mapped("ppnbm"))
            else:
                rec.jumlah_dpp = rec.jumlah_dpp or 0
                rec.jumlah_ppn = rec.jumlah_ppn or 0
                rec.jumlah_ppnbm = rec.jumlah_ppnbm or 0

    @api.onchange("sisi")
    def _onchange_sisi(self):
        if self.detail_transaksi and DL_SISI_BY_KD.get(DL_KD_BY_DETAIL.get(self.detail_transaksi)) != self.sisi:
            self.detail_transaksi = False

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

    def unlink(self):
        for rec in self:
            if rec.state != "draft":
                raise UserError(_("Dokumen lain %s sudah dikirim ke DJP sehingga tidak bisa dihapus. "
                                  "Batalkan dokumennya bila perlu.", rec.name))
        return super().unlink()

    # ── isian ke PajakMu ──────────────────────────────────────────────
    def _idempotency_base(self):
        uuid = self.env["ir.config_parameter"].sudo().get_str("database.uuid", "odoo")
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
            "referensi": (self.referensi or f"odoo-dokumen-lain-{self.id}")[:100],
        })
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
            "jumlahPpn": round(self.jumlah_ppn, 2),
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
        if self.fg_pengganti == "TD.00401":
            if not (self.nomor_dokumen_diganti or "").strip():
                error(_("Nomor dokumen yang diganti wajib diisi untuk dokumen pengganti."))
            if not self.tanggal_dokumen_diganti:
                error(_("Tanggal dokumen yang diganti wajib diisi untuk dokumen pengganti."))
        if keluaran:
            self._check_keluaran(error, kd)
        return problems

    def _check_keluaran(self, error, kd):
        detail = self.detail_transaksi
        if not (self.alamat_lawan or "").strip():
            error(_("Alamat lawan transaksi wajib diisi untuk dokumen keluaran."))
        if not re.fullmatch(r"OSD\.006\d{2}", (self.dokumen_transaksi or "").strip()):
            error(_("Dokumen transaksi harus berformat OSD.006xx, mis. OSD.00601."))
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
                                default="services")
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

    @api.onchange("harga_satuan", "jumlah", "diskon", "tarif_ppn")
    def _onchange_ppn(self):
        for line in self:
            line.ppn = round((line.harga_satuan * line.jumlah - line.diskon) * line.tarif_ppn / 100, 2)

    @api.onchange("kd_brg_jasa_id")
    def _onchange_kode(self):
        for line in self:
            if line.kd_brg_jasa_id and line.kd_brg_jasa_id.coretax_kind:
                line.brg_jasa = line.kd_brg_jasa_id.coretax_kind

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
