import logging
from datetime import datetime, timezone

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..tools.client import AksaTaxError
from ..tools.counts import SyncCount

_logger = logging.getLogger(__name__)

FM_STATES = [
    ("prepopulated", "Belum diputuskan"),
    ("dikreditkan", "Dikreditkan"),
    ("tidak_dikreditkan", "Tidak dikreditkan"),
    ("batal", "Batal / diganti di DJP"),
    ("invalid", "Tidak valid"),
]
FM_STATE_BY_REMOTE = {
    "PREPOPULATED": "prepopulated", "DIKREDITKAN": "dikreditkan", "TIDAK_DIKREDITKAN": "tidak_dikreditkan",
    "BATAL": "batal", "INVALID": "invalid",
}
# Daftar ditarik per halaman (PajakMu membatasi 100 baris) dan dibatasi jumlah halamannya per sinkron.
PAGE_SIZE = 100
MAX_PAGES = 50
OLD_PAJAKMU_MESSAGE = ("Faktur Masukan butuh PajakMu versi terbaru. Hubungi pengelola PajakMu atau perbarui PajakMu "
                       "lebih dulu.")


def _timestamp(text):
    """Waktu ISO dari PajakMu (…Z) menjadi datetime naif UTC, seperti kolom Datetime Odoo."""
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)
    except ValueError:
        return False


