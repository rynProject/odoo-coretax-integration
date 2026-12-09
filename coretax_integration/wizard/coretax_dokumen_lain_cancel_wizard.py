import hashlib

from odoo import _, fields, models
from odoo.exceptions import UserError

from ..models.coretax_dokumen_lain import DL_STATES
from ..tools.client import AksaTaxError

MIN_ALASAN = 5


class CoretaxDokumenLainCancelWizard(models.TransientModel):
    """Minta pembatalan dokumen lain yang sudah disetujui DJP, lengkap dengan alasan."""

    _name = "coretax.dokumen.lain.cancel.wizard"
    _description = "Batalkan dokumen lain"

    dokumen_id = fields.Many2one("coretax.dokumen.lain", string="Dokumen lain", required=True, ondelete="cascade")
    alasan = fields.Char(string="Alasan pembatalan", required=True)

    def action_confirm(self):
        self.ensure_one()
        doc = self.dokumen_id
        alasan = (self.alasan or "").strip()
        if len(alasan) < MIN_ALASAN:
            raise UserError(_("Alasan pembatalan minimal %s karakter. Jelaskan singkat kenapa dokumen lain dibatalkan.",
                              MIN_ALASAN))
        if doc.state != "approved" or not doc.aksatax_id:
            raise UserError(_("Hanya dokumen lain yang sudah disetujui DJP yang bisa dibatalkan."))
        connection = self.env["coretax.connection"]._for_company(doc.company_id)
        digest = hashlib.sha1(alasan.encode()).hexdigest()[:10]
        key = f"{doc._idempotency_base()}-batal-{doc.cancel_attempt + 1}-{digest}"
        try:
            result = connection._client(doc).cancel_dokumen_lain(doc.aksatax_id, alasan, key)
        except AksaTaxError as exc:
            raise UserError(exc.full_message()) from exc
        doc.write({
            "state": DL_STATES.get((result.get("status") or "").upper(), "cancel_requested"),
            "last_error": False, "alasan_batal": alasan, "cancel_attempt": doc.cancel_attempt + 1,
        })
        doc.message_post(body=_("Pembatalan dokumen lain diajukan ke DJP. Alasan: %s", alasan))
        return {"type": "ir.actions.act_window_close"}
