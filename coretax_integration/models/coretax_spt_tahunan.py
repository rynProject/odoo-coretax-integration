import base64
import binascii
import logging
import math
import re
import uuid

from psycopg2 import errors as pg_errors

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..tools.client import XLSX_MIME, AksaTaxError
from ..tools.kunci import db_uuid, ringkas
from .coretax_faktur import _parse_dt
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
    "KEPUTUSAN_DASAR": "data DJP berubah dan sumber datanya belum dipilih (tombol Pakai data DJP terbaru / Pertahankan isian saya)",
}
# Status efektif ID billing dari PajakMu.
BILLING_STATUS = {"UNPAID": "Belum dibayar", "PAID": "Lunas", "EXPIRED": "Kedaluwarsa", "FAILED": "Gagal dibuat",
                  "PENDING": "Menunggu PJAP"}
BILLING_ACTIVE = ("UNPAID", "PENDING")
MANAGER_GROUP = "coretax_integration.group_coretax_manager"
USER_GROUP = "coretax_integration.group_coretax_user"
# Batas isian yang sama dengan PajakMu (indukSptTahunanSchema / tabelSptTahunanSchema).
ISIAN_TEKS_MAX = 2000
ISIAN_BARIS_MAX = 500
# Batas tambahan sebelum memanggil PajakMu: jumlah dan panjang kunci per simpan, dan angka yang masih tepat di JavaScript.
ISIAN_KUNCI_MAX = 2000
# Sel per simpan tabel (semua baris): 500 baris x 40 kolom
ISIAN_SEL_MAX = 20000
ISIAN_KUNCI_PANJANG_MAX = 200
ISIAN_ANGKA_MAX = 2 ** 53 - 1
# Galat simpan yang dikembalikan ke layar sebagai data (versi berubah, terkunci, validasi per kolom).
ISIAN_GALAT_STATUS = (409, 422)
# Jawaban simpan isian yang hasilnya tidak pasti: PajakMu/PJAP mungkin sudah menyimpannya.
ISIAN_TAK_PASTI_STATUS = (502, 503, 504)
# Dokumen pendukung: batas PajakMu per berkas, dan jenis berkas per ekstensi.
DOKUMEN_MAX_BYTES = 10 * 1024 * 1024
DOKUMEN_NAMA_MAX = 255
DOKUMEN_MIME = {"pdf": "application/pdf", "xlsx": XLSX_MIME, "csv": "text/csv",
                "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}
# Kunci objek isian PajakMu yang memperbarui kepala SPT di Odoo.
ISIAN_HEADER_KEYS = ("versiSpt", "bolehEdit", "alasanBacaSaja", "perluKeputusanDasar", "stage", "fgBut")
SEND_TIMEOUT_MESSAGE = ("PajakMu belum menjawab. SPT mungkin sudah sampai ke DJP: segarkan statusnya dulu sebelum mengirim "
                        "lagi (PajakMu membaca status DJP lebih dulu, jadi mengirim ulang tidak melapor dua kali).")



def _nama_berkas_aman(nama):
    """Nama berkas seperti yang disimpan PajakMu (namaBerkasAman di spt-tahunan-dokumen.service.ts): pemisah path, "#",
    koma, dan karakter kontrol diganti "_", titik di awal diganti "_", paling panjang 150 huruf terakhir."""
    bersih = re.sub(r"^\.+", "_", re.sub(r"[\\/#,\x00-\x1f\x7f]", "_", nama or "")).strip()
    return bersih[-150:]


class CoretaxSptTahunan(models.Model):
    """SPT Tahunan PPh Badan satu tahun pajak di PajakMu: status, isian lewat Excel, dan dokumennya.

    Cermin yang diisi dari PajakMu. Odoo bisa membuat SPT, memuat data awal, mengisi lewat templat Excel, mengecek
    konsep, memutuskan sumber data DJP, mengirim ke DJP, membuat ID billing PPh Pasal 29, mengecek hasil, dan mengunduh
    SPT/BPE/billing. Menghapus konsep dan membuat ulang rekaman yang hilang dilakukan di PajakMu."""

    _name = "coretax.spt.tahunan"
    _description = "SPT Tahunan PPh Badan Coretax"
    _order = "tahun_pajak desc, pembetulan desc, id desc"
    _check_company_auto = True

    name = fields.Char(string="SPT", compute="_compute_name")
    company_id = fields.Many2one("res.company", string="Perusahaan", required=True, index=True,
                                 default=lambda self: self.env.company)
    currency_id = fields.Many2one("res.currency", string="Mata uang", compute="_compute_currency_id")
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
    # Bagian kunci idempotensi impor isian dan unggah dokumen: naik hanya sesudah tindakannya berhasil, jadi percobaan
    # ulang sesudah waktu habis memakai kunci yang sama apa pun yang terbaca sesudahnya (versi isian, daftar berkas).
    impor_seq = fields.Integer(string="Urutan impor isian", default=0, readonly=True, copy=False, group_operator=None)
    dokumen_seq = fields.Integer(string="Urutan perubahan dokumen", default=0, readonly=True, copy=False, group_operator=None)
    # Bagian kunci Pilih dasar dan Pakai cadangan: naik sesudah keputusan berhasil. Pertahankan isian tidak menaikkan versi
    # isian, jadi tanpa penghitung keputusan yang sama berikutnya memakai kunci lama dan PajakMu memutar ulang jawabannya.
    keputusan_seq = fields.Integer(string="Urutan keputusan data DJP", default=0, readonly=True, copy=False,
                                   group_operator=None)
    boleh_edit = fields.Boolean(string="Isian bisa diubah")
    alasan_baca_saja = fields.Char(string="Alasan baca saja")
    perlu_keputusan_dasar = fields.Boolean(string="Perlu keputusan data DJP")
    isian_tersedia = fields.Boolean(string="Form isian tersedia", default=True)
    dasar_status = fields.Char(string="Data dasar DJP")
    cadangan_ada = fields.Boolean(string="Ada isian cadangan")
    jumlah_isian_cadangan = fields.Integer(string="Isian cadangan", group_operator=None)
    keputusan_pilihan = fields.Char(string="Keputusan data DJP")
    keputusan_pada = fields.Datetime(string="Diputuskan pada")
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
    signer_ids = fields.One2many("coretax.spt.tahunan.signer", "spt_id", string="Penandatangan")
    billing_ids = fields.One2many("coretax.spt.tahunan.billing", "spt_id", string="ID billing")
    billing_active = fields.Boolean(string="Ada ID billing aktif", compute="_compute_billing_active")
    can_send = fields.Boolean(string="Bisa dikirim ke DJP", compute="_compute_can_send")

    _sql_constraints = [("remote_uniq", "unique(company_id, aksatax_id)", "SPT ini sudah ada di Odoo.")]

    def _compute_currency_id(self):
        # Nilai dari PajakMu/Coretax selalu Rupiah, apa pun mata uang perusahaan Odoo.
        self.currency_id = self.env.ref("base.IDR")

    @api.depends("tahun_pajak", "pembetulan", "masa_pajak")
    def _compute_name(self):
        for rec in self:
            label = f"SPT Tahunan Badan {rec.tahun_pajak}"
            if rec.masa_pajak and rec.masa_pajak != "0112":
                label += f" ({rec.masa_pajak[:2]}–{rec.masa_pajak[2:]})"
            rec.name = label + (f" pembetulan {rec.pembetulan}" if rec.pembetulan else "")

    @api.depends("billing_ids.status", "billing_ids.kedaluwarsa_pada")
    def _compute_billing_active(self):
        for rec in self:
            rec.billing_active = any(line._status_now() in BILLING_ACTIVE for line in rec.billing_ids)

    @api.depends("stage", "isian_tersedia", "perlu_keputusan_dasar")
    def _compute_can_send(self):
        for rec in self:
            # Isian form PJAP mati: konsep DJP apa adanya boleh dikirim dari konsep siap, selain itu hanya draf/ditolak.
            stages = ("KONSEP_SIAP", "DRAF", "TOLAK") if not rec.isian_tersedia else ("DRAF", "TOLAK")
            rec.can_send = rec.stage in stages and not rec.perlu_keputusan_dasar

    # ── baca dari PajakMu ─────────────────────────────────────────────
    def _apply_spt(self, row):
        """Isi dari objek `spt` (daftar atau detail) PajakMu; bidang yang tidak ada dibiarkan."""
        self.ensure_one()
        self.sudo().write({"last_sync": fields.Datetime.now(), **self._spt_vals(row)})
        # Hanya detail yang membawa daftar ini (daftar SPT tidak): tanpa kuncinya baris yang ada dibiarkan.
        if "penandatangan" in row:
            self._sync_lines("signer_ids", row["penandatangan"], lambda r: {
                "name": " – ".join(part for part in (r.get("nama"), r.get("jabatan")) if part) or r["id"],
                "bawaan": bool(r.get("bawaan"))})
        if "billing" in row:
            self._sync_lines("billing_ids", row["billing"], lambda r: {
                "kode_billing": r.get("kodeBilling") or False, "jumlah": r.get("jumlah") or 0,
                "status": r.get("status") or False, "kedaluwarsa_pada": _parse_dt(r.get("kedaluwarsaPada"))})

    def _spt_vals(self, row):
        """Nilai bidang SPT dari objek `spt` PajakMu (tanpa waktu baca dan baris anak)."""
        vals = {}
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
        if "dasar" in row:
            dasar = row.get("dasar") or {}
            vals.update({"cadangan_ada": bool(dasar.get("cadanganAda")),
                         "jumlah_isian_cadangan": dasar.get("jumlahIsianCadangan") or 0,
                         "keputusan_pilihan": dasar.get("keputusanPilihan") or False,
                         "keputusan_pada": _timestamp(dasar["keputusanPada"]) if dasar.get("keputusanPada") else False})
        if row.get("batasLapor"):
            try:
                vals["batas_lapor"] = fields.Date.to_date(row["batasLapor"])
            except (ValueError, TypeError):
                pass
        for key, name in (("submittedAt", "submitted_at"), ("reportedAt", "reported_at"), ("updatedAt", "remote_updated_at")):
            if key in row:
                vals[name] = _timestamp(row[key]) if row.get(key) else False
        return vals

    def _sync_lines(self, field_name, rows, make_vals):
        """Samakan baris anak dengan daftar dari PajakMu (per ID PajakMu): ubah yang ada, tambah yang baru, hapus yang
        sudah tidak ada. Urutan mengikuti PajakMu."""
        self.ensure_one()
        lines = self[field_name].sudo()
        existing = {line.aksatax_id: line for line in lines}
        Line = self.env[self._fields[field_name].comodel_name].sudo()
        seen = set()
        for order, row in enumerate(rows or []):
            remote_id = row.get("id")
            if not remote_id or remote_id in seen:
                continue
            seen.add(remote_id)
            vals = {**make_vals(row), "sequence": order}
            if remote_id in existing:
                existing[remote_id].write(vals)
            else:
                Line.create({"spt_id": self.id, "aksatax_id": remote_id, **vals})
        lines.filtered(lambda line: line.aksatax_id not in seen).unlink()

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
        if exc.code == "IDEMPOTENCY_CONFLICT":
            # Permintaan sebelumnya (mis. yang waktu tunggunya habis) sudah diproses PajakMu dengan isian lain.
            return _("Permintaan sebelumnya untuk SPT ini sudah diproses PajakMu dengan isian yang berbeda. Tutup jendela "
                     "ini, Segarkan SPT untuk melihat statusnya, lalu ulangi bila masih perlu.")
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

    # ── keputusan data DJP, kirim ke DJP, hasil, ID billing ───────────
    def _check_manager(self):
        """Pembuat keputusan, pengirim, dan pembuat ID billing: Administrator Coretax (seperti izin SPT di PajakMu)."""
        if not self.env.user.has_group(MANAGER_GROUP):
            raise UserError(_("Hanya Administrator Coretax yang boleh mengirim SPT, memutuskan data DJP, atau membuat ID billing."))

    def _decide_base(self, choice):
        self.ensure_one()
        self._check_manager()
        if not self.perlu_keputusan_dasar:
            raise UserError(_("Data DJP tidak sedang menunggu keputusan. Segarkan statusnya dulu."))
        # Kunci dari SPT, pilihan, versi isian, dan urutan keputusan: klik ulang sesudah waktu habis diputar ulang PajakMu,
        # bukan diproses dua kali; keputusan sesudah keputusan yang berhasil (atau sesudah versi isian berubah) mendapat
        # kunci baru.
        key = (f"odoo-{db_uuid(self.env)}-spt-tahunan-{self.aksatax_id}-dasar-{choice}-v{self.versi_spt or 0}"
               f"-k{self.keputusan_seq}")
        result = self._call(
            "decide_spt_tahunan_base", self.aksatax_id, choice, key,
            timeout_message=_("PajakMu belum menjawab. Keputusan mungkin masih berjalan di PajakMu: segarkan statusnya "
                              "dulu sebelum memilih lagi."))
        self.sudo().write({"keputusan_seq": self.keputusan_seq + 1})
        self._apply_spt(result.get("spt") or {})
        done = result.get("hasil") or {}
        if choice == "DJP_TERBARU":
            message = _("Data DJP terbaru dipakai untuk %s. Isian sebelumnya tersimpan sebagai cadangan; "
                        "unduh templat Excel untuk mengisinya lagi atau pakai lagi isian cadangan.", self.name)
        else:
            message = _("Isian %(spt)s dipertahankan: %(dibawa)s isian dibawa, %(tidak)s tidak dipakai, %(konflik)s bentrok.",
                        spt=self.name, dibawa=done.get("isianDibawa", 0), tidak=done.get("isianTidakDipakai", 0),
                        konflik=done.get("konflik", 0))
        return self._notify(message, kind="warning" if done.get("konflik") else "success", sticky=bool(done.get("konflik")))

    def action_use_djp_data(self):
        """Pakai data DJP terbaru: isian di PajakMu dibuang (tersimpan sebagai cadangan)."""
        return self._decide_base("DJP_TERBARU")

    def action_keep_my_data(self):
        """Pertahankan isian yang sudah ada dan baca ulang konsep DJP."""
        return self._decide_base("ISIAN_SAYA")

    def action_apply_backup(self):
        """Pakai lagi isian sebelum data DJP diperbarui."""
        self.ensure_one()
        self._check_manager()
        if not self.cadangan_ada:
            raise UserError(_("Tidak ada isian cadangan untuk dipakai lagi."))
        key = (f"odoo-{db_uuid(self.env)}-spt-tahunan-{self.aksatax_id}-cadangan-v{self.versi_spt or 0}"
               f"-k{self.keputusan_seq}")
        result = self._call(
            "apply_spt_tahunan_backup", self.aksatax_id, key,
            timeout_message=_("PajakMu belum menjawab. Periksa isian SPT dulu sebelum mencoba lagi."))
        self.sudo().write({"keputusan_seq": self.keputusan_seq + 1})
        self._apply_spt(result.get("spt") or {})
        done = result.get("hasil") or {}
        return self._notify(_("Isian cadangan dipakai lagi: %(dibawa)s isian dibawa, %(tidak)s tidak dipakai, %(konflik)s bentrok.",
                              dibawa=done.get("isianDibawa", 0), tidak=done.get("isianTidakDipakai", 0),
                              konflik=done.get("konflik", 0)),
                            kind="warning" if done.get("konflik") else "success", sticky=bool(done.get("konflik")))

    def _send_blocked_reason(self):
        self.ensure_one()
        if self.stage in LOCKED_STAGES:
            return _("SPT ini sudah dikirim ke DJP. Pantau hasilnya lewat Cek hasil DJP.")
        if self.perlu_keputusan_dasar:
            return _("Data DJP berubah. Pilih sumber datanya dulu (Pakai data DJP terbaru atau Pertahankan isian saya).")
        if self.stage in KONSEP_STAGES:
            return _("Konsep belum siap dikirim. Segarkan statusnya, lalu muat data awal.")
        return _("SPT ini belum bisa dikirim pada tahap %s.", dict(TAHUNAN_STAGES).get(self.stage, self.stage))

    def action_open_send(self):
        """Buka konfirmasi kirim. Status, versi isian, dan penandatangan dibaca ulang dari PajakMu lebih dulu."""
        self.ensure_one()
        self._check_manager()
        row = (self._call("get_spt_tahunan", self.aksatax_id) or {}).get("spt") or {}
        if "penandatangan" not in row:
            # PajakMu sebelum 10 Des 2026 tidak mengirim daftar penandatangan dan belum punya rute kirim.
            raise UserError(_(OLD_PAJAKMU_MESSAGE))
        self._apply_spt(row)
        if not self.can_send:
            raise UserError(self._send_blocked_reason())
        if not self.signer_ids:
            raise UserError(_("Belum ada penandatangan SPT yang aktif dan ber-NIK untuk entitas ini. Atur di PajakMu "
                              "(Pengguna & peran › Akses Coretax), lalu segarkan SPT ini."))
        return {"type": "ir.actions.act_window", "name": _("Kirim SPT Tahunan ke DJP"),
                "res_model": "coretax.spt.tahunan.send.wizard", "view_mode": "form", "target": "new",
                "context": {"default_spt_id": self.id}}

    def action_check_result(self):
        """Periksa DJP sekarang untuk SPT yang terkirim atau menunggu pembayaran."""
        self.ensure_one()
        if self.stage not in ("TERKIRIM", "BAYAR"):
            raise UserError(_("Hasil DJP dicek untuk SPT yang sudah dikirim atau menunggu pembayaran."))
        before = self.stage
        result = self._call("check_spt_tahunan_result", self.aksatax_id, f"odoo-spt-tahunan-hasil-{uuid.uuid4().hex}")
        self._apply_spt(result.get("spt") or {})
        if self.stage == "LAPOR":
            return self._notify(_("%s dilaporkan. SPT dan BPE bisa diunduh.", self.name))
        if self.stage == "BAYAR":
            message = (_("Pembayaran belum tercatat di DJP. Cek lagi setelah membayar.") if before == "BAYAR"
                       else _("%s diterima DJP. Bayar kurang bayarnya, lalu cek hasil lagi.", self.name))
            return self._notify(message, kind="warning")
        if self.stage == "TOLAK":
            return self._notify(_("DJP menolak %(spt)s: %(pesan)s", spt=self.name, pesan=self.pesan or _("lihat keterangan")),
                                kind="danger", sticky=True)
        return self._notify(_("DJP masih memproses %s. Cek lagi sebentar lagi.", self.name), kind="info")

    def action_open_billing(self):
        """Buka formulir ID billing PPh Pasal 29 untuk SPT yang menunggu pembayaran."""
        self.ensure_one()
        self._check_manager()
        self._apply_spt((self._call("get_spt_tahunan", self.aksatax_id) or {}).get("spt") or {})
        if self.stage != "BAYAR":
            raise UserError(_("ID billing dibuat setelah SPT diterima DJP dan menunggu pembayaran. Cek hasil DJP dulu."))
        paid = self.billing_ids.filtered(lambda line: line.status == "PAID")
        if paid:
            raise UserError(_("ID billing %s sudah dibayar. Cek hasil DJP: pembayarannya dicatat DJP sesudahnya.",
                              paid[0].kode_label))
        active = self.billing_ids.filtered(lambda line: line._status_now() in BILLING_ACTIVE)
        if active:
            raise UserError(_("Sudah ada ID billing yang aktif: %s. Bayar dengan kode itu, lalu cek hasil DJP.",
                              active[0].kode_label))
        return {"type": "ir.actions.act_window", "name": _("Buat ID billing PPh Pasal 29"),
                "res_model": "coretax.spt.tahunan.billing.wizard", "view_mode": "form", "target": "new",
                "context": {"default_spt_id": self.id}}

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

    # ── layar Isi SPT (dipanggil lewat RPC dari client action coretax_spt_tahunan_isian) ──
    def _isian_check(self):
        """Method isian bisa dipanggil lewat RPC: hanya Pengguna Coretax, dan hanya SPT perusahaan yang boleh dibacanya."""
        self.ensure_one()
        if not self.env.user.has_group(USER_GROUP):
            raise AccessError(_("Hanya Pengguna Coretax yang boleh membuka atau mengubah isian SPT Tahunan."))
        self.check_access_rights("read")
        self.check_access_rule("read")

    def _apply_isian(self, isian):
        """Kepala SPT dari isian: hanya bidang yang berubah yang ditulis, tanpa waktu baca, supaya layar Isi SPT tidak
        menulis baris SPT tanpa perlu (tulisan yang bentrok membuat Odoo mengulang seluruh permintaan)."""
        self.ensure_one()
        vals = self._spt_vals({key: isian[key] for key in ISIAN_HEADER_KEYS if key in isian})
        changed = {name: value for name, value in vals.items() if self[name] != value}
        if changed:
            self.sudo().write(changed)

    def _isian_tulis_check(self):
        """Tulis isian/dokumen hanya bila SPT masih bisa diubah (bukan konsep, terkirim, dibayar, atau dilaporkan)."""
        self._isian_check()
        reason = self._read_only_reason()
        if reason:
            raise UserError(_("Isian SPT ini tidak bisa diubah: %s. Muat ulang layar Isi SPT.", reason))

    def _isian_kunci(self):
        """Kunci baris SPT sebelum memanggil PajakMu. Bila baris ini bentrok dengan tulisan lain, Odoo mengulang seluruh
        permintaan; dengan kunci di awal, pengulangan itu terjadi sebelum isian terkirim, bukan sesudahnya (terkirim dua
        kali)."""
        # tulisan tertunda (mis. cache definisi form) ke database dulu: bentroknya juga terjadi sebelum PajakMu dipanggil
        self.env.flush_all()
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute(f'SELECT id FROM "{self._table}" WHERE id = %s FOR UPDATE NOWAIT', [self.id])
        except pg_errors.LockNotAvailable as exc:
            raise UserError(_("SPT ini sedang diperbarui proses lain (mis. simpanan lain yang belum selesai). Tunggu "
                              "sebentar, lalu simpan lagi.")) from exc

    def _isian_kepala(self):
        self.ensure_one()
        return {"id": self.id, "name": self.display_name, "stage": self.stage,
                "stage_label": dict(TAHUNAN_STAGES).get(self.stage, self.stage), "versi_spt": self.versi_spt,
                "baca_saja": self._read_only_reason() or False}

    @staticmethod
    def _isian_nilai_valid(nilai):
        def scalar(value):
            if isinstance(value, str):
                return len(value) <= ISIAN_TEKS_MAX
            if isinstance(value, bool) or value is None:
                return True
            if isinstance(value, float) and not math.isfinite(value):
                return False  # NaN/Infinity: JSON-RPC Odoo menerimanya, PajakMu tidak
            return isinstance(value, (int, float)) and abs(value) <= ISIAN_ANGKA_MAX
        return (isinstance(nilai, dict) and len(nilai) <= ISIAN_KUNCI_MAX
                and all(isinstance(k, str) and 0 < len(k) <= ISIAN_KUNCI_PANJANG_MAX for k in nilai)
                and all(map(scalar, nilai.values())))

    @staticmethod
    def _isian_versi(versi_spt):
        if not isinstance(versi_spt, int) or isinstance(versi_spt, bool) or versi_spt < 0:
            raise UserError(_("Versi isian tidak valid. Muat ulang layar Isi SPT."))

    def _isian_simpan(self, method, *args):
        """Simpan ke PajakMu. Galat 409/422 dikembalikan sebagai `galat` supaya layar menyimpan perubahan lokal dan menandai
        kolomnya; galat lain menjadi pesan biasa."""
        self._isian_kunci()
        try:
            result = getattr(self._client(), method)(*args)
        except AksaTaxError as exc:
            if exc.status in ISIAN_GALAT_STATUS:
                return {"galat": {"code": exc.code, "message": exc.user_message, "details": exc.details or exc.data or []}}
            if exc.code == "TIMEOUT" or exc.status in ISIAN_TAK_PASTI_STATUS:
                raise UserError(_("PajakMu belum memastikan simpanan ini (waktu tunggu habis atau layanan sedang sibuk); "
                                  "isian mungkin sudah tersimpan. Muat ulang layar Isi SPT dulu sebelum menyimpan lagi.")) from exc
            raise UserError(self._friendly(exc)) from exc
        result = result if isinstance(result, dict) else {}
        isian = result.get("isian")
        if not isinstance(isian, dict):
            # Jawaban simpan tanpa isian: baca ulang supaya layar tidak memakai versi lama.
            try:
                isian = self._call("spt_tahunan_isian", self.aksatax_id)
            except UserError as exc:
                raise UserError(_("Isian tersimpan di PajakMu, tetapi isian terbarunya belum terbaca. Muat ulang layar "
                                  "Isi SPT sebelum menyimpan lagi.")) from exc
        self._apply_isian(isian)
        catatan = result.get("catatanSimpan")
        return {"isian": isian, "catatan": catatan if isinstance(catatan, dict) else {}, "spt": self._isian_kepala()}

    def isian_simpan_induk(self, versi_spt, nilai):
        """Simpan isian induk dan isian lampiran di luar tabel (kunci yang berubah saja)."""
        self._isian_tulis_check()
        self._isian_versi(versi_spt)
        if not nilai:
            raise UserError(_("Tidak ada isian yang berubah."))
        if not self._isian_nilai_valid(nilai):
            raise UserError(_("Isian tidak valid: setiap nilai harus teks (paling panjang %s huruf), angka, ya/tidak, atau kosong.",
                              ISIAN_TEKS_MAX))
        return self._isian_simpan("save_spt_tahunan_induk", self.aksatax_id, versi_spt, nilai)

    def isian_simpan_tabel(self, versi_spt, bagian, baris, hapus):
        """Simpan satu tabel lampiran: baris baru tanpa id, baris berubah dengan id + versi, dan baris yang dihapus."""
        self._isian_tulis_check()
        self._isian_versi(versi_spt)
        if not isinstance(bagian, str) or not bagian:
            raise UserError(_("Tabel lampiran tidak dikenal."))
        if not isinstance(baris, list) or not isinstance(hapus, list) or not (baris or hapus):
            raise UserError(_("Tidak ada baris yang berubah."))
        if len(baris) > ISIAN_BARIS_MAX or len(hapus) > ISIAN_BARIS_MAX:
            raise UserError(_("Paling banyak %s baris per simpan. Simpan sebagian dulu.", ISIAN_BARIS_MAX))
        if sum(len(row.get("nilai") or {}) for row in baris if isinstance(row, dict)
               and isinstance(row.get("nilai"), dict)) > ISIAN_SEL_MAX:
            raise UserError(_("Paling banyak %s sel per simpan tabel. Simpan sebagian dulu.", ISIAN_SEL_MAX))
        for row in baris:
            if not (isinstance(row, dict) and set(row) <= {"id", "versi", "nilai"} and self._isian_nilai_valid(row.get("nilai"))
                    and isinstance(row.get("id", ""), str)
                    and (("id" in row) == ("versi" in row))
                    and (isinstance(row.get("versi", 0), int) and not isinstance(row.get("versi"), bool))):
                raise UserError(_("Baris tabel tidak valid. Muat ulang layar Isi SPT."))
        for row in hapus:
            if not (isinstance(row, dict) and set(row) == {"id", "versi"} and isinstance(row["id"], str)
                    and isinstance(row["versi"], int) and not isinstance(row["versi"], bool)):
                raise UserError(_("Baris yang dihapus tidak valid. Muat ulang layar Isi SPT."))
        return self._isian_simpan("save_spt_tahunan_tabel", self.aksatax_id, versi_spt, bagian, baris, hapus)

    def _isian_formulir(self):
        """Definisi form yang tersimpan di koneksi (diambil dari PajakMu bila belum ada)."""
        connection = self.env["coretax.connection"]._for_company(self.company_id)
        return connection._spt_formulir(None, lambda: self._call("spt_tahunan_formulir"))

    def _isian_dokumen_galat(self, method, *args, timeout_message=None, client=None, jawaban=None):
        """Unggah/kosongkan dokumen lalu baca ulang daftarnya; galat 409/422 dikembalikan sebagai data. `client` boleh
        diberikan supaya pemanggil bisa membaca `client.replayed` sesudahnya; `jawaban` (list) menerima bodi jawaban
        PajakMu atas unggah/kosongkan itu."""
        try:
            body = getattr(client or self._client(), method)(*args)
            if jawaban is not None:
                jawaban.append(body if isinstance(body, dict) else {})
        except AksaTaxError as exc:
            if exc.status in ISIAN_GALAT_STATUS:
                # Dokumen tidak punya kolom untuk ditandai: alasan penolakan (details) ikut di pesannya.
                return {"galat": {"code": exc.code, "message": exc.full_message(), "details": exc.details or exc.data or []}}
            if timeout_message and (exc.code == "TIMEOUT" or exc.status in ISIAN_TAK_PASTI_STATUS):
                raise UserError(timeout_message) from exc
            raise UserError(self._friendly(exc)) from exc
        # perubahan slot terkonfirmasi: unggahan berikutnya (berkas yang sama sekalipun) memakai kunci baru
        self.sudo().write({"dokumen_seq": self.dokumen_seq + 1})
        try:
            return self.isian_dokumen()
        except UserError as exc:
            # galat di sini membatalkan kenaikan urutan dan menyebut tindakan yang berhasil gagal: cukup catatan
            return {"catatan": _("Perubahan dokumen tersimpan di PajakMu, tetapi daftar berkas belum terbaca (%s). "
                                 "Daftar dibaca ulang.", exc.args[0] if exc.args else "")}

    def isian_dokumen(self):
        """Nama berkas dokumen pendukung per slot (dibaca langsung dari PajakMu)."""
        self._isian_check()
        return {"berkas": self._call("spt_tahunan_dokumen_pendukung", self.aksatax_id)}

    def isian_unggah_dokumen(self, jns, nama, isi_base64):
        """Unggah satu berkas ke slot `jns`. Slot dan ekstensinya dari definisi form; berkas kosong atau > 10 MB ditolak."""
        self._isian_tulis_check()
        if not (isinstance(jns, str) and isinstance(nama, str) and isinstance(isi_base64, str)):
            raise UserError(_("Data unggahan tidak valid. Muat ulang layar Isi SPT, lalu pilih berkasnya lagi."))
        nama = nama.strip()
        if len(nama) > DOKUMEN_NAMA_MAX:
            raise UserError(_("Nama berkas paling panjang %s huruf. Ganti nama berkasnya, lalu unggah lagi.", DOKUMEN_NAMA_MAX))
        # Perkiraan ukuran dari panjang base64 sebelum didekode: berkas raksasa tidak dimuat ke memori dua kali.
        if len(isi_base64.rstrip("=")) * 3 // 4 > DOKUMEN_MAX_BYTES:
            raise UserError(_("Berkas %s lebih dari 10 MB. Perkecil berkasnya lalu unggah lagi.", nama))
        slot = next((d for d in self._isian_formulir().get("dokumen") or [] if d.get("jns") == jns), None)
        if not slot:
            raise UserError(_("Slot dokumen %s tidak dikenal. Muat ulang layar Isi SPT.", jns))
        allowed = [ext.lower() for ext in slot.get("ekstensi") or []]
        ext = nama.rsplit(".", 1)[1].lower() if "." in nama else ""
        if ext not in allowed:
            raise UserError(_("Berkas %s tidak bisa diunggah ke slot ini. Jenis berkas yang diterima: %s.",
                              nama or "-", ", ".join(allowed)))
        try:
            content = base64.b64decode(isi_base64 or "", validate=True)
        except (binascii.Error, ValueError) as exc:
            raise UserError(_("Isi berkas tidak terbaca. Pilih berkasnya lagi.")) from exc
        if not content:
            raise UserError(_("Berkas %s kosong.", nama))
        if len(content) > DOKUMEN_MAX_BYTES:
            raise UserError(_("Berkas %s lebih dari 10 MB. Perkecil berkasnya lalu unggah lagi.", nama))
        # Kunci dari SPT, slot, isi berkas, dan urutan perubahan dokumen dari Odoo: unggah ulang sesudah waktu habis tidak
        # menggandakan berkas (urutan baru naik sesudah unggah/kosongkan yang berhasil); berkas yang sama sesudah slotnya
        # diubah dari Odoo menjadi unggahan baru. Isi berkas ikut kunci karena PajakMu tidak memasukkannya ke sidik jari.
        self._isian_kunci()
        for _attempt in range(2):
            key = (f"odoo-{db_uuid(self.env)}-spt-tahunan-{self.aksatax_id}-dokumen-{jns}-{self.dokumen_seq}-"
                   f"{ringkas(content)}")
            client = self._client()
            jawaban = []
            result = self._isian_dokumen_galat(
                "upload_spt_tahunan_dokumen", self.aksatax_id, jns, nama, content,
                DOKUMEN_MIME.get(ext, "application/octet-stream"), key, client=client, jawaban=jawaban,
                timeout_message=_("PajakMu belum memastikan unggahan ini; berkas mungkin sudah terunggah. Daftar dokumen "
                                  "dibaca ulang: periksa dulu sebelum mengunggah lagi."))
            # Jawaban putar ulang (kunci yang sama pernah berhasil) padahal berkasnya tidak ada lagi di slot: berkas itu
            # dihapus langsung di PajakMu sesudahnya. Urutan dokumen sudah naik, jadi unggah sekali lagi dengan kunci baru.
            # Dibandingkan dengan nama yang disimpan PajakMu (jawaban `nama`, atau dibersihkan seperti PajakMu), bukan nama
            # asli: koma, #, dan garis miring diganti "_".
            stored = (jawaban[0].get("nama") if jawaban else None) or _nama_berkas_aman(nama)
            gone = client.replayed and "berkas" in result and stored not in ((result.get("berkas") or {}).get(jns) or [])
            if not gone:
                return result
        return result

    def isian_hapus_dokumen(self, jns):
        """Kosongkan satu slot dokumen pendukung (semua berkasnya)."""
        self._isian_tulis_check()
        slot = isinstance(jns, str) and any(d.get("jns") == jns for d in self._isian_formulir().get("dokumen") or [])
        if not slot:
            raise UserError(_("Slot dokumen %s tidak dikenal. Muat ulang layar Isi SPT.", jns))
        self._isian_kunci()
        return self._isian_dokumen_galat(
            "delete_spt_tahunan_dokumen", self.aksatax_id, jns,
            timeout_message=_("PajakMu belum memastikan penghapusan ini; berkasnya mungkin sudah terhapus. Daftar "
                              "dokumen dibaca ulang: periksa dulu sebelum mencoba lagi."))

    def isian_buka(self):
        """Isian dan definisi form untuk layar Isi SPT. Isian tidak disimpan di Odoo; kepala SPT diperbarui."""
        self._isian_check()
        isian = self._call("spt_tahunan_isian", self.aksatax_id)
        self._apply_isian(isian)
        connection = self.env["coretax.connection"]._for_company(self.company_id)
        formulir = connection._spt_formulir(isian.get("versiFormulir"), lambda: self._call("spt_tahunan_formulir"))
        return {"spt": self._isian_kepala(), "formulir": formulir, "isian": isian}

    def action_open_isian(self):
        """Layar Isi SPT (client action): isian induk, lampiran, dan dokumen pendukung langsung di Odoo."""
        self.ensure_one()
        return {"type": "ir.actions.client", "tag": "coretax_spt_tahunan_isian", "name": _("Isi SPT"),
                "params": {"spt_id": self.id}, "context": {"active_id": self.id}}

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

    def action_download_billing(self):
        self.ensure_one()
        return self._download_pdf("billing", "Billing")

    def action_download_bpe(self):
        self.ensure_one()
        if not (self.ada_bpe or self.stage == "LAPOR"):
            raise UserError(_("BPE baru tersedia setelah SPT Tahunan dilaporkan ke DJP. Segarkan statusnya dulu."))
        return self._download_pdf("bpe", "BPE")


class CoretaxSptTahunanSigner(models.Model):
    """Penandatangan yang bisa dipilih saat mengirim SPT Tahunan (daftar dari PajakMu; NIK tidak pernah sampai ke Odoo)."""

    _name = "coretax.spt.tahunan.signer"
    _description = "Penandatangan SPT Tahunan Coretax"
    _order = "sequence, id"

    spt_id = fields.Many2one("coretax.spt.tahunan", string="SPT", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="spt_id.company_id", store=True, string="Perusahaan")
    sequence = fields.Integer(default=10)
    aksatax_id = fields.Char(string="ID PajakMu", required=True)
    name = fields.Char(string="Penandatangan", required=True)
    bawaan = fields.Boolean(string="Bawaan")


class CoretaxSptTahunanBilling(models.Model):
    """ID billing PPh Pasal 29 yang dibuat dari SPT Tahunan (daftar dari PajakMu, terbaru dulu)."""

    _name = "coretax.spt.tahunan.billing"
    _description = "ID billing SPT Tahunan Coretax"
    _order = "sequence, id"

    spt_id = fields.Many2one("coretax.spt.tahunan", string="SPT", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="spt_id.company_id", store=True, string="Perusahaan")
    currency_id = fields.Many2one(related="spt_id.currency_id", string="Mata uang")
    sequence = fields.Integer(default=10)
    aksatax_id = fields.Char(string="ID PajakMu", required=True)
    kode_billing = fields.Char(string="Kode billing")
    kode_label = fields.Char(string="Kode billing", compute="_compute_labels")
    jumlah = fields.Monetary(string="Jumlah", currency_field="currency_id")
    status = fields.Char(string="Kode status")
    status_label = fields.Char(string="Status", compute="_compute_labels")
    kedaluwarsa_pada = fields.Datetime(string="Batas bayar")

    def _status_now(self):
        """Status saat ini: ID billing UNPAID yang lewat batas bayar = EXPIRED walau belum disegarkan (aturan PajakMu)."""
        self.ensure_one()
        if self.status == "UNPAID" and self.kedaluwarsa_pada and self.kedaluwarsa_pada <= fields.Datetime.now():
            return "EXPIRED"
        return self.status

    @api.depends("kode_billing", "status", "kedaluwarsa_pada")
    def _compute_labels(self):
        for rec in self:
            rec.kode_label = re.sub(r"(\d{4})(?=\d)", r"\1 ", rec.kode_billing) if rec.kode_billing else _("Belum terbit")
            status = rec._status_now()
            rec.status_label = _(BILLING_STATUS.get(status or "", status or ""))
