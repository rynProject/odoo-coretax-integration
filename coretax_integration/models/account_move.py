import logging
import math
import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..tools.client import AksaTaxError
from .coretax_faktur import LOCKING_STATES, RECREATE_STATES, STATES
from .coretax_retur import LIVE_STATES as RETUR_LIVE_STATES

_logger = logging.getLogger(__name__)

# Kode transaksi yang bisa dibuat lewat Public API PajakMu (01-10). 07/08 ikut
# mengirim keterangan tambahan; 10 hanya diterima PajakMu versi terbaru.
SUPPORTED_TRX_CODES = {"01", "02", "03", "04", "05", "06", "07", "08", "09", "10"}
# Grup pajak PPN/PPnBM e-Faktur, sama dengan l10n_id_efaktur_coretax (_l10n_id_coretax_build_invoice_line_vals):
# reguler (bawaan, non-mewah, dipungut pemungut PPN), mewah, PPnBM (STLG), 0% dan dibebaskan.
PPN_TAX_GROUPS = ("default_tax_group", "l10n_id_tax_group_non_luxury_goods", "l10n_id_tax_group_vat_collector",
                  "l10n_id_tax_group_luxury_goods", "l10n_id_tax_group_stlg", "l10n_id_tax_group_0",
                  "l10n_id_tax_group_exempt")
# Tanggal faktur dinilai menurut waktu Indonesia, apa pun zona waktu pengguna atau cron.
ID_TZ = "Asia/Jakarta"


def _rupiah(amount):
    """Nilai rupiah gaya Indonesia: Rp 1.320.000 (sen hanya bila ada, mis. Rp 91.666,67)."""
    text = f"{amount:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return "Rp " + (text[:-3] if text.endswith(",00") else text)


