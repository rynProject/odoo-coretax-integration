import threading
import time

from odoo import models
from odoo.tools import config


class IrCron(models.Model):
    _inherit = "ir.cron"

    def _callback(self, *args, **kwargs):
        """Catat awal job di konteks supaya _commit_progress bisa menghitung sisa waktu cron (Odoo 19 memberi
        cron_end_time sendiri, Odoo 18 dan di bawahnya tidak)."""
        return super(IrCron, self.with_context(coretax_cron_start=time.time()))._callback(*args, **kwargs)

    def _commit_progress(self, processed=0, *, remaining=None, deactivate=False):
        """Odoo 19 menyediakan ir.cron._commit_progress (simpan kemajuan, lalu kembalikan sisa waktu cron); Odoo 18 dan
        di bawahnya tidak. Versi ini menyimpan kerja yang sudah selesai, lalu mengembalikan sisa detik sebelum Odoo
        menghentikan cron: `limit_time_real_cron` (atau `limit_time_real` bila -1/0) dihitung dari awal job, atau dari
        awal putaran thread cron bila lebih dulu (mode threaded). Pemanggil berhenti saat sisa waktunya kurang dari
        batasnya; sisa antrean dikerjakan putaran cron berikutnya. Di luar cron, atau tanpa batas waktu, sisa waktunya
        tak terhingga seperti Odoo 19."""
        self.env.cr.commit()
        start = self.env.context.get("coretax_cron_start")
        limit = config["limit_time_real_cron"]
        if not limit or limit < 0:
            limit = config["limit_time_real"]
        if not start or not limit or limit <= 0:
            return float("inf")
        thread_start = getattr(threading.current_thread(), "start_time", None)
        if thread_start:
            start = min(start, thread_start)
        return max(start + limit - time.time(), 0)
