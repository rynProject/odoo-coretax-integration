from freezegun import freeze_time

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import CoretaxTestCommon, FakeResponse

SPT_ID = "0b6b3f4e-8d2a-4c1e-9f7a-2d5e6c7b8a90"
LIST = ("GET", "/spt-tahunan")
XLSX = b"PK\x03\x04 isian"


def tahunan(stage="KONSEP_SIAP", sid=SPT_ID, tahun=2025, **extra):
    return {"id": sid, "jnsSpt": "ICT_RCITR", "masaPajak": "0112", "tahunPajak": tahun, "bulanAwal": 1, "tahunMulai": tahun,
            "fgBut": False, "batasLapor": "2026-04-30", "pembetulan": 0, "stage": stage, "statusSpt": "Konsep:Created",
            "versiSpt": 3, "bolehEdit": True, "alasanBacaSaja": None, "perluKeputusanDasar": False, "kurangBayar": 1500000,
            "ntte": None, "tanggalBpe": None, "adaBpe": False, "adaSpt": True, "pesan": None, "submittedAt": None,
            "reportedAt": None, "updatedAt": "2026-12-08T03:00:00.000Z", "isianTersedia": True, "dasarStatus": "SESUAI", **extra}


@tagged("post_install", "-at_install")
class TestSptTahunan(CoretaxTestCommon):
    """SPT Tahunan PPh Badan dari PajakMu: buat, muat data awal, isi lewat Excel, cek konsep, unduh SPT/BPE. Tanpa kirim ke DJP."""

    @property
    def Spt(self):
        return self.env["coretax.spt.tahunan"]

    def _spt(self, **vals):
        return self.Spt.sudo().create({"company_id": self.connection.company_id.id, "aksatax_id": SPT_ID, "jns_spt": "ICT_RCITR",
                                       "masa_pajak": "0112", "tahun_pajak": 2025, "bulan_awal": 1, "tahun_mulai": 2025,
                                       "stage": "KONSEP_SIAP", "versi_spt": 3, "boleh_edit": True, **vals})

    def _sync(self, routes, tahun=2025):
        fake, patcher = self._patch(routes)
        with patcher:
            count = self.Spt._sync_year(self.connection, tahun)
        return fake, count

    # ── baca ──────────────────────────────────────────────────────────
    def test_sync_upserts_rows_and_passes_the_year(self):
        other = "1c6b3f4e-8d2a-4c1e-9f7a-2d5e6c7b8a91"
        fake, count = self._sync({LIST: (200, {"data": [tahunan(), tahunan("LAPOR", other, 2024, ntte="NTTE-1", adaBpe=True)]})})
        self.assertEqual(count, 2)
        self.assertEqual(fake.calls[0]["params"], {"tahun": 2025})
        rec = self.Spt.search([("aksatax_id", "=", SPT_ID)])
        self.assertEqual((rec.stage, rec.tahun_pajak, rec.versi_spt, rec.kurang_bayar, rec.boleh_edit, rec.dasar_status),
                         ("KONSEP_SIAP", 2025, 3, 1500000, True, "SESUAI"))
        self.assertEqual(rec.jns_spt, "ICT_RCITR")
        self.assertEqual(str(rec.batas_lapor), "2026-04-30")
        done = self.Spt.search([("aksatax_id", "=", other)])
        self.assertEqual((done.stage, done.ntte, done.ada_bpe), ("LAPOR", "NTTE-1", True))

    def test_sync_keeps_rows_missing_from_pajakmu_and_updates_existing(self):
        self._sync({LIST: (200, {"data": [tahunan()]})})
        self._sync({LIST: (200, {"data": [tahunan("DRAF", versiSpt=4)]})})
        self.assertEqual(len(self.Spt.search([("aksatax_id", "=", SPT_ID)])), 1)
        self.assertEqual(self.Spt.search([("aksatax_id", "=", SPT_ID)]).stage, "DRAF")
        self._sync({LIST: (200, {"data": []})})
        self.assertEqual(len(self.Spt.search([("aksatax_id", "=", SPT_ID)])), 1)

    def test_sync_without_year_sends_no_filter(self):
        fake, patcher = self._patch({LIST: (200, {"data": []})})
        with patcher:
            self.Spt._sync_year(self.connection, None)
        self.assertEqual(fake.calls[0]["params"], {})

    def test_old_pajakmu_message(self):
        _fake, patcher = self._patch({})
        with patcher, self.assertRaisesRegex(UserError, "PajakMu versi terbaru"):
            self.Spt._sync_year(self.connection, 2025)

    @freeze_time("2026-12-09")
    def test_sync_wizard_defaults_to_last_tax_year_and_reports(self):
        wizard = self.env["coretax.spt.tahunan.sync.wizard"].create({})
        self.assertEqual(wizard.tahun, 2025)
        _fake, patcher = self._patch({LIST: (200, {"data": [tahunan()]})})
        with patcher:
            result = wizard.action_sync()
        self.assertEqual(result["tag"], "display_notification")
        self.assertIn("1 SPT", result["params"]["message"])

    # ── buat ──────────────────────────────────────────────────────────
    @freeze_time("2026-12-09")
    def test_create_wizard_defaults(self):
        wizard = self.env["coretax.spt.tahunan.create.wizard"].create({})
        self.assertEqual((wizard.jns_spt, wizard.bulan_awal, wizard.tahun_mulai, wizard.fg_but), ("ICT_RCITR", "1", 2025, False))

    def test_create_wizard_posts_schema_body_and_opens_the_record(self):
        wizard = self.env["coretax.spt.tahunan.create.wizard"].create({"jns_spt": "ICT_DCITR", "bulan_awal": "4", "tahun_mulai": 2025, "fg_but": True})
        answer = (200, {"spt": tahunan("KONSEP_PROSES"), "ditautkan": False, "butBeda": False})
        fake, patcher = self._patch({("POST", "/spt-tahunan"): answer})
        with patcher:
            result = wizard.action_create()
        self.assertEqual(fake.calls[0]["json"], {"jnsSpt": "ICT_DCITR", "bulanAwal": 4, "tahunMulai": 2025, "fgBut": True})
        self.assertTrue(fake.calls[0]["headers"].get("Idempotency-Key"))
        rec = self.Spt.search([("aksatax_id", "=", SPT_ID)])
        self.assertEqual(rec.stage, "KONSEP_PROSES")
        self.assertEqual(result["tag"], "display_notification")
        target = result["params"]["next"]
        self.assertEqual((target["res_model"], target["res_id"]), ("coretax.spt.tahunan", rec.id))

    def test_create_wizard_notes_linked_existing_record(self):
        wizard = self.env["coretax.spt.tahunan.create.wizard"].create({})
        answer = (200, {"spt": tahunan("DRAF"), "ditautkan": True, "butBeda": True})
        _fake, patcher = self._patch({("POST", "/spt-tahunan"): answer})
        with patcher:
            result = wizard.action_create()
        self.assertIn("ditautkan", result["params"]["message"])
        self.assertIn("BUT", result["params"]["message"])

    def test_create_wizard_opens_the_spt_that_already_exists_in_pajakmu(self):
        """PajakMu: "SPT Tahunan Badan tahun pajak 2025 sudah dibuat" (409 SPT_TAHUNAN_SUDAH_ADA, details.id): SPT itu
        dibaca dari PajakMu lalu dibuka, juga bila belum ada di Odoo (mis. dibuat langsung di PajakMu)."""
        wizard = self.env["coretax.spt.tahunan.create.wizard"].create({})
        exists = (409, {"error": {"code": "SPT_TAHUNAN_SUDAH_ADA", "message": "SPT Tahunan Badan tahun pajak 2025 sudah "
                                  "dibuat. Buka SPT itu untuk melanjutkan.", "details": {"id": SPT_ID}}})
        fake, patcher = self._patch({("POST", "/spt-tahunan"): exists,
                                     ("GET", f"/spt-tahunan/{SPT_ID}"): (200, {"spt": tahunan("DRAF")})})
        with patcher:
            result = wizard.action_create()
        rec = self.Spt.search([("aksatax_id", "=", SPT_ID)])
        self.assertEqual(rec.stage, "DRAF")
        self.assertIn("sudah ada", result["params"]["message"])
        target = result["params"]["next"]
        self.assertEqual((target["res_model"], target["res_id"]), ("coretax.spt.tahunan", rec.id))

    def test_create_wizard_existing_spt_unreadable_is_a_readable_error(self):
        """SPT yang sudah ada di PajakMu tetapi bacaannya tidak membawa SPT: pesan yang bisa dibaca, bukan galat 500."""
        wizard = self.env["coretax.spt.tahunan.create.wizard"].create({})
        exists = (409, {"error": {"code": "SPT_TAHUNAN_SUDAH_ADA", "message": "SPT Tahunan Badan tahun pajak 2025 sudah "
                                  "dibuat. Buka SPT itu untuk melanjutkan.", "details": {"id": SPT_ID}}})
        for answer in ({}, {"spt": None}, {"spt": {"tahunPajak": 2025}}):
            with self.subTest(answer=answer):
                _fake, patcher = self._patch({("POST", "/spt-tahunan"): exists,
                                              ("GET", f"/spt-tahunan/{SPT_ID}"): (200, answer)})
                with patcher, self.assertRaisesRegex(UserError, "Baca dari PajakMu"):
                    wizard.action_create()

    def test_create_wizard_shows_pajakmu_refusal(self):
        wizard = self.env["coretax.spt.tahunan.create.wizard"].create({})
        refusal = (422, {"error": {"code": "SPT_TAHUNAN_BELUM_BERAKHIR", "message": "Tahun buku Januari–Desember 2026 belum berakhir."}})
        _fake, patcher = self._patch({("POST", "/spt-tahunan"): refusal})
        with patcher, self.assertRaisesRegex(UserError, "belum berakhir"):
            wizard.action_create()
        self.assertFalse(self.Spt.search([("aksatax_id", "=", SPT_ID)]))

    # ── segarkan, muat ────────────────────────────────────────────────
    def test_refresh_during_konsep_uses_cek_konsep(self):
        spt = self._spt(stage="KONSEP_PROSES")
        fake, patcher = self._patch({("POST", f"/spt-tahunan/{SPT_ID}/cek-konsep"): (200, {"spt": tahunan("KONSEP_SIAP")})})
        with patcher:
            spt.action_refresh()
        self.assertTrue(fake.calls[0]["headers"].get("Idempotency-Key"))
        self.assertEqual(spt.stage, "KONSEP_SIAP")

    def test_refresh_of_filed_spt_only_reads_the_detail(self):
        spt = self._spt(stage="TERKIRIM")
        fake, patcher = self._patch({("GET", f"/spt-tahunan/{SPT_ID}"): (200, {"spt": tahunan("LAPOR", ntte="NTTE-2", adaBpe=True)})})
        with patcher:
            spt.action_refresh()
        self.assertEqual([(c["method"], c["path"]) for c in fake.calls], [("GET", f"/spt-tahunan/{SPT_ID}")])
        self.assertEqual((spt.stage, spt.ntte, spt.ada_bpe), ("LAPOR", "NTTE-2", True))

    def test_refresh_shows_djp_message(self):
        spt = self._spt(stage="KONSEP_PROSES")
        answer = (200, {"spt": tahunan("KONSEP_GAGAL", pesan="DJP: konsep gagal dibuat")})
        _fake, patcher = self._patch({("POST", f"/spt-tahunan/{SPT_ID}/cek-konsep"): answer})
        with patcher:
            spt.action_refresh()
        self.assertEqual((spt.stage, spt.pesan), ("KONSEP_GAGAL", "DJP: konsep gagal dibuat"))

    def test_load_initial_data_only_when_konsep_ready(self):
        spt = self._spt(stage="KONSEP_PROSES")
        with self.assertRaisesRegex(UserError, "konsep"):
            spt.action_load()
        spt.write({"stage": "KONSEP_SIAP"})
        fake, patcher = self._patch({("POST", f"/spt-tahunan/{SPT_ID}/muat"): (200, {"spt": tahunan("DRAF", versiSpt=5)})})
        with patcher:
            spt.action_load()
        self.assertTrue(fake.calls[0]["headers"].get("Idempotency-Key"))
        self.assertEqual((spt.stage, spt.versi_spt), ("DRAF", 5))

    # ── Excel ─────────────────────────────────────────────────────────
    def test_template_download_stores_the_xlsx(self):
        spt = self._spt(stage="DRAF")
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        xlsx = FakeResponse(200, raw=XLSX, headers={"Content-Type": mime})
        _fake, patcher = self._patch({("GET", f"/spt-tahunan/{SPT_ID}/templat.xlsx"): xlsx})
        with patcher:
            action = spt.action_download_template()
        self.assertEqual(action["type"], "ir.actions.act_url")
        attachment = self.env["ir.attachment"].search([("res_model", "=", "coretax.spt.tahunan"), ("res_id", "=", spt.id)])
        self.assertEqual((bytes(attachment.raw), attachment.name.startswith("Templat")), (XLSX, True))

    def test_template_rejects_a_non_xlsx_answer(self):
        spt = self._spt(stage="DRAF")
        html = FakeResponse(200, raw=b"<html>error</html>", headers={"Content-Type": "text/html"})
        _fake, patcher = self._patch({("GET", f"/spt-tahunan/{SPT_ID}/templat.xlsx"): html})
        with patcher, self.assertRaisesRegex(UserError, "bukan berkas Excel"):
            spt.action_download_template()

    def _import(self, spt, content=XLSX, filename="isian.xlsx", answer=None):
        import base64
        wizard = self.env["coretax.spt.tahunan.import.wizard"].create({
            "spt_id": spt.id, "file": base64.b64encode(content).decode() if content else False, "filename": filename})
        answer = answer or (200, {"kiriman": 2, "versiSpt": 5, "ringkasan": ["INDUK-1", "L1A"], "gagal": None, "tidakTerbaca": []})
        fake, patcher = self._patch({("POST", f"/spt-tahunan/{SPT_ID}/impor"): answer,
                                     ("GET", f"/spt-tahunan/{SPT_ID}"): (200, {"spt": tahunan("DRAF", versiSpt=5)})})
        with patcher:
            result = wizard.action_import()
        return fake, result

    def test_import_sends_multipart_with_the_row_version(self):
        spt = self._spt(stage="DRAF")
        fake, result = self._import(spt)
        call = fake.calls[0]
        self.assertEqual(call["form"], {"versiSpt": "3"})
        name, content, mime = call["files"]["file"]
        self.assertEqual((name, content), ("isian.xlsx", XLSX))
        self.assertIn("spreadsheetml", mime)
        self.assertTrue(call["headers"].get("Idempotency-Key"))
        self.assertNotIn("Content-Type", call["headers"])  # requests menyusun batas multipart sendiri
        self.assertEqual((spt.stage, spt.versi_spt), ("DRAF", 5))
        self.assertEqual(result["params"]["type"], "success")
        self.assertIn("2 lembar", result["params"]["message"])

    def test_import_failed_sheet_is_a_sticky_warning(self):
        spt = self._spt(stage="DRAF")
        answer = (200, {"kiriman": 1, "versiSpt": 4, "ringkasan": ["INDUK-1"], "gagal": {"lembar": "L4A", "pesan": "Kolom Nilai harus angka"},
                        "tidakTerbaca": [{"lembar": "L2", "sel": 3}]})
        _fake, result = self._import(spt, answer=answer)
        self.assertEqual((result["params"]["type"], result["params"]["sticky"]), ("warning", True))
        self.assertIn("L4A", result["params"]["message"])
        self.assertIn("Kolom Nilai harus angka", result["params"]["message"])
        self.assertIn("3 sel", result["params"]["message"])

    def test_import_lists_the_sheets_that_were_not_sent(self):
        spt = self._spt(stage="DRAF")
        answer = (200, {"kiriman": 1, "versiSpt": 4, "ringkasan": ["induk 5 kunci", "L1A: dilewati, sektor usaha belum dipilih",
                                                                    "L2: 3 sel tidak terbaca, dilewati"],
                        "gagal": None, "tidakTerbaca": [{"lembar": "L2", "sel": 3}]})
        _fake, result = self._import(spt, answer=answer)
        message = result["params"]["message"]
        self.assertEqual((result["params"]["type"], result["params"]["sticky"]), ("warning", True))
        self.assertIn("induk 5 kunci", message)
        self.assertIn("L1A: dilewati, sektor usaha belum dipilih", message)
        self.assertEqual(message.count("3 sel"), 1)  # sel tidak terbaca dihitung sekali

    def test_import_that_sent_nothing_is_not_a_success(self):
        spt = self._spt(stage="DRAF")
        answer = (200, {"kiriman": 0, "versiSpt": 3, "ringkasan": [], "gagal": None, "tidakTerbaca": []})
        _fake, result = self._import(spt, answer=answer)
        self.assertEqual((result["params"]["type"], result["params"]["sticky"]), ("warning", True))
        self.assertIn("Tidak ada lembar", result["params"]["message"])

    def test_failed_import_warns_that_reimporting_doubles_table_rows(self):
        spt = self._spt(stage="DRAF")
        answer = (200, {"kiriman": 1, "versiSpt": 4, "ringkasan": ["induk 5 kunci"],
                        "gagal": {"lembar": "L4A", "pesan": "Kolom Nilai harus angka"}, "tidakTerbaca": []})
        _fake, result = self._import(spt, answer=answer)
        self.assertIn("dua kali", result["params"]["message"])

    def test_import_waits_longer_than_a_normal_call(self):
        spt = self._spt(stage="DRAF")
        fake, _result = self._import(spt)
        self.assertEqual(fake.calls[0]["timeout"], 180)

    def test_import_timeout_says_it_may_still_be_running(self):
        import base64
        from unittest.mock import patch

        import requests
        spt = self._spt(stage="DRAF")
        wizard = self.env["coretax.spt.tahunan.import.wizard"].create({
            "spt_id": spt.id, "file": base64.b64encode(XLSX).decode(), "filename": "isian.xlsx"})
        with patch("requests.Session.request", side_effect=requests.Timeout("lambat")), \
                self.assertRaisesRegex(UserError, "mungkin masih berjalan"):
            wizard.action_import()

    def test_import_rejects_bad_files_before_any_call(self):
        spt = self._spt(stage="DRAF")
        for content, filename, pattern in ((b"", "isian.xlsx", "Pilih berkas"), (b"%PDF-1.4", "isian.pdf", "xlsx"),
                                           (b"bukan zip", "isian.xlsx", "Excel"), (XLSX + b"0" * (10 * 1024 * 1024), "isian.xlsx", "10 MB")):
            with self.subTest(filename=filename, size=len(content)):
                fake, patcher = self._patch({})
                import base64
                wizard = self.env["coretax.spt.tahunan.import.wizard"].create({
                    "spt_id": spt.id, "file": base64.b64encode(content).decode() if content else False, "filename": filename})
                with patcher, self.assertRaisesRegex(UserError, pattern):
                    wizard.action_import()
                self.assertEqual(fake.calls, [])

    def test_import_is_blocked_while_the_form_is_read_only(self):
        spt = self._spt(stage="KONSEP_SIAP", boleh_edit=False, alasan_baca_saja="KEPUTUSAN_DASAR")
        with self.assertRaisesRegex(UserError, "belum bisa diubah"):
            spt.action_open_import()
        filed = self._spt(aksatax_id="2c6b3f4e-8d2a-4c1e-9f7a-2d5e6c7b8a92", stage="TERKIRIM")
        with self.assertRaisesRegex(UserError, "belum bisa diubah"):
            filed.action_open_import()

    def test_import_opens_the_wizard_for_an_editable_row(self):
        spt = self._spt(stage="DRAF")
        action = spt.action_open_import()
        self.assertEqual((action["res_model"], action["context"]["default_spt_id"]), ("coretax.spt.tahunan.import.wizard", spt.id))

    def test_log_never_holds_the_file_content(self):
        spt = self._spt(stage="DRAF")
        self._import(spt, content=XLSX + b" RAHASIA-ISIAN")
        logs = self.env["coretax.log"].sudo().search([("path", "like", "/impor")])
        self.assertTrue(logs)
        for log in logs:
            self.assertNotIn("RAHASIA-ISIAN", (log.payload or "") + (log.response or ""))
        self.assertIn("isian.xlsx", logs[0].payload)

    # ── dokumen ───────────────────────────────────────────────────────
    def test_download_spt_pdf(self):
        spt = self._spt(stage="DRAF")
        pdf = FakeResponse(200, raw=b"%PDF-1.4 spt", headers={"Content-Type": "application/pdf"})
        _fake, patcher = self._patch({("GET", f"/spt-tahunan/{SPT_ID}/dokumen/spt"): pdf})
        with patcher:
            action = spt.action_download_spt()
        self.assertEqual(action["type"], "ir.actions.act_url")
        attachment = self.env["ir.attachment"].search([("res_model", "=", "coretax.spt.tahunan"), ("res_id", "=", spt.id)])
        self.assertEqual((bytes(attachment.raw), attachment.name.startswith("SPT")), (b"%PDF-1.4 spt", True))

    def test_download_bpe_needs_a_reported_spt(self):
        spt = self._spt(stage="TERKIRIM", ada_bpe=False)
        with self.assertRaisesRegex(UserError, "BPE"):
            spt.action_download_bpe()

    def test_download_shows_pajakmu_refusal_and_rejects_non_pdf(self):
        spt = self._spt(stage="DRAF")
        refusal = (409, {"error": {"code": "DOKUMEN_BELUM_ADA", "message": "Dokumen SPT belum tersedia dari DJP."}})
        _fake, patcher = self._patch({("GET", f"/spt-tahunan/{SPT_ID}/dokumen/spt"): refusal})
        with patcher, self.assertRaisesRegex(UserError, "belum tersedia dari DJP"):
            spt.action_download_spt()
        html = FakeResponse(200, raw=b"<html>x</html>", headers={"Content-Type": "text/html"})
        _fake, patcher = self._patch({("GET", f"/spt-tahunan/{SPT_ID}/dokumen/spt"): html})
        with patcher, self.assertRaisesRegex(UserError, "bukan PDF"):
            spt.action_download_spt()

    # ── batas ─────────────────────────────────────────────────────────
    def test_nik_and_passphrase_never_reach_odoo(self):
        """Kirim ke DJP lewat PajakMu: penandatangan dipilih dari daftar, NIK dan passphrase tidak pernah disimpan di Odoo."""
        for model in ("coretax.spt.tahunan", "coretax.spt.tahunan.signer", "coretax.spt.tahunan.send.wizard"):
            self.assertFalse([f for f in self.env[model]._fields if "nik" in f or "passphrase" in f], model)
        arch = self.Spt.get_view(view_type="form")["arch"].lower()
        self.assertNotIn('name="passphrase"', arch)

    def test_company_rule_isolates(self):
        other = self.env["res.company"].create({"name": "Perusahaan Lain"})
        self.Spt.sudo().create({"company_id": other.id, "aksatax_id": "3c6b3f4e-8d2a-4c1e-9f7a-2d5e6c7b8a93", "jns_spt": "ICT_RCITR",
                                "masa_pajak": "0112", "tahun_pajak": 2025})
        mine = self._spt()
        user = self.env["res.users"].create({
            "name": "tahunan", "login": "tahunan_user", "company_id": mine.company_id.id, "company_ids": [(6, 0, mine.company_id.ids)],
            "groups_id": [(6, 0, (self.env.ref("coretax_integration.group_coretax_user") | self.env.ref("base.group_user")).ids)]})
        self.assertEqual(self.Spt.with_user(user).search([]), mine)


