from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    # Satuan (Coretax) baris lama tampil di daftar baris faktur (sebelumnya kosong, dikirim memakai satuan bawaan)
    env["account.move.line"]._coretax_fill_missing_uom_codes()
    # e-Faktur gagal tanpa ID PajakMu dari faktur yang dibatalkan sebelum versi ini tidak lagi Perlu tindakan
    env["coretax.faktur"]._archive_orphans_of_cancelled_moves()
