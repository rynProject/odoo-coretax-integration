import logging
import re
from datetime import date, datetime, time, timedelta, timezone

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..tools.client import AksaTaxError
from .coretax_dokumen_lain import DL_KD_BY_DETAIL
from .coretax_retur import LIVE_STATES as RETUR_LIVE_STATES
from .coretax_spt import SPT_JENIS, SPT_STAGES

_logger = logging.getLogger(__name__)

# Status dokumen PajakMu (packages/shared/src/enums.ts) -> status di Odoo.
# "error" khusus Odoo: gagal membuat/mengirim ke PajakMu.
STATES = [
    ("draft", "Draft di PajakMu"),
    ("pending_approval", "Menunggu persetujuan di PajakMu"),
    ("validated", "Siap dikirim ke DJP"),
    ("submitted", "Dikirim ke DJP"),
    ("processing", "Diproses DJP"),
    ("approved", "Disetujui DJP"),
    ("rejected", "Ditolak DJP"),
    ("cancel_requested", "Pembatalan diajukan"),
    ("cancelled", "Dibatalkan"),
    ("replaced", "Diganti"),
    ("error", "Gagal - perlu tindakan"),
]
# Kode transaksi e-Faktur yang PPN-nya tidak disetor penjual: 02/03 dipungut pemungut, 07 tidak dipungut, 08 dibebaskan.
PPN_NOT_COLLECTED_CODES = ("02", "03", "07", "08")
REMOTE_STATES = {
    "DRAFT": "draft", "PENDING_APPROVAL": "pending_approval", "VALIDATED": "validated",
    "SUBMITTED": "submitted", "PROCESSING": "processing", "APPROVED": "approved",
    "REJECTED": "rejected", "CANCEL_REQUESTED": "cancel_requested", "CANCELLED": "cancelled",
    "AMENDED": "replaced",
}
# Status lapor SPT Masa PPN (turunan PajakMu, field `dilaporkan`).
LAPOR_STATES = [("YA", "Sudah dilaporkan"), ("BELUM", "Belum dilaporkan"), ("PEMBETULAN", "Perlu pembetulan SPT")]


def _lapor_state(value):
    """Status lapor dari `dilaporkan` PajakMu. Bentuk aslinya objek `{status, masa, tahun, reportedAt, jatuhTempo}`
    (GET /faktur dan event faktur.reported); string YA/BELUM/PEMBETULAN tetap dibaca. null atau nilai tak dikenal
    = tidak berlaku (False). Tidak pernah melempar galat: objek dipakai sebagai kunci dict membuat TypeError."""
    status = value.get("status") if isinstance(value, dict) else value
    return status if isinstance(status, str) and status in dict(LAPOR_STATES) else False
# Status yang masih "hidup" - faktur Odoo yang punya e-Faktur seperti ini tidak
# dikirim ulang dan tidak boleh dikembalikan ke draft. "Menunggu persetujuan" ikut
# mengunci: setelah disetujui, PajakMu mengirim isi lama ke DJP otomatis.
LOCKING_STATES = ("pending_approval", "submitted", "processing", "approved", "cancel_requested")
# Bisa dikirim ke DJP dari Odoo (endpoint /kirim memvalidasi draft dulu).
SENDABLE_STATES = ("draft", "validated")
# Boleh dibuat ulang dari Odoo (dokumen lama diarsipkan).
RECREATE_STATES = ("rejected", "cancelled", "error")
# PDF resmi faktur pajak tersedia setelah disetujui DJP (juga untuk yang sudah diminta batal/diganti).
PDF_STATES = ("approved", "cancel_requested", "cancelled", "replaced")
# PDF Faktur Pajak disiapkan otomatis: PajakMu bisa menjawab 409 PDF_NOT_AVAILABLE tepat setelah disetujui, jadi dicoba
# ulang dengan jeda (detik) 30, 60, 120, 300, 600, lalu tiap 30 menit, paling banyak 12 percobaan.
PDF_RETRY_DELAYS = (30, 60, 120, 300, 600)
PDF_RETRY_LONG = 1800
PDF_MAX_ATTEMPTS = 12
PDF_CRON_BATCH = 20
# Sisa waktu cron (detik) minimal untuk memulai unduhan PDF berikutnya: satu unduhan bisa 25 detik ditambah satu ulangan.
PDF_CRON_MIN_TIME = 30
# Galat permanen saat mengambil PDF: langsung gagal. Galat lain dicoba lagi sampai batas percobaan, termasuk 422
# PJAP_VALIDATION berisi gangguan jaringan PajakMu ke DJP ("error sending request for url (coretaxdjp…)") tepat setelah
# disetujui, dan isi yang bukan PDF (mis. halaman galat proxy).
PDF_PERMANENT_CODES = ("NOT_FOUND", "NOT_SUPPORTED", "NOT_CONFIGURED", "UNAUTHORIZED", "FORBIDDEN", "PLAN_FEATURE",
                       "QUOTA_EXCEEDED", "TENANT_FROZEN")
REPLACEMENT_STATES = [("open", "Penggantian dibuka"), ("processing", "Penggantian diproses DJP"),
                      ("done", "Penggantian selesai"), ("failed", "Penggantian ditolak")]
# Status yang disenggol ke DJP (POST /faktur/{id}/segarkan); backend tidak memeriksa status lain ke DJP.
NUDGE_STATES = ("processing", "cancel_requested")
# Status yang dicek ulang berkala (Dikirim ke DJP, Diproses, menunggu persetujuan internal, dll.).
REFRESH_STATES = ("pending_approval", "validated", "submitted", "processing", "cancel_requested")
PDF_STATE_LABELS = [("pending", "PDF disiapkan"), ("ready", "PDF siap diunduh"), ("failed", "PDF gagal disiapkan")]
ATTENTION_STATES = ("rejected", "error")
# Event status yang bisa terlambat dibanding status yang sudah diketahui Odoo (mis. faktur.submitted lama sesudah
# e-Faktur disetujui, atau faktur.approved lama saat pembatalan diajukan): status dibaca ulang dari PajakMu dulu.
REREAD_EVENTS = ("faktur.submitted", "faktur.approved", "faktur.rejected", "faktur.cancelled")
# Urutan maju status e-Faktur. PajakMu tidak bisa dibaca: status dari event tidak boleh memundurkannya.
STATE_RANK = {"draft": 0, "error": 0, "pending_approval": 1, "validated": 2, "submitted": 3, "processing": 4,
              "approved": 5, "rejected": 5, "cancel_requested": 6, "cancelled": 7, "replaced": 8}
# Sudah sampai ke DJP: dari "menunggu persetujuan" ke sini berarti disetujui lalu dikirim PajakMu.
SENT_STATES = ("submitted", "processing", "approved", "rejected")
# Peran penyetuju di PajakMu (`persetujuan.peran`), label seperti di aplikasi PajakMu.
APPROVER_ROLES = {"REVIEWER": "Reviewer", "ADMIN_PAJAK": "Admin Pajak", "OWNER": "Owner"}
IN_PROGRESS_STATES = ("pending_approval", "validated", "submitted", "processing", "cancel_requested")
# Kode barang/jasa umum 000000 yang diberikan Odoo ke produk baru (l10n_id_efaktur_coretax).
GENERIC_PRODUCT_CODES = ("l10n_id_efaktur_coretax.product_code_000000_goods",
                         "l10n_id_efaktur_coretax.product_code_000000_service")


def _parse_dt(value):
    """Tanggal/waktu ISO 8601 dari PajakMu -> datetime UTC tanpa tzinfo
    (bentuk simpan Datetime Odoo)."""
    if not value:
        return False
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        return datetime.combine(value, time.min)
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return False
    if parsed.tzinfo:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed



class CoretaxAlreadySent(Exception):
    """PUT draft dijawab 409: e-Faktur sudah diajukan/dikirim di PajakMu, statusnya sudah diikuti (bukan kegagalan)."""

