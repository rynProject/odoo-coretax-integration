from odoo import SUPERUSER_ID, api

CRONS = ("coretax_integration.ir_cron_coretax_sync", "coretax_integration.ir_cron_coretax_pdf")


def migrate(cr, version):
    """Odoo 16 dan 17: cron tanpa `numbercall` hanya berjalan sekali lalu menonaktifkan diri. Data cron bertanda noupdate,
    jadi pasang instalasi lama diperbaiki di sini; cron yang sudah -1 (diatur sendiri) dibiarkan."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    for xmlid in CRONS:
        cron = env.ref(xmlid, raise_if_not_found=False)
        if cron and cron.numbercall != -1:
            cron.write({"numbercall": -1, "active": True})
