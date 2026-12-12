import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.account_move import DB_CONCURRENCY_ERRORS
from ..models.coretax_faktur import STATES

_logger = logging.getLogger(__name__)


class CoretaxSendWizard(models.TransientModel):
    """Dua langkah: (1) periksa setiap faktur - siap / ada catatan / belum
    bisa dikirim; (2) kirim yang siap dan tampilkan hasilnya."""

    _name = "coretax.send.wizard"
    _description = "Kirim e-Faktur ke Coretax"

    move_ids = fields.Many2many("account.move", string="Faktur dipilih")
    step = fields.Selection([("check", "Periksa"), ("done", "Selesai")], default="check")
    mode = fields.Selection([
        ("send", "Langsung kirim ke DJP"),
        ("draft", "Simpan sebagai draft di PajakMu (disetujui/dikirim dari PajakMu)"),
    ], string="Cara kirim", required=True, default="send")
    line_ids = fields.One2many("coretax.send.wizard.line", "wizard_id", string="Faktur")
    connection_ready = fields.Boolean(compute="_compute_summary")
    connection_message = fields.Char(compute="_compute_summary")
    ready_count = fields.Integer(compute="_compute_summary")
    warning_count = fields.Integer(compute="_compute_summary")
    blocked_count = fields.Integer(compute="_compute_summary")
    sent_count = fields.Integer(compute="_compute_summary")
    pending_count = fields.Integer(compute="_compute_summary")
    failed_count = fields.Integer(compute="_compute_summary")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        move_ids = []
        for command in res.get("move_ids") or self.env.context.get("default_move_ids") or []:
            if isinstance(command, (list, tuple)) and command and command[0] == 6:
                move_ids = command[2]
            elif isinstance(command, int):
                move_ids.append(command)
        moves = self.env["account.move"].browse(move_ids)
        # setiap faktur diperiksa dan dikirim dengan koneksi PajakMu perusahaannya sendiri
        connections = {company: self._connection_for(company) for company in moves.company_id}
        default = self._connection_for(self.env.company) or next((c for c in connections.values() if c), None)
        if default:
            res["mode"] = default.default_send_mode
        lines = []
        for move in moves:
            issues = move._coretax_check(connections[move.company_id])
            level = "error" if any(l == "error" for l, _m in issues) else "warning" if issues else "ok"
            lines.append((0, 0, {
                "move_id": move.id, "level": level,
                "messages": "\n".join(f"• {m}" for _l, m in issues) or _("Siap dikirim."),
            }))
        res["line_ids"] = lines
        return res

    @api.model
    def _connection_for(self, company):
        return self.env["coretax.connection"]._for_company(company, raise_if_missing=False)

    @api.depends("line_ids.level", "line_ids.result", "line_ids.move_id")
    def _compute_summary(self):
        for wiz in self:
            # siap bila minimal satu perusahaan faktur punya koneksi ber-API key; masalah koneksi disebut per perusahaan
            companies = wiz.line_ids.move_id.company_id or self.env.company
            ready, messages = False, []
            for company in companies:
                connection = self._connection_for(company)
                if not connection:
                    messages.append(_("Koneksi PajakMu untuk %s belum diatur.", company.name))
                elif not connection.has_api_key:
                    messages.append(_("API key PajakMu untuk %s belum diisi.", company.name))
                else:
                    ready = True
                    if connection.state == "error":
                        messages.append(_("Uji koneksi terakhir untuk %s gagal - periksa Pengaturan › Koneksi "
                                          "PajakMu.", company.name))
            wiz.connection_ready = ready
            wiz.connection_message = " ".join(messages) or False
            wiz.ready_count = len(wiz.line_ids.filtered(lambda l: l.level == "ok"))
            wiz.warning_count = len(wiz.line_ids.filtered(lambda l: l.level == "warning"))
            wiz.blocked_count = len(wiz.line_ids.filtered(lambda l: l.level == "error"))
            wiz.sent_count = len(wiz.line_ids.filtered(lambda l: l.result in ("sent", "draft")))
            wiz.pending_count = len(wiz.line_ids.filtered(lambda l: l.result == "pending"))
            wiz.failed_count = len(wiz.line_ids.filtered(lambda l: l.result == "failed"))

    def _reopen(self):
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id, "view_mode": "form",
                "target": "new", "name": _("Kirim e-Faktur ke Coretax")}

    def action_send(self):
        self.ensure_one()
        sendable = self.line_ids.filtered(lambda l: l.level != "error")
        if not sendable:
            raise UserError(_("Tidak ada faktur yang siap dikirim. Perbaiki dulu catatan pada setiap faktur."))
        labels = dict(STATES)
        connections = {company: self._connection_for(company) for company in sendable.move_id.company_id}
        for line in sendable:
            company = line.move_id.company_id
            connection = connections[company]
            if not connection or not connection.has_api_key:
                line.write({"result": "failed", "result_message": _(
                    "Koneksi PajakMu untuk %s belum diatur atau API key-nya belum diisi. Buka Coretax › Pengaturan "
                    "› Koneksi PajakMu di perusahaan itu.", company.name)})
                continue
            try:
                with self.env.cr.savepoint():
                    faktur = line.move_id._coretax_create_faktur(mode=self.mode, connection=connection)
            except UserError as exc:
                line.write({"result": "failed", "result_message": str(exc.args[0] if exc.args else exc)})
                continue
            except DB_CONCURRENCY_ERRORS:
                # bentrok tulis dengan transaksi lain: Odoo mengulang seluruh permintaan dengan kunci idempotensi yang
                # sama (PajakMu memutar ulang jawabannya), jadi e-Faktur yang sudah di DJP tetap tertaut
                raise
            except Exception as exc:  # noqa: BLE001 - satu faktur gagal tidak menghentikan yang lain
                _logger.exception("Kirim e-Faktur gagal untuk %s", line.move_id.name)
                line.write({"result": "failed", "result_message": _("Kesalahan tak terduga: %s", exc)})
                continue
            # draft PajakMu dengan keterangan galat: kirim ke DJP gagal, atau totalnya berbeda dengan Odoo
            failed = faktur.state == "error" or (faktur.last_error and faktur.state in ("draft", "validated"))
            if failed:
                result, message = "failed", faktur.last_error
            elif faktur.state == "pending_approval":
                # belum terkirim ke DJP: PajakMu mengirimnya setelah disetujui penyetuju internal
                result = "pending"
                message = _("PajakMu mengirimnya ke DJP otomatis setelah disetujui.")
                if faktur.approval_step:
                    message = f"{faktur.approval_step}. {message}"
            else:
                result = "sent" if self.mode == "send" else "draft"
                message = labels.get(faktur.state)
            line.write({
                "faktur_id": faktur.id, "result": result, "result_message": message,
                "needs_match": failed and faktur.error_code == "COUNTERPARTY_MISSING",
            })
        self.line_ids.filtered(lambda l: l.level == "error").write({"result": "skipped",
                                                                     "result_message": _("Dilewati - belum lengkap.")})
        self.step = "done"
        return self._reopen()

    def action_open_connection(self):
        return self.env["coretax.connection"].action_open_for_company()

    def action_view_results(self):
        fakturs = self.line_ids.faktur_id
        action = self.env["ir.actions.act_window"]._for_xml_id("coretax_integration.action_coretax_faktur")
        action["domain"] = [("id", "in", fakturs.ids)]
        return action


