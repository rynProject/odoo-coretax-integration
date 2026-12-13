from freezegun import freeze_time

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_dokumen_lain import DL_ID, DokumenLainCommon, dl_body, dl_error

DL2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
DL3 = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
LIST = ("GET", "/dokumen-lain")
KREDIT = ("POST", f"/dokumen-lain/{DL_ID}/kredit")


def masukan_body(did=DL2, **extra):
    """Bentuk `publicDokumenLain` untuk dokumen lain masukan yang sudah disetujui."""
    return {"id": did, "sisi": "MASUKAN", "status": "APPROVED", "kdTransaksi": "IMPOR", "detailTransaksi": "TD.00314",
            "fgPengganti": "TD.00400", "nomorDokumen": f"PIB-{did[:2]}", "nomorDokumenDiganti": None,
            "tanggalDokumen": "2026-10-04", "tanggalDokumenDiganti": None, "masaPajak": 10, "tahunPajak": 2026,
            "referensi": None, "refDoc": "BL-1", "npwpLawan": "0000000000000000", "namaLawan": "Foreign Co",
            "alamatLawan": "", "jumlahDpp": 2000000, "jumlahPpn": 240000, "jumlahPpnbm": 0, "objekFaktur": [],
            "statusKredit": None, "masaKredit": None, "tahunKredit": None, "kreditProses": None, "alasanKredit": None,
            "kodeApproval": "KA-9", "alasanBatal": None, "lastError": None, **extra}


def listing(rows, page=1, limit=200):
    return (200, {"data": rows, "total": len(rows), "page": page, "limit": limit})


