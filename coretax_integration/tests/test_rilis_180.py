from odoo.tests import tagged

from .common import FAKTUR_ID, CoretaxTestCommon


@tagged("post_install", "-at_install", "post_install_l10n")
class TestRilis180(CoretaxTestCommon):
    """Migrasi 17.0.1.8.0: interval sinkron 1 menit, PDF otomatis aktif, lampiran PDF lama ditandai siap."""

    def _legacy_faktur(self, nomor, aksatax_id=FAKTUR_ID):
        move = self._invoice()
        faktur = self.env["coretax.faktur"].create({
            "move_id": move.id, "version": 1, "state": "approved", "aksatax_id": aksatax_id, "nomor_faktur": nomor})
        # keadaan sebelum 17.0.1.8.0: belum ada tanda PDF
        faktur.write({"pdf_state": False, "pdf_attachment_id": False, "pdf_next_try": False, "pdf_ready_at": False})
        return move, faktur

    def test_defaults_set_cron_interval_and_auto_pdf(self):
        cron = self.env.ref("coretax_integration.ir_cron_coretax_sync")
        cron.write({"interval_number": 5, "interval_type": "minutes"})
        self.connection.auto_pdf = False
        self.connection._apply_180_defaults()
        self.assertEqual((cron.interval_number, cron.interval_type), (1, "minutes"))
        self.assertTrue(self.connection.auto_pdf)

    def test_existing_attachment_marked_ready(self):
        move, faktur = self._legacy_faktur("0400260000000001")
        attachment = self.env["ir.attachment"].create({
            "name": "Faktur Pajak 0400260000000001.pdf", "raw": b"%PDF-1.7 lama", "mimetype": "application/pdf",
            "res_model": "account.move", "res_id": move.id})
        _other_move, other = self._legacy_faktur("0400260000000002", aksatax_id="33333333-3333-4333-8333-333333333333")
        self.env["coretax.faktur"]._mark_existing_pdf_ready()
        self.assertEqual(faktur.pdf_state, "ready")
        self.assertEqual(faktur.pdf_attachment_id, attachment)
        self.assertEqual(faktur.pdf_ready_at, attachment.create_date)
        self.assertFalse(other.pdf_state)
