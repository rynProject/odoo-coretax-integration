"""Kontrak Public API PajakMu terbaru: kunci grup (X-PajakMu-NPWP), alias sk_, galat baru,
event amended/reported, dan header webhook X-PajakMu-*."""
import json
import time

from odoo.exceptions import UserError
from odoo.modules.neutralize import get_neutralization_queries
from odoo.tests import HttpCase, tagged

from ..tools.signature import compute_signature
from .common import FAKTUR_ID, PphTestCommon, faktur_body

BUPOT_ID = "55555555-5555-4555-8555-555555555555"
BUPOT2_ID = "66666666-6666-4666-8666-666666666666"


@tagged("post_install", "-at_install")
class TestApiPajakMu(PphTestCommon):

    def _list_faktur(self):
        fake, patcher = self._patch({("GET", "/faktur"): (200, {"data": [], "page": 1, "limit": 1})})
        with patcher:
            self.connection.action_test_connection()
        return fake.calls[0]["headers"]

    def test_npwp_header_only_when_set(self):
        self.assertNotIn("X-PajakMu-NPWP", self._list_faktur())
        self.connection.npwp_entitas = "01.234.567.8-901.000"
        self.assertEqual(self._list_faktur()["X-PajakMu-NPWP"], "012345678901000")

    def test_npwp_entitas_length_and_retest(self):
        self.connection.state = "ok"
        self.connection.npwp_entitas = "1234567890123456"
        self.assertEqual(self.connection.state, "draft")
        with self.assertRaisesRegex(UserError, "NPWP entitas harus 15 atau 16 digit"):
            self.connection.npwp_entitas = "123"

    def test_sk_key_alias_environment(self):
        for key, env in (("sk_live_" + "x" * 32, "production"), ("sk_test_" + "x" * 32, "sandbox"),
                         ("ak_live_" + "x" * 32, "production"), ("lain", "unknown")):
            self.connection.api_key = key
            self.connection.invalidate_recordset(["environment"])
            self.assertEqual(self.connection.environment, env, key)
        self.connection.api_key = "sk_test_" + "x" * 32
        self.assertFalse(self.connection._onchange_api_key())

    def test_group_key_errors_are_readable(self):
        for code, text in (("ENTITAS_BELUM_DIPILIH", "Isi NPWP entitas di Koneksi PajakMu"),
                           ("ENTITAS_DI_LUAR_CAKUPAN", "tidak termasuk cakupan API key ini"),
                           ("INSUFFICIENT_SCOPE", "Periksa izin (scope) API key")):
            _fake, patcher = self._patch({("GET", "/faktur"): (403 if code != "ENTITAS_BELUM_DIPILIH" else 400,
                                                               {"error": {"code": code, "message": "x"}})})
            with patcher:
                self.connection.action_test_connection()
            self.assertIn(text, self.connection.last_error, code)

    def _approved_faktur(self):
        invoice = self._invoice()
        return self.env["coretax.faktur"].create({
            "move_id": invoice.id, "state": "approved", "aksatax_id": FAKTUR_ID, "nomor_faktur": "04002600000000001"})

    def _event(self, event_type, object_id, **data):
        return {"id": "evt_1", "sequence": 1, "type": event_type, "object": {"type": "x", "id": object_id},
                "data": {"id": object_id, **data}}

    def test_faktur_amended_event(self):
        faktur = self._approved_faktur()
        self.connection._process_event(self._event("faktur.amended", FAKTUR_ID, status="AMENDED",
                                                   nomorPengganti="04002600000000002"))
        self.assertEqual(faktur.state, "replaced")
        self.assertIn("diganti oleh faktur pengganti 04002600000000002", faktur.move_id.message_ids[0].body)

    def test_faktur_amended_status_from_remote(self):
        faktur = self._approved_faktur()
        faktur._apply_remote(faktur_body("AMENDED", dilaporkan="BELUM"))
        self.assertEqual((faktur.state, faktur.lapor_state), ("replaced", "BELUM"))

    def test_faktur_reported_event(self):
        faktur = self._approved_faktur()
        self.connection._process_event(self._event("faktur.reported", FAKTUR_ID, status="APPROVED", dilaporkan="YA"))
        self.assertEqual((faktur.state, faktur.lapor_state), ("approved", "YA"))

    def test_lapor_object_from_remote(self):
        """`dilaporkan` PajakMu adalah objek {status, masa, tahun, reportedAt, jatuhTempo}; membacanya sebagai string
        melempar TypeError (unhashable dict) pada setiap e-Faktur yang disetujui."""
        faktur = self._approved_faktur()
        lapor = {"status": "BELUM", "masa": 10, "tahun": 2026, "reportedAt": None, "jatuhTempo": "2026-11-30"}
        faktur._apply_remote(faktur_body("APPROVED", dilaporkan=lapor))
        self.assertEqual((faktur.state, faktur.lapor_state), ("approved", "BELUM"))
        faktur._apply_remote(faktur_body("APPROVED", dilaporkan={**lapor, "status": "PEMBETULAN"}))
        self.assertEqual(faktur.lapor_state, "PEMBETULAN")
        faktur._apply_remote(faktur_body("APPROVED", dilaporkan=None))
        self.assertFalse(faktur.lapor_state)
        faktur._apply_remote(faktur_body("APPROVED", dilaporkan={"status": "TAK-DIKENAL"}))
        self.assertFalse(faktur.lapor_state)

    def test_faktur_reported_event_object(self):
        faktur = self._approved_faktur()
        lapor = {"status": "YA", "masa": 10, "tahun": 2026, "reportedAt": "2026-11-05T01:00:00.000Z",
                 "jatuhTempo": "2026-11-30"}
        self.connection._process_event(self._event("faktur.reported", FAKTUR_ID, status="APPROVED", dilaporkan=lapor,
                                                   spt={"id": "x", "pembetulan": 0}))
        self.assertEqual((faktur.state, faktur.lapor_state), ("approved", "YA"))

    def test_faktur_reported_event_without_status_means_reported(self):
        faktur = self._approved_faktur()
        self.connection._process_event(self._event("faktur.reported", FAKTUR_ID, status="APPROVED"))
        self.assertEqual(faktur.lapor_state, "YA")

    def test_sync_refreshes_approved_with_lapor_object(self):
        """Sinkron berkala mengambil ulang e-Faktur yang masih diproses; jawaban memuat `dilaporkan` berupa objek."""
        faktur = self._approved_faktur()
        faktur.write({"state": "processing", "last_sync": False})
        lapor = {"status": "BELUM", "masa": 10, "tahun": 2026, "reportedAt": None, "jatuhTempo": "2026-11-30"}
        _fake, patcher = self._patch({
            ("GET", "/events"): (200, {"data": [], "next_after": 0, "has_more": False}),
            ("GET", f"/faktur/{FAKTUR_ID}"): (200, faktur_body("APPROVED", nomorFaktur="04002600000000001",
                                                                dilaporkan=lapor)),
        })
        with patcher:
            result = self.connection._sync()
        self.assertEqual(result["refreshed"], 1)
        self.assertEqual((faktur.state, faktur.lapor_state), ("approved", "BELUM"))

    def test_bupot_amended_event(self):
        bill = self._bill([(1_000_000, self.pph23, self.obj_teknik)])
        bupot = bill.coretax_bupot_ids
        bupot.write({"aksatax_id": BUPOT_ID, "state": "approved"})
        self.connection._process_event(self._event("bupot.amended", BUPOT_ID, status="AMENDED"))
        self.assertEqual(bupot.state, "replaced")
        # pengganti tidak diketahui: tagihan tetap terkunci (Administrator Coretax bisa melepas tautannya)
        with self.assertRaisesRegex(UserError, "PajakMu"):
            bill.button_draft()

    def test_bupot_amended_event_follows_replacement(self):
        bill = self._bill([(1_000_000, self.pph23, self.obj_teknik)])
        bupot = bill.coretax_bupot_ids
        bupot.write({"aksatax_id": BUPOT_ID, "state": "approved", "nomor_bupot": "2600000001"})
        _fake, patcher = self._patch({("GET", f"/dokumen/bupot-unifikasi/{BUPOT2_ID}"): (200, {
            "jenis": "bupot-unifikasi", "id": BUPOT2_ID, "status": "APPROVED", "nomor": "2600000002", "lastError": None})})
        with patcher:
            self.connection._process_event(self._event(
                "bupot.amended", BUPOT_ID, status="AMENDED", nomor="2600000001", penggantiId=BUPOT2_ID,
                nomorPengganti="2600000002"))
        self.assertRecordValues(bupot, [{"aksatax_id": BUPOT2_ID, "nomor_bupot": "2600000002", "state": "approved"}])
        self.assertIn("2600000002", bupot.message_ids[0].body)
        # event berikutnya untuk bupot pengganti diterapkan ke bupot yang sama
        self.assertTrue(self.connection._process_event(
            {**self._event("bupot.cancelled", BUPOT2_ID, status="CANCELLED"), "id": "evt_2", "sequence": 2}))
        self.assertEqual(bupot.state, "cancelled")

    def test_new_events_followed(self):
        fake, patcher = self._patch({("GET", "/events"): (200, {"data": [], "next_after": 0, "has_more": False})})
        with patcher:
            self.connection._sync()
        types = fake.calls[0]["params"]["type"].split(",")
        for event_type in ("faktur.amended", "faktur.reported", "bupot.amended"):
            self.assertIn(event_type, types)
        # Batas `type` di PajakMu 1000 karakter (200 sebelum 8 Des 2026: setiap sinkron ditolak 422).
        self.assertLessEqual(len(fake.calls[0]["params"]["type"]), 1000)

    # ── event diterapkan sekali dan berurutan (P2-g) ──────────────────
    def test_same_event_from_webhook_and_polling_applied_once(self):
        faktur = self._approved_faktur()
        faktur.write({"state": "submitted"})
        event = {**self._event("faktur.approved", FAKTUR_ID, status="APPROVED"), "id": "evt_5", "sequence": 5}
        fake, patcher = self._patch({("GET", f"/faktur/{FAKTUR_ID}"): (
            200, faktur_body("APPROVED", nomorFaktur="04002600000000001"))})
        with patcher:
            self.assertTrue(self.connection._process_event(event))  # webhook
            self.assertTrue(self.connection._process_event(event))  # polling membawa event yang sama
            # event yang lebih lama dari yang sudah diterapkan diabaikan
            self.assertTrue(self.connection._process_event(
                {**self._event("faktur.submitted", FAKTUR_ID, status="SUBMITTED"), "id": "evt_4", "sequence": 4}))
        self.assertEqual((faktur.state, faktur.last_event_seq), ("approved", 5))
        self.assertEqual(len(fake.calls), 1, "event yang sama tidak diproses dua kali")
        bodies = faktur.move_id.message_ids.mapped("body")
        self.assertEqual(sum("disetujui DJP" in body for body in bodies), 1)

    def test_event_sequence_from_id_for_every_document(self):
        bill = self._bill([(1_000_000, self.pph23, self.obj_teknik)])
        bupot = bill.coretax_bupot_ids
        bupot.write({"aksatax_id": BUPOT_ID, "state": "approved"})
        event = self._event("bupot.amended", BUPOT_ID, status="AMENDED")
        del event["sequence"]
        event["id"] = "evt_12"
        self.connection._process_event(event)
        self.assertEqual((bupot.state, bupot.last_event_seq), ("replaced", 12))
        bupot.write({"state": "approved"})
        self.connection._process_event(event)
        self.assertEqual(bupot.state, "approved", "event yang sama tidak diterapkan lagi")
        # event uji PajakMu (id evt_test_…, sequence null) tidak punya urutan: selalu diterapkan
        self.connection._process_event({**event, "id": "evt_test_1700000000000", "sequence": None})
        self.assertEqual((bupot.state, bupot.last_event_seq), ("replaced", 12))
        for model in ("coretax.faktur", "coretax.retur", "coretax.dokumen.lain", "coretax.bupot"):
            self.assertIn("last_event_seq", self.env[model]._fields, model)

    def test_stale_faktur_event_does_not_undo_newer_status(self):
        faktur = self._approved_faktur()
        move = faktur.move_id
        messages = len(move.message_ids)
        get = ("GET", f"/faktur/{FAKTUR_ID}")
        submitted = {**self._event("faktur.submitted", FAKTUR_ID, status="SUBMITTED"), "id": "evt_10", "sequence": 10}
        # status terkini dibaca dari PajakMu, bukan diambil dari event yang terlambat
        _fake, patcher = self._patch({get: (200, faktur_body("APPROVED", nomorFaktur="04002600000000001"))})
        with patcher:
            self.connection._process_event(submitted)
        self.assertEqual(faktur.state, "approved")
        # PajakMu tidak bisa dibaca: event lama tidak memundurkan status, dan tidak ada catatan ganda/palsu
        _fake, patcher = self._patch({get: (500, {"error": {"code": "INTERNAL", "message": "x"}})})
        with patcher:
            self.connection._process_event({**submitted, "id": "evt_11", "sequence": 11})
            self.assertEqual(faktur.state, "approved")
            self.connection._process_event({**self._event("faktur.approved", FAKTUR_ID, status="APPROVED"),
                                            "id": "evt_12", "sequence": 12})
            faktur.write({"state": "cancel_requested"})
            messages_cancel = len(move.message_ids)
            self.connection._process_event({**self._event("faktur.approved", FAKTUR_ID, status="APPROVED"),
                                            "id": "evt_13", "sequence": 13})
        self.assertEqual(faktur.state, "cancel_requested")
        self.assertEqual(len(move.message_ids), messages_cancel, "tanpa pesan palsu 'pembatalan tidak berhasil'")
        self.assertEqual(messages_cancel, messages)
        self.assertFalse(move.activity_ids)

    # ── database salinan (P2-h) ───────────────────────────────────────
    def test_neutralized_copy_cannot_send(self):
        self.connection.write({"webhook_secret": "whsec_uji", "auto_mode": "send", "state": "ok",
                               "last_error": "galat lama"})
        move = self._invoice()
        move.coretax_send_queued = True
        self.env.flush_all()
        queries = list(get_neutralization_queries(["coretax_integration"]))
        self.assertTrue(queries)
        for query in queries:
            self.env.cr.execute(query)
        self.env.invalidate_all()
        connection = self.connection.sudo()
        self.assertFalse(connection.api_key)
        self.assertFalse(connection.webhook_secret)
        self.assertEqual((connection.auto_mode, connection.state, connection.last_error), ("manual", "draft", False))
        self.assertFalse(move.coretax_send_queued)

    def test_neutralize_runs_on_database_not_yet_upgraded(self):
        """Salinan dari database yang belum di-upgrade ke 1.16.0 belum punya kolom antrean kirim: API key tetap
        dihapus (tanpa pemeriksaan kolom, seluruh netralisasi gagal dan API key produksi tertinggal)."""
        self.env.flush_all()
        cr = self.env.cr
        cr.execute("SAVEPOINT coretax_neutralize_lama")
        try:
            cr.execute("ALTER TABLE account_move DROP COLUMN coretax_send_queued")
            cr.execute("ALTER TABLE coretax_dokumen_lain DROP COLUMN send_queued")
            for query in get_neutralization_queries(["coretax_integration"]):
                cr.execute(query)
            cr.execute("SELECT api_key FROM coretax_connection WHERE id = %s", [self.connection.id])
            api_key = cr.fetchone()[0]
        finally:
            cr.execute("ROLLBACK TO SAVEPOINT coretax_neutralize_lama")
            self.env.invalidate_all()
        self.assertFalse(api_key)
        self.assertTrue(self.connection.sudo().api_key, "kolom dan data dipulihkan setelah uji")


