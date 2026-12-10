import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..tools.client import TRANSIENT_CODES, AksaTaxError

RETUR_STATES = [
    ("new", "Baru"),
    ("draft", "Draft di PajakMu"),
    ("pending_approval", "Menunggu persetujuan di PajakMu"),
    ("submitted", "Dikirim"),
    ("approved", "Disetujui DJP"),
    ("rejected", "Ditolak DJP"),
    ("cancel_requested", "Proses batal"),
    ("cancelled", "Dibatalkan"),
    ("error", "Gagal - perlu tindakan"),
]
REMOTE_RETUR_STATES = {
    # Siap kirim di PajakMu: masih draft dari sisi Odoo (belum terkirim ke DJP, bisa dikirim dari Odoo).
    "DRAFT": "draft", "VALIDATED": "draft", "PENDING_APPROVAL": "pending_approval", "SUBMITTED": "submitted",
    "APPROVED": "approved", "REJECTED": "rejected", "CANCEL_REQUESTED": "cancel_requested", "CANCELLED": "cancelled",
}
# Nota retur yang masih berlaku di PajakMu (menahan faktur kredit Odoo).
LIVE_STATES = ("draft", "pending_approval", "submitted", "approved", "cancel_requested")
SENDABLE_STATES = ("new", "draft", "error")
ATTENTION_STATES = ("rejected", "error")
NOT_FOUND_MESSAGE = "Nota retur tidak ditemukan di PajakMu. Kirim ulang dari Odoo."
# Aturan PajakMu/Coretax: retur atas faktur keluaran dibuat pembeli di Coretax, bukan oleh penjual.
KELUARAN_MESSAGE = ("Retur atas faktur keluaran dibuat oleh pembeli di Coretax, bukan dari Odoo. "
                    "Tarik returnya dari DJP di PajakMu › Retur pajak.")
# Nilai retur per barang/jasa: field Odoo -> field PajakMu (`items[]`) dan field faktur asal / sudah diretur.
ITEM_VALUES = [
    ("retur_jumlah", "returJmlBrgJasa", "jmlBrgJasa"),
    ("retur_diskon", "returDiskon", "diskon"),
    ("retur_dpp", "returDpp", "dpp"),
    ("retur_dpp_lain", "returDppLain", "dppLain"),
    ("retur_ppn", "returPpn", "ppn"),
    ("retur_ppnbm", "returPpnbm", "ppnbm"),
]
# Derau pecahan saat membandingkan nilai retur dengan sisa/nota kredit (bukan toleransi rupiah).
NOISE = 1e-6


