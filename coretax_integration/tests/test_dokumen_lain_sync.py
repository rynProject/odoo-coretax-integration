import json
import time
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import HttpCase, tagged

from ..models.coretax_connection import EVENT_TYPES
from ..tools.signature import compute_signature
from .common import FakeResponse
from .test_dokumen_lain import DL_ID, DokumenLainCommon, dl_body

SEGARKAN = ("POST", f"/dokumen-lain/{DL_ID}/segarkan")
GET = ("GET", f"/dokumen-lain/{DL_ID}")
PDF = ("GET", f"/dokumen-lain/{DL_ID}/pdf")
RATE_LIMITED = FakeResponse(429, {"error": {"code": "RATE_LIMITED", "message": "x"}}, headers={"Retry-After": "0"})


def _event(kind, **data):
    return {"id": "evt_1", "type": f"dokumen_lain.{kind}", "object": {"type": "dokumen_lain", "id": DL_ID},
            "data": {"id": DL_ID, "nomor": "PEB-1", "status": kind.upper(), **data}}


@tagged("post_install", "-at_install")
class TestDokumenLainSync(DokumenLainCommon):
    """Status dokumen lain kembali otomatis: event, webhook, dan putaran sinkron."""

    def _submitted(self, last_sync_seconds_ago=None, age_minutes=5, **vals):
        doc = self._doc(**vals)
        now = fields.Datetime.now()
        doc.write({
            "state": "submitted", "aksatax_id": DL_ID, "submitted_at": now - timedelta(minutes=age_minutes),
            "last_sync": now - timedelta(seconds=last_sync_seconds_ago) if last_sync_seconds_ago is not None else False,
        })
        return doc

    def _round(self, routes):
        fake, patcher = self._patch(routes)
        with patcher:
            count = self.connection._refresh_pending(self.connection._client())
        return fake, count

    @staticmethod
    def _paths(fake):
        return [(c["method"], c["path"]) for c in fake.calls]

    def test_event_types_include_dokumen_lain(self):
        for kind in ("approved", "rejected", "cancelled"):
            self.assertIn(f"dokumen_lain.{kind}", EVENT_TYPES)
        self.assertLess(len(",".join(EVENT_TYPES)), 1000)  # batas panjang filter `types` di PajakMu

    # --- event dokumen_lain.pdf_ready (modul 1.17.0): PDF Coretax bisa terbit beberapa jam sesudah disetujui ---

    def _approved_doc(self):
        doc = self._submitted()
        doc.write({"state": "approved", "kode_approval": "KA-1", "last_sync": False})
        return doc

    def _pdf_ready(self):
        return _event("pdf_ready", status="APPROVED")

    def test_event_types_include_pdf_ready(self):
        self.assertIn("dokumen_lain.pdf_ready", EVENT_TYPES)
        self.assertLess(len(",".join(EVENT_TYPES)), 1000)

    def test_pdf_ready_event_stores_pdf_without_rereading(self):
        doc = self._approved_doc()
        messages = len(doc.message_ids)
        fake, patcher = self._patch({PDF: FakeResponse(200, raw=b"%PDF-1.7 isi", headers={"Content-Type": "application/pdf"})})
        with patcher:
            handled = self.connection._process_event(self._pdf_ready())
        self.assertTrue(handled)
        self.assertEqual(self._paths(fake), [PDF])
        self.assertEqual(doc.state, "approved")
        self.assertTrue(doc.last_sync)
        self.assertEqual((doc.pdf_attachment_id.name, bytes(doc.pdf_attachment_id.raw)), ("Dokumen Lain PEB-1.pdf", b"%PDF-1.7 isi"))
        self.assertEqual(len(doc.message_ids), messages + 1)
        self.assertIn("PDF dokumen lain PEB-1 siap diunduh", doc.message_ids[0].body)

    def test_pdf_ready_event_leaves_stored_pdf_alone(self):
        doc = self._approved_doc()
        _fake, patcher = self._patch({PDF: FakeResponse(200, raw=b"%PDF-1.7 lama", headers={"Content-Type": "application/pdf"})})
        with patcher:
            doc.action_download_pdf()
        attachment, messages = doc.pdf_attachment_id, len(doc.message_ids)
        fake, patcher = self._patch({})
        with patcher:
            self.assertTrue(self.connection._process_event(self._pdf_ready()))
        self.assertEqual((fake.calls, doc.pdf_attachment_id, len(doc.message_ids)), ([], attachment, messages))

    def test_pdf_ready_event_failure_does_not_stop_sync(self):
        doc = self._approved_doc()
        messages = len(doc.message_ids)
        not_available = (409, {"error": {"code": "PDF_NOT_AVAILABLE", "message": "PDF dokumen lain dari Coretax belum tersedia"}})
        fake, patcher = self._patch({PDF: not_available})
        with patcher:
            self.assertTrue(self.connection._process_event(self._pdf_ready()))
        self.assertEqual(self._paths(fake), [PDF])
        self.assertEqual((doc.state, doc.pdf_attachment_id.id, len(doc.message_ids)), ("approved", False, messages))

    def test_pdf_ready_event_rereads_document_not_yet_approved(self):
        doc = self._submitted()
        fake, patcher = self._patch({
            GET: (200, dl_body("APPROVED", kodeApproval="KA-3")),
            PDF: FakeResponse(200, raw=b"%PDF-1.7 isi", headers={"Content-Type": "application/pdf"}),
        })
        with patcher:
            self.connection._process_event(self._pdf_ready())
        self.assertEqual(self._paths(fake), [GET, PDF])
        self.assertEqual((doc.state, doc.kode_approval), ("approved", "KA-3"))
        self.assertTrue(doc.pdf_attachment_id)

    def test_pdf_ready_event_not_found_marks_document_like_other_events(self):
        doc = self._submitted()
        fake, patcher = self._patch({GET: (404, {"error": {"code": "NOT_FOUND", "message": "Dokumen lain tidak ditemukan"}})})
        with patcher:
            self.assertTrue(self.connection._process_event(self._pdf_ready()))
        self.assertEqual(self._paths(fake), [GET])
        self.assertEqual((doc.state, doc.aksatax_id, doc.error_code, doc.pdf_attachment_id.id),
                         ("submitted", DL_ID, "NOT_FOUND", False))

    def test_event_approved_updates_state(self):
        doc = self._submitted()
        fake, patcher = self._patch({GET: (200, dl_body("APPROVED", kodeApproval="KA-1"))})
        with patcher:
            handled = self.connection._process_event(_event("approved"))
        self.assertTrue(handled)
        self.assertEqual((doc.state, doc.kode_approval), ("approved", "KA-1"))
        self.assertEqual(self._paths(fake), [GET])

    def test_event_rejected_without_detail_keeps_event_hint(self):
        doc = self._submitted()
        _fake, patcher = self._patch({GET: (503, {"error": {"code": "UNAVAILABLE", "message": "sibuk"}})})
        with patcher:
            self.connection._process_event(_event("rejected", alasan="Nomor dokumen sudah dipakai"))
        self.assertEqual(doc.state, "rejected")
        self.assertEqual(doc.last_error, "Nomor dokumen sudah dipakai")

    def test_event_for_unknown_document_ignored(self):
        self._submitted()
        other = _event("approved")
        other["object"]["id"] = other["data"]["id"] = "99999999-9999-4999-8999-999999999999"
        fake, patcher = self._patch({})
        with patcher:
            self.assertFalse(self.connection._process_event(other))
        self.assertEqual(fake.calls, [])

    def test_event_does_not_touch_other_company(self):
        doc = self._submitted()
        other_company = self.env["res.company"].create({"name": "Perusahaan Lain"})
        other_connection = self.env["coretax.connection"].create({"company_id": other_company.id, "api_key": "ak_test_x"})
        fake, patcher = self._patch({GET: (200, dl_body("APPROVED"))})
        with patcher:
            self.assertFalse(other_connection._process_event(_event("approved")))
        self.assertEqual((doc.state, fake.calls), ("submitted", []))

    def test_refresh_pending_covers_dokumen_lain(self):
        due = self._submitted(last_sync_seconds_ago=90)
        fake, count = self._round({SEGARKAN: (200, dl_body("APPROVED", kodeApproval="KA-2")), GET: (200, dl_body("SUBMITTED"))})
        self.assertIn(SEGARKAN, self._paths(fake))
        self.assertEqual((due.state, due.kode_approval, count), ("approved", "KA-2", 1))

    def test_refresh_pending_reads_when_nudges_used_up(self):
        doc = self._submitted(last_sync_seconds_ago=90)
        with patch("odoo.addons.coretax_integration.models.coretax_connection.NUDGE_BATCH", 0):
            fake, _count = self._round({SEGARKAN: (200, dl_body("SUBMITTED")), GET: (200, dl_body("APPROVED"))})
        self.assertEqual(self._paths(fake), [GET])
        self.assertEqual(doc.state, "approved")

    def test_refresh_pending_skips_not_due_and_non_pending(self):
        fresh = self._submitted(last_sync_seconds_ago=20)
        approved = self._doc(nomor_dokumen="PEB-2")
        approved.write({"state": "approved", "aksatax_id": DL_ID, "last_sync": False})
        fake, count = self._round({SEGARKAN: (200, dl_body("APPROVED")), GET: (200, dl_body("APPROVED"))})
        self.assertEqual((fake.calls, count, fresh.state), ([], 0, "submitted"))

    def test_rate_limited_stops_round(self):
        doc = self._submitted(last_sync_seconds_ago=90)
        fake, count = self._round({SEGARKAN: RATE_LIMITED, GET: (200, dl_body("APPROVED")),
                                   ("GET", "/retur"): (200, {"data": []})})
        self.assertEqual(set(self._paths(fake)), {SEGARKAN})  # klien mengulang 429 sekali; GET tidak pernah dipanggil
        self.assertEqual((doc.state, count), ("submitted", 0))

    def test_not_found_keeps_state_and_later_rounds_skip_it(self):
        doc = self._submitted(last_sync_seconds_ago=90)
        not_found = (404, {"error": {"code": "NOT_FOUND", "message": "Dokumen lain tidak ditemukan"}})
        _fake, _count = self._round({SEGARKAN: not_found, GET: not_found})
        self.assertEqual((doc.state, doc.aksatax_id, doc.error_code), ("submitted", DL_ID, "NOT_FOUND"))
        self.assertIn("tidak ditemukan di PajakMu", doc.last_error)
        # putaran berikutnya tidak lagi menanyakan dokumen ini sampai diperbaiki (Perbarui status atau Lepas tautan)
        doc.last_sync = fields.Datetime.now() - timedelta(hours=1)
        fake, count = self._round({SEGARKAN: not_found, GET: not_found})
        self.assertEqual((fake.calls, count, doc.state), ([], 0, "submitted"))

    def test_event_not_found_keeps_sent_document(self):
        doc = self._submitted()
        _fake, patcher = self._patch({GET: (404, {"error": {"code": "NOT_FOUND", "message": "Dokumen lain tidak ditemukan"}})})
        with patcher:
            self.connection._process_event(_event("approved"))
        self.assertEqual((doc.state, doc.aksatax_id, doc.error_code), ("submitted", DL_ID, "NOT_FOUND"))

    def test_interval_follows_age(self):
        doc = self._submitted(age_minutes=5)
        self.assertEqual(doc._refresh_interval(), timedelta(seconds=60))
        doc.submitted_at = fields.Datetime.now() - timedelta(minutes=30)
        self.assertEqual(doc._refresh_interval(), timedelta(minutes=5))
        doc.submitted_at = fields.Datetime.now() - timedelta(hours=2)
        self.assertEqual(doc._refresh_interval(), timedelta(minutes=15))
        doc.last_sync = False
        self.assertTrue(doc._refresh_due())
        doc.last_sync = fields.Datetime.now()
        self.assertFalse(doc._refresh_due())

    def test_send_records_submitted_at(self):
        doc = self._doc()
        self.assertFalse(doc.submitted_at)
        _fake, patcher = self._patch({
            ("POST", "/dokumen-lain"): (201, dl_body()),
            ("POST", f"/dokumen-lain/{DL_ID}/kirim"): (202, {"id": DL_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            doc.action_send()
        self.assertTrue(doc.submitted_at)


@tagged("post_install", "-at_install")
class TestDokumenLainWebhook(HttpCase):

    def setUp(self):
        super().setUp()
        company = self.env.company
        self.connection = self.env["coretax.connection"]._for_company(company, raise_if_missing=False) or \
            self.env["coretax.connection"].create({"company_id": company.id})
        self.connection.write({"webhook_secret": "whsec_uji", "api_key": "ak_test_uji"})

    def test_webhook_event_routes_to_dokumen_lain(self):
        doc = self.env["coretax.dokumen.lain"].create({
            "sisi": "masukan", "detail_transaksi": "TD.00314", "nomor_dokumen": "PIB-9", "tanggal_dokumen": "2026-10-05",
            "npwp_lawan": "0000000000000000", "nama_lawan": "Foreign Co", "jumlah_dpp": 1000, "jumlah_ppn": 110,
            "state": "submitted", "aksatax_id": DL_ID, "company_id": self.env.company.id})
        body = json.dumps(_event("approved")).encode()
        ts = str(int(time.time()))
        signature = f"t={ts},v1={compute_signature('whsec_uji', ts, body)}"
        with patch("odoo.addons.coretax_integration.tools.client.AksaTaxClient.get_dokumen_lain",
                   return_value=dl_body("APPROVED", sisi="MASUKAN", kodeApproval="KA-W")):
            response = self.url_open(f"/coretax/webhook/{self.connection.id}", data=body,
                                     headers={"Content-Type": "application/json", "X-PajakMu-Signature": signature})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "handled": True})
        self.assertEqual((doc.state, doc.kode_approval), ("approved", "KA-W"))
