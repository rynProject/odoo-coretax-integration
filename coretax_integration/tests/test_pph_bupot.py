from datetime import date, timedelta
from unittest.mock import patch

import requests

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..models.coretax_bupot import DOK_DASAR, DOK_DASAR_PAJAKMU
from .common import CP_ID, FakeResponse, PphTestCommon

BUPOT_ID = "55555555-5555-4555-8555-555555555555"
NOT_FOUND = (404, {"error": {"code": "NOT_FOUND", "message": "Bukti potong tidak ditemukan"}})


@tagged("post_install", "-at_install", "post_install_l10n")
class TestPphBupot(PphTestCommon):

    def _three_lines(self, **kw):
        return self._bill([(10_000_000, self.pph23), (5_000_000, self.pph23), (20_000_000, self.pph42)], **kw)

    def test_case_three_lines_creates_two_bupots(self):
        bill = self._three_lines()
        bupots = bill.coretax_bupot_ids.sorted(lambda b: b.tax_object_id.code)
        self.assertRecordValues(bupots, [
            {"origin": "bill", "state": "new", "tax_object_id": self.obj_teknik.id, "partner_id": self.partner_a.id,
             "jenis": "BPPU", "jumlah_bruto": 15_000_000, "tarif": 2.0, "pph_gl": 300_000, "pph_estimasi": 300_000,
             "pph_selisih": 0, "fasilitas": "NONE", "dok_jenis": "02", "dok_nomor": bill.name,
             "tanggal_pemotongan": bill.invoice_date, "dok_tanggal": bill.invoice_date},
            {"origin": "bill", "state": "new", "tax_object_id": self.obj_sewa.id, "partner_id": self.partner_a.id,
             "jenis": "BPPU", "jumlah_bruto": 20_000_000, "tarif": 10.0, "pph_gl": 2_000_000, "pph_estimasi": 2_000_000,
             "pph_selisih": 0, "fasilitas": "NONE", "dok_jenis": "02", "dok_nomor": bill.name,
             "tanggal_pemotongan": bill.invoice_date, "dok_tanggal": bill.invoice_date},
        ])
        self.assertEqual(bupots[0].source_line_ids, bill.invoice_line_ids[:2])
        self.assertEqual(bupots[1].source_line_ids, bill.invoice_line_ids[2])
        self.assertEqual(bupots[0].tax_line_ids.tax_line_id, self.pph23)

    def test_changed_object_creates_three_bupots(self):
        bill = self._bill([(10_000_000, self.pph23), (5_000_000, self.pph23, self.obj_konsultan),
                           (20_000_000, self.pph42)])
        self.assertEqual(sorted(zip(bill.coretax_bupot_ids.mapped("tax_object_id.code"),
                                    bill.coretax_bupot_ids.mapped("pph_gl"))),
                         [("24-104-01", 200_000), ("24-104-03", 100_000), ("28-402-01", 2_000_000)])

    def test_skb_bupot_without_journal_item(self):
        bill = self._bill([(10_000_000, self.pph23_skb)])
        self.assertRecordValues(bill.coretax_bupot_ids, [
            {"tax_object_id": self.obj_teknik.id, "jumlah_bruto": 10_000_000, "tarif": 0.0, "pph_gl": 0, "fasilitas": "SKB"}])
        self.assertFalse(bill.line_ids.filtered(lambda l: l.tax_line_id == self.pph23_skb))

    def test_mixed_rates_same_object_rejected(self):
        bill = self._bill([(10_000_000, self.pph23), (5_000_000, self.pph23_skb)], post=False)
        with self.assertRaisesRegex(UserError, "24-104-01"):
            bill.action_post()

    def test_foreign_currency_bill_dpp_in_idr(self):
        # Odoo 16 belum punya setup_other_currency
        usd = self.env.ref("base.USD")
        usd.active = True
        self.env["res.currency.rate"].create({"name": "2026-01-01", "rate": 0.0001, "currency_id": usd.id,
                                              "company_id": self.company_data["company"].id})  # 1 USD = 10.000 IDR
        bill = self._bill([(1_000, self.pph23)], currency_id=usd.id)
        bupot = bill.coretax_bupot_ids
        # kurs pajak awal = kurs tagihan, jadi DPP sama dengan jurnal sampai kurs KMK diisi
        self.assertRecordValues(bupot, [{"jumlah_bruto": 10_000_000, "pph_gl": 200_000, "kurs_pajak": 10_000,
                                         "is_foreign_currency": True, "kurs_pajak_checked": False}])
        with self.assertRaisesRegex(UserError, "Kurs pajak"):
            bupot._check_before_send()
        bupot.kurs_pajak = 15_000  # kurs KMK pada tanggal pemotongan
        self.assertRecordValues(bupot, [{"jumlah_bruto": 15_000_000, "pph_estimasi": 300_000,
                                         "kurs_pajak_checked": True}])
        bupot._check_before_send()
        # sinkron ulang dari tagihan memakai kurs pajak bupot, tidak menimpanya; jurnal tetap memakai kurs tagihan
        bill.button_draft()
        bill.action_post()
        self.assertRecordValues(bupot, [{"kurs_pajak": 15_000, "jumlah_bruto": 15_000_000, "pph_gl": 200_000}])
        idr_bupot = self._teknik(self._bill([(1_000, self.pph23)]))
        self.assertRecordValues(idr_bupot, [{"is_foreign_currency": False, "kurs_pajak": 0}])
        idr_bupot._check_before_send()

    def test_foreign_currency_rate_confirmed_without_change(self):
        usd = self.setup_other_currency("USD", rates=[("2026-01-01", 0.0001)])
        bupot = self._bill([(1_000, self.pph23)], currency_id=usd.id).coretax_bupot_ids
        bupot.kurs_pajak_checked = True
        bupot._check_before_send()
        self.assertEqual(bupot.jumlah_bruto, 10_000_000)

    def test_dpp_rounded_half_up_and_estimate_matches_payload(self):
        bill = self._bill([(1_000.50, self.pph23)])
        bupot = self._teknik(bill)
        # DPP Rupiah utuh, setengah ke atas; PPh perkiraan dari bruto yang sama dengan isi kiriman
        self.assertRecordValues(bupot, [{"jumlah_bruto": 1_001, "pph_estimasi": 20}])
        self.assertEqual(bupot._payload(CP_ID)["jumlahBruto"], 1_001)
        # selisih di bawah Rp1 tetap terlihat (jurnal 20,01 vs perkiraan 20)
        self.assertAlmostEqual(bupot.pph_selisih, 0.01)
        manual = self.env["coretax.bupot"].create({
            "partner_id": self.partner_a.id, "tax_object_id": self.obj_teknik.id, "jumlah_bruto": 1_002.5,
            "dok_nomor": "X"})
        # round() Python membulatkan 1002,5 ke 1002 (banker's); PajakMu menerima 1003 dan memotong dari 1003
        self.assertEqual(manual._payload(CP_ID)["jumlahBruto"], 1_003)
        self.assertEqual(manual.pph_estimasi, 20)
        manual.write({"jumlah_bruto": 700_000, "tarif": 0.7})
        # tarif desimal dihitung dengan bilangan bulat seperti PajakMu: float memberi 4.899
        self.assertEqual(manual.pph_estimasi, 4_900)

    def test_analytic_split_still_one_bupot(self):
        plan = self.env["account.analytic.plan"].create({"name": "Proyek"})
        a1, a2 = self.env["account.analytic.account"].create([{"name": n, "plan_id": plan.id} for n in ("A1", "A2")])
        bill = self._bill([(10_000_000, self.pph23), (5_000_000, self.pph23)], post=False)
        bill.invoice_line_ids[0].analytic_distribution = {str(a1.id): 100}
        bill.invoice_line_ids[1].analytic_distribution = {str(a2.id): 100}
        bill.action_post()
        self.assertEqual(len(bill.line_ids.filtered(lambda l: l.tax_line_id == self.pph23)), 2)
        self.assertRecordValues(bill.coretax_bupot_ids, [{"jumlah_bruto": 15_000_000, "pph_gl": 300_000}])

    def test_auto_bupot_send_payload_and_guards(self):
        bill = self._three_lines()
        bupot = bill.coretax_bupot_ids.filtered(lambda b: b.tax_object_id == self.obj_teknik)
        with self.assertRaises(UserError):
            bupot.unlink()
        self.partner_a.with_company(bill.company_id).coretax_counterparty_id = CP_ID
        fake, patcher = self._patch({
            ("POST", "/bupot-unifikasi"): (201, {"id": "33333333-3333-4333-8333-333333333333", "status": "DRAFT"})})
        with patcher:
            bupot.action_send_draft()
        sent = fake.calls[-1]["json"]
        self.assertEqual((sent["kodeObjek"], sent["jumlahBruto"]), ("24-104-01", 15_000_000))

    def _send_payload(self, bupot):
        self.partner_a.with_company(bupot.company_id).coretax_counterparty_id = CP_ID
        fake, patcher = self._patch({
            ("POST", "/bupot-unifikasi"): (201, {"id": "33333333-3333-4333-8333-333333333333", "status": "DRAFT"})})
        with patcher:
            bupot.action_send_draft()
        return fake.calls[-1]["json"]

    def test_payload_uses_pajakmu_codes_for_document_type(self):
        """PajakMu menolak kode angka Odoo ("02") dengan 422: yang dikirim kode dokReferensi."""
        self.assertEqual(set(DOK_DASAR_PAJAKMU), {kode for kode, _label in DOK_DASAR})
        bill = self._bill([(10_000_000, self.pph23)])
        bupot = self._teknik(bill)
        for kode, pajakmu in DOK_DASAR_PAJAKMU.items():
            bupot.dok_jenis = kode
            self.assertEqual(bupot._payload(CP_ID)["dokumenDasar"][0]["jenisDok"], pajakmu)

    def test_payload_without_facility(self):
        bill = self._bill([(10_000_000, self.pph23)])
        sent = self._send_payload(self._teknik(bill))
        self.assertEqual(sent["sertifikatInsentif"], "9")
        self.assertEqual(sent["dokumenDasar"][0]["jenisDok"], "COMMERCIALINVOICE")
        for key in ("fasilitas", "nomorFasilitas", "tarifFasilitas", "nomorSertifikat", "tarifSertifikat"):
            self.assertNotIn(key, sent)

    def test_payload_skb_pasal_23_sends_certificate(self):
        """Kunci lama `fasilitas` diabaikan server tanpa galat: SKB hilang dan PPh dihitung penuh."""
        bill = self._bill([(10_000_000, self.pph23_skb)])
        bupot = self._teknik(bill)
        bupot.nomor_fasilitas = "S-123/WPJ.19/2026"
        sent = self._send_payload(bupot)
        self.assertEqual((sent["sertifikatInsentif"], sent["nomorSertifikat"]), ("2", "S-123/WPJ.19/2026"))
        self.assertNotIn("fasilitas", sent)

    def test_payload_other_facilities(self):
        bill = self._bill([(10_000_000, self.pph23)])
        bupot = self._teknik(bill)
        for fasilitas, kode in (("DTP", "4"), ("PP23", "6"), ("LAINNYA", "8")):
            bupot.write({"fasilitas": fasilitas, "nomor_fasilitas": "DOK-1"})
            payload = bupot._payload(CP_ID)
            self.assertEqual((payload["sertifikatInsentif"], payload["nomorSertifikat"]), (kode, "DOK-1"), fasilitas)
            self.assertNotIn("tarifSertifikat", payload)
        bupot.write({"fasilitas": "SKD", "nomor_fasilitas": "DGT-1", "tarif_fasilitas": 10.0})
        payload = bupot._payload(CP_ID)
        self.assertEqual((payload["sertifikatInsentif"], payload["tarifSertifikat"]), ("7", 10.0))

    def test_skb_only_for_pasal_22_and_23(self):
        bill = self._bill([(10_000_000, self.pph23)])
        bupot = self._teknik(bill)
        bupot.write({"fasilitas": "SKB", "nomor_fasilitas": "SKB-1", "tarif": 0.0})
        for pasal, kode in (("22", "1"), ("Pasal 23", "2")):
            bupot.tax_object_id.pasal = pasal
            self.assertEqual(bupot._payload(CP_ID)["sertifikatInsentif"], kode, pasal)
            bupot._check_before_send()
        bupot.tax_object_id.pasal = "4(2)"
        with self.assertRaisesRegex(UserError, "hanya untuk kode objek PPh Pasal 22 atau 23"):
            bupot._check_before_send()

    def test_send_blocked_while_bill_draft(self):
        bill = self._three_lines()
        bill.button_draft()
        with self.assertRaisesRegex(UserError, "belum diposting"):
            bill.coretax_bupot_ids[0].action_send_draft()

    def test_full_reversal_deletes_new_bupots(self):
        bill = self._three_lines()
        self.assertEqual(len(bill.coretax_bupot_ids), 2)
        bill._reverse_moves([{"invoice_date": bill.invoice_date}], cancel=True)
        self.assertFalse(bill.coretax_bupot_ids)
        self.assertIn("DPP-nya menjadi 0", bill.message_ids[0].body)

    def test_repost_removes_stale_group(self):
        bill = self._three_lines()
        bill.button_draft()
        bill.invoice_line_ids[2].tax_ids = [(5, 0, 0)]
        bill.action_post()
        self.assertEqual(bill.coretax_bupot_ids.tax_object_id, self.obj_teknik)
        self.assertIn("tidak lagi memuat", bill.message_ids[0].body)

    def test_repost_keeps_facility(self):
        bill = self._three_lines()
        bupot = bill.coretax_bupot_ids.filtered(lambda b: b.tax_object_id == self.obj_teknik)
        bupot.write({"fasilitas": "SKD", "nomor_fasilitas": "SKD-1"})
        bill.button_draft()
        bill.action_post()
        self.assertRecordValues(bupot, [{"fasilitas": "SKD", "nomor_fasilitas": "SKD-1"}])

    def test_repost_keeps_user_date_and_document(self):
        bill = self._three_lines()
        bupot = self._teknik(bill)
        user_vals = {"tanggal_pemotongan": date(2026, 10, 20), "dok_jenis": "04", "dok_nomor": "KONTRAK-7",
                     "dok_tanggal": date(2026, 9, 15)}
        bupot.write(user_vals)
        bill.button_draft()
        bill.invoice_line_ids[0].price_unit = 20_000_000
        bill.partner_id = self.partner_b
        bill.action_post()
        # isian pengguna tetap; penerima, kode objek, tarif, dan DPP mengikuti tagihan
        self.assertRecordValues(bupot, [{**user_vals, "partner_id": self.partner_b.id, "tarif": 2.0,
                                         "jumlah_bruto": 25_000_000}])

    def _teknik(self, bill):
        return bill.coretax_bupot_ids.filtered(lambda b: b.tax_object_id == self.obj_teknik and b.state != "rejected")

    def test_repost_updates_same_bupot(self):
        bill = self._three_lines()
        before = self._teknik(bill)
        bill.button_draft()
        bill.invoice_line_ids[0].price_unit = 20_000_000
        bill.action_post()
        self.assertEqual(self._teknik(bill), before)
        self.assertEqual(before.jumlah_bruto, 25_000_000)

    def test_reset_and_cancel_blocked_when_bupot_at_aksatax(self):
        bill = self._three_lines()
        self._teknik(bill).write({"aksatax_id": "x-1", "state": "draft"})
        with self.assertRaisesRegex(UserError, "PajakMu"):
            bill.button_draft()
        with self.assertRaisesRegex(UserError, "PajakMu"):
            bill.button_cancel()

    def test_cancel_and_unlink_delete_new_bupots(self):
        bill = self._three_lines()
        bill.button_draft()
        bill.button_cancel()
        self.assertFalse(bill.coretax_bupot_ids)
        other = self._three_lines()
        other.button_draft()
        bupot_ids = other.coretax_bupot_ids.ids
        other.unlink()
        self.assertFalse(self.env["coretax.bupot"].browse(bupot_ids).exists())

    def test_repost_after_rejected_creates_new_bupot(self):
        bill = self._three_lines()
        old = self._teknik(bill)
        old.write({"aksatax_id": "x-1", "state": "rejected"})
        bill.button_draft()
        bill.action_post()
        new = self._teknik(bill)
        self.assertTrue(new and new != old)
        self.assertEqual(old.state, "rejected")

    def test_partial_credit_note_nets_dpp_and_reset_restores(self):
        bill = self._three_lines()
        refund = bill._reverse_moves([{"invoice_date": bill.invoice_date}])
        refund.invoice_line_ids[1:].unlink()
        refund.invoice_line_ids.price_unit = 4_000_000
        refund.action_post()
        self.assertRecordValues(self._teknik(bill), [{"jumlah_bruto": 11_000_000, "pph_gl": 220_000}])
        self.assertEqual(bill.coretax_bupot_ids.filtered(lambda b: b.tax_object_id == self.obj_sewa).jumlah_bruto, 20_000_000)
        refund.button_draft()
        self.assertEqual(self._teknik(bill).jumlah_bruto, 15_000_000)

    def test_credit_note_on_sent_bupot_schedules_activity(self):
        bill = self._three_lines()
        sent = self._teknik(bill)
        sent.write({"aksatax_id": "x-1", "state": "approved"})
        bill._reverse_moves([{"invoice_date": bill.invoice_date}], cancel=True)
        self.assertEqual(sent.jumlah_bruto, 15_000_000)
        self.assertTrue(bill.activity_ids.filtered(lambda a: sent.tax_object_id.code in (a.summary or "")))

    def _partial_refund(self, bill):
        refund = bill._reverse_moves([{"invoice_date": bill.invoice_date}])
        refund.invoice_line_ids[1:].unlink()
        refund.invoice_line_ids.price_unit = 4_000_000
        refund.action_post()
        return refund

    def test_cancel_posted_credit_note_restores_dpp(self):
        bill = self._three_lines()
        refund = self._partial_refund(bill)
        self.assertEqual(self._teknik(bill).jumlah_bruto, 11_000_000)
        refund.button_cancel()
        self.assertEqual(self._teknik(bill).jumlah_bruto, 15_000_000)

    def test_cancel_credit_note_on_sent_bupot_single_activity(self):
        bill = self._three_lines()
        sent = self._teknik(bill)
        sent.write({"aksatax_id": "x-1", "state": "approved"})
        refund = self._partial_refund(bill)
        summary = "Pembetulan bukti potong %s (%s)" % (sent.tax_object_id.code, sent.name)
        self.assertEqual(len(bill.activity_ids.filtered(lambda a: a.summary == summary)), 1)
        bill._coretax_sync_bupot()
        self.assertEqual(len(bill.activity_ids.filtered(lambda a: a.summary == summary)), 1)
        # nota kredit dibatalkan: DPP kembali sama dengan bupot di PajakMu, aktivitas pembetulan selesai (A11)
        refund.button_cancel()
        self.assertFalse(bill.activity_ids.filtered(lambda a: a.summary == summary))
        bill._coretax_sync_bupot()
        self.assertFalse(bill.activity_ids.filtered(lambda a: a.summary == summary))

    # --- temuan uji staging 12 Des 2026 (A6, A7, A11) ---

    def _manual_at_pajakmu(self, state):
        bupot = self.env["coretax.bupot"].create({
            "partner_id": self.partner_a.id, "tax_object_id": self.obj_teknik.id, "jumlah_bruto": 1_500_000,
            "dok_nomor": "SPK/1"})
        bupot.write({"aksatax_id": BUPOT_ID, "state": state})
        return bupot

    def test_manual_bupot_at_pajakmu_cannot_be_unlinked(self):
        """A6: bupot manual yang masih ada di PajakMu tidak boleh dihapus dari Odoo (PajakMu tidak punya hapus bupot
        lewat API, jadi draft-nya akan tertinggal tanpa pasangan)."""
        bupot = self._manual_at_pajakmu("draft")
        with self.assertRaisesRegex(UserError, "Hapus draft-nya di PajakMu"):
            bupot.unlink()
        bupot.state = "submitted"
        with self.assertRaisesRegex(UserError, "Batalkan di PajakMu"):
            bupot.unlink()
        # sudah final di PajakMu (dibatalkan/ditolak): boleh dihapus dari Odoo
        bupot.state = "cancelled"
        bupot.unlink()
        self.assertFalse(bupot.exists())
        # belum dikirim: tetap boleh
        new = self.env["coretax.bupot"].create({
            "partner_id": self.partner_a.id, "tax_object_id": self.obj_teknik.id, "jumlah_bruto": 1_000,
            "dok_nomor": "X"})
        new.unlink()
        self.assertFalse(new.exists())

    def test_content_of_bupot_at_pajakmu_cannot_be_changed(self):
        """A7: isi bupot yang sudah di PajakMu tidak bisa diubah lewat server (hanya readonly di tampilan); status dan
        sinkron tetap ditulis proses sinkron."""
        bupot = self._manual_at_pajakmu("draft")
        with self.assertRaisesRegex(UserError, "sudah ada di PajakMu"):
            bupot.write({"jumlah_bruto": 1_600_000})
        with self.assertRaisesRegex(UserError, "sudah ada di PajakMu"):
            bupot.write({"dok_nomor": "SPK/2"})
        self.assertEqual(bupot.jumlah_bruto, 1_500_000)
        # status/sinkron boleh
        bupot.write({"state": "approved", "nomor_bupot": "2600000009", "last_error": False})
        self.assertEqual(bupot.state, "approved")
        # proses sinkron (konteks khusus) boleh menulis isi
        bupot.with_context(coretax_bupot_sync=True).write({"jumlah_bruto": 1_700_000})
        self.assertEqual(bupot.jumlah_bruto, 1_700_000)
        # belum dikirim: bebas diubah
        new = self.env["coretax.bupot"].create({
            "partner_id": self.partner_a.id, "tax_object_id": self.obj_teknik.id, "jumlah_bruto": 1_000,
            "dok_nomor": "X"})
        new.write({"jumlah_bruto": 2_000})
        self.assertEqual(new.jumlah_bruto, 2_000)

    def test_sent_bupot_warning_follows_latest_dpp_and_closes(self):
        """A11: DPP bupot di PajakMu 15.000.000. Nota kredit pertama -> 11.000.000 (catatan + aktivitas); nota kredit
        kedua -> 7.000.000: catatan baru dan aktivitas menyebut angka terbaru; kembali 15.000.000: aktivitas ditutup."""
        bill = self._three_lines()
        sent = self._teknik(bill)
        sent.write({"aksatax_id": "x-1", "state": "approved"})
        summary = "Pembetulan bukti potong %s (%s)" % (sent.tax_object_id.code, sent.name)

        def activity():
            return bill.activity_ids.filtered(lambda a: a.summary == summary)

        def plain(html):
            return str(html or "").replace("&nbsp;", "\xa0")

        def notes():
            return [plain(m.body) for m in sent.message_ids if "DPP tagihan berubah" in (m.body or "")]

        fmt = bill.company_currency_id.format
        first = self._partial_refund(bill)
        self.assertEqual(len(activity()), 1)
        self.assertIn(fmt(11_000_000), plain(activity().note))
        self.assertEqual(len(notes()), 1)
        second = self._partial_refund(bill)
        self.assertEqual(len(activity()), 1)
        self.assertIn(fmt(7_000_000), plain(activity().note))
        self.assertNotIn(fmt(11_000_000), plain(activity().note))
        self.assertEqual(len(notes()), 2)
        self.assertIn(fmt(7_000_000), notes()[0])
        # sinkron ulang tanpa perubahan DPP: tidak menambah catatan
        bill._coretax_sync_bupot()
        self.assertEqual(len(notes()), 2)
        # DPP kembali sama dengan bupot di PajakMu: aktivitas selesai
        second.button_cancel()
        first.button_cancel()
        self.assertFalse(activity())
        self.assertEqual(sent.jumlah_bruto, 15_000_000)

    def test_orphan_rejected_bupot_can_be_unlinked(self):
        bill = self._three_lines()
        bupot = self._teknik(bill)
        bupot.write({"aksatax_id": "x-1", "state": "rejected"})
        bupot.move_id = False
        bupot.unlink()
        self.assertFalse(bupot.exists())

    def test_cancel_posted_credit_note_syncs_parent_once(self):
        bill = self._three_lines()
        refund = self._partial_refund(bill)
        original = type(bill)._coretax_sync_bupot
        calls = []

        def counting(records):
            calls.append(records.ids)
            return original(records)

        with patch.object(type(bill), "_coretax_sync_bupot", autospec=True, side_effect=counting):
            refund.button_cancel()
        self.assertEqual(calls, [bill.ids])

    # --- temuan review akhir ---

    def _plain_user(self, *xmlids):
        company = self.company_data["company"]
        groups = self.env.ref("base.group_user")
        for xmlid in xmlids:
            groups |= self.env.ref(xmlid)
        return self.env["res.users"].create({
            "name": "Pengguna biasa", "login": "plain_" + "_".join(xmlids or ["x"]),
            "company_id": company.id, "company_ids": [(6, 0, company.ids)], "groups_id": [(6, 0, groups.ids)],
        })

    def test_readonly_user_can_read_bill_form_fields(self):
        bill = self._three_lines()
        user = self._plain_user("account.group_account_readonly")
        self.assertFalse(user.has_group("coretax_integration.group_coretax_user"))
        self.env.invalidate_all()
        res = bill.with_user(user).read(["name", "coretax_bupot_count", "coretax_has_pph"])
        self.assertEqual(res[0]["coretax_bupot_count"], 2)
        self.assertTrue(res[0]["coretax_has_pph"])
        arch = self.env["account.move"].with_user(user).get_view(
            self.env.ref("account.view_move_form").id, "form")["arch"]
        self.assertNotIn("coretax_bupot_ids", arch)

    def test_user_without_coretax_group_can_unlink_reset_cancel_bill(self):
        # Invoicing otomatis mengimplikasikan grup Coretax; tiru pengguna Purchase/POS dengan grup
        # buatan yang punya hak penuh atas tagihan tetapi bukan pengguna Coretax.
        user = self._plain_user("account.group_account_readonly")
        group = self.env["res.groups"].create({"name": "Hak tagihan penuh (uji)"})
        for model in ("account.move", "account.move.line"):
            self.env["ir.model.access"].create({
                "name": "uji " + model, "model_id": self.env["ir.model"]._get(model).id, "group_id": group.id,
                "perm_read": True, "perm_write": True, "perm_create": True, "perm_unlink": True})
        user.write({"groups_id": [(4, group.id)]})
        self.assertFalse(user.has_group("coretax_integration.group_coretax_user"))
        draft = self._three_lines(post=False)
        self.env.invalidate_all()  # cache dibagi antar env; paksa pembacaan memeriksa hak akses
        draft.with_user(user).unlink()
        self.assertFalse(draft.exists())
        bill = self._three_lines()
        self.env.invalidate_all()
        bill.with_user(user).button_draft()
        bill.action_post()  # memposting memang butuh hak Invoicing
        self.env.invalidate_all()
        bill.with_user(user).button_draft()
        self.env.invalidate_all()
        bill.with_user(user).button_cancel()
        self.assertFalse(bill.coretax_bupot_ids)

    def test_rate_change_updates_facility_on_repost(self):
        bill = self._bill([(10_000_000, self.pph23)])
        bupot = self._teknik(bill)
        self.assertEqual(bupot.fasilitas, "NONE")
        bill.button_draft()
        bill.invoice_line_ids.tax_ids = self.pph23_skb
        bill.action_post()
        self.assertRecordValues(bupot, [{"tarif": 0.0, "fasilitas": "SKB"}])
        bupot.nomor_fasilitas = "SKB-1"
        bill.button_draft()
        bill.invoice_line_ids.tax_ids = self.pph23
        bill.action_post()
        self.assertRecordValues(bupot, [{"tarif": 2.0, "fasilitas": "NONE", "nomor_fasilitas": False}])

    def test_check_before_send_rejects_zero_rate_without_facility(self):
        bill = self._bill([(10_000_000, self.pph23)])
        bupot = self._teknik(bill)
        bupot.write({"tarif": 0.0, "fasilitas": "NONE"})
        with self.assertRaisesRegex(UserError, "tarif 0"):
            bupot._check_before_send()

    def test_two_sent_bupots_full_credit_note_two_activities(self):
        bill = self._bill([(10_000_000, self.pph23), (20_000_000, self.pph42)])
        for bupot in bill.coretax_bupot_ids:
            bupot.write({"aksatax_id": "x-%s" % bupot.id, "state": "draft"})
        bill._reverse_moves([{"invoice_date": bill.invoice_date}], cancel=True)
        self.assertEqual(len(bill.activity_ids.filtered(lambda a: "Pembetulan" in (a.summary or ""))), 2)
        for bupot in bill.coretax_bupot_ids:
            self.assertEqual(len(bupot.message_ids.filtered(lambda m: "DPP tagihan berubah" in (m.body or ""))), 1)

    def test_credit_note_after_tax_gets_object_later(self):
        tax = self.pph23.copy({"name": "PPh lama", "coretax_tax_object_id": False})
        bill = self._bill([(10_000_000, tax)], post=True)
        self.assertFalse(bill.invoice_line_ids.coretax_tax_object_id)
        tax.coretax_tax_object_id = self.obj_teknik
        refund = bill._reverse_moves([{"invoice_date": bill.invoice_date}], cancel=True)
        self.assertEqual(refund.invoice_line_ids.coretax_tax_object_id, self.obj_teknik)

    # --- review 1.12: kirim ulang, bupot hilang atau diganti di PajakMu ---

    def test_send_error_keeps_version_for_transient_and_conflict(self):
        bill = self._bill([(10_000_000, self.pph23)])
        bupot = self._teknik(bill)
        self.partner_a.with_company(bill.company_id).coretax_counterparty_id = CP_ID

        def timeout(params, body):
            raise requests.Timeout("habis waktu")

        unavailable = FakeResponse(503, {"error": {"code": "UNAVAILABLE", "message": "x"}}, headers={"Retry-After": "0"})
        keys = []
        for code, answer, version in (
                ("TIMEOUT", timeout, 1), ("UNAVAILABLE", unavailable, 1),
                ("IDEMPOTENCY_CONFLICT", (409, {"error": {"code": "IDEMPOTENCY_CONFLICT", "message": "x"}}), 1),
                ("VALIDATION", (422, {"error": {"code": "VALIDATION", "message": "Tarif salah"}}), 2)):
            fake, patcher = self._patch({("POST", "/bupot-unifikasi"): answer})
            with patcher:
                bupot.action_send_draft()
            keys.append(fake.calls[-1]["headers"]["Idempotency-Key"])
            self.assertEqual((bupot.state, bupot.version), ("error", version), code)
        # kiriman yang mungkin sudah diterima PajakMu diulang dengan kunci yang sama (v1)
        self.assertEqual(len(set(keys)), 1)
        self.assertTrue(keys[0].endswith("-v1"))
        fake, patcher = self._patch({("POST", "/bupot-unifikasi"): (201, {"id": BUPOT_ID, "status": "DRAFT"})})
        with patcher:
            bupot.action_send_draft()
        self.assertTrue(fake.calls[-1]["headers"]["Idempotency-Key"].endswith("-v2"))
        self.assertEqual(bupot.state, "draft")

    def test_send_idempotency_conflict_asks_to_check_pajakmu(self):
        bill = self._bill([(10_000_000, self.pph23)])
        bupot = self._teknik(bill)
        self.partner_a.with_company(bill.company_id).coretax_counterparty_id = CP_ID
        _fake, patcher = self._patch({("POST", "/bupot-unifikasi"): (
            409, {"error": {"code": "IDEMPOTENCY_CONFLICT", "message": "x"}})})
        with patcher:
            bupot.action_send_draft()
        self.assertEqual((bupot.state, bupot.version), ("error", 1))
        self.assertIn("mungkin sudah ada di PajakMu", bupot.last_error)

    def test_idempotency_conflict_released_by_manager(self):
        """Tanpa jalan keluar, setiap kirim ulang memakai kunci yang sama dan bentrok lagi. Administrator Coretax yang
        sudah memeriksa PajakMu melepasnya: versi (kunci) naik dan kirim ulang membuat bukti potong baru."""
        bill = self._bill([(10_000_000, self.pph23)])
        bupot = self._teknik(bill)
        self.partner_a.with_company(bill.company_id).coretax_counterparty_id = CP_ID
        _fake, patcher = self._patch({("POST", "/bupot-unifikasi"): (
            409, {"error": {"code": "IDEMPOTENCY_CONFLICT", "message": "x"}})})
        with patcher:
            bupot.action_send_draft()
        self.assertRecordValues(bupot, [{"state": "error", "version": 1, "error_code": "IDEMPOTENCY_CONFLICT"}])
        user = self._plain_user("coretax_integration.group_coretax_user")
        with self.assertRaises(AccessError):
            bupot.with_user(user).action_coretax_release_link()
        bupot.action_coretax_release_link()
        self.assertRecordValues(bupot, [{"state": "error", "version": 2, "error_code": False, "aksatax_id": False}])
        self.assertIn("PajakMu", bupot.message_ids[0].body)
        self.assertIn(self.env.user.name, bupot.message_ids[0].body)
        fake, patcher = self._patch({("POST", "/bupot-unifikasi"): (201, {"id": BUPOT_ID, "status": "DRAFT"})})
        with patcher:
            bupot.action_send_draft()
        self.assertTrue(fake.calls[-1]["headers"]["Idempotency-Key"].endswith("-v2"))
        self.assertEqual(bupot.state, "draft")

    def _at_pajakmu(self, state, **vals):
        bill = self._bill([(10_000_000, self.pph23)])
        bupot = self._teknik(bill)
        bupot.write({"aksatax_id": BUPOT_ID, "state": state, **vals})
        return bill, bupot

    def _refresh(self, bupot, answer):
        fake, patcher = self._patch({("GET", f"/dokumen/bupot-unifikasi/{BUPOT_ID}"): answer})
        with patcher:
            bupot.action_refresh()
        return fake

    def test_refresh_not_found_draft_unlocks_bill(self):
        bill, bupot = self._at_pajakmu("draft")
        self._refresh(bupot, NOT_FOUND)
        # draf dihapus di PajakMu: tautan lepas, versi naik (kirim ulang tidak memutar ulang jawaban lama)
        self.assertRecordValues(bupot, [{"state": "error", "aksatax_id": False, "version": 2, "error_code": False}])
        self.assertIn("tidak ditemukan di PajakMu", bupot.last_error)
        self.assertIn(BUPOT_ID, bupot.message_ids[0].body)
        bill.button_draft()
        self.assertEqual(bill.state, "draft")

    def test_refresh_not_found_sent_keeps_link_until_manager_releases(self):
        bill, bupot = self._at_pajakmu("submitted", nomor_bupot="2600000001")
        self._refresh(bupot, NOT_FOUND)
        self.assertRecordValues(bupot, [{"state": "submitted", "aksatax_id": BUPOT_ID, "error_code": "NOT_FOUND",
                                         "version": 1}])
        self.assertIn("tidak ditemukan di PajakMu", bupot.last_error)
        with self.assertRaisesRegex(UserError, "PajakMu"):
            bill.button_draft()
        # sinkron berkala tidak menanyakannya lagi
        bupot.last_sync = fields.Datetime.now() - timedelta(hours=1)
        fake, patcher = self._patch({})
        with patcher:
            self.connection._refresh_pending(self.connection._client())
        self.assertFalse([c for c in fake.calls if BUPOT_ID in c["path"]])
        user = self._plain_user("coretax_integration.group_coretax_user")
        with self.assertRaises(AccessError):
            bupot.with_user(user).action_coretax_release_link()
        bupot.action_coretax_release_link()
        self.assertRecordValues(bupot, [{"state": "error", "aksatax_id": False, "error_code": False, "version": 2}])
        self.assertIn("dilepas", bupot.message_ids[0].body)
        bill.button_draft()
        self.assertEqual(bill.state, "draft")

    def test_refresh_found_again_clears_not_found(self):
        _bill, bupot = self._at_pajakmu("submitted", error_code="NOT_FOUND", last_error="x")
        self._refresh(bupot, (200, {"jenis": "bupot-unifikasi", "id": BUPOT_ID, "status": "APPROVED",
                                    "nomor": "2600000001", "lastError": None}))
        self.assertRecordValues(bupot, [{"state": "approved", "error_code": False, "last_error": False,
                                         "nomor_bupot": "2600000001"}])

    def test_sync_polls_draft_bupot(self):
        _bill, bupot = self._at_pajakmu("draft", last_sync=fields.Datetime.now() - timedelta(hours=1))
        _fake, patcher = self._patch({
            ("GET", f"/dokumen/bupot-unifikasi/{BUPOT_ID}"): NOT_FOUND,
            ("GET", "/events"): (200, {"data": [], "next_after": 0, "has_more": False}),
        })
        with patcher:
            self.connection._sync()
        self.assertRecordValues(bupot, [{"state": "error", "aksatax_id": False}])

    def test_release_link_only_when_not_found_or_replaced(self):
        bill, bupot = self._at_pajakmu("approved")
        with self.assertRaisesRegex(UserError, "hanya bisa dilepas"):
            bupot.action_coretax_release_link()
        # diganti pembetulan yang tidak dikenal Odoo: tetap mengunci tagihan sampai tautannya dilepas
        bupot.state = "replaced"
        with self.assertRaisesRegex(UserError, "PajakMu"):
            bill.button_draft()
        bupot.action_coretax_release_link()
        self.assertFalse(bupot.aksatax_id)
        bill.button_draft()
        self.assertEqual(bill.state, "draft")

    def test_error_bupot_does_not_lock_bill(self):
        bill, _bupot = self._at_pajakmu("error")
        bill.button_draft()
        self.assertEqual(bill.state, "draft")