class CoretaxFaktur(models.Model):
    """e-Faktur Keluaran di PajakMu untuk satu faktur pelanggan Odoo.

    Setiap pengiriman ulang (setelah ditolak/dibatalkan) membuat dokumen baru
    dengan versi berikutnya; yang lama diarsipkan sebagai riwayat."""

    _name = "coretax.faktur"
    _description = "e-Faktur Coretax"
    _inherit = ["mail.thread"]
    _order = "create_date desc, id desc"
    _check_company_auto = True

    name = fields.Char(string="e-Faktur", compute="_compute_name", store=True)
    active = fields.Boolean(default=True)
    move_id = fields.Many2one("account.move", string="Faktur Odoo", required=True, ondelete="restrict", index=True,
                              check_company=True)
    company_id = fields.Many2one(related="move_id.company_id", store=True, index=True)
    partner_id = fields.Many2one(related="move_id.commercial_partner_id", string="Pelanggan", store=True)
    invoice_date = fields.Date(related="move_id.invoice_date", string="Tanggal faktur", store=True)
    currency_id = fields.Many2one("res.currency", default=lambda self: self.env.ref("base.IDR"), readonly=True)
    amount_total = fields.Monetary(related="move_id.amount_total", string="Total faktur Odoo",
                                   currency_field="move_currency_id")
    move_currency_id = fields.Many2one(related="move_id.currency_id", string="Mata uang faktur")

    state = fields.Selection(STATES, string="Status", default="draft", required=True, index=True, tracking=True)
    attention = fields.Boolean(string="Perlu tindakan", compute="_compute_flags", store=True)
    in_progress = fields.Boolean(string="Sedang diproses", compute="_compute_flags", store=True)
    version = fields.Integer(string="Versi", default=1, readonly=True)
    send_mode = fields.Selection([("send", "Kirim ke DJP"), ("draft", "Draft di PajakMu")],
                                 string="Cara kirim", default="send", readonly=True)

    aksatax_id = fields.Char(string="ID PajakMu", readonly=True, copy=False, index=True)
    nomor_faktur = fields.Char(string="Nomor Faktur Pajak", readonly=True, tracking=True, copy=False)
    kode_approval = fields.Char(string="Kode persetujuan DJP", readonly=True, copy=False)
    tanggal_approval = fields.Datetime(string="Disetujui pada", readonly=True, copy=False)
    kd_jenis_transaksi = fields.Char(string="Kode transaksi", readonly=True)
    masa_pajak = fields.Integer(string="Masa pajak", readonly=True)
    tahun_pajak = fields.Integer(string="Tahun pajak", readonly=True)
    total_dpp = fields.Monetary(string="DPP", readonly=True)
    total_dpp_nilai_lain = fields.Monetary(string="DPP nilai lain", readonly=True)
    total_ppn = fields.Monetary(string="PPN", readonly=True)
    total_ppnbm = fields.Monetary(string="PPnBM", readonly=True)
    last_error = fields.Text(string="Keterangan dari PajakMu/DJP", readonly=True)
    error_code = fields.Char(string="Kode galat", readonly=True, copy=False)
    cancel_attempt = fields.Integer(string="Percobaan batal", default=0, readonly=True, copy=False)
    replace_requested = fields.Boolean(string="Penggantian dibuka", default=False, copy=False, tracking=True)
    replaces_id = fields.Many2one("coretax.faktur", string="Mengganti e-Faktur", copy=False, readonly=True,
                                  index=True, ondelete="set null")
    replaced_by_id = fields.Many2one("coretax.faktur", string="Diganti oleh", copy=False, readonly=True,
                                     ondelete="set null")
    payload_hash = fields.Char(string="Sidik isi di PajakMu", readonly=True, copy=False,
                               help="Sidik isi faktur Odoo yang terakhir dibuat/diperbarui di PajakMu. Isi yang sama tidak "
                                    "diperbarui (PUT) lagi saat dikirim, karena PUT mengembalikan e-Faktur ke draft dan "
                                    "persetujuan di PajakMu harus diulang.")
    send_attempt = fields.Integer(string="Percobaan kirim", default=0, readonly=True, copy=False)
    submitted_at = fields.Datetime(string="Dikirim ke DJP pada", readonly=True, copy=False)
    approval_step = fields.Char(string="Tahap persetujuan", readonly=True, copy=False,
                                help="Langkah persetujuan internal PajakMu yang sedang ditunggu.")
    last_sync = fields.Datetime(string="Diperbarui dari PajakMu", readonly=True, copy=False)
    last_event_seq = fields.Integer(string="Urutan event PajakMu terakhir", readonly=True, copy=False,
                                    help="Event PajakMu dengan urutan ini atau lebih lama sudah diterapkan dan diabaikan.")
    lapor_state = fields.Selection(LAPOR_STATES, string="Lapor SPT Masa PPN", readonly=True, copy=False,
                                   help="Status lapor dari PajakMu: apakah faktur ini sudah termasuk SPT Masa PPN "
                                        "yang terlapor di Coretax.")
    replacement_state = fields.Selection(
        REPLACEMENT_STATES, string="Penggantian", compute="_compute_replacement_state", store=True, index=True,
        help="Tahap penggantian: dibuka, diproses DJP, selesai, atau ditolak. Kosong = tidak ada penggantian.")
    replacement_done_at = fields.Datetime(string="Penggantian selesai pada", readonly=True, copy=False)
    pdf_state = fields.Selection(PDF_STATE_LABELS, string="PDF Faktur Pajak", readonly=True, copy=False, index=True,
                                 help="Odoo menyiapkan PDF resmi otomatis setelah e-Faktur disetujui DJP. "
                                      "Kosong = belum berlaku.")
    pdf_attachment_id = fields.Many2one("ir.attachment", string="Lampiran PDF", readonly=True, copy=False,
                                        ondelete="set null")
    pdf_ready_at = fields.Datetime(string="PDF siap pada", readonly=True, copy=False)
    pdf_attempts = fields.Integer(string="Percobaan siapkan PDF", default=0, readonly=True, copy=False)
    pdf_next_try = fields.Datetime(string="Percobaan PDF berikutnya", readonly=True, copy=False)
    pdf_error = fields.Char(string="Keterangan PDF", readonly=True, copy=False)
    aksatax_url = fields.Char(string="Tautan PajakMu", compute="_compute_aksatax_url")
    log_count = fields.Integer(compute="_compute_log_count")

    @api.depends("nomor_faktur", "move_id.name", "version")
    def _compute_name(self):
        for rec in self:
            base = rec.nomor_faktur or rec.move_id.name or _("e-Faktur")
            rec.name = base if rec.version <= 1 or rec.nomor_faktur else f"{base} (v{rec.version})"

    @api.depends("state", "replace_requested", "replaces_id")
    def _compute_replacement_state(self):
        for rec in self:
            if rec.replaces_id:
                # e-Faktur pengganti: tahap proses di DJP
                if rec.state in ("approved", "replaced"):
                    value = "done"
                elif rec.state in ATTENTION_STATES:
                    value = "failed"
                elif rec.state in ("draft", "validated", "pending_approval", "submitted", "processing"):
                    value = "processing"
                else:
                    value = False
            elif rec.state == "replaced":
                value = "done"
            elif rec.state == "approved" and rec.replace_requested:
                value = "open"
            else:
                value = False
            rec.replacement_state = value

    @api.depends("state", "last_error", "send_mode", "error_code", "move_id.state")
    def _compute_flags(self):
        for rec in self:
            # draft yang gagal dikirim ke DJP, dan e-Faktur yang tidak ditemukan di PajakMu, juga perlu tindakan; e-Faktur
            # dari faktur yang sudah dibatalkan tidak (tidak ada yang bisa dikirim lagi)
            rec.attention = rec.move_id.state != "cancel" and (
                rec.state in ATTENTION_STATES or rec.error_code == "NOT_FOUND" or bool(
                    rec.state in SENDABLE_STATES and rec.send_mode == "send" and rec.last_error))
            rec.in_progress = rec.state in IN_PROGRESS_STATES

    def write(self, vals):
        state = vals.get("state")
        # Kembali ke "approved" dari "cancel_requested" = DJP menolak pembatalan (PajakMu tidak mengirim event).
        cancel_rejected = self.filtered(lambda r: r.state == "cancel_requested") if state == "approved" else self.browse()
        if state in ("cancel_requested", "cancelled") and "replace_requested" not in vals:
            # Pembatalan (juga dari PajakMu web) menutup penggantian yang masih dibuka.
            vals = {**vals, "replace_requested": False}
        entering_pdf = self.filtered(lambda r: r.state not in PDF_STATES) if state in PDF_STATES else self.browse()
        # Disetujui/ditolak DJP dicatat sekali, saat statusnya benar-benar berubah (dari event, pengecekan berkala, atau
        # Perbarui status). Kembali "approved" dari pembatalan diajukan dicatat sebagai pembatalan yang ditolak.
        newly_approved = entering_pdf if state == "approved" else self.browse()
        newly_rejected = self.filtered(lambda r: r.state != "rejected") if state == "rejected" else self.browse()
        left_approval = self.browse()
        if state and state != "pending_approval":
            left_approval = self.filtered(lambda r: r.state == "pending_approval")
            if "approval_step" not in vals:
                vals = {**vals, "approval_step": False}
        result = super().write(vals)
        if entering_pdf:
            entering_pdf._schedule_pdf()
        for rec in left_approval:
            rec._notify_approval_result()
        if state == "approved":
            for rec in self:
                old = rec.replaces_id
                if old and old.state == "approved":
                    old.write({"state": "replaced", "replaced_by_id": rec.id, "replace_requested": False})
                    rec.write({"replacement_done_at": fields.Datetime.now()})
                    message = _("Penggantian selesai: e-Faktur %(old)s diganti oleh %(new)s.",
                                old=old.nomor_faktur or old.display_name, new=rec.nomor_faktur or rec.display_name)
                    rec.move_id.message_post(body=message)
                    rec._notify_responsible(message)
            for rec in cancel_rejected:
                reason = re.sub(r"^Pembatalan ditolak:\s*", "", rec.last_error or "").strip().rstrip(".")
                rec.move_id.message_post(body=_("Pembatalan e-Faktur tidak berhasil: %s. e-Faktur tetap berlaku.",
                                                reason or _("tanpa keterangan")))
        for rec in newly_approved:
            rec.move_id.message_post(body=_("e-Faktur disetujui DJP. Nomor Faktur Pajak: %s", rec.nomor_faktur or "-"))
        for rec in newly_rejected:
            rec.move_id.message_post(body=_("e-Faktur ditolak DJP: %s", rec.last_error or _("tanpa keterangan")))
            rec._schedule_fix_activity(_("e-Faktur ditolak DJP"))
        return result

    def _notify_approval_result(self):
        """Catat di faktur Odoo hasil persetujuan internal PajakMu (status baru saja keluar dari
        "Menunggu persetujuan"), dari polling, event, maupun Perbarui status."""
        self.ensure_one()
        if self.state in SENT_STATES:
            if not self.submitted_at:
                self.write({"submitted_at": fields.Datetime.now()})
            body = _("e-Faktur disetujui di PajakMu dan dikirim ke DJP.")
        elif self.state == "validated":
            body = _("e-Faktur disetujui di PajakMu, tetapi belum terkirim ke DJP. "
                     "Klik Kirim ke DJP di e-Faktur untuk mengirimnya.")
        elif self.state == "draft" and self.last_error:
            # PajakMu: lastError "Dikembalikan penyetuju: <alasan>"; awalannya tidak diulang di pesan
            reason = re.sub(r"^Dikembalikan penyetuju:\s*", "", self.last_error).strip().rstrip(".")
            body = _("e-Faktur dikembalikan ke draft oleh penyetuju di PajakMu: %s. "
                     "Perbaiki datanya, lalu kirim lagi ke DJP.", reason or _("tanpa keterangan"))
        elif self.state == "draft":
            body = _("Pengajuan persetujuan e-Faktur ditarik di PajakMu. e-Faktur kembali menjadi draft.")
        else:
            return
        self.move_id.message_post(body=body)

    def _notify_pending_approval(self):
        self.ensure_one()
        step = f" ({self.approval_step})" if self.approval_step else ""
        self.move_id.message_post(body=_(
            "e-Faktur menunggu persetujuan di PajakMu%s. Setelah disetujui, PajakMu mengirimnya ke DJP otomatis.", step))

    def _approval_step_label(self, persetujuan):
        """`persetujuan` PajakMu {langkah, jumlah, peran} -> "Langkah 1 dari 2, menunggu Admin Pajak"."""
        if not isinstance(persetujuan, dict) or not persetujuan.get("langkah"):
            return False
        if persetujuan.get("jumlah"):
            label = _("Langkah %(langkah)s dari %(jumlah)s", langkah=persetujuan["langkah"],
                      jumlah=persetujuan["jumlah"])
        else:
            label = _("Langkah %s", persetujuan["langkah"])
        role = APPROVER_ROLES.get(persetujuan.get("peran"))
        # peran kosong = penyetuju mana pun
        return _("%(langkah)s, menunggu %(peran)s", langkah=label, peran=role) if role else label

    def _compute_aksatax_url(self):
        for rec in self:
            connection = self.env["coretax.connection"]._for_company(rec.company_id, raise_if_missing=False)
            base = (connection.base_url or "").rstrip("/")
            rec.aksatax_url = f"{base}/faktur-keluaran/{rec.aksatax_id}" if base and rec.aksatax_id else False

    def _compute_log_count(self):
        counts = {row["res_id"]: row["res_id_count"] for row in self.env["coretax.log"]._read_group(
            [("res_model", "=", self._name), ("res_id", "in", self.ids)], ["res_id"], ["res_id"])}
        for rec in self:
            rec.log_count = counts.get(rec.id, 0)

    def _idempotency_base(self):
        uuid = self.env["ir.config_parameter"].sudo().get_param("database.uuid", "odoo")
        return f"odoo-{uuid}-move-{self.move_id.id}-v{self.version}"

    # ── id PajakMu yang sudah tidak ada ───────────────────────────────
    def _relink_by_nomor(self, client):
        """`aksatax_id` tidak ditemukan lagi di PajakMu (404): data dibuat ulang di PajakMu, mis. lewat Tarik dari
        DJP, sehingga fakturnya berid baru. Cari ulang lewat nomor Faktur Pajak dan tautkan ke id yang berlaku.
        Mengembalikan True bila `aksatax_id` diganti; False bila nomor belum ada, tidak ditemukan, atau id itu sudah
        dipakai e-Faktur Odoo lain (tidak ditautkan diam-diam)."""
        self.ensure_one()
        if not self.nomor_faktur:
            return False
        found = client.find_faktur_by_nomor(self.nomor_faktur)
        if not found or found["id"] == self.aksatax_id:
            return False
        taken = self.sudo().with_context(active_test=False).search_count([
            ("aksatax_id", "=", found["id"]), ("company_id", "=", self.company_id.id), ("id", "!=", self.id)])
        if taken:
            return False
        old_id = self.aksatax_id
        self.write({"aksatax_id": found["id"]})
        self.move_id.message_post(body=_(
            "ID e-Faktur %(nomor)s di PajakMu diperbarui karena dokumennya dibuat ulang di PajakMu "
            "(ID lama %(lama)s, ID baru %(baru)s).", nomor=self.nomor_faktur, lama=old_id, baru=found["id"]))
        return True

    def _refresh_interval(self):
        """Jeda sebelum e-Faktur ini dicek ulang ke PajakMu: rapat saat baru dikirim, merenggang seiring umur."""
        self.ensure_one()
        if self.state == "pending_approval":
            return timedelta(minutes=5)
        age = fields.Datetime.now() - (self.submitted_at or self.create_date or fields.Datetime.now())
        if age < timedelta(minutes=10):
            return timedelta(seconds=60)
        if age < timedelta(hours=1):
            return timedelta(minutes=5)
        return timedelta(minutes=15)

    def _refresh_due(self):
        self.ensure_one()
        return not self.last_sync or fields.Datetime.now() - self.last_sync >= self._refresh_interval()

    def _nudge(self, client):
        """Minta PajakMu memeriksa status ke DJP sekarang. False bila rutenya tidak ada atau kunci tidak berizin
        (jangan dicoba lagi di putaran ini); RATE_LIMITED dilempar ulang supaya putaran berhenti. Galat lain
        diabaikan: pembacaan GET sesudahnya yang menentukan."""
        self.ensure_one()
        try:
            client.refresh_faktur(self.aksatax_id)
        except AksaTaxError as exc:
            if exc.code in ("NOT_SUPPORTED", "FORBIDDEN", "INSUFFICIENT_SCOPE"):
                return False
            if exc.code == "RATE_LIMITED":
                raise
        return True

    def _remote_get(self, client):
        """GET e-Faktur dari PajakMu; id yang sudah tidak ada dicari ulang lewat nomor faktur."""
        self.ensure_one()
        try:
            return client.get_faktur(self.aksatax_id)
        except AksaTaxError as exc:
            if exc.code != "NOT_FOUND" or not self._relink_by_nomor(client):
                raise
        return client.get_faktur(self.aksatax_id)

    def _remote_pdf(self, client):
        """PDF e-Faktur dari PajakMu; id yang sudah tidak ada dicari ulang lewat nomor faktur."""
        self.ensure_one()
        try:
            return client.faktur_pdf(self.aksatax_id)
        except AksaTaxError as exc:
            if exc.code != "NOT_FOUND" or not self._relink_by_nomor(client):
                raise
        return client.faktur_pdf(self.aksatax_id)

    # ── pembaruan dari PajakMu ────────────────────────────────────────
    def _apply_remote(self, data):
        """Isi dokumen dari bentuk `publicFaktur` PajakMu."""
        self.ensure_one()
        vals = {"last_sync": fields.Datetime.now()}
        state = REMOTE_STATES.get((data.get("status") or "").upper())
        if state and not (self.state == "replaced" and state == "approved"):
            vals["state"] = state
        mapping = {
            "id": "aksatax_id", "nomorFaktur": "nomor_faktur", "kodeApproval": "kode_approval",
            "kdJenisTransaksi": "kd_jenis_transaksi", "masaPajak": "masa_pajak", "tahunPajak": "tahun_pajak",
            "totalDpp": "total_dpp", "totalDppNilaiLain": "total_dpp_nilai_lain", "totalPpn": "total_ppn",
            "totalPpnbm": "total_ppnbm",
        }
        for key, field in mapping.items():
            if data.get(key) is not None:
                vals[field] = data[key]
        if "tanggalApproval" in data:
            vals["tanggal_approval"] = _parse_dt(data.get("tanggalApproval"))
        if "dilaporkan" in data:
            vals["lapor_state"] = _lapor_state(data.get("dilaporkan"))
        if "lastError" in data:
            vals["last_error"] = data.get("lastError") or False
        if state and state not in ATTENTION_STATES and "lastError" not in data:
            vals["last_error"] = False
        if "last_error" in vals or self.error_code == "NOT_FOUND":
            # keterangan galat Odoo diganti keterangan PajakMu; NOT_FOUND: e-Faktur ditemukan lagi di PajakMu
            vals["error_code"] = False
        if (state or self.state) == "pending_approval" and "persetujuan" in data:
            vals["approval_step"] = self._approval_step_label(data.get("persetujuan"))
        self.write(vals)

    def _apply_event(self, event, connection):
        """Event faktur.* (webhook / polling). Data event ringkas, jadi untuk event status dokumennya dibaca
        lengkap dari PajakMu (status terkini, nomor, kode DJP)."""
        self.ensure_one()
        data = event.get("data") or {}
        vals = {"last_sync": fields.Datetime.now()}
        if event.get("type") == "faktur.reported":
            # status lapor SPT saja; status dokumen tidak berubah
            lapor = data.get("dilaporkan")
            self.write({"last_sync": fields.Datetime.now(), "lapor_state": _lapor_state(lapor) if lapor else "YA"})
            return
        if event.get("type") in ("faktur.approval_rejected", "faktur.approval_withdrawn"):
            self._apply_approval_event(event, connection)
            return
        if event.get("type") == "faktur.pdf_ready":
            # PDF Coretax baru terbit (bisa berjam-jam sesudah disetujui). Status dokumen tidak berubah; PDF yang belum
            # tersimpan (menunggu jeda atau gagal karena percobaan habis) dicoba lagi sekarang lewat cron PDF.
            self.write(vals)
            if self.pdf_state != "ready":
                self._schedule_pdf()
            return
        state = REMOTE_STATES.get((data.get("status") or "").upper()) or {
            "faktur.submitted": "submitted", "faktur.approved": "approved",
            "faktur.rejected": "rejected", "faktur.cancelled": "cancelled", "faktur.amended": "replaced",
        }.get(event.get("type"))
        if event.get("type") in REREAD_EVENTS:
            # Isi event ringkas dan bisa terlambat: status terkini (dan rinciannya) dibaca dari PajakMu. Catatan
            # disetujui/ditolak ditulis write() hanya bila statusnya berubah.
            try:
                self._apply_remote(self._remote_get(connection._client(self)))
                return
            except AksaTaxError:
                if state and STATE_RANK.get(state, 0) < STATE_RANK.get(self.state, 0):
                    return  # event lama; status terkini menyusul saat sinkronisasi berikutnya
        if event.get("type") == "faktur.amended":
            state = "replaced"
            if self.state == "replaced":
                state = None  # penggantian dari Odoo sudah tercatat
        if self.state == "replaced" and state == "approved":
            state = None  # PajakMu tidak tahu e-Faktur ini sudah diganti; tetap Diganti
        replaced = state == "replaced" and self.state != "replaced"
        if state:
            vals["state"] = state
        if data.get("nomor"):
            vals["nomor_faktur"] = data["nomor"]
        if data.get("alasan"):
            vals["last_error"] = data["alasan"]
        self.write(vals)
        if replaced:
            self.move_id.message_post(body=_(
                "e-Faktur %(nomor)s diganti oleh faktur pengganti %(pengganti)s yang dibuat di PajakMu.",
                nomor=self.nomor_faktur or "-", pengganti=data.get("nomorPengganti") or "-"))

    def _apply_approval_event(self, event, connection):
        """Persetujuan internal PajakMu ditolak penyetuju / pengajuannya ditarik: faktur kembali DRAFT.
        Status diambil ulang dari PajakMu (event bisa terlambat, mis. faktur sudah diajukan lagi);
        data event dipakai bila PajakMu tidak bisa dibaca. Pesan di faktur Odoo ditulis oleh write()."""
        self.ensure_one()
        try:
            remote = self._remote_get(connection._client(self))
        except AksaTaxError:
            if self.state not in ("pending_approval", "draft"):
                return  # event lama untuk e-Faktur yang sudah dikirim; status menyusul saat sinkronisasi
            data = event.get("data") or {}
            remote = {"status": data.get("status") or "DRAFT", "lastError": None}
            if event.get("type") == "faktur.approval_rejected":
                # bentuk lastError PajakMu untuk penolakan penyetuju
                remote["lastError"] = f"Dikembalikan penyetuju: {data.get('alasan') or ''}".strip()
        self._apply_remote(remote)

    def _schedule_fix_activity(self, summary, recreate_hint=True):
        """Aktivitas 'perbaiki' untuk penanggung jawab faktur, supaya penolakan
        tidak luput (muncul di lonceng aktivitas & chatter faktur)."""
        self.ensure_one()
        move = self.move_id
        user = move.invoice_user_id or move.create_uid
        if not user or user == self.env.ref("base.user_root"):
            return
        if recreate_hint:
            note = _("%s<br/>Keterangan: %s<br/>Perbaiki datanya, lalu klik <b>Kirim e-Faktur</b> untuk membuat ulang.",
                     summary, self.last_error or "-")
        else:
            note = _("%s<br/>Keterangan: %s", summary, self.last_error or "-")
        move.activity_schedule("mail.mail_activity_data_todo", user_id=user.id,
                               summary=_("Perbaiki e-Faktur %s", move.name), note=note)

    def _mark_not_found(self, message):
        """`aksatax_id` tidak ditemukan di PajakMu (404), juga tidak lewat nomor faktur. Draft PajakMu (belum dikirim ke
        DJP) menjadi Gagal dan bisa dibuat ulang. Yang sudah lebih jauh mungkin masih berlaku di DJP (mis. koneksi atau
        NPWP entitas salah): status, ID PajakMu, dan kunci faktur Odoo tetap; ditandai perlu tindakan dan dilewati
        sinkron berkala sampai ditemukan lagi (Perbarui status) atau dilepas (`action_coretax_release_link`)."""
        self.ensure_one()
        now = fields.Datetime.now()
        if self.state in SENDABLE_STATES:
            self.write({"state": "error", "last_error": message, "error_code": "NOT_FOUND", "last_sync": now})
            return
        first = self.error_code != "NOT_FOUND"
        self.write({"error_code": "NOT_FOUND", "last_sync": now, "last_error": _(
            "e-Faktur ini tidak ditemukan di PajakMu. Periksa koneksi PajakMu dan NPWP entitas perusahaan: e-Faktur ini "
            "mungkin masih ada di DJP, jadi status, ID PajakMu, dan kunci faktur Odoo tidak diubah dan statusnya tidak "
            "lagi diperbarui otomatis. Setelah koneksi diperbaiki, klik Perbarui status. Bila e-Faktur ini memang tidak "
            "ada di PajakMu, Administrator Coretax dapat memakai Lepas tautan PajakMu.")})
        if first:
            self.move_id.message_post(body=_("e-Faktur %(efaktur)s: %(message)s", efaktur=self.display_name,
                                             message=self.last_error))
            self._schedule_fix_activity(_("e-Faktur tidak ditemukan di PajakMu"), recreate_hint=False)

    def _update_draft(self, client, payload):
        """Ganti isi draft e-Faktur di PajakMu dengan isi faktur Odoo terkini (PUT /faktur/{id}); jawabannya data faktur
        dengan total yang dihitung ulang. 409: draft sudah diajukan/dikirim di PajakMu, statusnya diikuti dulu."""
        self.ensure_one()
        try:
            return client.update_faktur(self.aksatax_id, payload)
        except AksaTaxError as exc:
            if exc.code == "NOT_SUPPORTED":
                raise AksaTaxError(_(
                    "Draft e-Faktur di PajakMu tidak bisa diperbarui dari Odoo karena butuh PajakMu versi terbaru, jadi "
                    "isinya yang lama tidak dikirim. Minta admin PajakMu memperbarui server, atau perbarui dan kirim "
                    "draft-nya langsung dari PajakMu."), code=exc.code, status=exc.status,
                    request_id=exc.request_id) from exc
            if exc.status == 409:
                try:
                    self._apply_remote(client.get_faktur(self.aksatax_id))
                except AksaTaxError:
                    pass
                else:
                    if self.state not in SENDABLE_STATES:
                        # sudah diajukan/dikirim di PajakMu (mis. percobaan sebelumnya yang dibatalkan Odoo)
                        raise CoretaxAlreadySent() from exc
            raise

    # ── tindakan pengguna ─────────────────────────────────────────────
    def action_send_to_djp(self):
        """Kirim e-Faktur yang masih draft di PajakMu ke DJP. Draft-nya lebih dulu diperbarui bila isi faktur Odoo berubah
        sejak terakhir dikirim ke PajakMu, dan totalnya dibandingkan dengan Odoo (`_coretax_create_faktur`), jadi isi lama
        tidak terkirim. Isi yang sama tidak diperbarui: e-Faktur Siap dikirim tidak perlu disetujui ulang.
        Kegagalan tersimpan di e-Faktur dan ditampilkan sebagai notifikasi, bukan galat yang membatalkan catatannya."""
        errors = []
        for rec in self:
            move = rec.move_id
            if rec.state not in SENDABLE_STATES or not rec.aksatax_id or move._coretax_pajakmu_draft() != rec:
                raise UserError(_("e-Faktur %s tidak dalam status yang bisa dikirim ke DJP.", rec.display_name))
            if move.state != "posted":
                raise UserError(_("Faktur %s belum diposting (masih draft atau dibatalkan), jadi e-Faktur-nya belum bisa "
                                  "dikirim ke DJP. Posting fakturnya dulu.", move.name))
            connection = self.env["coretax.connection"]._for_company(rec.company_id)
            move._coretax_create_faktur(mode="send", connection=connection)
            if rec.last_error:
                errors.append(rec.last_error)
        if errors:
            return {"type": "ir.actions.client", "tag": "display_notification",
                    "params": {"title": _("Kirim e-Faktur ke DJP"), "message": "\n".join(errors), "type": "danger",
                               "sticky": True, "next": {"type": "ir.actions.client", "tag": "soft_reload"}}}
        return True

    def _record_send_result(self, result, attempt):
        """Jawaban POST /faktur/{id}/kirim. PENDING_APPROVAL = masuk antrean persetujuan internal PajakMu:
        belum terkirim ke DJP (submitted_at kosong); PajakMu mengirimnya otomatis setelah disetujui."""
        self.ensure_one()
        state = REMOTE_STATES.get((result.get("status") or "").upper(), "submitted")
        vals = {"state": state, "send_mode": "send", "send_attempt": attempt, "last_error": False}
        if state == "pending_approval":
            vals["approval_step"] = self._approval_step_label(result.get("persetujuan"))
        else:
            vals["submitted_at"] = fields.Datetime.now()
        self.write(vals)
        if state == "pending_approval":
            self._notify_pending_approval()

    def _pending_after_conflict(self, client, exc):
        """PajakMu lama menjawab 409 (bukan 202 PENDING_APPROVAL) bila faktur masuk persetujuan internal.
        Status sebenarnya dibaca dari GET /faktur/{id}, bukan dari teks galat. Mengembalikan data faktur
        bila memang menunggu persetujuan, selain itu None (galat tetap galat)."""
        self.ensure_one()
        if exc.status != 409 or not self.aksatax_id:
            return None
        try:
            data = client.get_faktur(self.aksatax_id)
        except AksaTaxError:
            return None
        return data if (data.get("status") or "").upper() == "PENDING_APPROVAL" else None

    def _check_no_live_retur(self):
        """e-Faktur yang punya nota retur berlaku tidak boleh dibatalkan/diganti."""
        for rec in self:
            fakturs = rec.move_id.with_context(active_test=False).sudo().coretax_faktur_ids
            live = self.env["coretax.retur"].sudo().search_count([
                ("faktur_id", "in", fakturs.ids), ("state", "in", RETUR_LIVE_STATES)])
            if live:
                raise UserError(_("Faktur ini punya nota retur yang masih berlaku. Batalkan nota retur dulu."))

    def action_open_cancel_wizard(self):
        self.ensure_one()
        self._check_no_live_retur()
        if self.state != "approved" or not self.aksatax_id:
            raise UserError(_("Hanya e-Faktur yang sudah disetujui DJP yang bisa dibatalkan."))
        return {"type": "ir.actions.act_window", "res_model": "coretax.faktur.cancel.wizard",
                "view_mode": "form", "target": "new", "name": _("Batalkan e-Faktur"),
                "context": {"default_faktur_id": self.id}}

    def action_request_replacement(self):
        """Buka penggantian: faktur Odoo boleh di-reset ke draft, diperbaiki, lalu dikirim sebagai faktur pengganti."""
        self._check_no_live_retur()
        for rec in self:
            if rec.replaces_id:
                # PajakMu memakai ulang NSFP faktur asal dengan fgPengganti=1: satu faktur hanya diganti sekali.
                raise UserError(_("e-Faktur ini sudah merupakan pengganti. "
                                  "Penggantian berikutnya lakukan di PajakMu atau DJP."))
            if rec.state != "approved" or rec.replace_requested:
                raise UserError(_("Hanya e-Faktur yang sudah disetujui DJP dan belum dibuka penggantiannya yang bisa diganti."))
            rec.replace_requested = True
            rec.move_id.message_post(body=_(
                "Penggantian e-Faktur dibuka. Reset faktur ke draft, perbaiki, lalu kirim lagi sebagai faktur pengganti."))
        return True

    def action_replace(self):
        """Ganti e-Faktur sekali klik: buka penggantian lalu kembalikan faktur Odoo ke draft agar bisa diperbaiki.
        Tanpa try/except: galat di langkah mana pun membatalkan seluruh transaksi, jadi penggantian tidak
        tertinggal terbuka dengan faktur yang tetap terposting."""
        self.ensure_one()
        self.action_request_replacement()
        self.move_id.button_draft()
        return self.action_view_invoice()

    def action_cancel_replacement(self):
        for rec in self:
            if not rec.replace_requested:
                raise UserError(_("Penggantian e-Faktur ini belum dibuka."))
            if self.with_context(active_test=False).search_count([("replaces_id", "=", rec.id)]):
                raise UserError(_("Penggantian sudah dikirim. Perbaiki lalu kirim ulang faktur pengganti dari faktur Odoo."))
            move = rec.move_id
            if move.state == "draft":
                # Ganti e-Faktur sekali klik sudah mengembalikan faktur ke draft; posting ulang tanpa kirim otomatis
                # (kirim otomatis akan langsung mengirim faktur pengganti yang justru mau dibatalkan).
                move.with_context(coretax_no_auto=True).action_post()
                move.message_post(body=_("Faktur diposting ulang tanpa mengirim e-Faktur karena penggantian dibatalkan."))
            elif move.state != "posted":
                raise UserError(_("Posting faktur dulu, lalu batalkan penggantian."))
            rec.replace_requested = False
            move.message_post(body=_("Penggantian e-Faktur dibatalkan."))
        return True

    def action_refresh(self):
        """Perbarui status dari PajakMu. e-Faktur yang diproses DJP lebih dulu "disenggol" agar PajakMu memeriksa DJP
        sekarang; hasil pemeriksaan itu menyusul lewat event atau pembaruan otomatis berikutnya."""
        nudged = False
        for rec in self.filtered("aksatax_id"):
            connection = self.env["coretax.connection"]._for_company(rec.company_id)
            client = connection._client(rec)
            try:
                if rec.state in NUDGE_STATES and rec._nudge(client):
                    nudged = True
                rec._apply_remote(rec._remote_get(client))
            except AksaTaxError as exc:
                raise UserError(exc.full_message()) from exc
        if nudged:
            return {"type": "ir.actions.client", "tag": "display_notification",
                    "params": {"title": _("Status e-Faktur"),
                               "message": _("Pemeriksaan ke DJP diminta. Status diperbarui otomatis begitu DJP menjawab."),
                               "type": "info"}}
        return True

    # ── PDF Faktur Pajak ──────────────────────────────────────────────
    def _store_pdf(self, client):
        """Ambil PDF resmi dari PajakMu dan simpan sebagai lampiran faktur Odoo (satu lampiran per nomor faktur,
        ditimpa bila diambil ulang), lalu tandai `pdf_state = ready`. `AksaTaxError` dan `UserError` naik ke pemanggil."""
        self.ensure_one()
        content = self._remote_pdf(client)
        if not content:
            raise UserError(_("PDF dari PajakMu kosong. Coba lagi nanti atau periksa dokumennya di PajakMu."))
        if not content.startswith(b"%PDF-"):
            raise UserError(_("Berkas dari PajakMu bukan PDF. Coba lagi nanti atau unduh dari PajakMu."))
        name = f"Faktur Pajak {self.nomor_faktur or self.aksatax_id}.pdf"
        # Pengguna sudah lolos hak akses coretax.faktur; PDF milik faktur ini, jadi lampiran ditulis sebagai sudo
        # (hak baca faktur saja tidak cukup untuk membuat lampiran). Unduhan tetap memeriksa hak baca faktur.
        Attachment = self.env["ir.attachment"].sudo()
        attachment = Attachment.search([
            ("res_model", "=", "account.move"), ("res_id", "=", self.move_id.id), ("name", "=", name)], limit=1)
        if attachment:
            attachment.write({"raw": content, "mimetype": "application/pdf"})
        else:
            attachment = Attachment.create({
                "name": name, "raw": content, "mimetype": "application/pdf",
                "res_model": "account.move", "res_id": self.move_id.id})
        self.write({"pdf_attachment_id": attachment.id, "pdf_state": "ready", "pdf_ready_at": fields.Datetime.now(),
                    "pdf_error": False, "pdf_next_try": False})
        return attachment

    @api.model
    def _mark_existing_pdf_ready(self):
        """Upgrade: e-Faktur aktif yang sudah punya lampiran `Faktur Pajak {nomor}.pdf` di fakturnya langsung ditandai
        "PDF siap". Yang belum punya lampiran tidak disentuh (PDF-nya diambil saat diunduh)."""
        fakturs = self.sudo().search([("state", "in", list(PDF_STATES)), ("pdf_state", "=", False),
                                      ("nomor_faktur", "!=", False)])
        for faktur in fakturs:
            attachment = self.env["ir.attachment"].sudo().search([
                ("res_model", "=", "account.move"), ("res_id", "=", faktur.move_id.id),
                ("name", "=", f"Faktur Pajak {faktur.nomor_faktur}.pdf")], limit=1, order="id desc")
            if attachment:
                faktur.write({"pdf_state": "ready", "pdf_attachment_id": attachment.id,
                              "pdf_ready_at": attachment.create_date})
        return True

    def _schedule_pdf(self):
        """e-Faktur baru berhak PDF: tandai `pending` dan picu cron PDF segera (bukan mengambil PDF di sini, supaya
        penerima webhook dan sinkronisasi tetap cepat)."""
        scheduled = False
        for rec in self:
            connection = self.env["coretax.connection"]._for_company(rec.company_id, raise_if_missing=False)
            if not rec.aksatax_id or rec.state not in PDF_STATES or not (connection and connection.auto_pdf):
                continue
            rec.write({"pdf_state": "pending", "pdf_attempts": 0, "pdf_next_try": fields.Datetime.now(),
                       "pdf_error": False})
            scheduled = True
        if scheduled:
            cron = self.env.ref("coretax_integration.ir_cron_coretax_pdf", raise_if_not_found=False)
            if cron:
                cron.sudo()._trigger()

    def _pdf_retry(self, message):
        """Percobaan PDF belum berhasil: jadwalkan lagi menurut jeda, atau `failed` setelah percobaan terakhir."""
        self.ensure_one()
        attempts = self.pdf_attempts + 1
        if attempts >= PDF_MAX_ATTEMPTS:
            self._pdf_fail(message, attempts=attempts)
            return
        delay = PDF_RETRY_DELAYS[attempts - 1] if attempts <= len(PDF_RETRY_DELAYS) else PDF_RETRY_LONG
        self.write({"pdf_state": "pending", "pdf_attempts": attempts, "pdf_error": message,
                    "pdf_next_try": fields.Datetime.add(fields.Datetime.now(), seconds=delay)})

    def _pdf_fail(self, message, attempts=None):
        self.ensure_one()
        self.write({"pdf_state": "failed", "pdf_error": message, "pdf_next_try": False,
                    "pdf_attempts": self.pdf_attempts if attempts is None else attempts})
        self._notify_pdf_failed(message)

    @api.model
    def _notify_pdf_failed(self, message):
        """PDF tidak disiapkan otomatis lagi: catatan di faktur dan satu aktivitas untuk penanggung jawabnya."""
        self.ensure_one()
        move = self.move_id
        note = _("PDF Faktur Pajak %(name)s belum bisa disiapkan otomatis: %(message)s Klik Unduh PDF Faktur Pajak untuk "
                 "mencoba lagi.", name=self.nomor_faktur or self.display_name, message=message)
        move.message_post(body=note)
        user = move.invoice_user_id or move.create_uid
        summary = _("PDF Faktur Pajak %s gagal disiapkan", self.nomor_faktur or self.display_name)
        if user and user != self.env.ref("base.user_root") and not move.activity_ids.filtered(
                lambda activity: activity.summary == summary):
            move.activity_schedule("mail.mail_activity_data_todo", user_id=user.id, summary=summary, note=note)

    def _prepare_pdf(self):
        """Satu percobaan menyiapkan PDF: berhasil → `ready` + catatan + notifikasi; galat permanen (mis. NOT_FOUND) →
        `failed`; galat lain → coba lagi nanti, `failed` sesudah percobaan terakhir. `failed` diberitahukan di faktur."""
        self.ensure_one()
        connection = self.env["coretax.connection"]._for_company(self.company_id)
        try:
            self._store_pdf(connection._client(self))
        except AksaTaxError as exc:
            if exc.code == "RATE_LIMITED":
                raise  # batas laju: putaran cron berhenti dan percobaan ini tidak dihitung
            if exc.code in PDF_PERMANENT_CODES:
                self._pdf_fail(exc.user_message)
            else:
                self._pdf_retry(exc.user_message)
            return False
        except UserError as exc:
            # PDF kosong/bukan PDF dari PajakMu: bisa sementara, dicoba lagi sampai batas percobaan
            self._pdf_retry(str(exc.args[0] if exc.args else exc))
            return False
        message = _("PDF Faktur Pajak %s siap diunduh.", self.nomor_faktur or self.display_name)
        self.move_id.message_post(body=message)
        self._notify_responsible(message)
        return True

    def _requeue_orphan_pdfs(self):
        """PDF yang ditandai siap tetapi lampirannya sudah dihapus pengguna: siapkan ulang."""
        orphans = self.filtered(lambda r: r.pdf_state == "ready" and not r.pdf_attachment_id)
        orphans.write({"pdf_state": "pending", "pdf_attempts": 0, "pdf_next_try": fields.Datetime.now(),
                       "pdf_error": False})

    @api.model
    def _cron_prepare_pdf(self):
        self = self.sudo().with_context(active_test=False)
        self.search([("pdf_state", "=", "ready"), ("pdf_attachment_id", "=", False)])._requeue_orphan_pdfs()
        due = self.search([("pdf_state", "=", "pending"), ("pdf_next_try", "<=", fields.Datetime.now())],
                          limit=PDF_CRON_BATCH, order="pdf_next_try asc, id asc")
        for index, rec in enumerate(due, 1):
            try:
                with self.env.cr.savepoint():
                    rec._prepare_pdf()
            except AksaTaxError:
                break  # RATE_LIMITED: hentikan putaran; dokumen ini dan sisanya dicoba lagi menit berikutnya
            except Exception as exc:  # noqa: BLE001 - satu faktur bermasalah tidak menghentikan yang lain
                _logger.exception("Menyiapkan PDF e-Faktur %s gagal", rec.id)
                try:
                    with self.env.cr.savepoint():
                        rec._pdf_retry(_("Galat tak terduga: %s", exc))
                except Exception:  # noqa: BLE001
                    _logger.exception("Menjadwalkan ulang PDF e-Faktur %s gagal", rec.id)
            # simpan per dokumen: cron yang dihentikan karena waktu habis tidak mengulang percobaan yang sudah selesai
            if self.env["ir.cron"]._commit_progress(1, remaining=len(due) - index) < PDF_CRON_MIN_TIME:
                break

    def _notify_responsible(self, message, kind="success"):
        """Notifikasi singkat ke penanggung jawab faktur (pengguna faktur, atau pembuatnya). Tidak pernah melempar galat."""
        self.ensure_one()
        move = self.move_id
        user = move.invoice_user_id or move.create_uid
        if not user or user == self.env.ref("base.user_root"):
            return
        try:
            self.env["bus.bus"]._sendone(user.partner_id, "simple_notification", {
                "title": _("e-Faktur %s", self.display_name), "message": message, "type": kind, "sticky": False})
        except Exception:  # noqa: BLE001 - notifikasi tidak boleh menggagalkan sinkronisasi
            _logger.warning("Notifikasi e-Faktur %s gagal dikirim", self.id, exc_info=True)

    def _fetch_pdf_for_user(self):
        self.ensure_one()
        if self.state not in PDF_STATES or not self.aksatax_id:
            raise UserError(_("PDF faktur pajak baru tersedia setelah e-Faktur disetujui DJP. "
                              "Perbarui status e-Faktur lalu coba lagi."))
        connection = self.env["coretax.connection"]._for_company(self.company_id)
        try:
            return self._store_pdf(connection._client(self))
        except AksaTaxError as exc:
            raise UserError(exc.full_message()) from exc

    def action_download_pdf(self):
        """Unduh PDF faktur pajak. Bila Odoo sudah menyimpannya (`pdf_state = ready`), langsung dari lampiran tanpa
        ke PajakMu; selain itu diambil dari PajakMu dan disimpan sebagai lampiran faktur Odoo."""
        self.ensure_one()
        attachment = self.pdf_attachment_id if self.pdf_state == "ready" else self.env["ir.attachment"]
        if not attachment.exists():
            attachment = self._fetch_pdf_for_user()
        return {"type": "ir.actions.act_url", "url": f"/web/content/{attachment.id}?download=true",
                "target": "self"}

    def action_refresh_pdf(self):
        """Ambil ulang PDF dari PajakMu dan timpa lampiran yang ada."""
        self.ensure_one()
        self._fetch_pdf_for_user()
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"title": _("PDF diperbarui"), "message": _("PDF Faktur Pajak sudah diambil ulang dari PajakMu."),
                           "type": "success"}}

    def action_retry_pdf(self):
        """Mulai lagi menyiapkan PDF yang gagal (percobaan dihitung dari awal)."""
        for rec in self:
            if rec.state not in PDF_STATES or not rec.aksatax_id:
                raise UserError(_("PDF faktur pajak baru tersedia setelah e-Faktur disetujui DJP."))
        self.write({"pdf_state": "pending", "pdf_attempts": 0, "pdf_next_try": fields.Datetime.now(),
                    "pdf_error": False})
        cron = self.env.ref("coretax_integration.ir_cron_coretax_pdf", raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()
        return True

    def action_coretax_release_link(self):
        """Administrator Coretax: lepas tautan e-Faktur yang tidak ditemukan di PajakMu (NOT_FOUND). e-Faktur menjadi
        Gagal tanpa ID PajakMu, jadi faktur Odoo tidak terkunci lagi dan e-Faktur bisa dibuat ulang. PajakMu dan DJP
        tidak dihubungi; dicatat di chatter."""
        if not self.env.user.has_group("coretax_integration.group_coretax_manager"):
            raise AccessError(_("Hanya Administrator Coretax yang boleh melepas tautan PajakMu."))
        for rec in self:
            if rec.error_code != "NOT_FOUND" or rec.state in RECREATE_STATES:
                raise UserError(_("Tautan PajakMu e-Faktur %s hanya bisa dilepas bila e-Faktur-nya tidak ditemukan di "
                                  "PajakMu.", rec.display_name))
        labels = dict(STATES)
        for rec in self:
            old_id, old_state = rec.aksatax_id, labels[rec.state]
            rec.write({"state": "error", "aksatax_id": False, "replace_requested": False, "last_error": _(
                "Tautan PajakMu dilepas karena e-Faktur ini tidak ditemukan di PajakMu. Pastikan e-Faktur ini tidak "
                "berlaku di DJP, lalu buat ulang dari faktur Odoo.")})
            body = _("Tautan PajakMu e-Faktur %(efaktur)s (ID %(id)s) dilepas oleh %(user)s; status sebelumnya %(state)s. "
                     "Faktur Odoo tidak terkunci lagi. Pastikan e-Faktur ini tidak berlaku di DJP sebelum membuat ulang.",
                     efaktur=rec.display_name, id=old_id, user=self.env.user.name, state=old_state)
            rec.message_post(body=body)
            rec.move_id.message_post(body=body)
        return True

    def action_recreate(self):
        """Buat ulang e-Faktur dari faktur Odoo (setelah ditolak/dibatalkan/gagal)."""
        self.ensure_one()
        if self.state not in RECREATE_STATES:
            raise UserError(_("Hanya e-Faktur yang ditolak, dibatalkan, atau gagal yang bisa dibuat ulang."))
        return self.move_id.action_coretax_send()

    def action_open_aksatax(self):
        self.ensure_one()
        if not self.aksatax_url:
            raise UserError(_("Dokumen ini belum ada di PajakMu."))
        return {"type": "ir.actions.act_url", "url": self.aksatax_url, "target": "new"}

    def action_view_invoice(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "account.move", "res_id": self.move_id.id,
                "views": [[False, "form"]], "target": "current"}

    def action_view_logs(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("coretax_integration.action_coretax_log")
        action["domain"] = [("res_model", "=", self._name), ("res_id", "=", self.id)]
        return action

    # ── Ringkasan (dashboard) ─────────────────────────────────────────
    @api.model
    def get_dashboard_data(self):
        company = self.env.company
        connection = self.env["coretax.connection"]._for_company(company, raise_if_missing=False)
        Faktur = self.with_company(company)
        domain = [("company_id", "=", company.id)]
        today = fields.Date.context_today(self)
        month_start = today.replace(day=1)
        state_labels = dict(STATES)
        # masa pajak berjalan, menurut tanggal faktur
        month_domain = domain + [("invoice_date", ">=", month_start),
                                 ("invoice_date", "<", month_start + relativedelta(months=1))]
        [approved] = Faktur._read_group(
            month_domain + [("state", "=", "approved")], ["total_dpp:sum", "total_ppn:sum"], [])
        approved_month, approved_dpp, approved_ppn = (approved["__count"], approved["total_dpp"] or 0.0,
                                                      approved["total_ppn"] or 0.0)
        state_order = [state for state, _label in STATES]
        by_state = sorted(((row["state"], row["state_count"]) for row in Faktur._read_group(month_domain, ["state"], ["state"])),
                          key=lambda row: state_order.index(row[0]))
        month = {
            "start": fields.Date.to_string(month_start), "approved": approved_month,
            "dpp": approved_dpp, "ppn": approved_ppn,
            "by_state": [{"state": state, "label": state_labels[state], "count": count} for state, count in by_state],
        }
        ready = self.env["account.move"].search_count(self.env["account.move"]._coretax_ready_domain())
        counts = {
            "ready": ready,
            "in_progress": Faktur.search_count(domain + [("in_progress", "=", True)]),
            "approved_month": approved_month,
            # sama dengan daftar Perlu tindakan yang dibukanya (attention: tanpa faktur yang dibatalkan)
            "attention": Faktur.search_count(domain + [("attention", "=", True)]),
            "rejected": Faktur.search_count(domain + [("attention", "=", True), ("state", "=", "rejected")]),
            "failed": Faktur.search_count(domain + [("attention", "=", True), ("state", "!=", "rejected")]),
            "draft": Faktur.search_count(domain + [("state", "=", "draft")]),
            "bupot_open": self.env["coretax.bupot"].search_count(
                [("company_id", "=", company.id), ("state", "in", ["new", "error"])]),
            "partners_unmatched": self.env["res.partner"].search_count(
                self.env["res.partner"]._coretax_unmatched_domain()),
        }
        for kind, (model, kind_domain, _title) in self._readiness_domains().items():
            counts[kind] = self.env[model].search_count(kind_domain)
        recent = [{
            "id": f.id, "name": f.name, "partner": f.partner_id.display_name or "",
            "state": f.state, "state_label": state_labels.get(f.state, f.state),
            "date": fields.Datetime.to_string(f.write_date), "error": f.last_error or "",
        } for f in Faktur.search(domain, order="write_date desc", limit=8)]
        conn = False
        if connection:
            conn = {
                "id": connection.id, "state": connection.state, "environment": connection.environment,
                "state_label": dict(connection._fields["state"].selection).get(connection.state),
                "environment_label": dict(connection._fields["environment"].selection).get(connection.environment),
                "last_sync": fields.Datetime.to_string(connection.last_sync) if connection.last_sync else False,
                "has_api_key": connection.has_api_key, "url": connection.base_url,
            }
        return {"company": company.name, "connection": conn, "counts": counts, "month": month, "recent": recent,
                "features": self._dashboard_features(), "periods": self._dashboard_periods(),
                "spt_jenis": [{"key": key, "label": label} for key, label in SPT_JENIS],
                "currency_id": self.env.ref("base.IDR").id,
                "is_manager": self.env.user.has_group("coretax_integration.group_coretax_manager")}

    @api.model
    def _dashboard_periods(self):
        """12 masa terakhir untuk Ringkasan, terlama dulu, perusahaan aktif saja. Per masa:

        - keluaran: e-Faktur disetujui menurut tanggal faktur (`keluaran_*`), Dokumen Lain keluaran disetujui menurut
          masa pajaknya tanpa ekspor yang PPN-nya 0 (`dl_keluaran_*`), dikurangi Nota Retur keluaran disetujui menurut
          masa returnya (`retur_keluaran_*`). `*_pungut`: bagian yang dipungut sendiri (bukan kode 02, 03, 07, 08).
        - masukan: faktur masukan (`masukan_*`) dan Dokumen Lain masukan (`dl_masukan_*`) yang dikreditkan menurut masa
          kreditnya (tanpa masa kredit: masa pajaknya), dikurangi Nota Retur masukan disetujui menurut masa returnya
          (`retur_masukan_*`).
        - `keluaran_total` dan `masukan_total` setelah retur; `ppn_net` = keluaran yang dipungut sendiri dikurangi
          `masukan_total` (positif kurang bayar, negatif lebih bayar; perkiraan, angka resmi ada di SPT Masa PPN).
        - tahap SPT Masa per jenis (`False` bila belum ada di Odoo)."""
        company = self.env.company
        current = fields.Date.context_today(self).replace(day=1)
        starts = [current - relativedelta(months=11 - index) for index in range(12)]
        end = current + relativedelta(months=1)
        years = sorted({start.year for start in starts})
        amounts = ("keluaran_count", "keluaran_dpp", "keluaran_ppn", "keluaran_ppn_pungut",
                   "dl_keluaran_count", "dl_keluaran_ppn", "dl_keluaran_ppn_pungut",
                   "retur_keluaran_count", "retur_keluaran_ppn", "retur_keluaran_ppn_pungut",
                   "masukan_count", "masukan_ppn", "dl_masukan_count", "dl_masukan_ppn",
                   "retur_masukan_count", "retur_masukan_ppn", "keluaran_total", "masukan_total", "ppn_net")
        periods = {(start.year, start.month): {
            "key": f"{start.year}-{start.month:02d}", "year": start.year, "month": start.month,
            "start": fields.Date.to_string(start), **dict.fromkeys(amounts, 0),
            "spt": {key: False for key, _label in SPT_JENIS},
        } for start in starts}

        def collected(kode):
            return (kode or "").strip()[-2:] not in PPN_NOT_COLLECTED_CODES

        # Odoo 16: _read_group lama (dict per grup); bulan dibaca dari __range karena label grupnya teks terjemahan.
        keluaran = self.with_company(company)._read_group(
            [("company_id", "=", company.id), ("state", "=", "approved"), ("invoice_date", ">=", starts[0]),
             ("invoice_date", "<", end)],
            ["total_dpp:sum", "total_ppn:sum"], ["invoice_date:month", "kd_jenis_transaksi"], lazy=False)
        for row in keluaran:
            month = fields.Date.to_date(row["__range"]["invoice_date:month"]["from"])
            ppn = row["total_ppn"] or 0
            period = periods[(month.year, month.month)]
            period["keluaran_count"] += row["__count"]
            period["keluaran_dpp"] += row["total_dpp"] or 0
            period["keluaran_ppn"] += ppn
            if collected(row["kd_jenis_transaksi"]):
                period["keluaran_ppn_pungut"] += ppn

        # Dokumen Lain keluaran: penyerahan saja; ekspor (TD.00311-TD.00313) PPN-nya 0%. Kode detail TD.003xx memakai
        # nomor yang sama dengan kode faktur (TD.00302/03 pemungut, 07 tidak dipungut, 08 dibebaskan).
        export = tuple(code for code, kd in DL_KD_BY_DETAIL.items() if kd == "EXPORT")
        DokumenLain = self.env["coretax.dokumen.lain"]
        # Dokumen yang sudah diganti dokumen pengganti (TD.00401) yang disetujui tidak dihitung lagi: keduanya tetap
        # berstatus disetujui di PajakMu. Dicocokkan per nomor dan tanggal dokumen yang diganti, bukan pengganti itu
        # sendiri (pengganti boleh memakai nomor yang sama).
        replaced = {"keluaran": [], "masukan": []}
        for replacement in DokumenLain.search(
                [("company_id", "=", company.id), ("state", "=", "approved"), ("fg_pengganti", "=", "TD.00401"),
                 ("nomor_dokumen_diganti", "!=", False)]):
            domain = [("company_id", "=", company.id), ("sisi", "=", replacement.sisi), ("id", "!=", replacement.id),
                      ("nomor_dokumen", "=", replacement.nomor_dokumen_diganti)]
            if replacement.tanggal_dokumen_diganti:
                domain.append(("tanggal_dokumen", "=", replacement.tanggal_dokumen_diganti))
            replaced[replacement.sisi] += DokumenLain.search(domain).ids
        dl_keluaran = DokumenLain._read_group(
            [("company_id", "=", company.id), ("sisi", "=", "keluaran"), ("state", "=", "approved"),
             ("detail_transaksi", "not in", export), ("tahun_pajak", "in", years),
             ("id", "not in", replaced["keluaran"])],
            ["jumlah_ppn:sum"], ["tahun_pajak", "masa_pajak", "detail_transaksi"], lazy=False)
        for row in dl_keluaran:
            period = periods.get((row["tahun_pajak"], row["masa_pajak"]))
            if period:
                ppn = row["jumlah_ppn"] or 0
                period["dl_keluaran_count"] += row["__count"]
                period["dl_keluaran_ppn"] += ppn
                if collected(row["detail_transaksi"]):
                    period["dl_keluaran_ppn_pungut"] += ppn

        masukan = self.env["coretax.faktur.masukan"]._read_group(
            [("company_id", "=", company.id), ("state", "=", "dikreditkan"),
             "|", ("tahun_kredit", "in", years), ("tahun_pajak", "in", years)],
            ["nilai_ppn:sum"], ["tahun_kredit", "masa_kredit", "tahun_pajak", "masa_pajak"], lazy=False)
        dl_masukan = DokumenLain._read_group(
            [("company_id", "=", company.id), ("sisi", "=", "masukan"), ("status_kredit", "=", "CREDITED"),
             ("state", "=", "approved"), ("id", "not in", replaced["masukan"]),
             "|", ("tahun_kredit", "in", years), ("tahun_pajak", "in", years)],
            ["jumlah_ppn:sum"], ["tahun_kredit", "masa_kredit", "tahun_pajak", "masa_pajak"], lazy=False)
        for prefix, rows, amount in (("masukan", masukan, "nilai_ppn"), ("dl_masukan", dl_masukan, "jumlah_ppn")):
            for row in rows:
                credit = (row["tahun_kredit"], row["masa_kredit"])
                period = periods.get(credit if all(credit) else (row["tahun_pajak"], row["masa_pajak"]))
                if period:
                    period[f"{prefix}_count"] += row["__count"]
                    period[f"{prefix}_ppn"] += row[amount] or 0

        # Nota Retur keluaran atas e-Faktur yang PPN-nya tidak dipungut sendiri tidak mengurangi kurang bayar; Nota Retur
        # masukan atas faktur yang PPN-nya tidak dikreditkan (is_creditable kosong) tidak mengurangi PPN masukan.
        returs = self.env["coretax.retur"].search(
            [("company_id", "=", company.id), ("state", "=", "approved"), ("tahun", "in", years)])
        for retur in returs:
            period = periods.get((retur.tahun, retur.masa))
            if not period or (retur.sisi == "masukan" and not retur.is_creditable):
                continue
            period[f"retur_{retur.sisi}_count"] += 1
            period[f"retur_{retur.sisi}_ppn"] += retur.nilai_ppn
            if retur.sisi == "keluaran" and collected(retur.faktur_id.kd_jenis_transaksi):
                period["retur_keluaran_ppn_pungut"] += retur.nilai_ppn

        stage_labels = dict(SPT_STAGES)
        for spt in self.env["coretax.spt"].search([("company_id", "=", company.id), ("tahun", "in", years)]):
            period = periods.get((spt.tahun, spt.masa))
            if period:
                period["spt"][spt.jenis] = {"id": spt.id, "stage": spt.stage, "label": stage_labels.get(spt.stage, spt.stage),
                                            "nominal": spt.nominal or 0, "pembetulan": spt.pembetulan or 0}

        for period in periods.values():
            period["keluaran_total"] = period["keluaran_ppn"] + period["dl_keluaran_ppn"] - period["retur_keluaran_ppn"]
            period["masukan_total"] = period["masukan_ppn"] + period["dl_masukan_ppn"] - period["retur_masukan_ppn"]
            pungut = period["keluaran_ppn_pungut"] + period["dl_keluaran_ppn_pungut"] - period["retur_keluaran_ppn_pungut"]
            period["ppn_net"] = pungut - period["masukan_total"]
        return list(periods.values())

    @api.model
    def _dashboard_features(self):
        """Bagian Ringkasan per fitur selain e-Faktur (alurnya tampil terpisah): Dokumen Lain, Nota Retur, Bukti Potong,
        dan Lawan Transaksi. Dihitung dari data Odoo (sinkron otomatis menjaganya segar), untuk perusahaan aktif.
        Bentuk tiap bagian: `key`, `title`, `icon`, `total`, `attention`, `stats[]` (`key`, `label`, `count`, `tone`,
        `xmlid` aksi daftar, `context` saringan awal), dan `links[]` (aksi tambahan)."""
        company = self.env.company
        month_start = fields.Date.context_today(self).replace(day=1)
        month_domain = lambda field: [(field, ">=", month_start), (field, "<", month_start + relativedelta(months=1))]  # noqa: E731
        base = [("company_id", "=", company.id)]

        def section(key, title, icon, model, date_field, action, rows, attention_domain, links=()):
            """`rows`: (kunci, label, nada, domain, saringan pencarian); domain bulanan ditambahkan oleh pemanggil."""
            Model = self.env[model]
            stats = [{"key": row_key, "label": label, "count": Model.search_count(base + domain), "tone": tone,
                      "xmlid": action, "context": {f"search_default_{flt}": 1}}
                     for row_key, label, tone, domain, flt in rows]
            return {"key": key, "title": title, "icon": icon, "total": Model.search_count(base),
                    "attention": Model.search_count(base + attention_domain), "stats": stats,
                    "links": [{"label": label, "icon": link_icon, "xmlid": xmlid} for label, link_icon, xmlid in links]}

        dokumen_lain = section(
            "dokumen_lain", _("Dokumen Lain"), "fa-file-text-o", "coretax.dokumen.lain", "tanggal_dokumen",
            "coretax_integration.action_coretax_dokumen_lain", [
                ("draft", _("Draft"), "warning", [("state", "=", "draft")], "draft"),
                ("in_progress", _("Diproses DJP"), "info", [("state", "in", ["submitted", "cancel_requested"])], "submitted"),
                ("approved_month", _("Disetujui bulan ini"), "success",
                 [("state", "=", "approved")] + month_domain("tanggal_dokumen"), "approved_month"),
                ("rejected", _("Ditolak DJP"), "danger", [("state", "=", "rejected")], "rejected"),
            ], ["|", "|", ("state", "=", "rejected"), ("error_code", "=", "NOT_FOUND"),
                "&", ("state", "=", "draft"), ("last_error", "!=", False)],
            links=[(_("Impor"), "fa-upload", "coretax_integration.action_coretax_dokumen_lain_import")])
        retur = section(
            "retur", _("Nota Retur"), "fa-undo", "coretax.retur", "tanggal_retur", "coretax_integration.action_coretax_retur", [
                ("todo", _("Belum dikirim"), "warning", [("state", "=", "new")], "todo"),
                ("in_progress", _("Diproses"), "info",
                 [("state", "in", ["draft", "pending_approval", "submitted", "cancel_requested"])], "in_progress"),
                ("approved_month", _("Disetujui bulan ini"), "success",
                 [("state", "=", "approved")] + month_domain("tanggal_retur"), "approved_month"),
                ("attention", _("Perlu tindakan"), "danger", [("state", "in", ["error", "rejected"])], "attention"),
            ], [("state", "in", ["error", "rejected"])])
        bupot = section(
            "bupot", _("Bukti Potong"), "fa-scissors", "coretax.bupot", "tanggal_pemotongan",
            "coretax_integration.action_coretax_bupot", [
                ("todo", _("Belum dikirim / gagal"), "warning", [("state", "in", ["new", "error"])], "todo"),
                ("in_progress", _("Diproses"), "info", [("state", "in", [
                    "draft", "pending_approval", "validated", "submitted", "processing", "cancel_requested"])], "in_progress"),
                ("approved_month", _("Disetujui bulan ini"), "success",
                 [("state", "=", "approved")] + month_domain("tanggal_pemotongan"), "approved_month"),
                ("rejected", _("Ditolak DJP"), "danger", [("state", "=", "rejected")], "rejected"),
            ], ["|", ("state", "in", ["error", "rejected"]), ("error_code", "=", "NOT_FOUND")])
        faktur_masukan = section(
            "faktur_masukan", _("Faktur Masukan"), "fa-inbox", "coretax.faktur.masukan", "tanggal_faktur",
            "coretax_integration.action_coretax_faktur_masukan", [
                ("todo", _("Belum diputuskan"), "warning", [("state", "=", "prepopulated")], "todo"),
                ("credited", _("Dikreditkan"), "success", [("state", "=", "dikreditkan")], "credited"),
                ("uncredited", _("Tidak dikreditkan"), "muted", [("state", "=", "tidak_dikreditkan")], "uncredited"),
                ("failed", _("Gagal dikonfirmasi"), "danger", [("last_error", "!=", False)], "attention"),
            ], ["|", ("state", "=", "prepopulated"), ("last_error", "!=", False)],
            links=[(_("Segarkan"), "fa-refresh", "coretax_integration.action_coretax_faktur_masukan_sync")])
        spt = section(
            "spt", _("SPT Masa"), "fa-calendar-check-o", "coretax.spt", "masa",
            "coretax_integration.action_coretax_spt", [
                ("todo", _("Belum dibuat"), "warning", [("stage", "=", "BELUM")], "todo"),
                ("in_progress", _("Konsep / diproses"), "info",
                 [("stage", "in", ["DRAFT", "POSTED", "SIGNED", "SUBMITTED"])], "in_progress"),
                ("reported", _("Dilaporkan"), "success", [("stage", "=", "REPORTED")], "reported"),
                ("failed", _("Gagal"), "danger", [("stage", "=", "FAILED")], "failed"),
            ], [("stage", "=", "FAILED")],
            links=[(_("Baca"), "fa-refresh", "coretax_integration.action_coretax_spt_sync")])
        spt_tahunan = section(
            "spt_tahunan", _("SPT Tahunan Badan"), "fa-building-o", "coretax.spt.tahunan", "batas_lapor",
            "coretax_integration.action_coretax_spt_tahunan", [
                ("todo", _("Perlu diisi"), "warning", [("stage", "in", ["KONSEP_SIAP", "DRAF"])], "todo"),
                ("in_progress", _("Konsep diproses"), "info", [("stage", "=", "KONSEP_PROSES")], "in_progress"),
                ("reported", _("Dilaporkan"), "success", [("stage", "=", "LAPOR")], "reported"),
                ("failed", _("Gagal / ditolak"), "danger", [("stage", "in", ["KONSEP_GAGAL", "TOLAK"])], "failed"),
            ], [("stage", "in", ["KONSEP_SIAP", "DRAF", "KONSEP_GAGAL", "TOLAK"])],
            links=[(_("Buat"), "fa-plus", "coretax_integration.action_coretax_spt_tahunan_create"),
                   (_("Baca"), "fa-refresh", "coretax_integration.action_coretax_spt_tahunan_sync")])
        Partner = self.env["res.partner"]
        unmatched = Partner.search_count(Partner._coretax_unmatched_domain())
        partners = {
            "key": "partners", "title": _("Lawan Transaksi"), "icon": "fa-handshake-o",
            "total": Partner.search_count([("coretax_counterparty_id", "!=", False)]), "attention": unmatched,
            "stats": [{"key": "unmatched", "label": _("Belum ada di PajakMu"), "count": unmatched,
                       "tone": "warning" if unmatched else "muted", "xmlid": "coretax_integration.action_coretax_partner",
                       "context": {}}],
            "links": [],
        }
        return [dokumen_lain, faktur_masukan, retur, bupot, spt, spt_tahunan, partners]

    # ── Kesiapan data ─────────────────────────────────────────────────
    @api.model
    def _readiness_domains(self):
        """Data master yang membuat e-Faktur kurang tepat: {jenis: (model, domain, judul)}."""
        generic_codes = [self.env.ref(xmlid, raise_if_not_found=False) for xmlid in GENERIC_PRODUCT_CODES]
        uom_ids = [row["uom_id"][0] for row in self.env["product.template"]._read_group(
            [("sale_ok", "=", True)], ["uom_id"], ["uom_id"]) if row["uom_id"]]
        uoms = self.env["uom.uom"].browse(uom_ids)
        connection = self.env["coretax.connection"]._for_company(self.env.company, raise_if_missing=False)
        ready_moves = self.env["account.move"].search(self.env["account.move"]._coretax_ready_domain())
        partners = ready_moves.commercial_partner_id.filtered(lambda p: not p._coretax_identity(connection))
        return {
            "products_generic": ("product.template", [
                ("sale_ok", "=", True), "|", ("l10n_id_product_code", "=", False),
                ("l10n_id_product_code", "in", [code.id for code in generic_codes if code]),
            ], _("Produk berkode umum")),
            "uoms_no_code": ("uom.uom", [("id", "in", uoms.filtered(lambda u: not u.l10n_id_uom_code).ids)],
                             _("Satuan tanpa kode Coretax")),
            "partners_no_id": ("res.partner", [("id", "in", partners.ids)], _("Pelanggan tanpa NPWP/NIK")),
        }

    @api.model
    def action_readiness(self, kind):
        model, domain, title = self._readiness_domains()[kind]
        views = {
            "product.template": [[self.env.ref("coretax_integration.view_coretax_product_code_list").id, "tree"],
                                 [False, "form"]],
            "uom.uom": [[self.env.ref("coretax_integration.view_coretax_uom_code_list").id, "tree"]],
            "res.partner": [[self.env.ref("coretax_integration.view_partner_list_coretax").id, "tree"], [False, "form"]],
        }[model]
        return {"type": "ir.actions.act_window", "name": title, "res_model": model, "domain": domain,
                "views": views, "target": "current", "context": {"create": False}}