class CoretaxSendWizardLine(models.TransientModel):
    _name = "coretax.send.wizard.line"
    _description = "Baris pemeriksaan e-Faktur"

    wizard_id = fields.Many2one("coretax.send.wizard", required=True, ondelete="cascade")
    move_id = fields.Many2one("account.move", string="Faktur", required=True)
    partner_id = fields.Many2one(related="move_id.commercial_partner_id", string="Pelanggan")
    invoice_date = fields.Date(related="move_id.invoice_date", string="Tanggal")
    amount_total = fields.Monetary(related="move_id.amount_total", string="Total")
    currency_id = fields.Many2one(related="move_id.currency_id")
    level = fields.Selection([("ok", "Siap"), ("warning", "Siap, ada catatan"), ("error", "Belum bisa dikirim")],
                             string="Pemeriksaan", required=True, default="ok")
    messages = fields.Text(string="Catatan")
    result = fields.Selection([("sent", "Terkirim ke DJP"), ("pending", "Menunggu persetujuan di PajakMu"),
                               ("draft", "Tersimpan di PajakMu"), ("failed", "Gagal"), ("skipped", "Dilewati")],
                              string="Hasil")
    result_message = fields.Text(string="Keterangan hasil")
    faktur_id = fields.Many2one("coretax.faktur", string="e-Faktur")
    needs_match = fields.Boolean(string="Pelanggan perlu dicocokkan")

    def action_match_partner(self):
        self.ensure_one()
        return self.move_id.commercial_partner_id.action_coretax_match()

    def action_open_items(self):
        """Atur jenis dan kode barang/jasa faktur ini; setelah disimpan kembali ke pemeriksaan kirim."""
        self.ensure_one()
        return self.move_id.with_context(coretax_from_send=True).action_coretax_open_item_wizard()

    def action_open_move(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "account.move", "res_id": self.move_id.id,
                "views": [[False, "form"]], "target": "current"}
