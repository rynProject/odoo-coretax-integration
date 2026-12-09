from odoo import models


class IrCron(models.Model):
    _inherit = "ir.cron"

    def _commit_progress(self, processed=0, *, remaining=None, deactivate=False):
        """Odoo 19 menyediakan ir.cron._commit_progress (simpan kemajuan, lalu kembalikan sisa waktu cron); Odoo 18 dan
        di bawahnya tidak. Versi ini hanya menyimpan: kerja yang sudah selesai tidak ikut digulung bila cron dihentikan
        karena waktu habis. Sisa waktu tidak diketahui, jadi dikembalikan tak terhingga."""
        self.env.cr.commit()
        return float("inf")
