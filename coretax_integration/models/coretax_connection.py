import hashlib
import json
import logging
import re
import traceback
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.modules import module as odoo_module

from ..tools.client import AksaTaxClient, AksaTaxError
from .coretax_faktur import NUDGE_STATES, REFRESH_STATES

_logger = logging.getLogger(__name__)

# Event PajakMu yang diikuti Odoo (lewat webhook maupun /public/events).
EVENT_TYPES = [
    "faktur.submitted", "faktur.approved", "faktur.rejected", "faktur.cancelled", "faktur.amended", "faktur.reported",
    "faktur.pdf_ready",
    "faktur.approval_rejected", "faktur.approval_withdrawn",
    "bupot.approved", "bupot.rejected", "bupot.cancelled", "bupot.amended",
    "retur.approved", "retur.rejected", "retur.cancelled",
    "dokumen_lain.approved", "dokumen_lain.rejected", "dokumen_lain.cancelled", "dokumen_lain.pdf_ready",
    "faktur_masukan.prepopulated", "spt.reported", "spt.failed",
]
# Prefiks API key PajakMu: ak_ (bawaan) dan alias sk_.
LIVE_KEY_PREFIXES = ("ak_live_", "sk_live_")
TEST_KEY_PREFIXES = ("ak_test_", "sk_test_")
# Halaman event yang diambil per putaran sinkronisasi (200 event per halaman).
EVENT_PAGES_PER_RUN = 10
# Dokumen yang masih diproses dicek ulang statusnya setelah selang ini.
REFRESH_AFTER_MINUTES = 10
REFRESH_BATCH = 40
# Paling banyak panggilan "periksa DJP sekarang" per putaran sinkron per koneksi (batas laju PajakMu 120/menit).
NUDGE_BATCH = 20
WEBHOOK_TOUCH_INTERVAL = timedelta(minutes=5)

# Pemetaan data lawan transaksi -> field kontak Odoo bawaan.
DEFAULT_PARTNER_MAPPING = {
    "npwp": "vat",
    # Odoo 20: NIK = nomor dokumen pembeli (jenis dokumen NIK); field l10n_id_nik sudah tidak ada.
    "nik": "l10n_id_buyer_document_number",
    "doc_number": "l10n_id_buyer_document_number",
    # Odoo 20: TKU dari additional_identifiers (ID_TKU) lewat _l10n_id_efaktur_tku_branch(); bukan field biasa.
    "tku": "__l10n_id_tku_branch__",
    "name": "name",
    "address": "contact_address",
    "email": "email",
}
PARTNER_FIELD_DOMAIN = "[('model', '=', 'res.partner'), ('ttype', 'in', ('char', 'text', 'selection', 'many2one'))]"


def _event_sequence(event):
    """Urutan event PajakMu (`sequence`, atau angka di id "evt_<n>"); None untuk event tanpa urutan (mis. event uji)."""
    sequence = event.get("sequence")
    if isinstance(sequence, int) and not isinstance(sequence, bool):
        return sequence
    match = re.fullmatch(r"evt_(\d+)", str(event.get("id") or ""))
    return int(match.group(1)) if match else None


# Cache definisi form SPT Tahunan: lampiran koneksi; tanpa versi dari PajakMu dipakai ulang paling lama sehari.
SPT_FORMULIR_CACHE = "coretax_spt_tahunan_formulir.json"
SPT_FORMULIR_TTL = timedelta(days=1)