@tagged("post_install", "-at_install")
class TestDokumenLainTarikMasukan(DokumenLainCommon):
    """Dokumen lain masukan yang sudah ada di PajakMu (hasil tarikan DJP) ikut tampil di Odoo."""

    def _pull(self, routes, **kwargs):
        fake, patcher = self._patch(routes)
        with patcher:
            count = self.env["coretax.dokumen.lain"]._pull_masukan(self.connection, **kwargs)
        return fake, count

    def test_pull_creates_approved_masukan_documents(self):
        fake, count = self._pull({LIST: listing([masukan_body(DL2), masukan_body(DL3)])}, masa=10, tahun=2026)
        self.assertEqual(count, 2)
        params = fake.calls[0]["params"]
        self.assertEqual((params["sisi"], params["status"], params["masa"], params["tahun"], params["limit"]),
                         ("MASUKAN", "APPROVED", 10, 2026, 200))
        doc = self.env["coretax.dokumen.lain"].search([("aksatax_id", "=", DL2)])
        self.assertEqual((doc.sisi, doc.state, doc.detail_transaksi, doc.nama_lawan, doc.jumlah_ppn, doc.kode_approval),
                         ("masukan", "approved", "TD.00314", "Foreign Co", 240000, "KA-9"))
        self.assertEqual((doc.masa_pajak, doc.tahun_pajak, doc.company_id), (10, 2026, self.connection.company_id))

    def test_pull_updates_known_document_and_does_not_duplicate(self):
        self._pull({LIST: listing([masukan_body(DL2)])}, masa=10, tahun=2026)
        self._pull({LIST: listing([masukan_body(DL2, statusKredit="CREDITED", masaKredit=10, tahunKredit=2026)])}, masa=10, tahun=2026)
        docs = self.env["coretax.dokumen.lain"].search([("aksatax_id", "=", DL2)])
        self.assertEqual(len(docs), 1)
        self.assertEqual((docs.status_kredit, docs.masa_kredit, docs.tahun_kredit), ("CREDITED", 10, 2026))

    def test_pull_tells_when_the_page_cap_cut_the_list(self):
        from unittest.mock import patch

        def answer(params, _body):
            return listing([masukan_body(f"{params['page']:08d}-0000-4000-8000-000000000000")], params["page"], 1)
        with patch("odoo.addons.coretax_integration.models.coretax_dokumen_lain.PULL_PAGE", 1), \
                patch("odoo.addons.coretax_integration.models.coretax_dokumen_lain.PULL_MAX_PAGES", 2):
            _fake, cut = self._pull({LIST: answer})
            wizard = self.env["coretax.dokumen.lain.pull.wizard"].create({"tahun": 0})
            _fake2, patcher = self._patch({LIST: answer})
            with patcher:
                result = wizard.action_pull()
        self.assertEqual((cut, cut.truncated), (2, True))
        self.assertEqual((result["params"]["type"], result["params"]["sticky"]), ("warning", True))
        self.assertIn("per masa", result["params"]["message"])
        _fake, whole = self._pull({LIST: listing([masukan_body(DL2)])}, masa=10, tahun=2026)
        self.assertEqual((whole, whole.truncated), (1, False))

    def test_credit_wizard_warns_that_decisions_cannot_be_withdrawn(self):
        arch = self.env["coretax.dokumen.lain.credit.wizard"].get_view(view_type="form")["arch"].lower()
        self.assertIn("tidak bisa ditarik kembali", arch)
        self.assertIn("tidak valid bersifat final", arch)

    def test_pull_marks_where_the_document_comes_from(self):
        """PajakMu memberi tahu dokumen hasil tarik prepopulated DJP (`prepopulated`); PajakMu lama tanpa kunci itu:
        asalnya tidak diketahui (Pengkreditan tetap tampil, PajakMu yang memutuskan)."""
        self._pull({LIST: listing([masukan_body(DL2, prepopulated=True), masukan_body(DL3, prepopulated=False),
                                   masukan_body("dddddddd-dddd-4ddd-8ddd-dddddddddddd")])})
        asal = {doc.aksatax_id[:2]: doc.asal_dokumen for doc in self.env["coretax.dokumen.lain"].search(
            [("aksatax_id", "in", [DL2, DL3, "dddddddd-dddd-4ddd-8ddd-dddddddddddd"])])}
        self.assertEqual(asal, {"bb": "prepopulated", "cc": "rekam", "dd": False})
        self._pull({LIST: listing([masukan_body("dddddddd-dddd-4ddd-8ddd-dddddddddddd", prepopulated=True)])})
        known = self.env["coretax.dokumen.lain"].search([("aksatax_id", "=", "dddddddd-dddd-4ddd-8ddd-dddddddddddd")])
        self.assertEqual(known.asal_dokumen, "prepopulated")

    def test_documents_recorded_in_odoo_are_self_recorded(self):
        self.assertEqual(self._masukan().asal_dokumen, "rekam")
        self.assertEqual(self._doc().asal_dokumen, "rekam")

    def test_upgrade_marks_documents_recorded_in_odoo(self):
        """Migrasi 1.22.0: dokumen yang dibuat/dikirim dari Odoo = rekaman sendiri; masukan hasil tarik tetap kosong
        (asalnya diisi saat ditarik lagi dari PajakMu)."""
        import glob
        import importlib.util
        import os

        self._pull({LIST: listing([masukan_body(DL2)])})
        pulled = self.env["coretax.dokumen.lain"].search([("aksatax_id", "=", DL2)])
        sent = self._masukan(nomor_dokumen="PIB-ODOO")
        sent.write({"state": "approved", "aksatax_id": DL3, "submitted_at": "2026-10-06 08:00:00"})
        draft = self._masukan(nomor_dokumen="PIB-DRAF")
        keluaran = self._doc()
        docs = pulled | sent | draft | keluaran
        self.env.flush_all()
        self.env.cr.execute("UPDATE coretax_dokumen_lain SET asal_dokumen = NULL WHERE id IN %s", [tuple(docs.ids)])
        [path] = glob.glob(os.path.join(os.path.dirname(__file__), "..", "migrations", "*.1.22.0", "post-migration.py"))
        spec = importlib.util.spec_from_file_location("coretax_integration_migration_1220", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, "20.0.1.21.0")
        self.env.invalidate_all()
        self.assertEqual([d.asal_dokumen for d in docs], [False, "rekam", "rekam", "rekam"])

    def test_upgrade_keeps_pulled_document_in_cancellation_unknown(self):
        """Dokumen tarikan yang sedang/ sudah dibatalkan tetap hasil tarik (asal belum diketahui), bukan rekaman sendiri."""
        import glob
        import importlib.util
        import os

        self._pull({LIST: listing([masukan_body(DL2), masukan_body(DL3)])})
        docs = self.env["coretax.dokumen.lain"].search([("aksatax_id", "in", [DL2, DL3])], order="aksatax_id")
        docs[0].state = "cancel_requested"
        docs[1].state = "cancelled"
        self.env.flush_all()
        self.env.cr.execute("UPDATE coretax_dokumen_lain SET asal_dokumen = NULL WHERE id IN %s", [tuple(docs.ids)])
        [path] = glob.glob(os.path.join(os.path.dirname(__file__), "..", "migrations", "*.1.22.0", "post-migration.py"))
        spec = importlib.util.spec_from_file_location("coretax_integration_migration_1220b", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, "20.0.1.21.0")
        self.env.invalidate_all()
        self.assertEqual(docs.mapped("asal_dokumen"), [False, False])

    def test_pull_skips_keluaran_rows(self):
        _fake, count = self._pull({LIST: listing([masukan_body(DL2, sisi="KELUARAN")])})
        self.assertEqual(count, 0)
        self.assertFalse(self.env["coretax.dokumen.lain"].search([("aksatax_id", "=", DL2)]))

    def test_pull_old_pajakmu_message(self):
        _fake, patcher = self._patch({})
        with patcher, self.assertRaisesRegex(UserError, "PajakMu versi terbaru"):
            self.env["coretax.dokumen.lain"]._pull_masukan(self.connection, masa=10, tahun=2026)

    @freeze_time("2026-10-25")
    def test_pull_wizard_defaults_and_reports_count(self):
        wizard = self.env["coretax.dokumen.lain.pull.wizard"].create({})
        self.assertEqual((wizard.masa, wizard.tahun), ("10", 2026))
        _fake, patcher = self._patch({LIST: listing([masukan_body(DL2)])})
        with patcher:
            result = wizard.action_pull()
        self.assertIn("1 dokumen lain masukan", result["params"]["message"])


