from unittest.mock import patch

import psycopg2.errors
from freezegun import freeze_time

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import CP_ID, FAKTUR_ID, CoretaxTestCommon, FakeResponse, faktur_body

OTHER_ID = "44444444-4444-4444-8444-444444444444"


@tagged("post_install", "-at_install", "post_install_l10n")
class TestCoretaxFlow(CoretaxTestCommon):

    def test_payload_uses_odoo_efaktur_lines(self):
        move = self._invoice()
        payload = move._coretax_payload(CP_ID)
        self.assertEqual(payload["counterpartyId"], CP_ID)
        self.assertEqual(payload["kdJenisTransaksi"], "04")
        self.assertEqual(payload["tanggalFaktur"], "2026-10-01")
        self.assertEqual(payload["referensi"], move.name)
        [item] = payload["items"]
        self.assertEqual(item["hargaSatuan"], 50000.0)
        self.assertEqual(item["jumlahBarang"], 2.0)
        self.assertEqual(item["diskon"], 10000.0, "diskon PajakMu dalam rupiah, bukan persen")
        self.assertEqual(len(item["kodeObjek"]), 6)
        self.assertEqual(item["kodeSatuan"], "UM.0018", "kode satuan Coretax dikirim eksplisit")
        # DPP nilai lain Odoo (OtherTaxBase 11/12 x 90.000) dikirim, agar PPN PajakMu = PPN Odoo
        self.assertIs(item["cekDppLain"], True)
        self.assertEqual(item["dppNilaiLain"], 82500.0)

    def test_payload_marks_service_line_as_jasa(self):
        """TC-06: baris produk jasa dikirim sebagai JASA, bukan semuanya BARANG."""
        service = self.env["product.product"].create({"name": "Jasa Konsultasi", "type": "service", "sale_ok": True})
        taxes = [(6, 0, self.tax_sale_a.ids)]
        move = self._invoice(invoice_line_ids=[
            (0, 0, {"product_id": self.product_a.id, "quantity": 1, "price_unit": 10000, "tax_ids": taxes}),
            (0, 0, {"product_id": service.id, "quantity": 1, "price_unit": 20000, "tax_ids": taxes}),
        ])
        items = move._coretax_payload(CP_ID)["items"]
        self.assertEqual([item["jenis"] for item in items], ["BARANG", "JASA"])

    def test_send_flow_auto_matches_partner_and_submits(self):
        move = self._invoice()
        self.assertTrue(move.coretax_can_send)
        fake, patcher = self._patch({
            ("GET", "/lawan-transaksi"): (200, {"data": [{"id": CP_ID, "jenisId": "NPWP", "npwp": "1234567890123457",
                                                         "nama": "PT Pelanggan", "vswpStatus": "AKTIF"}]}),
            ("POST", "/faktur"): (201, faktur_body()),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED", "attempt": 1}),
        })
        with patcher:
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
        self.assertEqual(faktur.state, "submitted")
        self.assertEqual(faktur.aksatax_id, FAKTUR_ID)
        self.assertEqual(move.coretax_state, "submitted")
        self.assertEqual(self.partner_a.with_company(move.company_id).coretax_counterparty_id, CP_ID)
        post_calls = [c for c in fake.calls if c["method"] == "POST"]
        self.assertTrue(all(c["headers"].get("Idempotency-Key") for c in post_calls))
        self.assertTrue(fake.calls[0]["headers"]["Authorization"].startswith("Bearer ak_test_"))
        self.assertFalse(move.coretax_can_send, "faktur yang sedang diproses tidak dikirim lagi")
        with self.assertRaises(UserError):
            move.button_draft()
        self.assertTrue(self.env["coretax.log"].search_count([("connection_id", "=", self.connection.id)]) >= 3)

    def test_event_approved_updates_invoice(self):
        move = self._invoice()
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        fake, patcher = self._patch({
            ("POST", "/faktur"): (201, faktur_body()),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"}),
            ("GET", f"/faktur/{FAKTUR_ID}"): (200, faktur_body("APPROVED", nomorFaktur="0400260000000001",
                                                               kodeApproval="APPR-1", tanggalApproval="2026-10-01T03:00:00Z")),
            ("GET", "/events"): (200, {"data": [
                {"id": "evt_7", "sequence": 7, "type": "faktur.approved", "object": {"type": "faktur", "id": FAKTUR_ID},
                 "data": {"id": FAKTUR_ID, "nomor": "0400260000000001", "status": "APPROVED"}},
                {"id": "evt_8", "sequence": 8, "type": "faktur.approved", "object": {"type": "faktur", "id": "lain"},
                 "data": {"id": "lain", "status": "APPROVED"}},
            ], "next_after": 8, "has_more": False}),
        })
        with patcher:
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
            summary = self.connection._sync()
        self.assertEqual(summary["events"], 2)
        self.assertEqual(self.connection.event_cursor, 8)
        self.assertEqual(faktur.state, "approved")
        self.assertEqual(faktur.nomor_faktur, "0400260000000001")
        self.assertEqual(faktur.kode_approval, "APPR-1")
        self.assertEqual(move.coretax_nomor_faktur, "0400260000000001")

    def test_validation_error_is_readable(self):
        move = self._invoice()
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        _fake, patcher = self._patch({
            ("POST", "/faktur"): (422, {"error": {"code": "VALIDATION", "message": "Data tidak valid",
                                                  "details": [{"path": ["items", 0, "kodeObjek"], "message": "Kode objek wajib 6 digit"}]}}),
        })
        with patcher:
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
        self.assertEqual(faktur.state, "error")
        self.assertTrue(faktur.attention)
        self.assertIn("Kode objek wajib 6 digit", faktur.last_error)
        self.assertTrue(move.coretax_can_send, "faktur yang gagal boleh dikirim ulang")

    def test_unknown_customer_gets_instructions_when_auto_register_off(self):
        self.connection.auto_register_partner = False
        move = self._invoice()
        _fake, patcher = self._patch({("GET", "/lawan-transaksi"): (200, {"data": []})})
        with patcher:
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
        self.assertEqual(faktur.state, "error")
        self.assertIn("Lawan Transaksi", faktur.last_error)

    def test_check_blocks_unsupported_transaction_code(self):
        move = self._invoice()
        move.l10n_id_kode_transaksi = "10"
        with patch("odoo.addons.coretax_integration.models.account_move.SUPPORTED_TRX_CODES",
                   {"01", "02", "03", "04", "05", "06", "07", "08", "09"}):
            levels = [level for level, _msg in move._coretax_check(self.connection)]
            self.assertIn("error", levels)
            with self.assertRaises(UserError):
                move._coretax_create_faktur(connection=self.connection)

    def test_send_wizard_reports_results(self):
        move = self._invoice()
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        wizard = self.env["coretax.send.wizard"].with_context(default_move_ids=[(6, 0, move.ids)]).create({})
        self.assertEqual(wizard.line_ids.level, "ok")
        _fake, patcher = self._patch({
            ("POST", "/faktur"): (201, faktur_body()),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            wizard.action_send()
        self.assertEqual(wizard.step, "done")
        self.assertEqual(wizard.line_ids.result, "sent")
        self.assertEqual(wizard.sent_count, 1)

    # ── koneksi milik perusahaan faktur (A1) ──────────────────────────
    def test_send_wizard_uses_connection_of_invoice_company(self):
        """Wizard memeriksa dan mengirim memakai koneksi PajakMu perusahaan faktur, bukan perusahaan aktif."""
        data = self.setup_company_data("PT Cabang Uji")  # Odoo 16: belum ada setup_other_company
        company = data["company"]
        move = self.env["account.move"].with_company(company).create({
            "move_type": "out_invoice", "partner_id": self.partner_a.id, "invoice_date": "2026-10-01",
            "invoice_line_ids": [(0, 0, {"product_id": self.product_a.id, "quantity": 2, "price_unit": 50000,
                                         "tax_ids": [(6, 0, data["default_tax_sale"].ids)]})],
        })
        move.action_post()
        self.partner_a.with_company(company).coretax_counterparty_id = CP_ID
        Wizard = self.env["coretax.send.wizard"].with_context(
            allowed_company_ids=[self.env.company.id, company.id], default_move_ids=[(6, 0, move.ids)])
        self.assertNotEqual(Wizard.env.company, company)

        wizard = Wizard.create({})
        self.assertEqual(wizard.line_ids.level, "error", "perusahaan faktur belum punya koneksi PajakMu")
        self.assertIn("PT Cabang Uji", wizard.line_ids.messages)
        self.assertFalse(wizard.connection_ready)
        self.assertIn("PT Cabang Uji", wizard.connection_message)
        _fake, patcher = self._patch({})
        with patcher, self.assertRaisesRegex(UserError, "PT Cabang Uji"):
            move._coretax_create_faktur(connection=self.connection)
        self.assertFalse(move.coretax_faktur_id)

        key = "ak_test_" + "c" * 32
        Wizard.env["coretax.connection"].create({"company_id": company.id, "base_url": "https://aksatax.test",
                                                 "api_key": key})
        wizard = Wizard.create({})
        self.assertEqual(wizard.line_ids.level, "ok", wizard.line_ids.messages)
        self.assertTrue(wizard.connection_ready)
        fake, patcher = self._patch({
            ("POST", "/faktur"): (201, faktur_body()),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            wizard.action_send()
        self.assertEqual(wizard.line_ids.result, "sent", wizard.line_ids.result_message)
        self.assertTrue(fake.calls)
        self.assertTrue(all(call["headers"]["Authorization"] == f"Bearer {key}" for call in fake.calls))

    # ── DPP nilai lain & total PajakMu (A3) ───────────────────────────
    def test_payload_sends_dpp_nilai_lain_only_when_it_differs(self):
        """Seperti XML Coretax Odoo: baris non-mewah DPP nilai lain 11/12; baris mewah DPP nilai lain = DPP. Kode 01
        tidak pernah membawa DPP nilai lain: DJP menolak "[ERR_GOODS_SERVICES_OTHER_TAX_BASE_CHECK_NOT_ALLOWED]
        ObjekFaktur:CekDppLain should be False" (sandbox, 12 Des 2026)."""
        move = self._invoice()
        move.l10n_id_kode_transaksi = "01"
        [item] = move._coretax_payload(CP_ID)["items"]
        self.assertNotIn("cekDppLain", item)
        self.assertNotIn("dppNilaiLain", item)
        luxury = self._chart_ref("tax_ST3")
        move = self._invoice(invoice_line_ids=[(0, 0, {"product_id": self.product_a.id, "quantity": 1,
                                                       "price_unit": 100000, "tax_ids": [(6, 0, luxury.ids)]})])
        move.l10n_id_kode_transaksi = "01"
        [item] = move._coretax_payload(CP_ID)["items"]
        self.assertNotIn("cekDppLain", item)
        self.assertNotIn("dppNilaiLain", item)
        # kode 04: PajakMu selalu memakai DPP nilai lain (bawaan 11/12), jadi nilai Odoo dikirim
        move.l10n_id_kode_transaksi = "04"
        [item] = move._coretax_payload(CP_ID)["items"]
        self.assertEqual((item["cekDppLain"], item["dppNilaiLain"]), (True, 100000.0))

    def test_code_01_with_non_luxury_tax_is_not_sendable(self):
        """Kode 01 = DPP penuh (PPN 12% x harga jual); pajak non-mewah Odoo memakai DPP nilai lain 11/12 (PPN 11%).
        DJP menolak DPP nilai lain pada kode 01, dan tanpa itu PPN e-Faktur berbeda dengan Odoo: ditahan di
        pemeriksaan dengan saran kode 04."""
        move = self._invoice()
        move.l10n_id_kode_transaksi = "01"
        errors = [message for level, message in move._coretax_check() if level == "error"]
        self.assertTrue(any("kode transaksi 01" in message.lower() and "04" in message for message in errors), errors)
        move.l10n_id_kode_transaksi = "04"
        self.assertFalse([m for level, m in move._coretax_check() if level == "error" and "kode transaksi 01" in m.lower()])
        luxury = self._chart_ref("tax_ST3")
        move = self._invoice(invoice_line_ids=[(0, 0, {"product_id": self.product_a.id, "quantity": 1,
                                                       "price_unit": 100000, "tax_ids": [(6, 0, luxury.ids)]})])
        move.l10n_id_kode_transaksi = "01"
        self.assertFalse([m for level, m in move._coretax_check() if level == "error" and "kode transaksi 01" in m.lower()])

    def test_send_when_pajakmu_totals_match_odoo(self):
        move = self._invoice()  # DPP 90.000, DPP nilai lain 82.500, PPN 9.900
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        fake, patcher = self._patch({
            ("POST", "/faktur"): (201, faktur_body()),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
        self.assertEqual(faktur.state, "submitted", faktur.last_error)
        self.assertEqual((faktur.total_dpp_nilai_lain, faktur.total_ppn), (82500, 9900))
        self.assertTrue([call for call in fake.calls if call["path"].endswith("/kirim")])

    def test_send_stops_when_pajakmu_totals_differ(self):
        """Total PajakMu dibandingkan dengan Odoo sebelum dikirim ke DJP: bila berbeda, tidak dikirim dan draft
        PajakMu tetap tertaut dengan keterangan yang bisa dibaca."""
        move = self._invoice()
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        fake, patcher = self._patch({
            ("POST", "/faktur"): (201, faktur_body(totalDpp=90000, totalDppNilaiLain=90000, totalPpn=10800)),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
        self.assertFalse([call for call in fake.calls if call["path"].endswith("/kirim")], "tidak dikirim ke DJP")
        self.assertEqual((faktur.state, faktur.aksatax_id), ("draft", FAKTUR_ID))
        self.assertEqual(move.coretax_faktur_id, faktur)
        self.assertTrue(faktur.attention)
        for amount in ("Rp 10.800", "Rp 9.900", "Rp 90.000", "Rp 82.500"):
            self.assertIn(amount, faktur.last_error)

    def test_kode_01_non_luxury_is_blocked_and_never_sends_dpp_nilai_lain(self):
        """Kasus staging Odoo 19: kode 01, pajak "12% (Non-Luxury Good)" (tarif 11, grup non-mewah), DPP 12.000.000,
        PPN dibukukan 1.320.000. DJP menolak DPP nilai lain pada kode 01 ("CekDppLain should be False", sandbox
        12 Des 2026) dan tanpa itu PPN e-Faktur 1.440.000: ditahan di pemeriksaan dengan saran kode 04. Bila tetap
        dibuat langsung (tanpa wizard), tetap ditolak sebelum memanggil PajakMu."""
        # tax_ST1 bawaan (tarif 11); di uji ini tax_sale_a = tax_ST1 yang tarifnya diubah ke 12, jadi disalin
        tax = self._chart_ref("tax_ST1").copy({"name": "12% (Non-Luxury Good) staging", "amount": 11.0})
        self.assertEqual(tax.tax_group_id, self._chart_ref("l10n_id_tax_group_non_luxury_goods"))

        def invoice():
            move = self._invoice(invoice_line_ids=[(0, 0, {"product_id": self.product_a.id, "quantity": 1,
                                                           "price_unit": 12_000_000, "tax_ids": [(6, 0, tax.ids)]})])
            move.l10n_id_kode_transaksi = "01"
            return move

        move = invoice()
        self.assertEqual(move.amount_tax, 1_320_000)
        [item] = move._coretax_payload(CP_ID)["items"]
        self.assertNotIn("cekDppLain", item)
        self.assertNotIn("dppNilaiLain", item)
        errors = [message for level, message in move._coretax_check() if level == "error"]
        self.assertTrue(any("kode transaksi 01" in message.lower() and "04" in message for message in errors), errors)
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID

        fake, patcher = self._patch({})
        with patcher, self.assertRaisesRegex(UserError, "Kode transaksi 01"):
            move._coretax_create_faktur(mode="send", connection=self.connection)
        self.assertEqual(fake.calls, [], "tidak ada yang dikirim ke PajakMu")

    def test_total_check_uses_ppn_12_for_luxury_and_zero_rated_lines(self):
        """Odoo 16: penyusun e-Faktur menaruh PPN 12% barang mewah di STLG (PPN 0), memberi PPN 0 untuk grup 0%, dan
        DPP nilai lain 11/12 untuk barang mewah kode 04. Seperti Odoo 17, PPN Odoo untuk cek total adalah 12% x DPP
        nilai lain dan barang mewah memakai DPP nilai lain = DPP, jadi faktur barang mewah dan kode 07 tidak diblok."""
        luxury, zero = self._chart_ref("tax_ST3"), self._chart_ref("tax_ST0")
        self.partner_a.with_company(self.company_data["company"]).coretax_counterparty_id = CP_ID
        for index, (tax, code) in enumerate([(luxury, "01"), (luxury, "04"), (zero, "07")]):
            with self.subTest(tax=tax.name, code=code):
                move = self._invoice(invoice_line_ids=[(0, 0, {"product_id": self.product_a.id, "quantity": 1,
                                                               "price_unit": 100_000, "tax_ids": [(6, 0, tax.ids)]})])
                move.l10n_id_kode_transaksi = code
                if code == "07":
                    move.l10n_id_coretax_add_info_07 = "TD.00505"
                [(_line, val)] = move._coretax_efaktur_lines()
                self.assertEqual((float(val["OtherTaxBase"]), float(val["VAT"])), (100_000, 12_000))
                faktur_id = f"11111111-1111-4111-8111-00000000000{index}"
                _fake, patcher = self._patch({
                    ("POST", "/faktur"): (201, faktur_body(id=faktur_id)),
                    ("POST", f"/faktur/{faktur_id}/kirim"): (202, {"id": faktur_id, "status": "SUBMITTED"}),
                })
                with patcher:
                    faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
                self.assertEqual(faktur.state, "submitted", faktur.last_error)
                self.assertEqual(faktur.total_ppn, 12_000)

    def test_send_wizard_reports_total_mismatch(self):
        move = self._invoice()
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        wizard = self.env["coretax.send.wizard"].with_context(default_move_ids=[(6, 0, move.ids)]).create({})
        _fake, patcher = self._patch({("POST", "/faktur"): (201, faktur_body(totalPpn=10800))})
        with patcher:
            wizard.action_send()
        self.assertEqual(wizard.line_ids.result, "failed")
        self.assertIn("Rp 10.800", wizard.line_ids.result_message)

    # ── kirim otomatis lewat antrean, di luar transaksi posting (A7) ──
    def _run_send_cron(self):
        # cron kirim otomatis menyimpan per faktur lewat ir.cron._commit_progress; commit dilarang di dalam uji
        with patch.object(type(self.env["ir.cron"]), "_commit_progress", return_value=float("inf")) as commit:
            self.env["account.move"]._cron_coretax_send_queued()
        return commit

    def test_auto_send_runs_in_cron_after_posting(self):
        self.connection.auto_mode = "send"
        self.partner_a.with_company(self.company_data["company"]).coretax_counterparty_id = CP_ID
        fake, patcher = self._patch({
            ("POST", "/faktur"): (201, faktur_body()),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"}),
        })
        cron = self.env.ref("coretax_integration.ir_cron_coretax_send")
        with patcher, patch.object(type(cron), "_trigger", autospec=True) as trigger:
            move = self._invoice()
        self.assertEqual(fake.calls, [], "posting tidak menghubungi PajakMu")
        self.assertTrue(move.coretax_send_queued)
        self.assertFalse(move.coretax_faktur_id)
        # Odoo 16: account_edi juga memicu cron-nya sendiri saat faktur diposting
        self.assertEqual([call.args[0] for call in trigger.call_args_list if call.args[0] == cron], [cron])
        with patcher:
            commit = self._run_send_cron()
        self.assertEqual(commit.call_count, 1, "disimpan per faktur")
        self.assertFalse(move.coretax_send_queued)
        self.assertEqual(move.coretax_state, "submitted")
        self.assertEqual([c["path"] for c in fake.calls], ["/faktur", f"/faktur/{FAKTUR_ID}/kirim"])

    def test_reset_or_cancel_removes_invoice_from_send_queue(self):
        self.connection.auto_mode = "draft"
        for action in ("button_draft", "button_cancel"):
            with patch.object(type(self.env["ir.cron"]), "_trigger"):
                move = self._invoice()
            self.assertTrue(move.coretax_send_queued)
            getattr(move, action)()
            self.assertFalse(move.coretax_send_queued, action)
        fake, patcher = self._patch({})
        with patcher:
            self._run_send_cron()
        self.assertEqual(fake.calls, [])

    def test_auto_send_unexpected_error_is_recorded_on_invoice(self):
        self.connection.auto_mode = "send"
        with patch.object(type(self.env["ir.cron"]), "_trigger"):
            move = self._invoice()
        with patch.object(type(move), "_coretax_create_faktur", side_effect=RuntimeError("soket tertutup")), \
                mute_logger("odoo.addons.coretax_integration.models.account_move"):
            self._run_send_cron()
        self.assertFalse(move.coretax_send_queued, "tidak diulang terus-menerus")
        self.assertIn("soket tertutup", " ".join(move.message_ids.mapped("body")))
        self.assertEqual(len(move.activity_ids), 1)
        self.assertTrue(move.coretax_can_send, "bisa dikirim lagi dari faktur")

    def test_auto_send_rate_limited_stays_queued(self):
        self.connection.auto_mode = "send"
        self.partner_a.with_company(self.company_data["company"]).coretax_counterparty_id = CP_ID
        with patch.object(type(self.env["ir.cron"]), "_trigger"):
            move = self._invoice()
        _fake, patcher = self._patch({("POST", "/faktur"): FakeResponse(
            429, {"error": {"code": "RATE_LIMITED", "message": "Terlalu banyak permintaan"}}, headers={"Retry-After": "0"})})
        with patcher:
            commit = self._run_send_cron()
        self.assertTrue(move.coretax_send_queued, "dibatasi PajakMu: tetap antre untuk putaran berikutnya")
        self.assertFalse(move.with_context(active_test=False).coretax_faktur_ids)
        commit.assert_called_once_with(remaining=0)

    def test_auto_send_rate_limited_after_create_keeps_pajakmu_draft(self):
        """Draft sudah dibuat di PajakMu, kirim ke DJP dibatasi: tautan draft disimpan (tanpa itu putaran berikutnya
        membuat e-Faktur baru) dan faktur tetap antre; putaran berikutnya mengirim draft itu."""
        self.connection.auto_mode = "send"
        self.partner_a.with_company(self.company_data["company"]).coretax_counterparty_id = CP_ID
        with patch.object(type(self.env["ir.cron"]), "_trigger"):
            move = self._invoice()
        kirim = ("POST", f"/faktur/{FAKTUR_ID}/kirim")
        _fake, patcher = self._patch({("POST", "/faktur"): (201, faktur_body()), kirim: FakeResponse(
            429, {"error": {"code": "RATE_LIMITED", "message": "Terlalu banyak permintaan"}}, headers={"Retry-After": "0"})})
        with patcher:
            commit = self._run_send_cron()
        faktur = move.coretax_faktur_id
        self.assertEqual((faktur.state, faktur.aksatax_id, faktur.error_code), ("draft", FAKTUR_ID, "RATE_LIMITED"))
        self.assertIn("dibatasi", faktur.last_error)
        self.assertIn("dicoba lagi", faktur.last_error)
        self.assertTrue(move.coretax_send_queued, "tetap antre untuk putaran berikutnya")
        self.assertFalse(move.activity_ids, "dicoba lagi otomatis: tidak perlu tindakan pengguna")
        commit.assert_called_once_with(remaining=0)
        fake, patcher = self._patch({kirim: (202, {"id": FAKTUR_ID, "status": "SUBMITTED"})})
        with patcher:
            self._run_send_cron()
        self.assertEqual([c["path"] for c in fake.calls], [f"/faktur/{FAKTUR_ID}/kirim"])
        self.assertEqual((move.coretax_faktur_id, faktur.state, faktur.error_code), (faktur, "submitted", False))
        self.assertFalse(faktur.last_error)
        self.assertFalse(move.coretax_send_queued)

    def test_queue_skips_invoice_no_longer_queued(self):
        """Antrean dibaca sekali di awal cron: faktur yang sementara itu dikirim atau di-reset di transaksi lain (flag
        antre sudah dihapus di database) tidak dikirim lagi."""
        self.connection.auto_mode = "send"
        self.partner_a.with_company(self.company_data["company"]).coretax_counterparty_id = CP_ID
        with patch.object(type(self.env["ir.cron"]), "_trigger"):
            move = self._invoice()
        self.env.flush_all()
        self.env.cr.execute("UPDATE account_move SET coretax_send_queued = FALSE WHERE id = %s", [move.id])
        fake, patcher = self._patch({("POST", "/faktur"): (201, faktur_body()),
                                     ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"})})
        with patcher:
            self.assertTrue(move._coretax_send_from_queue())
        self.assertEqual(fake.calls, [])
        self.assertFalse(move.coretax_faktur_id)

    def test_queue_clears_flag_in_database_before_sending(self):
        self.connection.auto_mode = "send"
        self.partner_a.with_company(self.company_data["company"]).coretax_counterparty_id = CP_ID
        with patch.object(type(self.env["ir.cron"]), "_trigger"):
            move = self._invoice()
        seen = []

        def create(params, body):
            self.env.cr.execute("SELECT coretax_send_queued FROM account_move WHERE id = %s", [move.id])
            seen.append(self.env.cr.fetchone()[0])
            return 201, faktur_body()

        _fake, patcher = self._patch({("POST", "/faktur"): create,
                                      ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"})})
        with patcher:
            self._run_send_cron()
        self.assertEqual(seen, [False], "flag antre sudah tersimpan False sebelum PajakMu dihubungi")
        self.assertEqual(move.coretax_state, "submitted")

    # ── bentrok database saat kirim (temuan A1) ──────────────────────
    def _send_routes(self):
        return {("POST", "/faktur"): (201, faktur_body()),
                ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"})}

    def _nowait_busy(self, table, error=psycopg2.errors.LockNotAvailable):
        """Kunci NOWAIT pada tabel `table` sedang dipegang transaksi lain (`error`: LockNotAvailable; SerializationFailure
        bila barisnya sudah diubah transaksi lain sejak transaksi ini dimulai)."""
        cursor = type(self.env.cr)
        execute = cursor.execute

        def locked(cr, query, *args, **kwargs):
            text = str(getattr(query, "code", query))
            if "NOWAIT" in text.upper() and f"FROM {table} " in text:
                raise error("could not obtain lock on row")
            return execute(cr, query, *args, **kwargs)
        return patch.object(cursor, "execute", locked)

    def test_wizard_does_not_swallow_database_conflict(self):
        """Bentrok tulis (mis. cron sinkron menulis e-Faktur lama) dilempar ulang: Odoo mengulang seluruh permintaan
        dengan kunci idempotensi yang sama, bukan menandai faktur gagal padahal e-Faktur mungkin sudah di DJP."""
        move = self._invoice()
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        wizard = self.env["coretax.send.wizard"].with_context(default_move_ids=[(6, 0, move.ids)]).create({})
        conflict = psycopg2.errors.SerializationFailure("could not serialize access due to concurrent update")
        with patch.object(type(move), "_coretax_create_faktur", side_effect=conflict), \
                self.assertRaises(psycopg2.errors.SerializationFailure):
            wizard.action_send()

    def test_retry_after_database_conflict_reuses_idempotency_keys(self):
        """Bentrok sesudah PajakMu menjawab: percobaan ulang Odoo memakai kunci buat dan kirim yang sama, jadi PajakMu
        memutar ulang jawabannya (tidak ada e-Faktur kedua di DJP)."""
        move = self._invoice()
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        wizard = self.env["coretax.send.wizard"].with_context(default_move_ids=[(6, 0, move.ids)]).create({})
        conflict = psycopg2.errors.SerializationFailure("could not serialize access due to concurrent update")

        def kirim_then_conflict(_params, _body):
            raise conflict

        fake, patcher = self._patch({("POST", "/faktur"): (201, faktur_body()),
                                     ("POST", f"/faktur/{FAKTUR_ID}/kirim"): kirim_then_conflict})
        with patcher, self.assertRaises(psycopg2.errors.SerializationFailure):
            wizard.action_send()
        first = [c["headers"]["Idempotency-Key"] for c in fake.calls]
        fake, patcher = self._patch(self._send_routes())
        with patcher:
            wizard.action_send()
        self.assertEqual([c["headers"]["Idempotency-Key"] for c in fake.calls], first)
        self.assertEqual(wizard.line_ids.result, "sent", wizard.line_ids.result_message)

    def test_wizard_waits_when_invoice_is_locked_elsewhere(self):
        """Faktur atau e-Faktur lamanya sedang dikunci proses lain: ditandai gagal dengan pesan jelas, PajakMu tidak
        dihubungi (bentrok terjadi sebelum ada panggilan keluar)."""
        for table in ("account_move", "coretax_faktur"):
            with self.subTest(table=table):
                move = self._invoice()
                self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
                wizard = self.env["coretax.send.wizard"].with_context(default_move_ids=[(6, 0, move.ids)]).create({})
                fake, patcher = self._patch(self._send_routes())
                with patcher, self._nowait_busy(table):
                    wizard.action_send()
                self.assertEqual(fake.calls, [])
                self.assertEqual(wizard.line_ids.result, "failed")
                self.assertIn("sedang diproses proses lain", wizard.line_ids.result_message)

    def test_conflict_raised_by_the_lock_itself_waits_instead_of_retrying_the_batch(self):
        """Baris faktur/e-Faktur sudah diubah transaksi lain sejak permintaan dimulai: SerializationFailure dari kunci
        (sebelum ada panggilan keluar) ditangani seperti kunci yang sedang dipegang, bukan diulang seluruh permintaan
        (yang memutar ulang semua kiriman faktur sebelumnya dalam satu batch)."""
        for table in ("account_move", "coretax_faktur"):
            with self.subTest(table=table):
                move = self._invoice()
                self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
                wizard = self.env["coretax.send.wizard"].with_context(default_move_ids=[(6, 0, move.ids)]).create({})
                fake, patcher = self._patch(self._send_routes())
                with patcher, self._nowait_busy(table, psycopg2.errors.SerializationFailure):
                    wizard.action_send()
                self.assertEqual(fake.calls, [])
                self.assertEqual(wizard.line_ids.result, "failed")
                self.assertIn("sedang diproses proses lain", wizard.line_ids.result_message)

    def test_resend_after_aborted_attempt_follows_efaktur_already_sent(self):
        """Percobaan sebelumnya sudah memperbarui dan mengirim draft ke DJP lalu dibatalkan Odoo (bentrok): percobaan
        ulang mendapat 409 NOT_EDITABLE dari PUT. e-Faktur mengikuti status PajakMu dan dianggap terkirim, tanpa galat,
        tanpa catatan "Gagal mengirim", dan tanpa kirim kedua."""
        move = self._invoice()
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        faktur = self.env["coretax.faktur"].create({"move_id": move.id, "state": "draft", "aksatax_id": FAKTUR_ID,
                                                    "send_mode": "send", "payload_hash": "isi-lama"})
        not_editable = FakeResponse(409, {"error": {"code": "NOT_EDITABLE",
                                                    "message": "Faktur berstatus SUBMITTED tidak dapat diubah"}})
        fake, patcher = self._patch({("PUT", f"/faktur/{FAKTUR_ID}"): not_editable,
                                     ("GET", f"/faktur/{FAKTUR_ID}"): (200, faktur_body("SUBMITTED"))})
        with patcher:
            result = move._coretax_create_faktur(mode="send", connection=self.connection)
        self.assertEqual(result, faktur)
        self.assertEqual(faktur.state, "submitted")
        self.assertFalse(faktur.last_error)
        self.assertFalse(faktur.error_code)
        self.assertFalse([c for c in fake.calls if c["path"].endswith("/kirim")])
        self.assertNotIn("Gagal mengirim", " ".join(faktur.message_ids.mapped("body")))

    def test_queue_does_not_swallow_database_conflict(self):
        self.connection.auto_mode = "send"
        with patch.object(type(self.env["ir.cron"]), "_trigger"):
            move = self._invoice()
        conflict = psycopg2.errors.SerializationFailure("could not serialize access due to concurrent update")
        with patch.object(type(move), "_coretax_create_faktur", side_effect=conflict), \
                self.assertRaises(psycopg2.errors.SerializationFailure):
            move._coretax_send_from_queue()
        self.assertFalse(move.activity_ids, "bukan kegagalan kirim: tidak dicatat di faktur")

    def test_queue_skips_invoice_whose_efaktur_is_locked(self):
        """e-Faktur lama sedang ditulis sinkron: antrean melewati faktur ini putaran sekarang (tetap antre), tanpa
        memanggil PajakMu dan tanpa mencatat kegagalan."""
        self.connection.auto_mode = "send"
        self.partner_a.with_company(self.company_data["company"]).coretax_counterparty_id = CP_ID
        with patch.object(type(self.env["ir.cron"]), "_trigger"):
            move = self._invoice()
        fake, patcher = self._patch(self._send_routes())
        with patcher, self._nowait_busy("coretax_faktur"):
            self.assertTrue(move._coretax_send_from_queue())
        self.assertEqual(fake.calls, [])
        self.assertTrue(move.coretax_send_queued, "tetap antre untuk putaran berikutnya")
        self.assertFalse(move.activity_ids)
        self.assertFalse(move.with_context(active_test=False).coretax_faktur_ids)

    # ── faktur dibatalkan dan riwayat kunci (temuan A13, A16) ─────────
    def test_cancelling_invoice_archives_efaktur_never_in_pajakmu(self):
        """e-Faktur gagal tanpa ID PajakMu (mis. tautan dilepas) dari faktur yang dibatalkan tidak lagi Perlu tindakan."""
        move = self._invoice()
        faktur = self.env["coretax.faktur"].create({"move_id": move.id, "state": "error", "last_error": "NOT_FOUND",
                                                    "error_code": "NOT_FOUND"})
        kept = self.env["coretax.faktur"].create({"move_id": self._invoice().id, "state": "error",
                                                  "last_error": "galat", "aksatax_id": OTHER_ID})
        Faktur = self.env["coretax.faktur"]
        before = Faktur.get_dashboard_data()["counts"]
        move.button_cancel()
        self.assertFalse(faktur.active)
        after = Faktur.get_dashboard_data()["counts"]
        self.assertEqual((after["attention"], after["failed"]), (before["attention"] - 1, before["failed"] - 1))
        self.assertTrue(kept.active)

    def test_dashboard_ignores_failed_efaktur_of_cancelled_invoice(self):
        """Data lama (dibatalkan sebelum versi ini): migrasi 1.21.0 menghitung ulang Perlu tindakan, jadi e-Faktur gagal
        dari faktur yang dibatalkan tidak dihitung."""
        move = self._invoice()
        Faktur = self.env["coretax.faktur"]
        before = Faktur.get_dashboard_data()["counts"]
        self.env["coretax.faktur"].create({"move_id": move.id, "state": "error", "last_error": "galat",
                                           "error_code": "TIMEOUT"})
        self.env.flush_all()
        self.env.cr.execute("UPDATE account_move SET state = 'cancel' WHERE id = %s", [move.id])
        self.env.invalidate_all()
        self._migrate_1210()
        after = Faktur.get_dashboard_data()["counts"]
        self.assertEqual((after["attention"], after["failed"]), (before["attention"], before["failed"]))

    def _migrate_1210(self):
        import glob
        import importlib.util
        import os
        [path] = glob.glob(os.path.join(os.path.dirname(__file__), "..", "migrations", "*.1.21.0", "post-migration.py"))
        spec = importlib.util.spec_from_file_location("coretax_integration_migration_1210_flow", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.env.flush_all()
        module.migrate(self.env.cr, "20.0.1.20.0")
        self.env.invalidate_all()

    def test_rejected_efaktur_of_cancelled_invoice_needs_no_action_everywhere(self):
        """e-Faktur ditolak DJP (punya ID PajakMu) dari faktur yang dibatalkan: tidak Perlu tindakan di mana pun, jadi
        angka Ringkasan sama dengan daftar Perlu tindakan yang dibukanya."""
        move = self._invoice()
        faktur = self.env["coretax.faktur"].create({"move_id": move.id, "state": "rejected", "aksatax_id": FAKTUR_ID,
                                                    "nomor_faktur": "0400260000000001"})
        Faktur = self.env["coretax.faktur"]
        self.assertTrue(faktur.attention)
        move.button_cancel()
        self.assertTrue(faktur.active, "punya ID PajakMu: tetap tercatat")
        self.assertFalse(faktur.attention)
        counts = Faktur.get_dashboard_data()["counts"]
        self.assertEqual(counts["attention"], Faktur.search_count([("attention", "=", True)]))
        self.assertEqual(counts["rejected"], Faktur.search_count([("attention", "=", True), ("state", "=", "rejected")]))
        # filter faktur "e-Faktur: perlu tindakan" memakai syarat yang sama
        from lxml import etree
        from odoo.tools.safe_eval import safe_eval
        arch = etree.fromstring(self.env.ref("coretax_integration.view_account_invoice_filter_coretax").arch)
        [node] = arch.xpath("//filter[@name='coretax_attention']")
        self.assertNotIn(move, self.env["account.move"].search(safe_eval(node.get("domain"))))

    def test_cancelling_invoice_keeps_efaktur_whose_creation_may_have_reached_pajakmu(self):
        """Gagal sementara (waktu habis, koneksi, PajakMu sibuk) tanpa ID PajakMu: draft mungkin sudah dibuat di PajakMu,
        jadi e-Faktur tidak diarsipkan diam-diam; tetap tidak Perlu tindakan karena fakturnya dibatalkan."""
        for code in ("TIMEOUT", "CONNECTION", "UNAVAILABLE"):
            with self.subTest(code=code):
                move = self._invoice()
                faktur = self.env["coretax.faktur"].create({"move_id": move.id, "state": "error", "error_code": code,
                                                            "last_error": "PajakMu tidak menjawab tepat waktu."})
                move.button_cancel()
                self.assertTrue(faktur.active)
                self.assertFalse(faktur.attention)

    def test_sync_log_records_idempotency_key(self):
        move = self._invoice()
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        _fake, patcher = self._patch(self._send_routes())
        with patcher:
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
        log = self.env["coretax.log"].search([("path", "like", "/faktur"), ("method", "=", "POST")], order="id desc",
                                             limit=2)
        self.assertEqual(sorted(log.mapped("idempotency_key")),
                         sorted([faktur._idempotency_base(), f"{faktur._idempotency_base()}-kirim-1"]))

    def test_total_check_tolerates_price_rounding_per_quantity(self):
        """PajakMu menghitung DPP dari harga satuan 2 desimal x jumlah: harga termasuk pajak 10.000 x 1.000 memberi
        DPP Rp 8.928.570 di PajakMu dan Rp 8.928.571,43 di Odoo. Selisih pembulatan ini tidak menghentikan kiriman."""
        # Odoo 16: harga termasuk pajak lewat price_include (belum ada price_include_override)
        luxury = self._chart_ref("tax_ST3").copy({"name": "PPN mewah termasuk harga uji", "price_include": True})
        move = self._invoice(invoice_line_ids=[(0, 0, {"product_id": self.product_a.id, "quantity": 1000,
                                                       "price_unit": 10000, "tax_ids": [(6, 0, luxury.ids)]})])
        move.l10n_id_kode_transaksi = "01"
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        fake, patcher = self._patch({
            ("POST", "/faktur"): (201, faktur_body()),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
        self.assertEqual(faktur.total_dpp_nilai_lain, 8928570)
        self.assertEqual(faktur.state, "submitted", faktur.last_error)

    # ── hanya faktur ber-PPN (P2-a) ───────────────────────────────────
    def test_only_invoices_with_ppn_are_candidates(self):
        # Odoo 16: grup pajak tidak per perusahaan
        group = self.env["account.tax.group"].create({"name": "Pajak daerah uji",
                                                      "country_id": self.env.ref("base.id").id})
        other_tax = self.tax_sale_a.copy({"name": "Pajak daerah uji 10%", "amount": 10.0, "tax_group_id": group.id})
        line = {"product_id": self.product_a.id, "quantity": 1, "price_unit": 1000}
        Move = self.env["account.move"]
        move = self._invoice(invoice_line_ids=[(0, 0, {**line, "tax_ids": [(6, 0, other_tax.ids)]})])
        self.assertFalse(move.coretax_can_send)
        self.assertIn(("error", "Tidak ada baris faktur yang dikenai PPN."), move._coretax_check())
        self.assertNotIn(move, Move.search(Move._coretax_ready_domain()))
        mixed = self._invoice(invoice_line_ids=[(0, 0, {**line, "tax_ids": [(6, 0, other_tax.ids)]}),
                                                (0, 0, {**line, "tax_ids": [(6, 0, self.tax_sale_a.ids)]})])
        ppn_line = mixed.invoice_line_ids.filtered(lambda l: self.tax_sale_a in l.tax_ids)
        self.assertTrue(mixed.coretax_can_send)
        self.assertIn(mixed, Move.search(Move._coretax_ready_domain()))
        self.assertEqual(mixed._coretax_ppn_lines(), ppn_line)
        wizard = self.env["coretax.item.wizard"].with_context(default_move_id=mixed.id).create({})
        self.assertEqual(wizard.line_ids.move_line_id, ppn_line)

    # ── tanggal menurut waktu Indonesia (P3-a) ────────────────────────
    def test_future_date_uses_indonesian_time(self):
        move = self._invoice(invoice_date="2026-10-02")

        def future(tz):
            issues = move.with_context(tz=tz)._coretax_check()
            return any("masa depan" in msg for level, msg in issues if level == "error")

        with freeze_time("2026-10-01 18:00:00"):  # 2 Oktober 01.00 WIB
            for tz in (False, "UTC", "America/New_York"):
                self.assertFalse(future(tz), tz)
        with freeze_time("2026-10-01 16:00:00"):  # 1 Oktober 23.00 WIB
            for tz in (False, "Asia/Tokyo"):
                self.assertTrue(future(tz), tz)

    # ── IDTKU pembeli cabang (P2-k) ───────────────────────────────────
    def test_payload_sends_buyer_tku_of_branch(self):
        move = self._invoice()
        self.assertNotIn("idtkuPembeli", move._coretax_payload(CP_ID), "TKU 000000 (pusat) = bawaan PajakMu")
        self.partner_a.l10n_id_tku = "000001"  # Odoo 16: TKU cabang di field l10n_id_tku
        self.assertEqual(move._coretax_payload(CP_ID)["idtkuPembeli"], "1234567890123457000001")
        self.partner_a.write({"l10n_id_buyer_document_type": "NIK",
                              "l10n_id_buyer_document_number": "3171234567890123"})
        self.assertNotIn("idtkuPembeli", move._coretax_payload(CP_ID), "IDTKU cabang hanya untuk pembeli NPWP")

    def test_bupot_draft(self):
        self.partner_a.with_company(self.company_data["company"]).coretax_counterparty_id = CP_ID
        bupot = self.env["coretax.bupot"].create({
            "partner_id": self.partner_a.id, "tax_object_id": self.env.ref("coretax_integration.tax_object_24_104_01").id,
            "jumlah_bruto": 10_000_000, "dok_nomor": "INV/V/001",
        })
        self.assertEqual(bupot.pph_estimasi, 200_000)
        # PajakMu sibuk: percobaan berikutnya memakai kunci idempotensi yang sama
        busy, patcher = self._patch({("POST", "/bupot-unifikasi"): FakeResponse(
            503, {"error": {"code": "UNAVAILABLE", "message": "x"}}, headers={"Retry-After": "0"})})
        with patcher:
            bupot.action_send_draft()
        self.assertEqual((bupot.state, bupot.version), ("error", 1))
        fake, patcher = self._patch({
            ("POST", "/bupot-unifikasi"): (201, {"id": "33333333-3333-4333-8333-333333333333", "status": "DRAFT"}),
        })
        with patcher:
            bupot.action_send_draft()
        self.assertEqual(bupot.state, "draft")
        self.assertEqual(fake.calls[-1]["headers"]["Idempotency-Key"], busy.calls[-1]["headers"]["Idempotency-Key"])
        sent = fake.calls[-1]["json"]
        self.assertEqual(sent["kodeObjek"], "24-104-01")
        self.assertEqual(sent["jumlahBruto"], 10_000_000)
        # Kode PajakMu (enum dokReferensi), bukan kode angka Odoo; fasilitas = sertifikatInsentif ("9" = tanpa).
        self.assertEqual(sent["dokumenDasar"][0]["jenisDok"], "COMMERCIALINVOICE")
        self.assertEqual(sent["sertifikatInsentif"], "9")
        for lama in ("fasilitas", "nomorFasilitas", "tarifFasilitas", "nomorSertifikat"):
            self.assertNotIn(lama, sent)

    def test_bulk_partner_match_and_rejection_activity(self):
        move = self._invoice()
        fake, patcher = self._patch({
            ("GET", "/lawan-transaksi"): (200, {"data": [{"id": CP_ID, "jenisId": "NPWP", "npwp": "1234567890123457",
                                                         "nama": "PT Pelanggan", "vswpStatus": "AKTIF"}]}),
            ("POST", "/faktur"): (201, faktur_body()),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"}),
            ("GET", f"/faktur/{FAKTUR_ID}"): (200, faktur_body("REJECTED", lastError="NPWP pembeli tidak aktif")),
        })
        with patcher:
            self.env["res.partner"].action_coretax_match_all()
            self.assertEqual(self.partner_a.with_company(move.company_id).coretax_counterparty_id, CP_ID)
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
            faktur._apply_event({"type": "faktur.rejected", "object": {"type": "faktur", "id": FAKTUR_ID},
                                 "data": {"id": FAKTUR_ID, "status": "REJECTED", "alasan": "NPWP pembeli tidak aktif"}},
                                self.connection)
        self.assertEqual(faktur.state, "rejected")
        self.assertTrue(faktur.attention)
        activity = move.activity_ids.filtered(lambda a: "Perbaiki e-Faktur" in (a.summary or ""))
        self.assertTrue(activity, "penolakan harus memunculkan aktivitas untuk penanggung jawab faktur")
        self.assertTrue(move.coretax_can_send)

    def test_dashboard_data(self):
        self._invoice()
        data = self.env["coretax.faktur"].get_dashboard_data()
        self.assertEqual(data["counts"]["ready"], 1)
        self.assertEqual(data["connection"]["environment"], "sandbox")

    def _faktur(self, invoice_date, **vals):
        return self.env["coretax.faktur"].create({"move_id": self._invoice(invoice_date=invoice_date).id, **vals})

    @freeze_time("2026-10-25")
    def test_dashboard_month_summary_counts_only_approved_this_month(self):
        self._faktur("2026-10-01", state="approved", total_dpp=100000, total_ppn=11000)
        self._faktur("2026-10-05", state="rejected", total_dpp=50000, total_ppn=5500)
        self._faktur("2026-09-30", state="approved", total_dpp=70000, total_ppn=7700)
        month = self.env["coretax.faktur"].get_dashboard_data()["month"]
        self.assertEqual(month["start"], "2026-10-01")
        self.assertEqual(month["approved"], 1)
        self.assertEqual(month["dpp"], 100000)
        self.assertEqual(month["ppn"], 11000)
        self.assertEqual({row["state"]: row["count"] for row in month["by_state"]}, {"approved": 1, "rejected": 1})

    def test_dashboard_splits_attention_into_rejected_and_failed(self):
        self._faktur("2026-10-01", state="rejected", last_error="NPWP tidak aktif")
        self._faktur("2026-10-02", state="error", last_error="Pelanggan belum terdaftar")
        # draft yang gagal dikirim ke DJP juga termasuk "gagal dikirim"
        self._faktur("2026-10-03", state="draft", send_mode="send", last_error="PajakMu tidak menjawab")
        counts = self.env["coretax.faktur"].get_dashboard_data()["counts"]
        self.assertEqual(counts["attention"], 3)
        self.assertEqual(counts["rejected"], 1)
        self.assertEqual(counts["failed"], 2)

    # ── mesin sinkron: satu event/dokumen bermasalah tidak menghentikan sinkron (P2-f, P3-b) ──
    def _approved_event(self, seq, object_id):
        return {"id": f"evt_{seq}", "sequence": seq, "type": "faktur.approved",
                "object": {"type": "faktur", "id": object_id}, "data": {"id": object_id, "status": "APPROVED"}}

    def _failure_logs(self):
        return self.env["coretax.log"].search([("connection_id", "=", self.connection.id), ("success", "=", False)])

    @mute_logger("odoo.addons.coretax_integration.models.coretax_connection")
    def test_sync_skips_failing_event_and_continues(self):
        bad = self._faktur("2026-10-01", state="submitted", aksatax_id=OTHER_ID)
        good = self._faktur("2026-10-01", state="submitted", aksatax_id=FAKTUR_ID)
        broken = {**self._approved_event(7, OTHER_ID), "data": "rusak"}
        _fake, patcher = self._patch({
            ("GET", "/events"): (200, {"data": [broken, self._approved_event(8, FAKTUR_ID)], "next_after": 8,
                                       "has_more": False}),
            ("GET", f"/faktur/{FAKTUR_ID}"): (200, faktur_body("APPROVED", nomorFaktur="0400260000000001")),
            ("GET", f"/faktur/{OTHER_ID}"): (200, faktur_body("SUBMITTED", id=OTHER_ID)),
        })
        with patcher:
            summary = self.connection._sync()
        self.assertEqual(summary["events"], 2)
        self.assertEqual(self.connection.event_cursor, 8)
        self.assertEqual((bad.state, good.state), ("submitted", "approved"))
        self.assertEqual(self.connection.state, "ok")
        log = self._failure_logs()
        self.assertEqual(len(log), 1)
        self.assertIn("faktur.approved", log.operation)
        self.assertIn("evt_7", log.message)

    @mute_logger("odoo.addons.coretax_integration.models.coretax_connection")
    def test_refresh_skips_failing_document_and_continues(self):
        bad = self._faktur("2026-10-01", state="submitted", aksatax_id=OTHER_ID, masa_pajak=10)
        good = self._faktur("2026-10-01", state="submitted", aksatax_id=FAKTUR_ID)
        _fake, patcher = self._patch({
            ("GET", f"/faktur/{OTHER_ID}"): (200, faktur_body("APPROVED", id=OTHER_ID, masaPajak="rusak")),
            ("GET", f"/faktur/{FAKTUR_ID}"): (200, faktur_body("APPROVED", nomorFaktur="0400260000000001")),
        })
        with patcher:
            count = self.connection._refresh_pending(self.connection._client())
        self.assertEqual(count, 1)
        self.assertEqual((bad.state, bad.masa_pajak, good.state), ("submitted", 10, "approved"))
        self.assertTrue(bad.last_sync, "dicek ulang menurut jedanya, tidak selalu di depan antrean")
        log = self._failure_logs()
        self.assertEqual((len(log), log.res_model, log.res_id), (1, "coretax.faktur", bad.id))

    def test_cron_sync_failure_is_shown_on_connection(self):
        # cron memproses semua koneksi ber-API key; koneksi lain di database uji tidak boleh ikut
        self.env["coretax.connection"].sudo().search([("id", "!=", self.connection.id)]).write({"api_key": False})
        self.connection.write({"state": "ok", "last_error": False})
        self._faktur("2026-10-01", state="submitted", aksatax_id=FAKTUR_ID)

        def events(params, _body):
            if params["after"] == 0:
                return 200, {"data": [self._approved_event(8, FAKTUR_ID)], "next_after": 8, "has_more": True}
            return 401, {"error": {"code": "UNAUTHORIZED", "message": "kunci dicabut"}}

        _fake, patcher = self._patch({("GET", "/events"): events,
                                      ("GET", f"/faktur/{FAKTUR_ID}"): (200, faktur_body("APPROVED"))})
        committed = []
        cr = self.env.cr
        # commit/rollback dilarang di dalam uji: dicatat saja
        with patcher, patch.object(cr, "commit", side_effect=lambda: committed.append(self.connection.event_cursor)), \
                patch.object(cr, "rollback") as rollback:
            self.env["coretax.connection"]._cron_sync()
        self.assertEqual(committed[0], 8, "posisi event halaman pertama tersimpan sebelum halaman berikutnya gagal")
        rollback.assert_called_once()
        self.assertEqual(len(committed), 2, "status galat koneksi disimpan setelah transaksinya dibatalkan")
        self.assertEqual(self.connection.state, "error")
        self.assertIn("API key PajakMu salah", self.connection.last_error)
        # putaran berikutnya berhasil: status kembali Terhubung
        _fake, patcher = self._patch({("GET", "/events"): (200, {"data": [], "next_after": 8, "has_more": False})})
        with patcher, patch.object(cr, "commit"), patch.object(cr, "rollback"):
            self.env["coretax.connection"]._cron_sync()
        self.assertEqual((self.connection.state, self.connection.last_error), ("ok", False))

    # ── event diterapkan sekali dan berurutan (P2-g) ──────────────────
    def test_rejection_noted_once_whether_refresh_or_event_comes_first(self):
        faktur = self._faktur("2026-10-01", state="submitted", aksatax_id=FAKTUR_ID)
        move = faktur.move_id
        _fake, patcher = self._patch({
            ("GET", f"/faktur/{FAKTUR_ID}"): (200, faktur_body("REJECTED", lastError="NPWP pembeli tidak aktif")),
        })
        with patcher:
            self.connection._refresh_pending(self.connection._client())
            self.assertEqual(faktur.state, "rejected")
            self.connection._process_event({
                "id": "evt_20", "sequence": 20, "type": "faktur.rejected", "object": {"type": "faktur", "id": FAKTUR_ID},
                "data": {"id": FAKTUR_ID, "status": "REJECTED", "alasan": "NPWP pembeli tidak aktif"}})
        bodies = move.message_ids.mapped("body")
        self.assertEqual(sum("ditolak DJP" in body for body in bodies), 1)
        self.assertEqual(len(move.activity_ids.filtered(lambda a: "Perbaiki e-Faktur" in (a.summary or ""))), 1)