class CoretaxConnection(models.Model):
    """Koneksi ke PajakMu untuk satu perusahaan. API key per entitas mewakili
    satu wajib pajak (NPWP); API key tingkat grup melayani beberapa entitas dan
    memilihnya lewat NPWP entitas. Setiap perusahaan di Odoo punya koneksinya
    sendiri."""

    _name = "coretax.connection"
    _description = "Koneksi PajakMu"
    _inherit = ["mail.thread"]
    _check_company_auto = True

    name = fields.Char(string="Nama", compute="_compute_name", store=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", string="Perusahaan", required=True, default=lambda self: self.env.company)
    company_vat = fields.Char(related="company_id.vat", string="NPWP Perusahaan")

    base_url = fields.Char(string="Alamat PajakMu", required=True, default="https://app.aksatax.id", tracking=True,
                           help="Alamat aplikasi PajakMu yang Anda pakai, mis. https://app.aksatax.id")
    api_key = fields.Char(string="API Key", copy=False, groups="coretax_integration.group_coretax_manager",
                          help="Dibuat di PajakMu › Integrasi › API Key. Diawali ak_live_ / sk_live_ (produksi) "
                               "atau ak_test_ / sk_test_ (sandbox).")
    npwp_entitas = fields.Char(string="NPWP entitas", tracking=True,
                               help="Wajib bila API key dibuat tingkat grup: NPWP entitas (15/16 digit) yang dipakai "
                                    "perusahaan ini di PajakMu. Kosongkan untuk API key per entitas.")
    has_api_key = fields.Boolean(string="API key terisi", compute="_compute_has_api_key")
    # Definisi form isian SPT Tahunan dari PajakMu (sama untuk semua SPT, ratusan KB): diambil ulang hanya bila versinya berubah.
    environment = fields.Selection([("production", "Produksi"), ("sandbox", "Sandbox (uji coba)"), ("unknown", "Belum diketahui")],
                                   string="Lingkungan", compute="_compute_environment", compute_sudo=True)
    state = fields.Selection([("draft", "Belum diuji"), ("ok", "Terhubung"), ("error", "Gagal terhubung")],
                             string="Status koneksi", default="draft", readonly=True, tracking=True)
    last_check = fields.Datetime(string="Terakhir diuji", readonly=True)
    last_error = fields.Text(string="Pesan galat terakhir", readonly=True)

    auto_mode = fields.Selection([
        ("manual", "Manual - saya kirim sendiri dari faktur"),
        ("draft", "Otomatis simpan sebagai draft di PajakMu saat faktur diposting"),
        ("send", "Otomatis kirim ke DJP saat faktur diposting"),
    ], string="Saat faktur pelanggan diposting", default="manual", required=True, tracking=True)
    auto_pdf = fields.Boolean(
        string="Simpan PDF Faktur Pajak otomatis setelah disetujui", default=True,
        help="Setelah e-Faktur disetujui DJP, Odoo mengambil PDF resminya dari PajakMu di latar belakang dan "
             "menyimpannya di faktur, jadi tombol unduh langsung siap.")
    default_send_mode = fields.Selection([
        ("send", "Langsung kirim ke DJP"),
        ("draft", "Simpan sebagai draft di PajakMu (disetujui di PajakMu)"),
    ], string="Pilihan awal saat mengirim", default="send", required=True)

    sync_method = fields.Selection([
        ("poll", "Otomatis setiap menit (disarankan)"),
        ("webhook", "Webhook - lebih cepat, butuh alamat Odoo yang bisa diakses dari internet"),
    ], string="Cara menerima hasil DJP", default="poll", required=True)
    webhook_secret = fields.Char(string="Webhook Secret", copy=False, groups="coretax_integration.group_coretax_manager",
                                 help="Diawali whsec_. Ditampilkan sekali saat membuat webhook di PajakMu › Integrasi › Webhook.")
    webhook_url = fields.Char(string="Alamat webhook untuk PajakMu", compute="_compute_webhook_url")
    event_cursor = fields.Integer(string="Posisi event terakhir", default=0, readonly=True, copy=False)
    last_sync = fields.Datetime(string="Sinkronisasi terakhir", readonly=True, copy=False)
    last_webhook_at = fields.Datetime(string="Webhook terakhir diterima", readonly=True, copy=False,
                                      help="Kapan PajakMu terakhir mengirim webhook ke Odoo. Kosong = belum pernah; "
                                           "Odoo hanya mengandalkan pengecekan berkala.")

    # ── lawan transaksi ───────────────────────────────────────────────
    auto_register_partner = fields.Boolean(
        string="Daftarkan lawan transaksi baru otomatis", default=True,
        help="Saat mengirim e-Faktur atau bukti potong, kontak yang belum ada di PajakMu didaftarkan dulu "
             "sebagai Lawan Transaksi (bila datanya lengkap), lalu dokumennya langsung dikirim.")
    # Field kontak Odoo yang dipakai untuk data lawan transaksi. Bawaan: field standar
    # Odoo/l10n_id; bisa diganti field lain, termasuk field kustom (x_…/Studio).
    map_npwp_field_id = fields.Many2one("ir.model.fields", string="Field NPWP", domain=PARTNER_FIELD_DOMAIN,
                                        default=lambda self: self._default_map("npwp"), ondelete="set null")
    map_nik_field_id = fields.Many2one("ir.model.fields", string="Field NIK", domain=PARTNER_FIELD_DOMAIN,
                                       default=lambda self: self._default_map("nik"), ondelete="set null")
    map_doc_number_field_id = fields.Many2one(
        "ir.model.fields", string="Field nomor paspor / identitas lain", domain=PARTNER_FIELD_DOMAIN,
        default=lambda self: self._default_map("doc_number"), ondelete="set null")
    map_tku_field_id = fields.Many2one("ir.model.fields", string="Field NITKU / TKU", domain=PARTNER_FIELD_DOMAIN,
                                       default=lambda self: self._default_map("tku"), ondelete="set null",
                                       help="22 digit NITKU, atau 6 digit nomor cabang (digabung dengan NPWP). Kosong = ID TKU bawaan kontak Odoo 20 (identitas tambahan).")
    map_name_field_id = fields.Many2one("ir.model.fields", string="Field nama", domain=PARTNER_FIELD_DOMAIN,
                                        default=lambda self: self._default_map("name"), ondelete="set null")
    map_address_field_id = fields.Many2one("ir.model.fields", string="Field alamat", domain=PARTNER_FIELD_DOMAIN,
                                           default=lambda self: self._default_map("address"), ondelete="set null")
    map_email_field_id = fields.Many2one("ir.model.fields", string="Field email", domain=PARTNER_FIELD_DOMAIN,
                                         default=lambda self: self._default_map("email"), ondelete="set null")

    log_count = fields.Integer(compute="_compute_log_count")

    _company_uniq = models.Constraint("unique(company_id)", "Setiap perusahaan hanya boleh punya satu koneksi PajakMu.")

    @api.depends("company_id")
    def _compute_name(self):
        for rec in self:
            rec.name = _("PajakMu – %s", rec.company_id.name or "")

    def _compute_has_api_key(self):
        for rec in self:
            rec.has_api_key = bool(rec.sudo().api_key)

    def _compute_environment(self):
        for rec in self:
            key = rec.sudo().api_key or ""
            rec.environment = ("production" if key.startswith(LIVE_KEY_PREFIXES)
                               else "sandbox" if key.startswith(TEST_KEY_PREFIXES) else "unknown")

    @api.depends("company_id")
    def _compute_webhook_url(self):
        base = self.env["ir.config_parameter"].sudo().get_str("web.base.url", "")
        for rec in self:
            rec.webhook_url = f"{base.rstrip('/')}/coretax/webhook/{rec.id}" if rec.id else ""

    def _compute_log_count(self):
        counts = dict(self.env["coretax.log"]._read_group([("connection_id", "in", self.ids)], ["connection_id"], ["__count"]))
        for rec in self:
            rec.log_count = counts.get(rec, 0)

    @api.onchange("api_key")
    def _onchange_api_key(self):
        key = (self.api_key or "").strip()
        if key and not key.startswith(LIVE_KEY_PREFIXES + TEST_KEY_PREFIXES):
            return {"warning": {"title": _("Format API key"),
                                "message": _("API key PajakMu biasanya diawali ak_live_, ak_test_, sk_live_, atau sk_test_. "
                                             "Periksa lagi salinannya.")}}

    @api.constrains("npwp_entitas")
    def _check_npwp_entitas(self):
        for rec in self:
            if rec.npwp_entitas and len(re.sub(r"\D", "", rec.npwp_entitas)) not in (15, 16):
                raise UserError(_("NPWP entitas harus 15 atau 16 digit."))

    def write(self, vals):
        # kunci/alamat/entitas berubah: status koneksi perlu diuji ulang
        if {"api_key", "base_url", "npwp_entitas"} & set(vals):
            vals = dict(vals, state="draft")
        return super().write(vals)

    # ── pemetaan field lawan transaksi ────────────────────────────────
    @api.model
    def _default_map(self, key):
        return self.env["ir.model.fields"]._get("res.partner", DEFAULT_PARTNER_MAPPING[key]).id

    def _partner_field_name(self, key):
        """Nama field kontak untuk satu data lawan transaksi; field bawaan bila belum/tidak lagi dipetakan."""
        field = self[f"map_{key}_field_id"] if self else False
        return field.name if field else DEFAULT_PARTNER_MAPPING[key]

    def action_reset_partner_mapping(self):
        self.ensure_one()
        self.write({f"map_{key}_field_id": self._default_map(key) for key in DEFAULT_PARTNER_MAPPING})
        return True

    # ── akses ─────────────────────────────────────────────────────────
    def _spt_formulir(self, versi, fetch):
        """Definisi form isian SPT Tahunan untuk `versi`; `fetch()` mengambilnya dari PajakMu bila cache kosong, beda
        versi, atau (tanpa versi) sudah lebih dari sehari. Cache disimpan sebagai lampiran koneksi, bukan di baris
        koneksi yang juga ditulis cron; isi yang sama tidak ditulis ulang."""
        self.ensure_one()
        cache = self.env["ir.attachment"].sudo().search([
            ("res_model", "=", self._name), ("res_id", "=", self.id), ("name", "=", SPT_FORMULIR_CACHE)], limit=1)
        now = fields.Datetime.now()
        try:
            meta = json.loads(cache.description or "{}") if cache else {}
        except ValueError:
            meta = {}
        if cache:
            checked = fields.Datetime.to_datetime(meta.get("diperiksa") or None)
            recent = bool(checked) and now - checked < SPT_FORMULIR_TTL
            fresh = meta.get("versi") == versi if versi else recent
            if fresh:
                try:
                    formulir = json.loads(bytes(cache.raw or b""))  # Odoo 20: BinaryValue
                except (TypeError, ValueError):
                    pass
                else:
                    if versi and not recent:
                        # versi cocok (dibaca dari isian terbaru): cache diperiksa lagi, jadi unggah/hapus tanpa versi
                        # tidak mengambil ulang definisi form; ditulis paling sering sekali sehari
                        cache.write({"description": json.dumps({"versi": versi, "diperiksa": fields.Datetime.to_string(now)})})
                    return formulir
        formulir = fetch()
        raw = json.dumps(formulir, ensure_ascii=False, sort_keys=True).encode()
        description = json.dumps({"versi": formulir.get("versiFormulir") or None, "diperiksa": fields.Datetime.to_string(now)})
        if not cache:
            self.env["ir.attachment"].sudo().create({"name": SPT_FORMULIR_CACHE, "res_model": self._name, "res_id": self.id,
                                                    "raw": raw, "mimetype": "application/json", "description": description})
        elif cache.checksum == hashlib.sha1(raw).hexdigest():
            cache.write({"description": description})
        else:
            cache.write({"raw": raw, "description": description})
        return formulir

    @api.model
    def _for_company(self, company=None, raise_if_missing=True):
        company = company or self.env.company
        connection = self.sudo().search([("company_id", "=", company.id)], limit=1)
        if not connection and raise_if_missing:
            raise UserError(_("Koneksi PajakMu untuk %s belum diatur. Buka Coretax › Pengaturan › Koneksi PajakMu.", company.name))
        return connection

    @api.model
    def action_open_for_company(self):
        """Menu Pengaturan › Koneksi PajakMu: langsung membuka koneksi milik
        perusahaan aktif (dibuat bila belum ada)."""
        connection = self._for_company(raise_if_missing=False)
        if not connection:
            connection = self.create({"company_id": self.env.company.id})
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": connection.id,
                "views": [[False, "form"]], "target": "current", "name": _("Koneksi PajakMu")}

    def _client(self, res=None):
        """Klien API untuk koneksi ini; setiap panggilan dicatat di Riwayat
        Sinkronisasi (cursor terpisah, supaya catatan galat tetap tersimpan
        walau transaksinya dibatalkan)."""
        self.ensure_one()
        connection_id, company_id = self.id, self.company_id.id
        res_model = res._name if res else False
        res_id = res.id if res else False
        document_name = res.display_name if res else False

        def logger(entry):
            self._create_log(dict(entry, connection_id=connection_id, company_id=company_id,
                                  res_model=res_model, res_id=res_id, document_name=document_name))

        return AksaTaxClient(self.sudo().base_url, self.sudo().api_key, logger=logger, npwp=self.sudo().npwp_entitas)

    def _create_log(self, vals):
        """Satu baris Riwayat Sinkronisasi di cursor terpisah, supaya tetap tersimpan walau transaksinya dibatalkan."""
        if odoo_module.current_test:
            # saat pengujian: cursor yang sama (data uji belum di-commit)
            self.env["coretax.log"].sudo().create(vals)
            return
        with self.env.registry.cursor() as cr:
            self.env(cr=cr, su=True)["coretax.log"].create(vals)

    def _log_sync_failure(self, operation, message, exc, record=None):
        """Event atau dokumen yang gagal diproses saat sinkron: dicatat di log server dan Riwayat Sinkronisasi, lalu
        sinkron berlanjut. Dipanggil dari dalam blok except (traceback ikut dicatat)."""
        self.ensure_one()
        _logger.exception("Sinkronisasi PajakMu %s: %s", self.company_id.name, operation)
        try:
            self._create_log({
                "connection_id": self.id, "company_id": self.company_id.id, "operation": operation, "success": False,
                "message": _("%(message)s Galat: %(error)s", message=message, error=str(exc) or type(exc).__name__),
                "technical": traceback.format_exc()[-4000:],
                "res_model": record._name if record else False, "res_id": record.id if record else False,
                "document_name": record.display_name if record else False,
            })
        except Exception:  # noqa: BLE001 - catatan riwayat tidak boleh menghentikan sinkron
            _logger.exception("Gagal mencatat riwayat PajakMu")

    # ── tombol ────────────────────────────────────────────────────────
    def _notify(self, title, message, kind="success", sticky=False):
        return {
            "type": "ir.actions.client", "tag": "display_notification",
            "params": {"title": title, "message": message, "type": kind, "sticky": sticky,
                       "next": {"type": "ir.actions.client", "tag": "soft_reload"}},
        }

    def action_test_connection(self):
        self.ensure_one()
        try:
            self._client().list_faktur(limit=1)
        except AksaTaxError as exc:
            self.write({"state": "error", "last_check": fields.Datetime.now(), "last_error": exc.full_message()})
            return self._notify(_("Koneksi gagal"), exc.full_message(), "danger", sticky=True)
        self.write({"state": "ok", "last_check": fields.Datetime.now(), "last_error": False})
        env_label = dict(self._fields["environment"].selection).get(self.environment)
        return self._notify(_("Terhubung ke PajakMu"), _("Koneksi berhasil (%s). Odoo siap mengirim e-Faktur.", env_label))

    def action_sync_now(self):
        self.ensure_one()
        try:
            summary = self._sync()
        except AksaTaxError as exc:
            return self._notify(_("Sinkronisasi gagal"), exc.full_message(), "danger", sticky=True)
        return self._notify(_("Sinkronisasi selesai"),
                            _("%(events)s kabar baru dari PajakMu, %(refreshed)s dokumen diperbarui.", **summary))

    def action_open_aksatax(self):
        self.ensure_one()
        return {"type": "ir.actions.act_url", "url": self.base_url, "target": "new"}

    def action_open_aksatax_integrasi(self):
        self.ensure_one()
        return {"type": "ir.actions.act_url", "url": f"{self.base_url.rstrip('/')}/integrasi/api", "target": "new"}

    def action_match_all_partners(self):
        self.ensure_one()
        return self.env["res.partner"].with_company(self.company_id).action_coretax_match_all()

    def action_view_logs(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("coretax_integration.action_coretax_log")
        action["domain"] = [("connection_id", "=", self.id)]
        return action

    # ── sinkronisasi ──────────────────────────────────────────────────
    @api.model
    def _cron_sync(self):
        for connection in self.sudo().search([]):
            if not connection.api_key:
                continue
            try:
                connection._sync(commit=True)
                self.env.cr.commit()
            except AksaTaxError as exc:
                self.env.cr.rollback()
                _logger.warning("Sinkronisasi PajakMu %s gagal: %s", connection.company_id.name, exc.full_message())
                connection._record_sync_error(exc.full_message())
            except Exception as exc:  # noqa: BLE001
                self.env.cr.rollback()
                _logger.exception("Sinkronisasi PajakMu %s gagal", connection.company_id.name)
                connection._record_sync_error(_("Sinkronisasi gagal karena galat di Odoo: %s", str(exc) or type(exc).__name__))

    def _record_sync_error(self, message):
        """Sinkron berkala gagal dan transaksinya sudah dibatalkan: status Gagal dan pesannya disimpan di koneksi, supaya
        tidak tampil "Terhubung" yang sudah usang. Sinkron berikutnya yang berhasil mengembalikannya ke Terhubung."""
        try:
            self.write({"state": "error", "last_error": message})
            self.env.cr.commit()
        except Exception:  # noqa: BLE001
            self.env.cr.rollback()
            _logger.exception("Status galat sinkronisasi PajakMu %s tidak tersimpan", self.company_id.name)

    def _sync(self, commit=False):
        """Ambil kabar terbaru dari PajakMu (event), lalu cek ulang dokumen
        yang masih diproses DJP. Aman dijalankan berulang. Event yang gagal diproses dicatat dan dilewati (tidak diulang;
        statusnya menyusul lewat pengecekan berkala). Posisi event disimpan per halaman; `commit` (cron) menyimpannya
        langsung, supaya halaman yang sudah diproses tidak diulang bila halaman berikutnya gagal."""
        self.ensure_one()
        self = self.with_company(self.company_id)
        client = self._client()
        processed = 0
        cursor = self.event_cursor
        for _page in range(EVENT_PAGES_PER_RUN):
            result = client.events(after=cursor, types=EVENT_TYPES, limit=200)
            for event in result.get("data") or []:
                try:
                    with self.env.cr.savepoint():
                        self._process_event(event)
                except Exception as exc:  # noqa: BLE001 - satu event bermasalah tidak menghentikan sinkron
                    info = event if isinstance(event, dict) else {}
                    self._log_sync_failure(
                        _("Event gagal diproses: %s", info.get("type") or "-"),
                        _("Event %s dilewati; status dokumennya diperbarui lewat pengecekan berkala.",
                          info.get("id") or "-"), exc)
                processed += 1
            cursor = result.get("next_after") or cursor
            if cursor != self.event_cursor:
                self.sudo().write({"event_cursor": cursor})
                if commit:
                    self.env.cr.commit()
            if not result.get("has_more"):
                break
        refreshed = self._refresh_pending(client)
        self.sudo().write({"last_sync": fields.Datetime.now(), "state": "ok", "last_error": False})
        return {"events": processed, "refreshed": refreshed}

    @api.model
    def _apply_180_defaults(self):
        """Migrasi 20.0.1.8.0. Cron sinkron ada di data `noupdate`, jadi interval barunya (1 menit) tidak ikut terbarui
        saat upgrade; PDF otomatis diaktifkan untuk semua koneksi (termasuk yang diarsipkan)."""
        cron = self.env.ref("coretax_integration.ir_cron_coretax_sync", raise_if_not_found=False)
        if cron:
            cron.sudo().write({"interval_number": 1, "interval_type": "minutes"})
        self.sudo().with_context(active_test=False).search([]).write({"auto_pdf": True})
        self.env["l10n_id_efaktur_coretax.product.code"]._coretax_fill_kind()
        self.env["coretax.faktur"]._mark_existing_pdf_ready()
        return True

    def _touch_webhook(self):
        """Catat kiriman webhook terakhir, paling sering tiap 5 menit: putaran sinkron menahan transaksi selama panggilan
        HTTP lalu menulis baris koneksi yang sama, dan tulisan webhook yang lebih dulu selesai membuatnya gagal bentrok."""
        now = fields.Datetime.now()
        for connection in self.sudo():
            if not connection.last_webhook_at or now - connection.last_webhook_at >= WEBHOOK_TOUCH_INTERVAL:
                connection.write({"last_webhook_at": now})

    def _refresh_pending(self, client):
        threshold = fields.Datetime.now() - timedelta(minutes=REFRESH_AFTER_MINUTES)
        count = 0
        # e-Faktur berjeda menurut umur (`_refresh_interval`); yang menunggu persetujuan internal PajakMu bisa
        # ditolak/ditarik (kembali draft) atau disetujui tanpa terkirim. Dokumen yang sedang berjalan jumlahnya kecil,
        # jadi disaring di Python lalu dibatasi REFRESH_BATCH. Yang tidak ditemukan di PajakMu (NOT_FOUND) dilewati sampai
        # ditemukan lagi lewat Perbarui status atau tautannya dilepas.
        fakturs = self.env["coretax.faktur"].sudo().search([
            ("company_id", "=", self.company_id.id), ("aksatax_id", "!=", False),
            ("state", "in", list(REFRESH_STATES)), ("error_code", "!=", "NOT_FOUND"),
        ], order="last_sync asc, id asc")
        nudges = 0
        nudge_supported = True
        for faktur in fakturs.filtered(lambda f: f._refresh_due())[:REFRESH_BATCH]:
            try:
                with self.env.cr.savepoint():
                    if nudge_supported and nudges < NUDGE_BATCH and faktur.state in NUDGE_STATES:
                        nudges += 1
                        nudge_supported = faktur._nudge(client)
                    faktur._apply_remote(faktur._remote_get(client))
                count += 1
            except AksaTaxError as exc:
                if exc.code == "RATE_LIMITED":
                    return count  # batas laju: hentikan seluruh putaran, dicoba lagi di putaran berikut
                if exc.code == "NOT_FOUND":
                    faktur._mark_not_found(exc.user_message)
            except Exception as exc:  # noqa: BLE001 - satu dokumen bermasalah tidak menghentikan sinkron
                self._log_refresh_failure(faktur, exc)
        # draft PajakMu ikut dicek (bisa dihapus di sana); bupot NOT_FOUND tidak dicek lagi sampai ditemukan/dilepas
        bupots = self.env["coretax.bupot"].sudo().search([
            ("company_id", "=", self.company_id.id), ("aksatax_id", "!=", False),
            ("state", "in", ["draft", "pending_approval", "validated", "submitted", "processing", "cancel_requested"]),
            ("error_code", "!=", "NOT_FOUND"),
            "|", ("last_sync", "=", False), ("last_sync", "<", threshold),
        ], limit=REFRESH_BATCH, order="last_sync asc")
        for bupot in bupots:
            try:
                with self.env.cr.savepoint():
                    bupot._apply_status(client.document_status("bupot-unifikasi", bupot.aksatax_id))
                count += 1
            except AksaTaxError as exc:
                if exc.code == "RATE_LIMITED":
                    return count  # batas laju: hentikan seluruh putaran
                if exc.code == "NOT_FOUND":
                    bupot._mark_not_found()
                continue
            except Exception as exc:  # noqa: BLE001
                self._log_refresh_failure(bupot, exc)
        returs = self.env["coretax.retur"].sudo().search([
            ("company_id", "=", self.company_id.id), ("aksatax_id", "!=", False),
            ("state", "in", ["draft", "pending_approval", "submitted", "cancel_requested"]),
            "|", ("last_sync", "=", False), ("last_sync", "<", threshold),
        ], limit=REFRESH_BATCH, order="last_sync asc")
        for retur in returs:
            try:
                with self.env.cr.savepoint():
                    retur._apply_remote(client.get_retur(retur.aksatax_id))
                count += 1
            except AksaTaxError as exc:
                if exc.code == "RATE_LIMITED":
                    return count  # batas laju: hentikan seluruh putaran
                if exc.code == "NOT_FOUND":
                    retur._mark_not_found()
                continue
            except Exception as exc:  # noqa: BLE001
                self._log_refresh_failure(retur, exc)
        return count + self._refresh_pending_dokumen_lain(client)

    def _refresh_pending_dokumen_lain(self, client):
        """Dokumen lain yang menunggu DJP: berjeda menurut umur (seperti e-Faktur), disenggol ke DJP paling banyak
        NUDGE_BATCH per putaran (jawabannya sudah dokumen terbaru), selebihnya dibaca biasa. RATE_LIMITED menghentikan
        putaran; dokumen yang tidak ditemukan PajakMu ditandai NOT_FOUND (status tetap) dan tidak dicek lagi di sini."""
        count = 0
        pending = self.env["coretax.dokumen.lain"].sudo().search([
            ("company_id", "=", self.company_id.id), ("aksatax_id", "!=", False),
            ("state", "in", ["submitted", "cancel_requested"]), ("error_code", "!=", "NOT_FOUND"),
        ], order="last_sync asc, id asc")
        nudges = 0
        for doc in pending.filtered(lambda d: d._refresh_due())[:REFRESH_BATCH]:
            try:
                with self.env.cr.savepoint():
                    if nudges < NUDGE_BATCH:
                        nudges += 1
                        data = client.refresh_dokumen_lain(doc.aksatax_id)
                    else:
                        data = doc._remote_get(client)
                    doc._apply_remote(data)
                count += 1
            except AksaTaxError as exc:
                if exc.code == "RATE_LIMITED":
                    break  # batas laju: hentikan putaran, dicoba lagi di putaran berikut
                if exc.code == "NOT_FOUND":
                    doc._mark_not_found()
            except Exception as exc:  # noqa: BLE001 - satu dokumen bermasalah tidak menghentikan sinkron
                self._log_refresh_failure(doc, exc)
        return count

    def _log_refresh_failure(self, record, exc):
        """Dokumen yang gagal diperbarui di pengecekan berkala (savepoint-nya sudah dibatalkan): dicatat, lalu lanjut.
        Waktu cek ulangnya tetap dimajukan, supaya dokumen ini tidak selalu di depan antrean dan dicatat tiap menit."""
        self._log_sync_failure(_("Perbarui status gagal: %s", record.display_name),
                               _("Dokumen ini dilewati dan dicek ulang di putaran sinkron berikutnya."), exc, record)
        try:
            with self.env.cr.savepoint():
                record.write({"last_sync": fields.Datetime.now()})
        except Exception:  # noqa: BLE001
            _logger.exception("Waktu cek ulang %s tidak tersimpan", record.display_name)

    def _process_event(self, event):
        """Satu event PajakMu (dari /public/events atau webhook)."""
        kind = (event.get("type") or "").split(".")[0]
        if event.get("type") in ("faktur_masukan.prepopulated", "spt.reported", "spt.failed"):
            # Isi event ringkas: baca ulang masa itu dari PajakMu. Gagal baca tidak menghentikan sinkron.
            data = event.get("data") or {}
            try:
                if kind == "spt":
                    self.env["coretax.spt"]._sync_period(self, data.get("masa"), data.get("tahun"))
                else:
                    self.env["coretax.faktur.masukan"]._sync_period(self, data.get("masa"), data.get("tahun"))
            except UserError as exc:
                _logger.warning("Sinkron %s gagal: %s", event.get("type"), exc.args[0] if exc.args else exc)
                return False
            return True
        object_id = (event.get("object") or {}).get("id") or (event.get("data") or {}).get("id")
        if not object_id:
            return False
        if kind == "faktur":
            record = self.env["coretax.faktur"].sudo().with_context(active_test=False).search(
                [("aksatax_id", "=", object_id), ("company_id", "=", self.company_id.id)], limit=1)
        elif kind == "bupot":
            record = self.env["coretax.bupot"].sudo().search(
                [("aksatax_id", "=", object_id), ("company_id", "=", self.company_id.id)], limit=1)
        elif kind == "retur":
            record = self.env["coretax.retur"].sudo().search(
                [("aksatax_id", "=", object_id), ("company_id", "=", self.company_id.id)], limit=1)
        elif kind == "dokumen_lain":
            record = self.env["coretax.dokumen.lain"].sudo().search(
                [("aksatax_id", "=", object_id), ("company_id", "=", self.company_id.id)], limit=1)
        else:
            return False
        if not record:
            # dokumen dibuat langsung di PajakMu, bukan dari Odoo - abaikan
            return False
        sequence = _event_sequence(event)
        if sequence and record.last_event_seq >= sequence:
            # sudah diterapkan (webhook dan polling membawa event yang sama) atau lebih lama dari event yang sudah
            # diterapkan: diabaikan, dianggap selesai
            return True
        record._apply_event(event, self)
        if sequence:
            record.write({"last_event_seq": sequence})
        return True