@tagged("post_install", "-at_install")
class TestDokumenLainKredit(DokumenLainCommon):
    """Keputusan pengkreditan dokumen lain masukan dari Odoo."""

    def _approved(self, **vals):
        """Dokumen masukan hasil tarik prepopulated DJP yang sudah disetujui (yang bisa dikreditkan lewat API)."""
        doc = self._masukan(**vals)
        doc.write({"state": "approved", "aksatax_id": DL_ID, "asal_dokumen": "prepopulated"})
        return doc

    def _wizard(self, doc, **vals):
        return self.env["coretax.dokumen.lain.credit.wizard"].create({"dokumen_id": doc.id, **vals})

    def _confirm(self, wizard, answer):
        fake, patcher = self._patch({KREDIT: answer})
        with patcher:
            result = wizard.action_confirm()
        return fake, result

    def test_defaults_come_from_document_period(self):
        doc = self._approved()
        wizard = self._wizard(doc)
        self.assertEqual((wizard.status, wizard.masa_kredit, wizard.tahun_kredit), ("CREDITED", "10", 2026))

    def test_credit_posts_status_and_period_and_updates_document(self):
        doc = self._approved()
        body = masukan_body(DL_ID, statusKredit="CREDITED", masaKredit=11, tahunKredit=2026, kreditProses="PROSES")
        fake, result = self._confirm(self._wizard(doc, masa_kredit="11", tahun_kredit=2026), (202, body))
        post = fake.calls[0]
        self.assertEqual(post["json"], {"status": "CREDITED", "masaKredit": 11, "tahunKredit": 2026})
        self.assertTrue(post["headers"].get("Idempotency-Key"))
        self.assertEqual((doc.status_kredit, doc.masa_kredit, doc.tahun_kredit, doc.kredit_proses), ("CREDITED", 11, 2026, "PROSES"))
        self.assertEqual(result["type"], "ir.actions.act_window_close")

    def test_uncredited_needs_reason_of_three_characters_and_sends_it(self):
        doc = self._approved()
        fake, patcher = self._patch({KREDIT: (202, masukan_body(DL_ID, statusKredit="UNCREDITED"))})
        with patcher:
            with self.assertRaisesRegex(UserError, "Alasan"):
                self._wizard(doc, status="UNCREDITED", alasan="ab").action_confirm()
            self.assertFalse(fake.calls)
            self._wizard(doc, status="UNCREDITED", alasan="Bukan kegiatan usaha").action_confirm()
        self.assertEqual(fake.calls[0]["json"]["alasan"], "Bukan kegiatan usaha")
        self.assertEqual(doc.status_kredit, "UNCREDITED")

    def test_only_approved_masukan_can_be_credited(self):
        draft = self._masukan()
        with self.assertRaisesRegex(UserError, "disetujui DJP"):
            self._wizard(draft).action_confirm()
        keluaran = self._doc()
        keluaran.write({"state": "approved", "aksatax_id": DL_ID})
        with self.assertRaisesRegex(UserError, "masukan"):
            self._wizard(keluaran).action_confirm()

    def test_pajakmu_refusal_is_shown(self):
        doc = self._approved()
        refusal = dl_error(422, "DL_BUKAN_PREPOPULATED", "Pengkreditan hanya untuk dokumen lain hasil tarikan DJP.")
        _fake, patcher = self._patch({KREDIT: refusal})
        with patcher, self.assertRaisesRegex(UserError, "hasil tarikan DJP"):
            self._wizard(doc).action_confirm()

    def test_self_recorded_document_needs_no_credit_confirmation(self):
        """Dokumen masukan rekaman sendiri tidak dikonfirmasi lewat API (PajakMu menolaknya): Odoo menjelaskannya tanpa
        memanggil PajakMu; asal yang belum diketahui tetap dicoba."""
        doc = self._approved()
        doc.asal_dokumen = "rekam"
        with self.assertRaisesRegex(UserError, "tidak perlu dikonfirmasi"):
            doc.action_open_credit_wizard()
        fake, patcher = self._patch({KREDIT: (202, masukan_body(DL_ID, statusKredit="CREDITED"))})
        with patcher, self.assertRaisesRegex(UserError, "tidak perlu dikonfirmasi"):
            self._wizard(doc).action_confirm()
        self.assertFalse(fake.calls)
        doc.asal_dokumen = False
        self.assertEqual(doc.action_open_credit_wizard()["res_model"], "coretax.dokumen.lain.credit.wizard")

    def test_refusal_for_self_recorded_document_marks_it(self):
        """PajakMu menolak karena dokumennya rekaman sendiri: asalnya dicatat (tombol Pengkreditan hilang) dan
        penjelasannya tampil, bukan galat."""
        doc = self._approved()
        doc.asal_dokumen = False
        refusal = dl_error(409, "DL_KREDIT_HANYA_PREPOPULATED",
                           "Konfirmasi pengkreditan lewat API hanya untuk dokumen masukan hasil tarik prepopulated DJP.")
        _fake, result = self._confirm(self._wizard(doc), refusal)
        self.assertEqual(doc.asal_dokumen, "rekam")
        self.assertEqual(result["tag"], "display_notification")
        self.assertIn("tidak perlu dikonfirmasi", result["params"]["message"])
        self.assertIn("tidak perlu dikonfirmasi", doc.message_ids[0].body)

    def test_open_wizard_button_only_for_approved_masukan(self):
        doc = self._approved()
        action = doc.action_open_credit_wizard()
        self.assertEqual((action["res_model"], action["context"]["default_dokumen_id"]), ("coretax.dokumen.lain.credit.wizard", doc.id))
        with self.assertRaises(UserError):
            self._masukan(nomor_dokumen="PIB-2").action_open_credit_wizard()
