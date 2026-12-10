from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import CP_ID, FAKTUR_ID, CoretaxTestCommon, FakeResponse, faktur_body

NEW_ID = "33333333-3333-4333-8333-333333333333"
NOMOR = "01012600001413652"


@tagged("post_install", "-at_install", "post_install_l10n")
class TestRelinkByNomor(CoretaxTestCommon):
    """Data PajakMu dibuat ulang (mis. Tarik dari DJP) sehingga id yang tersimpan di Odoo 404, tetapi nomor Faktur Pajak
    yang sama ada dengan id baru: Odoo mencari ulang lewat nomor dan menautkan id baru (PDF, refresh, sinkron berkala)."""

    def _faktur(self, state="approved", nomor=NOMOR):
        move = self._invoice()
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        _fake, patcher = self._patch({
            ("POST", "/faktur"): (201, faktur_body()),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
        faktur.write({"state": state, "aksatax_id": FAKTUR_ID, "nomor_faktur": nomor})
        return move, faktur

    @staticmethod
    def _hilang(path_suffix=""):
        return {("GET", f"/faktur/{FAKTUR_ID}{path_suffix}"): (404, {"error": {"code": "NOT_FOUND", "message": "Faktur tidak ditemukan"}})}

    def _cari(self, rows):
        """GET /faktur: tiru PajakMu baru (filter nomorFaktur) dan simpan parameter yang diterima."""
        return {("GET", "/faktur"): (200, {"data": rows, "page": 1, "limit": 100})}

    def _pdf(self, content=b"%PDF-1.7 baru"):
        return {("GET", f"/faktur/{NEW_ID}/pdf"): FakeResponse(200, raw=content, headers={"Content-Type": "application/pdf"})}

    def _attachments(self, move):
        return self.env["ir.attachment"].search([("res_model", "=", "account.move"), ("res_id", "=", move.id)])

    def test_pdf_found_again_by_nomor(self):
        move, faktur = self._faktur()
        fake, patcher = self._patch({**self._hilang("/pdf"), **self._cari([faktur_body("APPROVED", id=NEW_ID, nomorFaktur=NOMOR)]),
                                     **self._pdf()})
        with patcher:
            action = faktur.action_download_pdf()
        self.assertEqual([(c["method"], c["path"]) for c in fake.calls],
                         [("GET", f"/faktur/{FAKTUR_ID}/pdf"), ("GET", "/faktur"), ("GET", f"/faktur/{NEW_ID}/pdf")])
        self.assertEqual(fake.calls[1]["params"], {"nomorFaktur": NOMOR, "limit": 100})
        self.assertEqual(faktur.aksatax_id, NEW_ID)
        att = self._attachments(move)
        self.assertEqual(bytes(att.raw), b"%PDF-1.7 baru")
        self.assertEqual(att.name, f"Faktur Pajak {NOMOR}.pdf")
        self.assertEqual(action["url"], f"/web/content/{att.id}?download=true")
        body = " ".join(move.message_ids.mapped("body"))
        self.assertIn(FAKTUR_ID, body)
        self.assertIn(NEW_ID, body)

    def test_refresh_found_again_by_nomor(self):
        _move, faktur = self._faktur(state="processing")
        fake, patcher = self._patch({**self._hilang(), **self._cari([faktur_body("APPROVED", id=NEW_ID, nomorFaktur=NOMOR)]),
                                     ("GET", f"/faktur/{NEW_ID}"): (200, faktur_body("APPROVED", id=NEW_ID, nomorFaktur=NOMOR))})
        with patcher:
            faktur.action_refresh()
        self.assertEqual(faktur.aksatax_id, NEW_ID)
        self.assertEqual(faktur.state, "approved")
        self.assertFalse(faktur.last_error)

    def test_nomor_format_is_normalised_for_search_and_match(self):
        _move, faktur = self._faktur(nomor="010.126-00001413652")
        fake, patcher = self._patch({**self._hilang(), **self._cari([faktur_body("APPROVED", id=NEW_ID, nomorFaktur=NOMOR)]),
                                     ("GET", f"/faktur/{NEW_ID}"): (200, faktur_body("APPROVED", id=NEW_ID, nomorFaktur=NOMOR))})
        with patcher:
            faktur.action_refresh()
        self.assertEqual(fake.calls[1]["params"]["nomorFaktur"], NOMOR)
        self.assertEqual(faktur.aksatax_id, NEW_ID)

    def test_old_server_ignoring_filter_does_not_link_other_faktur(self):
        """PajakMu lama mengabaikan `nomorFaktur` dan menjawab daftar biasa: hanya baris bernomor sama yang dipakai."""
        _move, faktur = self._faktur()
        lain = faktur_body("APPROVED", id=NEW_ID, nomorFaktur="01002600001413652")
        fake, patcher = self._patch({**self._hilang(), **self._cari([lain])})
        with patcher, self.assertRaisesRegex(UserError, "tidak ditemukan di PajakMu"):
            faktur.action_refresh()
        self.assertEqual(faktur.aksatax_id, FAKTUR_ID)
        self.assertEqual([c["path"] for c in fake.calls], [f"/faktur/{FAKTUR_ID}", "/faktur"])

    def test_not_found_without_nomor_does_not_search(self):
        _move, faktur = self._faktur(nomor=False)
        fake, patcher = self._patch({**self._hilang(), **self._cari([faktur_body("APPROVED", id=NEW_ID, nomorFaktur=NOMOR)])})
        with patcher, self.assertRaisesRegex(UserError, "tidak ditemukan di PajakMu"):
            faktur.action_refresh()
        self.assertEqual([c["path"] for c in fake.calls], [f"/faktur/{FAKTUR_ID}"])

    def test_id_already_used_by_other_odoo_faktur_is_not_taken(self):
        move, faktur = self._faktur()
        other_move = self._invoice()
        self.env["coretax.faktur"].create({"move_id": other_move.id, "version": 1, "state": "approved", "aksatax_id": NEW_ID,
                                           "nomor_faktur": "01002600001413652"})
        _fake, patcher = self._patch({**self._hilang(), **self._cari([faktur_body("APPROVED", id=NEW_ID, nomorFaktur=NOMOR)])})
        with patcher, self.assertRaisesRegex(UserError, "tidak ditemukan di PajakMu"):
            faktur.action_refresh()
        self.assertEqual(faktur.aksatax_id, FAKTUR_ID)

    def test_other_errors_are_not_retried_by_nomor(self):
        """Hanya 404 domain (NOT_FOUND) memicu pencarian ulang; galat lain tetap galat."""
        _move, faktur = self._faktur()
        fake, patcher = self._patch({("GET", f"/faktur/{FAKTUR_ID}"): (403, {"error": {"code": "FORBIDDEN", "message": "x"}}),
                                     **self._cari([faktur_body("APPROVED", id=NEW_ID, nomorFaktur=NOMOR)])})
        with patcher, self.assertRaises(UserError):
            faktur.action_refresh()
        self.assertEqual([c["path"] for c in fake.calls], [f"/faktur/{FAKTUR_ID}"])

    def test_periodic_refresh_relinks_instead_of_marking_error(self):
        _move, faktur = self._faktur(state="processing")
        faktur.last_sync = False  # sinkron berkala hanya memilih e-Faktur yang belum/lama tidak disinkronkan
        fake, patcher = self._patch({**self._hilang(), **self._cari([faktur_body("APPROVED", id=NEW_ID, nomorFaktur=NOMOR)]),
                                     ("GET", f"/faktur/{NEW_ID}"): (200, faktur_body("APPROVED", id=NEW_ID, nomorFaktur=NOMOR))})
        with patcher:
            self.connection._refresh_pending(self.connection._client(faktur))
        self.assertEqual(faktur.aksatax_id, NEW_ID)
        self.assertEqual(faktur.state, "approved")

    def _not_found(self, state="processing"):
        """Sinkron berkala: id e-Faktur tidak ditemukan di PajakMu dan nomornya pun tidak."""
        move, faktur = self._faktur(state=state)
        faktur.last_sync = False
        fake, patcher = self._patch({**self._hilang(), **self._cari([])})
        with patcher:
            self.connection._refresh_pending(self.connection._client(faktur))
        return move, faktur, fake, patcher

    def test_periodic_refresh_keeps_sent_faktur_locked_when_nomor_not_found(self):
        """e-Faktur yang sudah dikirim mungkin masih berlaku di DJP: status dan tautannya tetap, faktur Odoo tetap
        terkunci, perlu tindakan, dan tidak ditanyakan lagi di putaran berikutnya."""
        move, faktur, fake, patcher = self._not_found()
        self.assertEqual((faktur.state, faktur.aksatax_id, faktur.error_code), ("processing", FAKTUR_ID, "NOT_FOUND"))
        for text in ("tidak ditemukan di PajakMu", "NPWP entitas", "DJP", "Lepas tautan PajakMu"):
            self.assertIn(text, faktur.last_error)
        self.assertTrue(faktur.attention)
        self.assertEqual(len(move.activity_ids), 1, "penanggung jawab faktur diberi aktivitas")
        with self.assertRaisesRegex(UserError, "masih berlaku di DJP"):
            move.button_draft()
        faktur.last_sync = False
        calls = len(fake.calls)
        with patcher:
            self.connection._refresh_pending(self.connection._client(faktur))
        self.assertEqual(len(fake.calls), calls, "dilewati sampai ditemukan lagi atau tautannya dilepas")
        self.assertEqual(len(move.activity_ids), 1)

    def test_not_found_cleared_when_found_again(self):
        _move, faktur, _fake, _patcher = self._not_found()
        _fake, patcher = self._patch({("GET", f"/faktur/{FAKTUR_ID}"): (200, faktur_body("APPROVED", nomorFaktur=NOMOR))})
        with patcher:
            faktur.action_refresh()
        self.assertEqual((faktur.state, faktur.error_code, faktur.last_error), ("approved", False, False))
        self.assertFalse(faktur.attention)

    def test_periodic_refresh_unlocks_pajakmu_draft_not_found(self):
        """Draft PajakMu (belum dikirim ke DJP) yang hilang di PajakMu boleh dibuat ulang."""
        move, faktur, _fake, _patcher = self._not_found(state="validated")
        self.assertEqual((faktur.state, faktur.error_code), ("error", "NOT_FOUND"))
        self.assertIn("tidak ditemukan di PajakMu", faktur.last_error)
        self.assertTrue(move.coretax_can_send)

    def test_release_link_only_by_manager(self):
        move, faktur, _fake, _patcher = self._not_found(state="submitted")
        company = move.company_id
        staff = self.env["res.users"].create({
            "name": "Staf pajak", "login": "staf_pajak_relink", "company_id": company.id,
            "company_ids": [(6, 0, company.ids)],
            "group_ids": [(6, 0, self.env.ref("coretax_integration.group_coretax_user").ids)]})
        with self.assertRaises(AccessError):
            faktur.with_user(staff).action_coretax_release_link()
        self.assertEqual((faktur.state, faktur.aksatax_id), ("submitted", FAKTUR_ID))
        faktur.action_coretax_release_link()
        self.assertEqual((faktur.state, faktur.aksatax_id), ("error", False))
        self.assertIn("Tautan PajakMu", " ".join(move.message_ids.mapped("body")))
        self.assertIn(FAKTUR_ID, " ".join(faktur.message_ids.mapped("body")))
        self.assertTrue(move.coretax_can_send, "e-Faktur bisa dibuat ulang")
        move.button_draft()  # tidak terkunci lagi
        arch = etree.fromstring(self.env.ref("coretax_integration.view_coretax_faktur_form").arch)
        [button] = arch.xpath("//button[@name='action_coretax_release_link']")
        self.assertEqual(button.get("groups"), "coretax_integration.group_coretax_manager")
        self.assertTrue(button.get("confirm"))

    def test_release_link_needs_not_found(self):
        _move, faktur = self._faktur(state="submitted")
        with self.assertRaisesRegex(UserError, "tidak ditemukan di PajakMu"):
            faktur.action_coretax_release_link()
        self.assertEqual((faktur.state, faktur.aksatax_id), ("submitted", FAKTUR_ID))