class CoretaxFakturMasukan(models.Model):
    """Cermin hanya-baca faktur masukan hasil tarikan DJP (prepopulated) yang tersimpan di PajakMu.

    Diisi dari PajakMu per masa/tahun (event `faktur_masukan.prepopulated` atau menu Segarkan). Keputusan pengkreditan
    dikirim lewat wizard, lalu masa terkait ditarik ulang. Baris yang tidak lagi ada di PajakMu tidak dihapus."""

    _name = "coretax.faktur.masukan"
    _description = "Faktur Masukan Coretax"
    _rec_name = "nomor_faktur"
    _order = "tanggal_faktur desc, id desc"
    _check_company_auto = True

    company_id = fields.Many2one("res.company", string="Perusahaan", required=True, index=True,
                                 default=lambda self: self.env.company)
    currency_id = fields.Many2one("res.currency", string="Mata uang", compute="_compute_currency_id")
    aksatax_id = fields.Char(string="ID PajakMu", required=True, index=True, copy=False)
    nomor_faktur = fields.Char(string="Nomor faktur", index=True)
    kd_jenis_transaksi = fields.Char(string="Kode transaksi")
    fg_pengganti = fields.Char(string="Faktur pengganti")
    tanggal_faktur = fields.Date(string="Tanggal faktur")
    npwp_penjual = fields.Char(string="NPWP penjual")
    nama_penjual = fields.Char(string="Penjual")
    masa_pajak = fields.Integer(string="Masa pajak")
    tahun_pajak = fields.Integer(string="Tahun pajak", group_operator=None)
    nilai_dpp = fields.Monetary(string="DPP", currency_field="currency_id")
    nilai_ppn = fields.Monetary(string="PPN", currency_field="currency_id")
    nilai_ppnbm = fields.Monetary(string="PPnBM", currency_field="currency_id")
    state = fields.Selection(FM_STATES, string="Status", default="prepopulated", required=True, index=True)
    is_creditable = fields.Boolean(string="Bisa dikreditkan")
    masa_kredit = fields.Integer(string="Masa kredit")
    tahun_kredit = fields.Integer(string="Tahun kredit", group_operator=None)
    sumber = fields.Char(string="Sumber")
    synced_at = fields.Datetime(string="Terakhir ditarik PajakMu")
    proses_status = fields.Char(string="Konfirmasi ke DJP")
    last_error = fields.Text(string="Galat terakhir")

    _sql_constraints = [("aksatax_uniq", "unique(company_id, aksatax_id)", "Faktur masukan ini sudah ada untuk perusahaan ini.")]

    def _compute_currency_id(self):
        # Nilai dari PajakMu/Coretax selalu Rupiah, apa pun mata uang perusahaan Odoo.
        self.currency_id = self.env.ref("base.IDR")

    def _decision_action(self, mode):
        names = {"kredit": _("Kreditkan faktur masukan"), "tidak": _("Faktur masukan tidak dikreditkan"),
                 "invalid": _("Tandai faktur masukan tidak valid")}
        return {"type": "ir.actions.act_window", "name": names[mode], "res_model": "coretax.faktur.masukan.decision.wizard",
                "view_mode": "form", "target": "new",
                "context": {"default_mode": mode, "default_masukan_ids": [(6, 0, self.ids)]}}

    def action_decide_kredit(self):
        return self._decision_action("kredit")

    def action_decide_tidak(self):
        return self._decision_action("tidak")

    def action_decide_invalid(self):
        return self._decision_action("invalid")

    @api.model
    def _remote_vals(self, row):
        seller = row.get("penjual") or {}
        return {
            "nomor_faktur": row.get("nomorFaktur"),
            "kd_jenis_transaksi": row.get("kdJenisTransaksi"),
            "fg_pengganti": row.get("fgPengganti"),
            "tanggal_faktur": fields.Date.to_date((row.get("tanggalFaktur") or "")[:10] or False),
            "npwp_penjual": seller.get("npwp"),
            "nama_penjual": seller.get("nama"),
            "masa_pajak": row.get("masaPajak") or 0,
            "tahun_pajak": row.get("tahunPajak") or 0,
            "nilai_dpp": row.get("nilaiDpp") or 0,
            "nilai_ppn": row.get("nilaiPpn") or 0,
            "nilai_ppnbm": row.get("nilaiPpnbm") or 0,
            "state": FM_STATE_BY_REMOTE.get((row.get("status") or "").upper(), "prepopulated"),
            "is_creditable": bool(row.get("isCreditable")),
            "masa_kredit": row.get("masaKredit") or 0,
            "tahun_kredit": row.get("tahunKredit") or 0,
            "sumber": row.get("sumber"),
            "synced_at": _timestamp(row.get("syncedAt")) if row.get("syncedAt") else False,
            "proses_status": row.get("prosesStatus"),
            "last_error": row.get("lastError"),
        }

    @api.model
    def _sync_period(self, connection, masa=None, tahun=None):
        """Tarik daftar faktur masukan dari PajakMu (semua masa bila `masa`/`tahun` kosong) dan simpan per `aksatax_id`.
        Hasil: jumlah baris yang dibaca."""
        company = connection.company_id
        client = connection._client()
        filters = {key: value for key, value in (("masa", masa), ("tahun", tahun)) if value}
        known = {rec.aksatax_id: rec for rec in self.sudo().with_context(active_test=False).search(
            [("company_id", "=", company.id)])}
        seen = 0
        for number in range(1, MAX_PAGES + 1):
            try:
                result = client.list_faktur_masukan(limit=PAGE_SIZE, page=number, **filters)
            except AksaTaxError as exc:
                if exc.code in ("NOT_SUPPORTED", "NOT_FOUND"):
                    raise UserError(_(OLD_PAJAKMU_MESSAGE)) from exc
                raise UserError(exc.full_message()) from exc
            rows = [row for row in result.get("data") or [] if row.get("id")]
            for row in rows:
                vals = self._remote_vals(row)
                rec = known.get(row["id"])
                if rec:
                    rec.write(vals)
                else:
                    known[row["id"]] = self.sudo().create(dict(vals, company_id=company.id, aksatax_id=row["id"]))
            seen += len(result.get("data") or [])
            if len(result.get("data") or []) < PAGE_SIZE:
                break
        else:
            return SyncCount(seen, truncated=True)  # halaman terakhir masih penuh: daftarnya mungkin lebih panjang
        return SyncCount(seen)
