from odoo.tests import Form, tagged
from odoo.tools.safe_eval import safe_eval

from .test_dokumen_lain import DokumenLainCommon

# Nilai awal yang dipasang tindakan menu (sama dengan dialog "Buat dokumen lain" di PajakMu).
AWAL = {"default_detail_transaksi": "TD.00311", "default_kode_dokumen": "OSD.00704",
        "default_dokumen_transaksi": False, "default_npwp_lawan": "0000000000000000"}


@tagged("post_install", "-at_install")
class TestDokumenLainForm(DokumenLainCommon):
    """Formulir Dokumen Lain mengikuti dialog PajakMu: isian awal, pilihan bertahap, PPN otomatis, sakelar."""

    def _form(self, **context):
        return Form(self.env["coretax.dokumen.lain"].with_context(**{**AWAL, **context}))

    def test_menu_action_gives_pajakmu_defaults(self):
        action = self.env["ir.actions.act_window"]._for_xml_id("coretax_integration.action_coretax_dokumen_lain")
        context = action["context"]
        self.assertEqual(safe_eval(context) if isinstance(context, str) else context, AWAL)

    def test_new_document_starts_as_export_peb_for_foreign_counterparty(self):
        form = self._form()
        self.assertEqual(form.sisi, "keluaran")
        self.assertEqual(form.kd_keluaran, "EXPORT")
        self.assertEqual(form.detail_ekspor, "TD.00311")
        self.assertEqual(form.kode_dokumen_ekspor, "OSD.00704")
        self.assertFalse(form.dokumen_transaksi)
        self.assertTrue(form.luar_negeri)
        self.assertEqual(form.npwp_lawan, "0000000000000000")
        self.assertFalse(form.pengganti)
        self.assertEqual(form.jumlah_ppn, 0)

    def test_masa_label_follows_date(self):
        form = self._form()
        form.tanggal_dokumen = "2026-12-10"
        self.assertEqual(form.masa_label, "Desember 2026")
        form.tanggal_dokumen = "2025-03-01"
        self.assertEqual(form.masa_label, "Maret 2025")

    def test_switching_to_delivery_resets_detail_and_code(self):
        form = self._form()
        form.kd_keluaran = "DELIVERY"
        self.assertEqual(form.detail_penyerahan, "TD.00301")
        self.assertFalse(form.kode_dokumen_penyerahan)  # penyerahan boleh tanpa kode dokumen
        form.kode_dokumen_penyerahan = "OSD.00702"
        form.detail_penyerahan = "TD.00305"
        form.kd_keluaran = "EXPORT"
        self.assertEqual(form.detail_ekspor, "TD.00311")
        self.assertEqual(form.kode_dokumen_ekspor, "OSD.00704")

    def test_switching_side_picks_import_defaults(self):
        form = self._form()
        form.sisi = "masukan"
        self.assertEqual(form.kd_transaksi, "IMPORT")
        self.assertEqual(form.detail_impor, "TD.00314")
        form.sisi = "keluaran"
        self.assertEqual(form.kd_keluaran, "EXPORT")
        self.assertEqual(form.detail_ekspor, "TD.00311")
        self.assertEqual(form.kode_dokumen_ekspor, "OSD.00704")

    def test_changing_detail_clears_objects_and_extra_note(self):
        form = self._form()
        form.detail_ekspor = "TD.00313"
        with form.objek_ids.new() as line:
            line.brg_jasa = "services"
            line.kd_brg_jasa_id = self.code_service
            line.nama = "Jasa"
            line.satuan_id = self.uom
            line.harga_satuan = 100
            line.jumlah = 1
        self.assertEqual(len(form.objek_ids), 1)
        form.detail_ekspor = "TD.00311"  # ekspor BKP berwujud tidak memakai barang/jasa
        self.assertEqual(len(form.objek_ids), 0)

    def test_export_ppn_is_zero_and_delivery_ppn_is_automatic(self):
        form = self._form()
        form.jumlah_dpp = 1000000
        self.assertEqual(form.jumlah_ppn, 0)
        form.kd_keluaran = "DELIVERY"
        self.assertEqual(form.jumlah_ppn, 110000)  # 12% x 11/12 x DPP
        form.jumlah_dpp = 2000000
        self.assertEqual(form.jumlah_ppn, 220000)

    def test_manual_ppn_is_kept_when_dpp_changes(self):
        form = self._form()
        form.kd_keluaran = "DELIVERY"
        form.jumlah_dpp = 1000000
        form.jumlah_ppn = 100000
        form.jumlah_dpp = 3000000
        self.assertEqual(form.jumlah_ppn, 100000)

    def test_ppn_rounding_matches_pajakmu(self):
        from ..models.coretax_dokumen_lain import ppn_otomatis
        self.assertEqual(ppn_otomatis(1000000), 110000)
        self.assertEqual(ppn_otomatis(0), 0)
        self.assertEqual(ppn_otomatis(1), 0)
        self.assertEqual(ppn_otomatis(1234567), 135802)

    def test_foreign_switch_sets_and_clears_npwp(self):
        form = self._form()
        form.luar_negeri = False
        self.assertFalse(form.npwp_lawan)
        form.npwp_lawan = "0019632991058000"
        form.luar_negeri = True
        self.assertEqual(form.npwp_lawan, "0000000000000000")

    def test_replacement_switch_sets_flag_and_clears_replaced_fields(self):
        form = self._form()
        form.pengganti = True
        self.assertEqual(form.fg_pengganti, "TD.00401")
        form.nomor_dokumen_diganti = "PEB-0"
        form.tanggal_dokumen_diganti = "2026-10-01"
        form.pengganti = False
        self.assertEqual(form.fg_pengganti, "TD.00400")
        self.assertFalse(form.nomor_dokumen_diganti)
        self.assertFalse(form.tanggal_dokumen_diganti)

    def test_transaction_document_is_uppercased(self):
        form = self._form()
        form.dokumen_transaksi = " osd.00601 "
        self.assertEqual(form.dokumen_transaksi, "OSD.00601")

    def test_saved_form_is_a_valid_document(self):
        form = self._form()
        form.nomor_dokumen = "PEB-FORM-1"
        form.tanggal_dokumen = "2026-10-05"
        form.dokumen_transaksi = "OSD.00601"
        form.nama_lawan = "Google Inc"
        form.alamat_lawan = "Mountain View"
        form.jumlah_dpp = 5000000
        doc = form.save()
        self.assertEqual((doc.sisi, doc.kd_transaksi, doc.detail_transaksi, doc.kode_dokumen),
                         ("keluaran", "EXPORT", "TD.00311", "OSD.00704"))
        self.assertEqual((doc.npwp_lawan, doc.fg_pengganti, doc.masa_pajak, doc.tahun_pajak), ("0000000000000000", "TD.00400", 10, 2026))
        self.assertEqual((doc.jumlah_dpp, doc.jumlah_ppn), (5000000, 0))
        self.assertEqual(self._errors(doc), [])

    def test_saved_delivery_without_document_code(self):
        form = self._form()
        form.kd_keluaran = "DELIVERY"
        form.nomor_dokumen = "INV-DL-1"
        form.tanggal_dokumen = "2026-10-05"
        form.dokumen_transaksi = "OSD.00601"
        form.luar_negeri = False
        form.npwp_lawan = "0019632991058000"
        form.nama_lawan = "PT Pembeli"
        form.alamat_lawan = "Jakarta"
        form.jumlah_dpp = 1000000
        doc = form.save()
        self.assertEqual((doc.kd_transaksi, doc.detail_transaksi, doc.kode_dokumen), ("DELIVERY", "TD.00301", False))
        self.assertEqual(doc.jumlah_ppn, 110000)
        self.assertEqual(self._errors(doc), [])

    def test_saved_import_document(self):
        form = self._form()
        form.sisi = "masukan"
        form.nomor_dokumen = "PIB-FORM-1"
        form.tanggal_dokumen = "2026-10-05"
        form.nama_lawan = "Foreign Co"
        form.ref_doc = "BL-9"
        form.jumlah_dpp = 2000000
        doc = form.save()
        self.assertEqual((doc.sisi, doc.kd_transaksi, doc.detail_transaksi), ("masukan", "IMPORT", "TD.00314"))
        self.assertEqual(doc.jumlah_ppn, 220000)  # 12% x (11/12 x DPP), seperti PajakMu
        self.assertEqual(self._errors(doc), [])

    def test_helper_fields_write_through_to_data(self):
        doc = self._doc(detail_transaksi="TD.00311", objek_ids=False)
        doc.write({"detail_ekspor": "TD.00312", "luar_negeri": False, "pengganti": True})
        self.assertEqual((doc.detail_transaksi, doc.kd_transaksi, doc.fg_pengganti), ("TD.00312", "EXPORT", "TD.00401"))
        self.assertEqual(doc.npwp_lawan, False)
        doc.luar_negeri = True
        self.assertEqual(doc.npwp_lawan, "0000000000000000")

    def test_helper_fields_follow_stored_data(self):
        doc = self._masukan()
        self.assertEqual((doc.detail_impor, doc.detail_ekspor, doc.kd_keluaran), ("TD.00314", False, False))
        self.assertTrue(doc.luar_negeri)
        self.assertEqual(doc.masa_label, "Oktober 2026")

    def test_check_rejects_dates_before_coretax(self):
        doc = self._doc(tanggal_dokumen="2024-12-31")
        self.assertIn("Tanggal dokumen paling awal 1 Jan 2025 (awal Coretax).", self._errors(doc))
        self.assertNotIn("Tanggal dokumen paling awal 1 Jan 2025 (awal Coretax).", self._errors(self._doc(nomor_dokumen="X2")))