class CoretaxRetur(models.Model):
    """Nota retur (pengembalian BKP/JKP) di PajakMu untuk satu faktur kredit Odoo.

    Retur baru hanya untuk sisi masukan (nota kredit vendor) atas faktur masukan
    yang sudah ada di PajakMu, per barang/jasa. Retur keluaran lama tetap
    disinkronkan dan bisa dibatalkan."""

    _name = "coretax.retur"
    _description = "Nota Retur Coretax"
    _inherit = ["mail.thread"]
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(string="Nota retur", compute="_compute_name", store=True)
    sisi = fields.Selection([("keluaran", "Keluaran"), ("masukan", "Masukan")], string="Sisi", required=True)
    move_id = fields.Many2one("account.move", string="Faktur kredit Odoo", required=True, ondelete="restrict",
                              index=True, check_company=True)
    origin_move_id = fields.Many2one("account.move", string="Faktur asal", related="move_id.reversed_entry_id",
                                     store=True, index=True)
    faktur_id = fields.Many2one("coretax.faktur", string="e-Faktur asal", index=True, ondelete="restrict",
                                check_company=True)
    nomor_faktur = fields.Char(string="Nomor Faktur Pajak asal")
    partner_id = fields.Many2one("res.partner", string="Lawan transaksi", check_company=True)
    nomor_dokumen_retur = fields.Char(string="Nomor dokumen retur", required=True)
    tanggal_retur = fields.Date(string="Tanggal retur", required=True)
    masa = fields.Integer(string="Masa pajak", compute="_compute_masa_tahun", store=True)
    tahun = fields.Integer(string="Tahun pajak", compute="_compute_masa_tahun", store=True)
    company_id = fields.Many2one(related="move_id.company_id", store=True, index=True)
    currency_id = fields.Many2one("res.currency", string="Mata uang", compute="_compute_currency_id")
    nilai_dpp = fields.Monetary(string="DPP retur")
    nilai_ppn = fields.Monetary(string="PPN retur")
    nilai_ppnbm = fields.Monetary(string="PPnBM retur")
    tarif_ppn = fields.Float(string="Tarif PPN (%)", default=12)
    referensi = fields.Char(string="Referensi")
    faktur_masukan_id = fields.Char(string="ID faktur masukan PajakMu", copy=False,
                                    help="Faktur masukan di PajakMu yang diretur (hasil tarikan dari DJP).")
    is_creditable = fields.Boolean(string="Retur dapat dikreditkan", default=True)
    line_ids = fields.One2many("coretax.retur.line", "retur_id", string="Barang/jasa diretur", copy=True)

    state = fields.Selection(RETUR_STATES, string="Status", default="new", required=True, index=True, tracking=True)
    aksatax_id = fields.Char(string="ID PajakMu", readonly=True, copy=False, index=True)
    last_error = fields.Text(string="Keterangan dari PajakMu/DJP", readonly=True, copy=False)
    error_code = fields.Char(string="Kode galat", readonly=True, copy=False)
    version = fields.Integer(string="Versi", default=1, readonly=True, copy=False)
    send_attempt = fields.Integer(string="Percobaan kirim", default=0, readonly=True, copy=False)
    cancel_attempt = fields.Integer(string="Percobaan batal", default=0, readonly=True, copy=False)
    last_sync = fields.Datetime(string="Diperbarui dari PajakMu", readonly=True, copy=False)
    last_event_seq = fields.Integer(string="Urutan event PajakMu terakhir", readonly=True, copy=False,
                                    help="Event PajakMu dengan urutan ini atau lebih lama sudah diterapkan dan diabaikan.")
    alasan_batal = fields.Char(string="Alasan batal", readonly=True, copy=False)

    def _compute_currency_id(self):
        # Nilai dari PajakMu/Coretax selalu Rupiah, apa pun mata uang perusahaan Odoo.
        self.currency_id = self.env.ref("base.IDR")

    @api.depends("nomor_dokumen_retur")
    def _compute_name(self):
        for rec in self:
            rec.name = rec.nomor_dokumen_retur or _("Nota retur")

    @api.depends("tanggal_retur")
    def _compute_masa_tahun(self):
        for rec in self:
            rec.masa = rec.tanggal_retur.month if rec.tanggal_retur else 0
            rec.tahun = rec.tanggal_retur.year if rec.tanggal_retur else 0

    def _idempotency_base(self):
        uuid = self.env["ir.config_parameter"].sudo().get_param("database.uuid", "odoo")
        return f"odoo-{uuid}-retur-{self.id}-v{self.version}"

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.filtered("line_ids")._sync_totals_from_lines()
        return records

    def _sync_totals_from_lines(self):
        for rec in self:
            lines = rec.line_ids
            super(CoretaxRetur, rec).write({
                "nilai_dpp": sum(lines.mapped("retur_dpp")), "nilai_ppn": sum(lines.mapped("retur_ppn")),
                "nilai_ppnbm": sum(lines.mapped("retur_ppnbm")),
            })

    def write(self, vals):
        if "line_ids" in vals:
            result = self._write_state(vals)
            self.filtered("line_ids")._sync_totals_from_lines()
            return result
        return self._write_state(vals)

    def _write_state(self, vals):
        state = vals.get("state")
        # Kembali ke "approved" dari "cancel_requested" = DJP menolak pembatalan.
        cancel_rejected = (self.filtered(lambda r: r.state == "cancel_requested")
                           if state == "approved" else self.browse())
        left_approval = (self.filtered(lambda r: r.state == "pending_approval")
                         if state and state != "pending_approval" else self.browse())
        result = super().write(vals)
        for rec in cancel_rejected:
            rec.move_id.message_post(body=_(
                "Pembatalan nota retur %(nomor)s tidak berhasil: %(alasan)s. Nota retur tetap berlaku.",
                nomor=rec.nomor_dokumen_retur, alasan=rec.last_error or _("tanpa keterangan")))
        for rec in left_approval:
            rec._notify_approval_result()
        return result

    def _notify_approval_result(self):
        """Status baru saja keluar dari "Menunggu persetujuan di PajakMu" (polling / Perbarui status)."""
        self.ensure_one()
        nomor = self.nomor_dokumen_retur
        if self.state in ("submitted", "approved", "rejected"):
            body = _("Nota retur %s disetujui di PajakMu dan dikirim ke DJP.", nomor)
        elif self.state == "draft" and self.last_error:
            # PajakMu: lastError "Dikembalikan ke draf: <catatan>"; awalannya tidak diulang di pesan
            reason = re.sub(r"^Dikembalikan ke draf:\s*", "", self.last_error).strip().rstrip(".")
            body = _("Nota retur %(nomor)s dikembalikan ke draft di PajakMu: %(alasan)s.",
                     nomor=nomor, alasan=reason or _("tanpa keterangan"))
        elif self.state == "draft":
            body = _("Nota retur %s tidak lagi menunggu persetujuan di PajakMu dan belum dikirim ke DJP. "
                     "Klik Kirim ke DJP di nota retur untuk mengirimnya.", nomor)
        else:
            return
        self.move_id.message_post(body=body)

    # ── kirim ke PajakMu ──────────────────────────────────────────────
    def _payload(self):
        """Isi POST /nota-retur: retur faktur masukan per barang/jasa (IF_TXR_017)."""
        self.ensure_one()
        if self.sisi == "keluaran":
            raise UserError(_(KELUARAN_MESSAGE))
        payload = {
            "sisi": "MASUKAN",
            "fakturMasukanId": self.faktur_masukan_id,
            "tanggalRetur": fields.Date.to_string(self.tanggal_retur),
            "isCreditable": bool(self.is_creditable),
            "items": [line._payload() for line in self.line_ids.sorted("index") if line._has_value()],
            "referensi": (self.referensi or self.move_id.name or self.nomor_dokumen_retur or "")[:100],
        }
        if self.nomor_dokumen_retur:
            payload["nomorDokumenRetur"] = self.nomor_dokumen_retur[:50]
        return payload

    def _check_before_send(self, client=None):
        """Daftar masalah (kalimat Indonesia) yang menghalangi pengiriman; kosong = siap. Dengan `client`, sisa faktur
        masukan di PajakMu juga dicek ulang sebelum nota retur dibuat."""
        self.ensure_one()
        if self.sisi == "keluaran":
            return [_(KELUARAN_MESSAGE)]
        problems = []
        if not self.faktur_masukan_id:
            problems.append(_("Faktur masukan asal belum dipilih. Kirim nota retur lewat tombol Kirim nota retur "
                              "di nota kredit vendor."))
        if not any(line.retur_dpp > 0 for line in self.line_ids):
            problems.append(_("DPP retur harus lebih dari 0 pada minimal satu barang/jasa."))
        indexes = self.line_ids.mapped("index")
        if len(indexes) != len(set(indexes)):
            problems.append(_("Barang/jasa yang sama tercantum dua kali."))
        problems += self._credit_note_problems(self.move_id, self.line_ids)
        # kiriman yang habis waktu dsb. diulang dengan kunci yang sama: nota retur mungkin sudah mengurangi sisanya
        if client and not problems and not self.aksatax_id and self.error_code not in TRANSIENT_CODES:
            problems += self._remainder_problems(client)
        return problems

    @api.model
    def _credit_note_problems(self, move, lines):
        """Masalah bila total DPP/PPN/PPnBM retur (`lines`: barang/jasa nota retur atau wizard) melebihi nota kredit
        Odoo `move`. PPN nota kredit dibulatkan ke bawah per baris, sedangkan nilai DJP per barang/jasa bisa berbeda
        pembulatannya: toleransi Rp1 per barang/jasa yang diretur. DPP hanya dibatasi bila DPP nota kredit dikenali
        (lebih dari 0) dan nota kreditnya Rupiah (nilai DJP valas memakai kurs KMK, bukan kurs pembukuan); PPN hanya bila
        PPN nota kredit lebih dari 0 (mis. PPN masukan tidak dapat dikreditkan: 0 di Odoo, tidak 0 di DJP)."""
        lines = lines.filtered(lambda l: any(l[field] for field, _key, _asal in ITEM_VALUES))
        amounts = move._coretax_retur_amounts()
        currency = self.env.ref("base.IDR")
        problems = []
        for field, key, label in (("retur_dpp", "dpp", "DPP"), ("retur_ppn", "ppn", "PPN"),
                                  ("retur_ppnbm", "ppnbm", "PPnBM")):
            if key == "dpp" and (amounts["dpp"] <= 0 or move.currency_id != currency):
                continue
            if key == "ppn" and amounts["ppn"] <= 0:
                continue
            total = sum(lines.mapped(field))
            if total > amounts[key] + len(lines) + NOISE:
                problems.append(_("Total %(label)s retur (%(total)s) melebihi %(label)s nota kredit %(move)s "
                                  "(%(credit)s). Sesuaikan nilai retur dengan nota kreditnya.", label=label,
                                  total=currency.format(total), move=move.name, credit=currency.format(amounts[key])))
        return problems

    def _remainder_problems(self, client):
        """Cek ulang sisa per barang/jasa faktur masukan di PajakMu sebelum nota retur dibuat di sana (nilainya bisa
        diubah setelah wizard). Bila sisa tidak terbaca, cek dilewati: PajakMu memeriksa sisa sendiri saat membuat."""
        self.ensure_one()
        try:
            detail = client.retur_faktur_masukan_items(self.faktur_masukan_id)
        except AksaTaxError:
            return []
        remaining = {line["index"]: line for line in self.env["coretax.retur.wizard"]._lines_from_detail(detail)}
        problems = []
        for line in self.line_ids.filtered(lambda l: l._has_value()):
            rest = remaining.get(line.index)
            if rest is None:
                problems.append(_("%(nama)s: barang/jasa no. %(index)s tidak ada di faktur masukan asal.",
                                  nama=line.nama or "-", index=line.index))
                continue
            for field, _key, _asal in ITEM_VALUES:
                sisa = rest[f"sisa_{field[6:]}"]
                if line[field] > sisa + NOISE:
                    problems.append(_("%(nama)s: %(label)s retur melebihi sisa faktur asal (%(sisa)s).",
                                      nama=line.nama or "-", label=line._fields[field].string, sisa=sisa))
        return problems

    def _record_error(self, exc, **extra):
        self.write({"state": "error", "last_error": exc.user_message, "error_code": exc.code or False,
                    "last_sync": fields.Datetime.now(), **extra})
        self.message_post(body=_("Gagal mengirim nota retur: %s", exc.user_message))

    def action_send(self):
        for rec in self:
            if rec.state not in SENDABLE_STATES:
                raise UserError(_("Nota retur %s tidak bisa dikirim pada status ini.", rec.name))
            connection = self.env["coretax.connection"]._for_company(rec.company_id)
            client = connection._client(rec)
            problems = rec._check_before_send(client)
            if problems:
                raise UserError("\n".join(problems))
            base = rec._idempotency_base()
            if not rec.aksatax_id:
                try:
                    data = client.create_retur(rec._payload(), base)
                except AksaTaxError as exc:
                    # galat sementara: kiriman belum tentu gagal di PajakMu, jadi kunci idempotensi dipakai ulang
                    rec._record_error(exc, **({} if exc.code in TRANSIENT_CODES else {"version": rec.version + 1}))
                    continue
                rec.write({"aksatax_id": data.get("id"), "state": "draft", "last_error": False, "error_code": False})
            try:
                result = client.send_retur(rec.aksatax_id, f"{base}-kirim-{rec.send_attempt + 1}")
            except AksaTaxError as exc:
                result = rec._pending_after_conflict(client, exc)
                if not result:
                    rec.write({"state": "draft", "last_error": exc.user_message, "error_code": exc.code or False,
                               "last_sync": fields.Datetime.now()})
                    rec.message_post(body=_("Nota retur tersimpan sebagai draft di PajakMu, tetapi belum terkirim: %s",
                                            exc.user_message))
                    continue
            state = REMOTE_RETUR_STATES.get((result.get("status") or "").upper(), "submitted")
            rec.write({
                "state": state, "send_attempt": rec.send_attempt + 1, "last_error": False, "error_code": False,
                "last_sync": fields.Datetime.now(),
            })
            if state == "pending_approval":
                # Belum terkirim ke DJP: PajakMu mengirimnya setelah disetujui penyetuju internal.
                rec.move_id.message_post(body=_(
                    "Nota retur %s menunggu persetujuan di PajakMu. Setelah disetujui, PajakMu mengirimnya ke DJP.",
                    rec.nomor_dokumen_retur))
            else:
                rec.move_id.message_post(body=_("Nota retur %s dikirim ke DJP.", rec.nomor_dokumen_retur))
        return True

    def _pending_after_conflict(self, client, exc):
        """PajakMu lama menjawab 409 (bukan 202 PENDING_APPROVAL) untuk nota retur yang menunggu persetujuan
        internal. Status sebenarnya dibaca dari GET /nota-retur/{id}, bukan dari teks galat."""
        self.ensure_one()
        if exc.status != 409 or not self.aksatax_id:
            return None
        try:
            data = client.get_retur(self.aksatax_id)
        except AksaTaxError:
            return None
        return data if (data.get("status") or "").upper() == "PENDING_APPROVAL" else None

    # ── pembaruan dari PajakMu ────────────────────────────────────────
    def _apply_remote(self, data):
        """Isi dari bentuk `publicRetur` PajakMu."""
        self.ensure_one()
        vals = {"last_sync": fields.Datetime.now()}
        state = REMOTE_RETUR_STATES.get((data.get("status") or "").upper())
        if state:
            vals["state"] = state
        if data.get("id"):
            vals["aksatax_id"] = data["id"]
        if data.get("nomorDokumenRetur"):
            vals["nomor_dokumen_retur"] = data["nomorDokumenRetur"]
        if "lastError" in data:
            vals["last_error"] = data.get("lastError") or False
        elif state and state not in ATTENTION_STATES:
            vals["last_error"] = False
        if state and state not in ATTENTION_STATES:
            vals["error_code"] = False
        self.write(vals)

    def _apply_event(self, event, connection):
        """Event retur.* (webhook / polling); data event ringkas, jadi detail diambil ulang."""
        self.ensure_one()
        data = event.get("data") or {}
        state = REMOTE_RETUR_STATES.get((data.get("status") or "").upper()) or {
            "retur.approved": "approved", "retur.rejected": "rejected", "retur.cancelled": "cancelled",
        }.get(event.get("type"))
        vals = {"last_sync": fields.Datetime.now()}
        if state:
            vals["state"] = state
        if data.get("alasan"):
            vals["last_error"] = data["alasan"]
        self.write(vals)
        if state in ("approved", "rejected", "cancelled"):
            try:
                self._apply_remote(connection._client(self).get_retur(self.aksatax_id))
            except AksaTaxError:
                pass  # status sudah tercatat dari event; rincian menyusul saat sinkronisasi berikutnya
        nomor = self.nomor_dokumen_retur
        if state == "approved":
            self.move_id.message_post(body=_("Nota retur %s disetujui DJP.", nomor))
        elif state == "rejected":
            self.move_id.message_post(body=_("Nota retur %s ditolak DJP: %s.", nomor,
                                             self.last_error or _("tanpa keterangan")))
        elif state == "cancelled":
            self.move_id.message_post(body=_("Nota retur %s dibatalkan.", nomor))

    def _mark_not_found(self):
        self.ensure_one()
        self.write({"state": "error", "last_error": NOT_FOUND_MESSAGE, "error_code": "NOT_FOUND",
                    "aksatax_id": False, "last_sync": fields.Datetime.now()})

    def action_refresh(self):
        for rec in self.filtered("aksatax_id"):
            connection = self.env["coretax.connection"]._for_company(rec.company_id)
            try:
                rec._apply_remote(connection._client(rec).get_retur(rec.aksatax_id))
            except AksaTaxError as exc:
                if exc.code == "NOT_FOUND":
                    rec._mark_not_found()
                    continue
                raise UserError(exc.full_message()) from exc
        return True

    def action_open_cancel_wizard(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": _("Batalkan nota retur"),
            "res_model": "coretax.retur.cancel.wizard", "view_mode": "form", "target": "new",
            "context": {"default_retur_id": self.id},
        }


class CoretaxReturLine(models.Model):
    """Nilai retur satu barang/jasa faktur masukan asal (urutan `index` dari DJP)."""

    _name = "coretax.retur.line"
    _description = "Barang/jasa nota retur"
    _order = "index"

    retur_id = fields.Many2one("coretax.retur", required=True, ondelete="cascade", index=True)
    index = fields.Integer(string="No. barang/jasa", required=True, help="Urutan pada faktur asal di DJP, mulai 0.")
    nama = fields.Char(string="Barang/jasa")
    retur_jumlah = fields.Float(string="Jumlah", digits=(16, 2))
    retur_diskon = fields.Float(string="Diskon", digits=(16, 2))
    retur_dpp = fields.Float(string="DPP", digits=(16, 2))
    retur_dpp_lain = fields.Float(string="DPP nilai lain", digits=(16, 2))
    retur_ppn = fields.Float(string="PPN", digits=(16, 2))
    retur_ppnbm = fields.Float(string="PPnBM", digits=(16, 2))

    def _has_value(self):
        return any(self[field] for field, _key, _asal in ITEM_VALUES)

    def _payload(self):
        self.ensure_one()
        return {"index": self.index, **{key: round(self[field], 2) for field, key, _asal in ITEM_VALUES}}