class AccountMove(models.Model):
    _inherit = "account.move"

    coretax_vendor_tax_number = fields.Char(string="Nomor Faktur Pajak vendor", copy=False,
                                            help="Nomor faktur pajak dari vendor; dipakai untuk nota retur pembelian.")
    coretax_retur_ids = fields.One2many("coretax.retur", "move_id", string="Nota retur Coretax")
    coretax_retur_count = fields.Integer(compute="_compute_coretax_retur", string="Jumlah nota retur")
    coretax_retur_live = fields.Boolean(compute="_compute_coretax_retur", string="Nota retur masih berlaku")
    coretax_faktur_ids = fields.One2many("coretax.faktur", "move_id", string="e-Faktur Coretax")
    coretax_faktur_id = fields.Many2one("coretax.faktur", string="e-Faktur terakhir",
                                        compute="_compute_coretax_faktur_id", store=True, index=True)
    coretax_state = fields.Selection(string="Status e-Faktur", related="coretax_faktur_id.state", store=True)
    coretax_nomor_faktur = fields.Char(related="coretax_faktur_id.nomor_faktur", string="Nomor Faktur Pajak")
    coretax_pdf_state = fields.Selection(related="coretax_faktur_id.pdf_state", string="PDF Faktur Pajak")
    coretax_replacement_state = fields.Selection(related="coretax_faktur_id.replacement_state", string="Penggantian e-Faktur")
    coretax_last_error = fields.Text(related="coretax_faktur_id.last_error", string="Keterangan e-Faktur")
    coretax_can_send = fields.Boolean(string="Bisa dikirim ke Coretax", compute="_compute_coretax_can_send")
    coretax_faktur_count = fields.Integer(compute="_compute_coretax_faktur_id", store=True)
    coretax_is_replacement = fields.Boolean(string="e-Faktur pengganti", compute="_compute_coretax_is_replacement",
                                            compute_sudo=True)

    @api.constrains("coretax_vendor_tax_number")
    def _check_coretax_vendor_tax_number(self):
        for move in self.filtered("coretax_vendor_tax_number"):
            digits = re.sub(r"\D", "", move.coretax_vendor_tax_number)
            if len(digits) not in (13, 16, 17):
                raise ValidationError(_("Nomor Faktur Pajak vendor harus 13, 16, atau 17 digit."))

    @api.depends("coretax_faktur_id.replaces_id")
    def _compute_coretax_is_replacement(self):
        # e-Faktur pengganti tidak bisa diganti lagi dari Odoo (tombol Ganti e-Faktur disembunyikan)
        for move in self:
            move.coretax_is_replacement = bool(move.coretax_faktur_id.replaces_id)

    @api.depends("coretax_faktur_ids", "coretax_faktur_ids.active", "coretax_faktur_ids.version")
    def _compute_coretax_faktur_id(self):
        for move in self:
            fakturs = move.coretax_faktur_ids.filtered("active").sorted("version", reverse=True)
            move.coretax_faktur_id = fakturs[:1]
            move.coretax_faktur_count = len(move.with_context(active_test=False).coretax_faktur_ids)

    @api.depends("state", "move_type", "coretax_state", "coretax_faktur_id.replace_requested", "line_ids.tax_ids")
    def _compute_coretax_can_send(self):
        for move in self:
            move.coretax_can_send = (
                move._coretax_is_candidate()
                and (not move.coretax_faktur_id or move.coretax_state in RECREATE_STATES
                     or move.coretax_faktur_id == move._coretax_replacing())
            )

    def _coretax_replacing(self):
        """e-Faktur (termasuk yang diarsipkan) yang disetujui dan penggantiannya dibuka, maksimal satu.
        Dicari di semua versi: bila pengganti ditolak, versi terakhir adalah yang ditolak."""
        self.ensure_one()
        return self.sudo().with_context(active_test=False).coretax_faktur_ids.filtered(
            lambda f: f.state == "approved" and f.replace_requested)[:1]

    def _coretax_is_candidate(self):
        self.ensure_one()
        return (self.move_type == "out_invoice" and self.state == "posted" and self.country_code == "ID"
                and bool(self._coretax_ppn_lines()))

    @api.model
    def _coretax_ppn_tax_groups(self, company=None):
        """Grup pajak PPN/PPnBM perusahaan (PPN_TAX_GROUPS); pajak lain (mis. PPh) tidak membuat e-Faktur."""
        template = self.env["account.chart.template"].with_company(company or self.env.company)
        groups = self.env["account.tax.group"]
        for xmlid in PPN_TAX_GROUPS:
            groups |= template.ref(xmlid, raise_if_not_found=False) or groups
        return groups

    def _coretax_ppn_lines(self):
        """Baris produk faktur yang dikenai PPN/PPnBM: hanya baris ini yang masuk e-Faktur."""
        self.ensure_one()
        groups = self._coretax_ppn_tax_groups(self.company_id)
        return self.invoice_line_ids.filtered(
            lambda l: l.display_type == "product" and l.tax_ids.tax_group_id & groups)

    @api.model
    def _coretax_ready_domain(self):
        """Faktur pelanggan terposting ber-PPN yang belum punya e-Faktur aktif."""
        return [
            ("company_id", "=", self.env.company.id), ("move_type", "=", "out_invoice"), ("state", "=", "posted"),
            ("invoice_line_ids.tax_ids.tax_group_id", "in", self._coretax_ppn_tax_groups().ids),
            "|", "|", ("coretax_faktur_id", "=", False), ("coretax_state", "in", list(RECREATE_STATES)),
            "&", ("coretax_state", "=", "approved"), ("coretax_faktur_id.replace_requested", "=", True),
        ]

    # ── pemeriksaan sebelum kirim ─────────────────────────────────────
    def _coretax_check(self, connection=None):
        """Daftar (tingkat, pesan) untuk satu faktur. 'error' = tidak bisa
        dikirim; 'warning' = boleh dikirim tapi sebaiknya diperbaiki."""
        self.ensure_one()
        issues = []
        if self.move_type != "out_invoice":
            return [("error", _("Hanya faktur pelanggan yang bisa dibuatkan e-Faktur."))]
        if self.state != "posted":
            issues.append(("error", _("Faktur belum diposting (masih draft atau dibatalkan).")))
        if (self.coretax_faktur_id and self.coretax_state not in RECREATE_STATES
                and self.coretax_faktur_id != self._coretax_replacing()):
            label = dict(STATES).get(self.coretax_state)
            issues.append(("error", _("Sudah punya e-Faktur (%s). Tidak dikirim lagi.", label)))
        replacing = self._coretax_replacing()
        if replacing and not replacing.nomor_faktur:
            issues.append(("error", _("Nomor Faktur Pajak e-Faktur lama belum ada. "
                                      "Klik Perbarui status di e-Faktur lama dulu.")))
        if self.currency_id != self.env.ref("base.IDR"):
            issues.append(("error", _("Mata uang faktur %s - e-Faktur harus dalam Rupiah (IDR).", self.currency_id.name)))
        lines = self._coretax_ppn_lines()
        if not lines:
            issues.append(("error", _("Tidak ada baris faktur yang dikenai PPN.")))
        if not self.invoice_date:
            issues.append(("error", _("Tanggal faktur belum diisi.")))
        elif self.invoice_date > fields.Date.context_today(self.with_context(tz=ID_TZ)):
            issues.append(("error", _("Tanggal faktur di masa depan - DJP menolak faktur bertanggal ke depan.")))
        code = self.l10n_id_kode_transaksi
        if not code:
            issues.append(("error", _("Kode transaksi e-Faktur belum dipilih (tab Lainnya / Other Info faktur).")))
        elif code not in SUPPORTED_TRX_CODES:
            issues.append(("error", _("Kode transaksi %s belum didukung PajakMu. Buat e-Faktur ini langsung di PajakMu.", code)))
        elif code in ("07", "08") and not self._coretax_keterangan_tambahan():
            issues.append(("error", _("Pilih keterangan tambahan untuk kode transaksi %s (tab Info Lainnya).", code)))
        partner = self.commercial_partner_id
        if not partner._coretax_identity():
            issues.append(("error", _("Pelanggan %s belum punya NPWP atau NIK.", partner.display_name)))
        elif not partner.with_company(self.company_id).coretax_counterparty_id:
            if connection and connection.auto_register_partner:
                issues.append(("warning", _("Pelanggan %s belum dicocokkan dengan PajakMu - Odoo akan mencarinya lewat "
                                            "NPWP, atau mendaftarkannya sebagai lawan transaksi baru, saat mengirim.",
                                            partner.display_name)))
            else:
                issues.append(("warning", _("Pelanggan %s belum dicocokkan dengan data di PajakMu - Odoo akan mencarinya "
                                            "otomatis lewat NPWP saat mengirim.", partner.display_name)))
        no_code = lines.filtered(lambda l: not (l.coretax_product_code_id or l.product_id.l10n_id_product_code))
        if no_code:
            issues.append(("warning", _("%s baris tanpa Kode Barang/Jasa Coretax (produk: %s) - akan memakai kode "
                                        "umum 000000.", len(no_code),
                                        ", ".join(no_code.mapped("product_id.display_name")[:3]) or _("tanpa produk"))))
        for line in lines:
            for mismatch in (line._coretax_item_mismatch(), line._coretax_unit_mismatch()):
                if mismatch:
                    issues.append(("error", mismatch))
        if hasattr(self, "_validate_tax_groups"):
            for message in self._validate_tax_groups() or []:
                issues.append(("error", message))
        try:
            self._coretax_line_vals()
        except (UserError, ValidationError) as exc:
            issues.append(("error", str(exc.args[0] if exc.args else exc)))
        if connection is not None and not connection:
            issues.insert(0, ("error", _("Koneksi PajakMu untuk %s belum diatur. Buka Coretax › Pengaturan › "
                                         "Koneksi PajakMu di perusahaan itu.", self.company_id.name)))
        elif connection is not None and not connection.has_api_key:
            issues.insert(0, ("error", _("API key PajakMu untuk %s belum diisi. Buka Coretax › Pengaturan › "
                                         "Koneksi PajakMu di perusahaan itu.", self.company_id.name)))
        return issues

    # ── data yang dikirim ─────────────────────────────────────────────
    def _coretax_efaktur_lines(self):
        """(baris faktur, data baris XML Coretax Odoo) untuk setiap baris e-Faktur, dari penyusun data e-Faktur
        bawaan Odoo (l10n_id_efaktur_coretax)."""
        self.ensure_one()
        vals = {}
        # Odoo 20: baris negatif (diskon global) dibagikan dulu ke baris lain yang pajaknya sama, seperti XML Coretax
        base_lines, remaining = self._l10n_id_coretax_dispatch_negative_lines()
        if remaining:
            raise UserError(_("Faktur %s punya baris negatif yang tidak bisa dibagikan ke baris lain (pajaknya berbeda "
                              "atau nilainya melebihi baris lain). Coretax menolak nilai negatif; samakan pajaknya "
                              "atau ubah barisnya.", self.name))
        lines = []
        for base_line in base_lines:
            base_line["record"]._l10n_id_coretax_build_invoice_line_vals(vals, base_line)
            lines.append(base_line["record"])
        return list(zip(lines, vals.get("lines", [])))

    def _coretax_line_vals(self):
        """Baris e-Faktur memakai penyusun data e-Faktur bawaan Odoo
        (l10n_id_efaktur_coretax), supaya angkanya sama dengan XML Coretax."""
        self.ensure_one()
        result = []
        ChartTemplate = self.env["account.chart.template"].with_company(self.company_id)
        luxury_groups = {ChartTemplate.ref(xmlid, raise_if_not_found=False)
                         for xmlid in ("l10n_id_tax_group_luxury_goods", "l10n_id_tax_group_stlg")}
        luxury_groups.discard(False)
        for line, val in self._coretax_efaktur_lines():
            unit = val.get("Unit") or line.product_uom_id.name or "UNIT"
            item = {
                "kodeObjek": (line.coretax_product_code_id.code or val.get("Code") or "000000")[:20],
                # Opt bawaan Odoo: "A" barang, "B" jasa. Tanpa `jenis`, PajakMu menganggap semua baris BARANG.
                # Pilihan pengguna pada baris (jenis, kode) menggantikan nilai bawaan dari produk.
                "jenis": ("JASA" if line.coretax_item_type == "service" else "BARANG") if line.coretax_item_type
                         else ("JASA" if val.get("Opt") == "B" else "BARANG"),
                "nama": (val.get("Name") or line.name or _("Barang/Jasa"))[:300],
                "satuan": unit[:30],
                "hargaSatuan": float(val["Price"]),
                "jumlahBarang": float(val["Qty"]),
                "diskon": float(val["TotalDiscount"]),
                "tarifPpnbm": float(val.get("STLGRate") or 0),
                "barangMewah": any(group in luxury_groups for group in line.tax_ids.tax_group_id),
                "keterangan": (line.name or "")[:300] if line.name and line.name != val.get("Name") else "",
            }
            if re.fullmatch(r"UM\.\d{4}", unit):
                # kode satuan eksplisit; tanpa ini PajakMu menebak kode dari teks `satuan`
                item["kodeSatuan"] = unit
            # DPP nilai lain Odoo (OtherTaxBase: 11/12 DPP untuk non-mewah) dikirim agar PPN PajakMu (12% x DPP nilai
            # lain) sama dengan PPN Odoo. Kode 04 selalu memakai DPP nilai lain di PajakMu (bawaan 11/12), jadi nilai
            # Odoo juga dikirim untuk baris yang DPP nilai lainnya sama dengan DPP.
            other_base = float(val["OtherTaxBase"])
            if other_base != float(val["TaxBase"]) or self.l10n_id_kode_transaksi == "04":
                item.update(cekDppLain=True, dppNilaiLain=other_base)
            result.append(item)
        return result

    def _coretax_total_mismatch(self, faktur):
        """Pesan bila total PPN atau DPP nilai lain e-Faktur di PajakMu berbeda dengan Odoo (VAT dan OtherTaxBase XML
        Coretax Odoo), selain itu False. Selisih pembulatan sampai Rp1 per baris diabaikan."""
        self.ensure_one()
        efaktur_lines = self._coretax_efaktur_lines()
        tolerance = max(1, len(efaktur_lines))
        odoo_ppn = sum(float(val["VAT"]) for _line, val in efaktur_lines)
        odoo_dpp_lain = sum(float(val["OtherTaxBase"]) for _line, val in efaktur_lines)
        differences = []
        if abs(faktur.total_ppn - odoo_ppn) > tolerance:
            differences.append(_("PPN di PajakMu %(pajakmu)s, di Odoo %(odoo)s",
                                 pajakmu=_rupiah(faktur.total_ppn), odoo=_rupiah(odoo_ppn)))
        if abs(faktur.total_dpp_nilai_lain - odoo_dpp_lain) > tolerance:
            differences.append(_("DPP nilai lain di PajakMu %(pajakmu)s, di Odoo %(odoo)s",
                                 pajakmu=_rupiah(faktur.total_dpp_nilai_lain), odoo=_rupiah(odoo_dpp_lain)))
        if not differences:
            return False
        return _("Nilai e-Faktur di PajakMu berbeda dengan faktur Odoo (%s), jadi belum dikirim ke DJP. Draft-nya "
                 "tetap di PajakMu: periksa pajak dan DPP nilai lain baris faktur, lalu perbaiki draft di PajakMu "
                 "sebelum dikirim.", "; ".join(differences))

    def _coretax_keterangan_tambahan(self):
        """ID keterangan tambahan (mis. 'TD.00530' -> '30') untuk kode 07/08, '' bila tidak ada."""
        self.ensure_one()
        code = self.l10n_id_kode_transaksi
        if code not in ("07", "08"):
            return ""
        value = self["l10n_id_coretax_add_info_%s" % code]
        return str(int(value[-2:])) if value else ""

    def _coretax_buyer_idtku(self, connection=None):
        """IDTKU pembeli cabang (NPWP 16 digit + TKU 6 digit), seperti BuyerIDTKU Odoo; kosong untuk kantor pusat
        (TKU 000000: PajakMu memakai TKU utama lawan transaksi) dan pembeli tanpa NPWP."""
        self.ensure_one()
        if connection is None:
            connection = self.env["coretax.connection"]._for_company(self.company_id, raise_if_missing=False)
        partner = self.commercial_partner_id.with_company(self.company_id)
        if partner._coretax_kind(connection) != "NPWP":
            return ""
        tku = re.sub(r"\D", "", partner._coretax_value("tku", connection))
        if not tku or tku == "000000":
            return ""
        npwp = re.sub(r"\D", "", partner._coretax_value("npwp", connection))
        npwp = "0" + npwp if len(npwp) == 15 else npwp
        idtku = npwp + tku if len(tku) == 6 and len(npwp) == 16 else tku
        return idtku if len(idtku) == 22 else ""

    def _coretax_payload(self, counterparty_id, connection=None):
        self.ensure_one()
        payload = {
            "counterpartyId": counterparty_id,
            "kdJenisTransaksi": self.l10n_id_kode_transaksi or "01",
            "fgPengganti": "0",
            "fgUangMuka": "0",
            "tanggalFaktur": fields.Date.to_string(self.invoice_date),
            "referensi": (self.name or "")[:100],
            "items": self._coretax_line_vals(),
        }
        replacing = self._coretax_replacing()
        if replacing:
            payload["fgPengganti"] = "1"
            payload["nomorFakturDiganti"] = replacing.nomor_faktur
        keterangan = self._coretax_keterangan_tambahan()
        if keterangan:
            payload["idKeteranganTambahan"] = keterangan
        idtku = self._coretax_buyer_idtku(connection)
        if idtku:
            payload["idtkuPembeli"] = idtku
        if self.ref:
            payload["nomorDokumenPendukung"] = self.ref[:100]
        return payload

    # ── pengiriman ────────────────────────────────────────────────────
    def _coretax_explain_error(self, exc):
        """PajakMu lama menolak kode transaksi 10 (atau keterangan tambahan
        baru untuk 07/08) sebagai VALIDATION; terjemahkan jadi pesan
        'perbarui server'."""
        self.ensure_one()
        kode = self.l10n_id_kode_transaksi
        if exc.code != "VALIDATION" or kode not in ("07", "08", "10"):
            return exc
        for detail in exc.details or []:
            if not isinstance(detail, dict):
                continue
            path = detail.get("path")
            if isinstance(path, (list, tuple)):
                path = ".".join(str(part) for part in path)
            if kode == "10" and path == "kdJenisTransaksi":
                return AksaTaxError(
                    _("Kode transaksi 10 butuh PajakMu versi terbaru. Minta admin PajakMu memperbarui server."),
                    code="NOT_SUPPORTED", status=exc.status, request_id=exc.request_id)
            if kode in ("07", "08") and path == "idKeteranganTambahan":
                return AksaTaxError(
                    _("Keterangan tambahan ini butuh PajakMu versi terbaru. Minta admin PajakMu memperbarui server."),
                    code="NOT_SUPPORTED", status=exc.status, request_id=exc.request_id)
        return exc

    def _coretax_create_faktur(self, mode="send", connection=None):
        """Buat e-Faktur di PajakMu untuk satu faktur, lalu (bila mode 'send')
        kirim ke DJP. Selalu menghasilkan dokumen coretax.faktur - yang gagal
        berstatus 'Gagal - perlu tindakan' dengan pesan yang bisa dibaca."""
        self.ensure_one()
        connection = connection or self.env["coretax.connection"]._for_company(self.company_id)
        if connection.company_id != self.company_id:
            # satu koneksi = satu NPWP di PajakMu: faktur perusahaan lain tidak boleh terbit atas NPWP itu
            raise UserError(_("Faktur %(faktur)s milik %(perusahaan)s, tetapi koneksi PajakMu yang dipakai milik "
                              "%(koneksi)s. Kirim memakai koneksi PajakMu %(perusahaan)s.", faktur=self.name,
                              perusahaan=self.company_id.name, koneksi=connection.company_id.name))
        errors = [msg for level, msg in self._coretax_check(connection) if level == "error"]
        if errors:
            raise UserError("\n".join(errors))
        replacing = self._coretax_replacing()
        previous = self.coretax_faktur_id
        if previous:
            previous.active = False
        version = max(self.with_context(active_test=False).coretax_faktur_ids.mapped("version") or [0]) + 1
        faktur = self.env["coretax.faktur"].create({"move_id": self.id, "version": version, "send_mode": mode,
                                                    "kd_jenis_transaksi": self.l10n_id_kode_transaksi,
                                                    "replaces_id": replacing.id})
        client = connection._client(faktur)
        try:
            partner = self.commercial_partner_id.with_company(self.company_id)
            counterparty = partner._coretax_counterparty_for(connection)
            if not counterparty:
                raise AksaTaxError(_(
                    "Pelanggan %s (NPWP %s) belum terdaftar di PajakMu. Klik 'Daftarkan ke PajakMu' di "
                    "Coretax › Data Master › Lawan Transaksi, lalu kirim ulang.",
                    partner.display_name, partner._coretax_identity() or "-"), code="COUNTERPARTY_MISSING")
            data = client.create_faktur(self._coretax_payload(counterparty, connection), faktur._idempotency_base())
            faktur._apply_remote(data)
            mismatch = self._coretax_total_mismatch(faktur)
            if mismatch:
                # draft PajakMu tetap tertaut (aksatax_id), tidak dikirim ke DJP; dicatat seperti kirim yang gagal
                raise AksaTaxError(mismatch, code="TOTAL_MISMATCH")
            if mode == "send":
                try:
                    result = client.send_faktur(faktur.aksatax_id, f"{faktur._idempotency_base()}-kirim-1")
                except AksaTaxError as exc:
                    # PajakMu lama: 409 untuk faktur yang masuk persetujuan internal
                    result = faktur._pending_after_conflict(client, exc)
                    if not result:
                        raise
                faktur._record_send_result(result, 1)
        except AksaTaxError as caught:
            exc = self._coretax_explain_error(caught)
            if faktur.aksatax_id:
                # draft sudah ada di PajakMu, hanya kirim ke DJP yang gagal:
                # status tetap draft dan bisa dikirim ulang dari Odoo
                faktur.write({"last_error": exc.full_message()})
            else:
                faktur.write({"state": "error", "last_error": exc.full_message()})
            faktur.message_post(body=_("Gagal mengirim ke PajakMu: %s", exc.full_message()))
            faktur.error_code = exc.code or ""
            if self.env.context.get("coretax_auto"):
                faktur._schedule_fix_activity(_("e-Faktur gagal dikirim otomatis"))
            return faktur
        if faktur.state != "pending_approval":  # yang menunggu persetujuan sudah dicatat _record_send_result
            self.message_post(body=_("e-Faktur dibuat di PajakMu (%s).", dict(STATES).get(faktur.state)))
        return faktur

    def action_coretax_send(self):
        """Tombol 'Kirim e-Faktur' - buka wizard pemeriksaan & pengiriman."""
        moves = self.filtered(lambda m: m.move_type == "out_invoice")
        if not moves:
            raise UserError(_("Pilih minimal satu faktur pelanggan."))
        return {
            "type": "ir.actions.act_window", "res_model": "coretax.send.wizard", "view_mode": "form",
            "target": "new", "name": _("Kirim e-Faktur ke Coretax"),
            "context": {"default_move_ids": [(6, 0, moves.ids)]},
        }

    def action_coretax_refresh(self):
        self.coretax_faktur_id.action_refresh()
        return True

    def action_coretax_open_item_wizard(self):
        """Atur jenis (Barang/Jasa) dan kode barang/jasa e-Faktur, termasuk pada faktur yang sudah diposting."""
        self.ensure_one()
        context = {"default_move_id": self.id}
        if self.env.context.get("coretax_from_send"):
            context["coretax_from_send"] = True
        return {"type": "ir.actions.act_window", "res_model": "coretax.item.wizard", "view_mode": "form",
                "target": "new", "name": _("Atur barang/jasa e-Faktur"), "context": context}

    def action_coretax_download_pdf(self):
        self.ensure_one()
        if not self.coretax_faktur_id:
            raise UserError(_("Faktur ini belum punya e-Faktur."))
        return self.coretax_faktur_id.action_download_pdf()

    def action_coretax_cancel_efaktur(self):
        self.ensure_one()
        if not self.coretax_faktur_id:
            raise UserError(_("Faktur ini belum punya e-Faktur."))
        return self.coretax_faktur_id.action_open_cancel_wizard()

    def action_coretax_replace(self):
        self.ensure_one()
        # tanpa sudo: reset ke draft memakai hak pengguna sendiri (hak tulis faktur dan aturan perusahaan tetap berlaku)
        if not self.coretax_faktur_id:
            raise UserError(_("Faktur ini belum punya e-Faktur."))
        return self.coretax_faktur_id.action_replace()

    def action_coretax_request_replacement(self):
        self.ensure_one()
        if not self.coretax_faktur_id:
            raise UserError(_("Faktur ini belum punya e-Faktur."))
        return self.coretax_faktur_id.action_request_replacement()

    def action_coretax_view_faktur(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("coretax_integration.action_coretax_faktur")
        action["domain"] = [("move_id", "=", self.id)]
        action["context"] = {"active_test": False}
        if self.coretax_faktur_count == 1:
            action.update(views=[[False, "form"]], res_id=self.with_context(active_test=False).coretax_faktur_ids.id)
        return action

    def action_coretax_create_bupot(self):
        """Dari tagihan vendor: siapkan Bukti Potong PPh (draft)."""
        self.ensure_one()
        bill_date = self.invoice_date or fields.Date.context_today(self)
        return {
            "type": "ir.actions.act_window", "res_model": "coretax.bupot", "view_mode": "form", "target": "current",
            "name": _("Bukti Potong baru"),
            "context": {
                "default_move_id": self.id, "default_partner_id": self.commercial_partner_id.id,
                "default_jumlah_bruto": round(self.amount_untaxed_signed and abs(self.amount_untaxed_signed) or 0),
                "default_tanggal_pemotongan": fields.Date.to_string(bill_date),
                "default_dok_jenis": "02", "default_dok_nomor": (self.ref or self.name or "")[:100],
                "default_dok_tanggal": fields.Date.to_string(bill_date),
            },
        }

    # ── otomatis saat posting & pengaman reset ────────────────────────
    def _post(self, soft=True):
        posted = super()._post(soft=soft)
        candidates = posted.filtered(lambda m: m.move_type == "out_invoice")
        if not candidates or self.env.context.get("coretax_no_auto"):
            return posted
        for company in candidates.company_id:
            connection = self.env["coretax.connection"]._for_company(company, raise_if_missing=False)
            if not connection or connection.auto_mode == "manual" or not connection.has_api_key:
                continue
            for move in candidates.filtered(lambda m: m.company_id == company and m.coretax_can_send):
                if any(level == "error" for level, _msg in move._coretax_check(connection)):
                    move.message_post(body=_("e-Faktur tidak dikirim otomatis: data belum lengkap. "
                                             "Klik 'Kirim e-Faktur' untuk melihat yang perlu diperbaiki."))
                    continue
                try:
                    with self.env.cr.savepoint():
                        move.with_context(coretax_auto=True)._coretax_create_faktur(
                            mode=connection.auto_mode, connection=connection)
                except Exception:  # pengiriman otomatis tidak boleh menggagalkan posting
                    _logger.exception("Kirim e-Faktur otomatis gagal untuk %s", move.name)
        return posted

    def _coretax_locking_faktur(self, allow_replacing=False):
        """e-Faktur yang mengunci faktur ini dari reset/batal, atau kosong."""
        self.ensure_one()
        replacing = self._coretax_replacing()
        if replacing and not allow_replacing:
            # e-Faktur lama masih berlaku di DJP selama penggantian dibuka, walau versi terakhir
            # (pengganti) ditolak/gagal - yang dijelaskan adalah e-Faktur lama itu.
            return replacing
        latest = self.sudo().coretax_faktur_id
        if self.coretax_state in LOCKING_STATES and not (allow_replacing and latest == replacing):
            return latest
        return self.env["coretax.faktur"]

    def _coretax_guard(self, action_label, allow_replacing=False):
        locks = [(move, move._coretax_locking_faktur(allow_replacing)) for move in self]
        locks = [(move, faktur) for move, faktur in locks if faktur]
        if not locks:
            return
        pending = [move for move, faktur in locks if faktur.state == "pending_approval"]
        if pending:
            # Setelah disetujui, PajakMu mengirim isi e-Faktur yang lama ke DJP otomatis.
            raise UserError(_(
                "Faktur %(moves)s sedang menunggu persetujuan di PajakMu, jadi belum bisa %(action)s. "
                "Tarik pengajuannya di PajakMu dulu, lalu klik Perbarui status e-Faktur.",
                moves=", ".join(move.name for move in pending), action=action_label))
        if allow_replacing:
            # reset ke draft: penggantian yang dibuka juga melepas kuncinya
            hint = _("Batalkan e-Faktur-nya dengan tombol Batalkan e-Faktur, atau buka penggantian dengan tombol "
                     "Ganti e-Faktur.")
        else:
            hint = _("Batalkan e-Faktur-nya dulu dengan tombol Batalkan e-Faktur.")
        raise UserError(_(
            "Faktur %(moves)s belum bisa %(action)s karena e-Faktur-nya masih berlaku di DJP (%(state)s). %(hint)s",
            moves=", ".join(move.name for move, _faktur in locks), action=action_label,
            state=dict(STATES).get(locks[0][1].state), hint=hint))

    # ── nota retur ────────────────────────────────────────────────────
    @api.depends("coretax_retur_ids", "coretax_retur_ids.state")
    def _compute_coretax_retur(self):
        for move in self:
            returs = move.sudo().coretax_retur_ids
            move.coretax_retur_count = len(returs)
            move.coretax_retur_live = any(r.state in RETUR_LIVE_STATES for r in returs)

    def _coretax_retur_guard(self, action_label):
        """Nota kredit dengan nota retur yang masih berlaku di PajakMu tidak boleh diubah."""
        refunds = self.filtered(lambda m: m.move_type in ("out_refund", "in_refund"))
        for move in refunds:
            live = move.sudo().coretax_retur_ids.filtered(lambda r: r.state in RETUR_LIVE_STATES)[:1]
            if live:
                raise UserError(_(
                    "Nota kredit ini punya nota retur %(nomor)s di PajakMu. Batalkan nota retur dulu, "
                    "lalu %(action)s.", nomor=live.nomor_dokumen_retur, action=action_label))

    def _coretax_origin_faktur(self):
        """e-Faktur terbaru yang disetujui DJP dari faktur asal nota kredit ini, atau kosong."""
        self.ensure_one()
        fakturs = self.reversed_entry_id.with_context(active_test=False).sudo().coretax_faktur_ids
        return fakturs.filtered(lambda f: f.state == "approved").sorted("version", reverse=True)[:1]

    def _coretax_tax_rules(self, tax, groups):
        """Aturan hitung satu pajak baris: daftar (jenis, tarif). Jenis: ppn_non_luxury, ppn_luxury, ppn_zero,
        ppn_generic, ppnbm. Pajak negatif (PPh, anak WAPU -100%) diabaikan."""
        if tax.amount_type == "group":
            rules = [rule for child in tax.children_tax_ids for rule in self._coretax_tax_rules(child, groups)]
            parent = groups.get(tax.tax_group_id.id)
            if parent:
                # pasangan +100%/-100% (WAPU) mengikuti aturan PPN grup induknya
                rules = [rule for rule in rules if not rule[0].startswith("ppn_")] + [(parent, 0)]
            return rules
        group = groups.get(tax.tax_group_id.id)
        if group == "ppn_non_luxury" and abs(tax.amount - 11) > 1e-9:
            # hanya pajak 11% (DPP nilai lain 11/12) yang memakai aturan non-mewah PajakMu
            group = "ppn_generic" if tax.amount > 0 else None
            return [(group, tax.amount)] if group else []
        if group == "ppnbm":
            return [("ppnbm", tax.amount)] if tax.amount > 0 else []
        if group:
            return [(group, 0)]
        if tax.amount > 0:
            return [("ppn_generic", tax.amount)]
        return []

    def _coretax_retur_amounts(self, faktur=None):
        """Nilai retur dari nota kredit, dalam mata uang perusahaan: dict(dpp, ppn, ppnbm, tarif).

        PPN dihitung per baris dan dibulatkan ke bawah per baris seperti PajakMu. Untuk nota kredit keluaran
        dengan `faktur` (e-Faktur asal yang disetujui): retur penuh memakai total e-Faktur, retur sebagian
        dibatasi sisa e-Faktur setelah dikurangi nota retur lain yang masih berlaku."""
        self.ensure_one()
        template = self.env["account.chart.template"].with_company(self.company_id)
        groups = {}
        for xmlid, kind in (("l10n_id_tax_group_non_luxury_goods", "ppn_non_luxury"),
                            ("l10n_id_tax_group_luxury_goods", "ppn_luxury"),
                            ("l10n_id_tax_group_0", "ppn_zero"), ("l10n_id_tax_group_exempt", "ppn_zero"),
                            ("l10n_id_tax_group_stlg", "ppnbm")):
            group = template.ref(xmlid, raise_if_not_found=False)
            if group:
                groups[group.id] = kind
        by_kind = {}  # (jenis, tarif) -> baris yang kena PPN
        ppnbm = 0
        for line in self.line_ids.filtered(lambda l: l.display_type == "product"):
            rules = [rule for tax in line.tax_ids for rule in self._coretax_tax_rules(tax, groups)]
            for kind, rate in rules:
                if kind == "ppnbm":
                    ppnbm += math.floor(abs(line.balance) * rate / 100)
            ppn_rule = next((rule for rule in rules if rule[0].startswith("ppn_")), None)
            if ppn_rule:
                by_kind.setdefault(ppn_rule, self.env["account.move.line"])
                by_kind[ppn_rule] |= line
        dpp = ppn = 0
        for (kind, rate), lines in by_kind.items():
            net = sum(lines.mapped("balance"))
            dpp += abs(net)  # baris 0%/dibebaskan (kode 07/08) ikut DPP dengan PPN 0
            for line in lines:
                base = abs(line.balance)
                if kind == "ppn_non_luxury":
                    value = math.floor(math.floor(base * 11 / 12) * 12 / 100)
                elif kind == "ppn_luxury":
                    value = math.floor(base * 12 / 100)
                elif kind == "ppn_generic":
                    value = math.floor(base * rate / 100)
                else:
                    value = 0
                # baris berlawanan arah dengan saldo bersih jenisnya mengurangi
                ppn += value if (line.balance >= 0) == (net >= 0) else -value
        dpp, ppn = int(round(dpp)), int(round(ppn))
        if faktur and self.move_type == "out_refund":
            if dpp == int(round(faktur.total_dpp)):
                dpp, ppn, ppnbm = int(round(faktur.total_dpp)), int(round(faktur.total_ppn)), int(round(faktur.total_ppnbm))
            elif faktur.total_dpp:
                origin = self.reversed_entry_id
                live = self.env["coretax.retur"].sudo().search([
                    ("sisi", "=", "keluaran"), ("state", "in", RETUR_LIVE_STATES),
                    ("faktur_id", "in", origin.with_context(active_test=False).sudo().coretax_faktur_ids.ids)])
                dpp = max(0, min(dpp, int(round(faktur.total_dpp - sum(live.mapped("nilai_dpp"))))))
                ppn = max(0, min(ppn, int(round(faktur.total_ppn - sum(live.mapped("nilai_ppn"))))))
                ppnbm = max(0, min(ppnbm, int(round(faktur.total_ppnbm - sum(live.mapped("nilai_ppnbm"))))))
        return {"dpp": dpp, "ppn": ppn, "ppnbm": int(ppnbm), "tarif": 12}

    def action_coretax_open_retur_wizard(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": _("Kirim nota retur"), "res_model": "coretax.retur.wizard",
            "view_mode": "form", "target": "new",
            "context": {"active_model": "account.move", "active_id": self.id, "default_move_id": self.id},
        }

    def action_coretax_view_retur(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("coretax_integration.action_coretax_retur")
        action["domain"] = [("move_id", "=", self.id)]
        if self.coretax_retur_count == 1:
            action.update(views=[[False, "form"]], res_id=self.sudo().coretax_retur_ids.id)
        return action

    def button_draft(self):
        self._coretax_guard(_("dikembalikan ke draft"), allow_replacing=True)
        self._coretax_retur_guard(_("kembalikan ke draft"))
        return super().button_draft()

    def button_cancel(self):
        self._coretax_guard(_("dibatalkan"))
        self._coretax_retur_guard(_("batalkan nota kredit"))
        return super().button_cancel()

    def unlink(self):
        self._coretax_retur_guard(_("hapus nota kredit"))
        returs = self.filtered(lambda m: m.move_type in ("out_refund", "in_refund")).sudo().coretax_retur_ids
        # Nota retur yang tidak pernah sampai ke PajakMu ikut dihapus; yang punya riwayat menahan penghapusan.
        returs.filtered(lambda r: not r.aksatax_id).unlink()
        history = returs.exists()
        if history:
            raise UserError(_("Nota kredit ini punya riwayat nota retur %s di PajakMu, jadi tidak bisa dihapus. "
                              "Batalkan nota kredit saja.", history[0].nomor_dokumen_retur))
        return super().unlink()
