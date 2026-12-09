from odoo import api, fields, models
from odoo.tools.sql import column_exists, create_column


class EfakturProductCode(models.Model):
    _inherit = "l10n_id_efaktur_coretax.product.code"

    coretax_kind = fields.Selection(
        [("goods", "Barang"), ("service", "Jasa")], string="Jenis", index=True, readonly=True,
        help="Jenis kode menurut akhiran id datanya (_goods / _service). Dipakai untuk menyaring pilihan kode pada baris faktur.")

    def _auto_init(self):
        # kolom dibuat langsung agar tidak ada recompute; isinya diisi `_coretax_fill_kind`
        if not column_exists(self.env.cr, "l10n_id_efaktur_coretax_product_code", "coretax_kind"):
            create_column(self.env.cr, "l10n_id_efaktur_coretax_product_code", "coretax_kind", "varchar")
        return super()._auto_init()

    def init(self):
        super().init()
        self._coretax_fill_kind()

    @api.model
    def _coretax_fill_kind(self):
        """Isi `coretax_kind` dari akhiran xml id (`_goods` / `_service`) data modul l10n_id_efaktur_coretax.
        Satu UPDATE, aman dijalankan berulang (hanya mengisi yang masih kosong)."""
        self.env.cr.execute("""
            UPDATE l10n_id_efaktur_coretax_product_code code
               SET coretax_kind = CASE WHEN data.name LIKE '%%\\_goods' THEN 'goods' ELSE 'service' END
              FROM ir_model_data data
             WHERE data.model = 'l10n_id_efaktur_coretax.product.code'
               AND data.module = 'l10n_id_efaktur_coretax'
               AND data.res_id = code.id
               AND (data.name LIKE '%%\\_goods' OR data.name LIKE '%%\\_service')
               AND code.coretax_kind IS NULL
        """)
        self.invalidate_model(["coretax_kind"])
        return True
