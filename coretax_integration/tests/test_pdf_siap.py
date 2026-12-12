from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from .common import CP_ID, FAKTUR_ID, CoretaxTestCommon, FakeResponse, faktur_body

NOMOR = "04002600000000001"
OTHER_ID = "44444444-4444-4444-8444-444444444444"
PDF_PATH = f"/faktur/{FAKTUR_ID}/pdf"
OTHER_PDF_PATH = f"/faktur/{OTHER_ID}/pdf"
NOT_AVAILABLE = (409, {"error": {"code": "PDF_NOT_AVAILABLE", "message": "PDF faktur dari Coretax belum tersedia"}})


def _pdf_ok(content=b"%PDF-1.7 x"):
    return {("GET", PDF_PATH): FakeResponse(200, raw=content, headers={"Content-Type": "application/pdf"})}


@tagged("post_install", "-at_install", "post_install_l10n")
class TestPdfSiap(CoretaxTestCommon):
    """PDF Faktur Pajak disiapkan otomatis setelah e-Faktur disetujui, dengan tanda `pdf_state`."""

    def setUp(self):
        super().setUp()
        # cron PDF menyimpan per dokumen lewat ir.cron._commit_progress; commit dilarang di dalam uji
        patcher = patch.object(type(self.env["ir.cron"]), "_commit_progress", return_value=float("inf"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _submitted(self):
        move = self._invoice()
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        _fake, patcher = self._patch({
            ("POST", "/faktur"): (201, faktur_body()),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
        faktur.write({"nomor_faktur": NOMOR})
        return move, faktur

    def _pending(self, attempts=0):
        """e-Faktur disetujui dengan PDF yang menunggu disiapkan (percobaan sekarang)."""
        move, faktur = self._submitted()
        faktur.write({"state": "approved"})
        faktur.write({"pdf_state": "pending", "pdf_attempts": attempts, "pdf_next_try": fields.Datetime.now()})
        return move, faktur

    @staticmethod
    def _seconds_from_now(value):
        return (value - fields.Datetime.now()).total_seconds()

    def _attachments(self, move):
        return self.env["ir.attachment"].search([("res_model", "=", "account.move"), ("res_id", "=", move.id)])

    def test_entering_approved_schedules_pdf(self):
        _move, faktur = self._submitted()
        fake, patcher = self._patch({})
        with patcher:
            faktur._apply_remote(faktur_body("APPROVED", nomorFaktur=NOMOR))
        self.assertEqual(faktur.state, "approved")
        self.assertEqual(faktur.pdf_state, "pending")
        self.assertEqual(faktur.pdf_attempts, 0)
        self.assertTrue(faktur.pdf_next_try)
        self.assertFalse([c for c in fake.calls if c["path"].endswith("/pdf")])

    def test_auto_pdf_off_does_not_schedule(self):
        self.connection.auto_pdf = False
        _move, faktur = self._submitted()
        faktur.write({"state": "approved"})
        self.assertFalse(faktur.pdf_state)

    def test_cron_stores_pdf_and_marks_ready(self):
        move, faktur = self._pending()
        _fake, patcher = self._patch(_pdf_ok())
        with patcher:
            self.env["coretax.faktur"]._cron_prepare_pdf()
        self.assertEqual(faktur.pdf_state, "ready")
        self.assertEqual(faktur.pdf_attachment_id.name, f"Faktur Pajak {NOMOR}.pdf")
        self.assertEqual(bytes(faktur.pdf_attachment_id.raw), b"%PDF-1.7 x")
        self.assertTrue(faktur.pdf_ready_at)
        self.assertIn("siap diunduh", " ".join(move.message_ids.mapped("body")))

    def _second_pending(self):
        move, faktur = self._pending()
        faktur.write({"aksatax_id": OTHER_ID, "nomor_faktur": "0400260000000002"})
        return move, faktur

    def test_cron_commits_per_record_and_stops_when_time_runs_out(self):
        _m1, first = self._pending()
        _m2, second = self._second_pending()
        routes = {**_pdf_ok(), ("GET", OTHER_PDF_PATH): FakeResponse(200, raw=b"%PDF-1.7 y")}
        cron = type(self.env["ir.cron"])
        _fake, patcher = self._patch(routes)
        with patcher, patch.object(cron, "_commit_progress", return_value=0.0) as commit:
            self.env["coretax.faktur"]._cron_prepare_pdf()
        self.assertEqual(commit.call_count, 1)
        self.assertEqual((first.pdf_state, second.pdf_state, second.pdf_attempts), ("ready", "pending", 0))
        _fake, patcher = self._patch(routes)
        with patcher, patch.object(cron, "_commit_progress", return_value=1000.0) as commit:
            self.env["coretax.faktur"]._cron_prepare_pdf()
        self.assertEqual(commit.call_count, 1)
        self.assertEqual(second.pdf_state, "ready")

    def test_rate_limited_stops_round_without_burning_attempts(self):
        _m1, first = self._pending()
        _m2, second = self._second_pending()
        limited = FakeResponse(429, {"error": {"code": "RATE_LIMITED", "message": "x"}}, headers={"Retry-After": "0"})
        fake, patcher = self._patch({("GET", PDF_PATH): limited, ("GET", OTHER_PDF_PATH): FakeResponse(200, raw=b"%PDF-1.7 y")})
        with patcher:
            self.env["coretax.faktur"]._cron_prepare_pdf()
        self.assertEqual((first.pdf_state, first.pdf_attempts), ("pending", 0))
        self.assertEqual((second.pdf_state, second.pdf_attempts), ("pending", 0))
        self.assertNotIn(OTHER_PDF_PATH, [c["path"] for c in fake.calls])

    def test_not_available_retries_with_backoff(self):
        _move, faktur = self._pending()
        _fake, patcher = self._patch({("GET", PDF_PATH): NOT_AVAILABLE})
        with patcher:
            faktur._prepare_pdf()
        self.assertEqual(faktur.pdf_state, "pending")
        self.assertEqual(faktur.pdf_attempts, 1)
        self.assertTrue(25 <= self._seconds_from_now(faktur.pdf_next_try) <= 35)
        self.assertIn("belum tersedia", faktur.pdf_error)
        with patcher:
            faktur._prepare_pdf()
        self.assertEqual(faktur.pdf_attempts, 2)
        self.assertTrue(55 <= self._seconds_from_now(faktur.pdf_next_try) <= 65)
        faktur.pdf_attempts = 5
        with patcher:
            faktur._prepare_pdf()
        self.assertEqual(faktur.pdf_attempts, 6)
        self.assertTrue(1750 <= self._seconds_from_now(faktur.pdf_next_try) <= 1850)

    def test_gives_up_after_max_attempts(self):
        move, faktur = self._pending(attempts=11)
        _fake, patcher = self._patch({("GET", PDF_PATH): NOT_AVAILABLE})
        with patcher:
            faktur._prepare_pdf()
        self.assertEqual(faktur.pdf_state, "failed")
        self.assertEqual(faktur.pdf_attempts, 12)
        # percobaan habis: pengguna diberi tahu di faktur (catatan + aktivitas), bukan diam-diam Gagal
        self.assertIn("belum bisa disiapkan", " ".join(move.message_ids.mapped("body")))
        self.assertEqual(len(move.activity_ids), 1)

    def test_temporary_pajakmu_errors_are_retried(self):
        """Galat sementara dari PajakMu/DJP (mis. 422 PJAP_VALIDATION "error sending request for url (coretaxdjp…)"
        sebelas detik setelah disetujui) dicoba lagi, bukan langsung Gagal."""
        pjap = (422, {"error": {"code": "PJAP_VALIDATION",
                                "message": "error sending request for url (coretaxdjp/DocumentExternalLink)"}})
        for answer in (pjap, FakeResponse(200, raw=b"<html>proxy</html>", headers={"Content-Type": "text/html"})):
            with self.subTest(answer=str(answer)[:40]):
                move, faktur = self._pending()
                _fake, patcher = self._patch({("GET", PDF_PATH): answer})
                with patcher:
                    faktur._prepare_pdf()
                self.assertEqual((faktur.pdf_state, faktur.pdf_attempts), ("pending", 1))
                self.assertFalse(move.activity_ids)

    def test_cron_skips_not_yet_due_and_does_not_retry_failed(self):
        _move, faktur = self._pending()
        faktur.pdf_next_try = fields.Datetime.add(fields.Datetime.now(), minutes=5)
        other_move, other = self._submitted()
        other.write({"aksatax_id": "44444444-4444-4444-8444-444444444444", "state": "approved"})
        other.write({"pdf_state": "failed"})
        fake, patcher = self._patch(_pdf_ok())
        with patcher:
            self.env["coretax.faktur"]._cron_prepare_pdf()
        self.assertEqual(fake.calls, [])
        self.assertEqual(faktur.pdf_state, "pending")
        self.assertEqual(other.pdf_state, "failed")

    def test_permanent_error_fails_immediately(self):
        _move2, faktur2 = self._pending()
        faktur2.write({"nomor_faktur": False})
        _fake, patcher = self._patch({("GET", f"/faktur/{faktur2.aksatax_id}/pdf"): (
            404, {"error": {"code": "NOT_FOUND", "message": "Faktur tidak ditemukan"}})})
        with patcher:
            faktur2._prepare_pdf()
        self.assertEqual(faktur2.pdf_state, "failed")
        self.assertEqual(len(_move2.activity_ids), 1, "galat permanen juga diberitahukan")

    def test_download_uses_stored_attachment(self):
        _move, faktur = self._pending()
        _fake, patcher = self._patch(_pdf_ok())
        with patcher:
            faktur._prepare_pdf()
        fake, patcher = self._patch({})
        with patcher:
            action = faktur.action_download_pdf()
        self.assertEqual(fake.calls, [])
        self.assertEqual(action["url"], f"/web/content/{faktur.pdf_attachment_id.id}?download=true")

    def test_retry_and_refresh_actions(self):
        move, faktur = self._pending()
        faktur.write({"pdf_state": "failed", "pdf_attempts": 12})
        faktur.action_retry_pdf()
        self.assertEqual(faktur.pdf_state, "pending")
        self.assertEqual(faktur.pdf_attempts, 0)
        _fake, patcher = self._patch(_pdf_ok())
        with patcher:
            faktur._prepare_pdf()
        self.assertEqual(faktur.pdf_state, "ready")
        fake, patcher = self._patch(_pdf_ok(b"%PDF-1.7 baru"))
        with patcher:
            faktur.action_refresh_pdf()
        self.assertEqual(len([c for c in fake.calls if c["path"] == PDF_PATH]), 1)
        self.assertEqual(len(self._attachments(move)), 1)
        self.assertEqual(bytes(faktur.pdf_attachment_id.raw), b"%PDF-1.7 baru")

    def test_deleted_attachment_returns_to_pending_and_is_stored_again(self):
        move, faktur = self._pending()
        _fake, patcher = self._patch(_pdf_ok())
        with patcher:
            faktur._prepare_pdf()
        self._attachments(move).unlink()
        self.assertFalse(faktur.pdf_attachment_id)
        faktur._requeue_orphan_pdfs()
        self.assertEqual(faktur.pdf_state, "pending")
        with patcher:
            self.env["coretax.faktur"]._cron_prepare_pdf()
        self.assertEqual(faktur.pdf_state, "ready")
        self.assertEqual(len(self._attachments(move)), 1)

    def test_notify_uses_invoice_user_and_never_raises(self):
        move, faktur = self._pending()
        user = self.env.ref("base.user_admin")
        move.invoice_user_id = user
        bus_cls = type(self.env["bus.bus"])
        with patch.object(bus_cls, "_sendone") as sendone:
            faktur._notify_responsible("PDF siap")
        sendone.assert_called_once()
        self.assertEqual(sendone.call_args.args[0], user.partner_id)
        move.invoice_user_id = False
        with patch.object(bus_cls, "_sendone", side_effect=RuntimeError("bus mati")):
            faktur._notify_responsible("PDF siap")

    # --- event faktur.pdf_ready (modul 1.15.0): PDF Coretax bisa terbit beberapa jam sesudah disetujui ---

    def _pdf_ready_event(self, seq=9):
        return {"id": f"evt_{seq}", "type": "faktur.pdf_ready", "object": {"type": "faktur_keluaran", "id": FAKTUR_ID},
                "data": {"id": FAKTUR_ID, "nomor": NOMOR, "referensi": None, "status": "APPROVED", "masa": 12,
                         "tahun": 2026}}

    def test_pdf_ready_event_is_followed(self):
        from ..models.coretax_connection import EVENT_TYPES
        self.assertIn("faktur.pdf_ready", EVENT_TYPES)

    def test_pdf_ready_event_retries_failed_or_waiting_pdf_now(self):
        move, faktur = self._pending(attempts=7)
        faktur._pdf_fail("PDF faktur dari Coretax belum tersedia", attempts=8)
        later = fields.Datetime.add(fields.Datetime.now(), hours=3)
        for seq, before in enumerate(({"pdf_state": "failed", "pdf_next_try": False},
                                      {"pdf_state": "pending", "pdf_attempts": 5, "pdf_next_try": later}), 9):
            faktur.write(before)
            messages = len(move.message_ids)
            fake, patcher = self._patch({})
            with patcher:
                handled = self.connection._process_event(self._pdf_ready_event(seq))
            self.assertTrue(handled)
            self.assertEqual((faktur.state, faktur.pdf_state, faktur.pdf_attempts), ("approved", "pending", 0))
            self.assertLessEqual(self._seconds_from_now(faktur.pdf_next_try), 1)
            self.assertFalse(faktur.pdf_error)
            # bukan persetujuan baru: tanpa catatan "disetujui DJP" dan tanpa membaca ulang dokumen
            self.assertEqual(len(move.message_ids), messages)
            self.assertFalse(fake.calls)

    def test_pdf_ready_event_leaves_stored_pdf_alone(self):
        move, faktur = self._pending()
        _fake, patcher = self._patch(_pdf_ok())
        with patcher:
            self.env["coretax.faktur"]._cron_prepare_pdf()
        self.assertEqual(faktur.pdf_state, "ready")
        attachment, messages = faktur.pdf_attachment_id, len(move.message_ids)
        fake, patcher = self._patch({})
        with patcher:
            self.connection._process_event(self._pdf_ready_event())
        self.assertEqual((faktur.pdf_state, faktur.pdf_attachment_id), ("ready", attachment))
        self.assertEqual(len(move.message_ids), messages)
        self.assertFalse(fake.calls)
