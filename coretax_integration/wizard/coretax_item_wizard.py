from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.account_move_line import UNIT_FOR_BOTH_XMLID, _unit_fits


class CoretaxItemWizard(models.TransientModel):
    """Atur jenis (Barang/Jasa), kode barang/jasa, dan satuan e-Faktur pada faktur yang sudah diposting."""

    _name = "coretax.item.wizard"
    _description = "Atur barang/jasa e-Faktur"

    move_id = fields.Many2one("account.move", string="Faktur", required=True, ondelete="cascade")
    line_ids = fields.One2many("coretax.item.wizard.line", "wizard_id", string="Baris faktur")
    from_send = fields.Boolean(default=lambda self: bool(self.env.context.get("coretax_from_send")))

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        move = self.env["account.move"].browse(res.get("move_id") or self.env.context.get("default_move_id"))
        if move:
            res["line_ids"] = [(0, 0, {
                "move_line_id": line.id, "item_type": line.coretax_item_type,
                "product_code_id": line.coretax_product_code_id.id, "uom_code_id": line._coretax_uom_code().id,
            }) for line in move._coretax_ppn_lines()]
        return res

    def action_save(self):
        self.ensure_one()
        move = self.move_id
        if move.move_type != "out_invoice":
            raise UserError(_("Hanya faktur pelanggan yang punya e-Faktur."))
        for wiz_line in self.line_ids:
            line = wiz_line.move_line_id
            # baris datang dari klien: harus baris produk faktur ini, kalau tidak penjaga e-Faktur di bawah terlewati
            if line.move_id != move or line.display_type != "product":
                raise UserError(_("Baris '%(baris)s' bukan baris faktur %(faktur)s.",
                                  baris=line.name or line.display_name, faktur=move.name))
        # e-Faktur yang masih berlaku di DJP mengunci isinya; perubahan lewat Ganti e-Faktur (penggantian terbuka lolos)
        move._coretax_guard(_("diubah barang/jasanya"), allow_replacing=True)
        # satuan dibandingkan dengan yang akan dikirim: baris lama yang Satuan (Coretax)-nya kosong tidak dianggap berubah
        changed = self.line_ids.filtered(
            lambda l: (l.item_type, l.product_code_id, l.uom_code_id) != (
                l.move_line_id.coretax_item_type, l.move_line_id.coretax_product_code_id, l.move_line_id._coretax_uom_code()))
        # hanya tiga field ini yang ditulis (sudo), sekaligus supaya satuan pilihan tidak dihitung ulang dari jenis;
        # ketiganya di luar hash integritas jurnal. Galat membatalkan transaksi.
        for wiz_line in changed:
            line = wiz_line.move_line_id.sudo()
            line.write({"coretax_item_type": wiz_line.item_type, "coretax_product_code_id": wiz_line.product_code_id.id,
                        "coretax_uom_code_id": wiz_line.uom_code_id.id})
            mismatch = line._coretax_item_mismatch() or line._coretax_unit_mismatch()
            if mismatch:
                raise UserError(mismatch)
        if changed:
            move.message_post(body=_("Jenis, kode barang/jasa, dan satuan e-Faktur diubah pada %s baris.", len(changed)))
        if self.from_send:
            return {"type": "ir.actions.act_window", "res_model": "coretax.send.wizard", "view_mode": "form",
                    "target": "new", "name": _("Kirim e-Faktur ke Coretax"),
                    "context": {"default_move_ids": [(6, 0, move.ids)]}}
        return {"type": "ir.actions.act_window_close"}


class CoretaxItemWizardLine(models.TransientModel):
    _name = "coretax.item.wizard.line"
    _description = "Baris atur barang/jasa e-Faktur"

    wizard_id = fields.Many2one("coretax.item.wizard", required=True, ondelete="cascade")
    move_line_id = fields.Many2one("account.move.line", string="Baris", required=True, ondelete="cascade")
    name = fields.Text(related="move_line_id.name", string="Uraian")
    product_id = fields.Many2one(related="move_line_id.product_id", string="Produk")
    item_type = fields.Selection([("goods", "Barang"), ("service", "Jasa")], string="Jenis")
    product_code_id = fields.Many2one("l10n_id_efaktur_coretax.product.code", string="Kode barang/jasa")
    uom_code_id = fields.Many2one("l10n_id_efaktur_coretax.uom.code", string="Satuan (Coretax)")
    unit_kind = fields.Selection([("goods", "Barang"), ("service", "Jasa")], compute="_compute_unit_kind",
                                 help="Jenis yang dikirim (pilihan baris, atau jenis produk bila kosong): menyaring satuan.")

    @api.depends("item_type", "product_id")
    def _compute_unit_kind(self):
        for wiz_line in self:
            wiz_line.unit_kind = wiz_line.item_type or ("service" if wiz_line.product_id.type == "service" else "goods")

    @api.onchange("item_type")
    def _onchange_item_type(self):
        """Satuan yang tidak cocok dengan jenis baru diganti Lainnya (UM.0033), yang sah untuk barang dan jasa."""
        for wiz_line in self:
            service = wiz_line.unit_kind == "service"
            if wiz_line.uom_code_id and not _unit_fits(wiz_line.uom_code_id.code, service):
                wiz_line.uom_code_id = self.env.ref(UNIT_FOR_BOTH_XMLID, raise_if_not_found=False) or wiz_line.uom_code_id