@tagged("post_install", "-at_install")
class TestYearDisplay(CoretaxTestCommon):
    """Tahun dan versi tampil polos ("2026"), bukan dengan pemisah ribuan ("2.026")."""

    FIELDS = {"tahun", "tahun_pajak", "tahun_kredit", "tahun_mulai", "versi_spt"}
    MODELS = ("coretax.spt", "coretax.spt.tahunan", "coretax.faktur.masukan", "coretax.dokumen.lain",
              "coretax.spt.sync.wizard", "coretax.spt.tahunan.create.wizard", "coretax.spt.tahunan.sync.wizard",
              "coretax.faktur.masukan.sync.wizard", "coretax.faktur.masukan.decision.wizard",
              "coretax.dokumen.lain.credit.wizard", "coretax.dokumen.lain.pull.wizard")

    def test_year_fields_have_no_thousands_separator(self):
        from lxml import etree
        checked, bad = 0, []
        for model in self.MODELS:
            for view_type in ("form", "list"):
                try:
                    arch = self.env[model].get_view(view_type=view_type)["arch"]
                except ValueError:
                    continue
                for node in etree.fromstring(arch).xpath("//field"):
                    if node.get("name") not in self.FIELDS or node.get("invisible") == "True":
                        continue
                    checked += 1
                    if "'enable_formatting': False" not in (node.get("options") or "").replace('"', "'").replace("false", "False"):
                        bad.append(f"{model}/{view_type}: {node.get('name')}")
        self.assertGreater(checked, 10)
        self.assertEqual(bad, [])