@tagged("post_install", "-at_install")
class TestWebhookHeaders(HttpCase):

    def setUp(self):
        super().setUp()
        company = self.env.company
        self.connection = self.env["coretax.connection"]._for_company(company, raise_if_missing=False) or \
            self.env["coretax.connection"].create({"company_id": company.id})
        self.connection.webhook_secret = "whsec_uji"

    def _post(self, headers, event=None):
        body = json.dumps(event or {"id": "evt_9", "type": "faktur.approved", "object": {"type": "faktur", "id": "lain"},
                                    "data": {"id": "lain", "status": "APPROVED"}}).encode()
        ts = str(int(time.time()))
        signature = f"t={ts},v1={compute_signature('whsec_uji', ts, body)}"
        return self.url_open(f"/coretax/webhook/{self.connection.id}", data=body,
                             headers={"Content-Type": "application/json",
                                      **{name: signature if value == "SIG" else value for name, value in headers.items()}})

    def test_pajakmu_headers_accepted(self):
        response = self._post({"X-PajakMu-Signature": "SIG", "X-PajakMu-Delivery": "dlv_baru"})
        self.assertEqual(response.status_code, 200)
        log = self.env["coretax.log"].search([("connection_id", "=", self.connection.id)], order="id desc", limit=1)
        self.assertEqual(log.request_id, "dlv_baru")

    def test_legacy_headers_still_accepted(self):
        response = self._post({"AksaTax-Signature": "SIG", "AksaTax-Delivery": "dlv_lama"})
        self.assertEqual(response.status_code, 200)

    def test_bad_signature_rejected(self):
        response = self._post({"X-PajakMu-Signature": "t=1,v1=00"})
        self.assertEqual(response.status_code, 401)

    def test_personal_data_masked_in_log(self):
        event = {"id": "evt_9", "type": "faktur.approved", "object": {"type": "faktur", "id": "lain"},
                 "data": {"id": "lain", "status": "APPROVED",
                          "pembeli": {"npwp": "1234567890123457", "NIK": "3171234567890123", "nama": "Budi",
                                      "alamat": "Jl. Rahasia 9", "Email": "budi@contoh.test"},
                          "kontak": [{"telepon": "081234567890", "phone": "+62811"}]}}
        response = self._post({"X-PajakMu-Signature": "SIG", "X-PajakMu-Delivery": "dlv_pribadi"}, event)
        self.assertEqual(response.status_code, 200)
        log = self.env["coretax.log"].search([("request_id", "=", "dlv_pribadi")])
        for secret in ("3171234567890", "Jl. Rahasia", "budi@contoh", "081234567890", "+62811"):
            self.assertNotIn(secret, log.response)
        self.assertIn("1234567890123457", log.response, "NPWP tetap terlihat")
        self.assertIn('"***0123"', log.response, "4 digit terakhir NIK tetap terlihat")
