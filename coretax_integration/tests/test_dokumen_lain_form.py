from odoo.exceptions import UserError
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

    def test_export_jkp_picks_djp_codes(self):
        """Ekspor JKP (TD.00313): DJP hanya menerima dokumen transaksi OSD.00605 dan kode dokumen OSD.00701."""
        form = self._form()
        form.detail_ekspor = "TD.00313"
        # kode dokumen TD.00313 tetap (tampil baca-saja), bukan pilihan ekspor
        self.assertEqual(form.kode_dokumen, "OSD.00701")
        self.assertFalse(form.kode_dokumen_ekspor)
        self.assertEqual(form.dokumen_transaksi, "OSD.00605")
        form.detail_ekspor = "TD.00311"
        self.assertEqual(form.kode_dokumen_ekspor, "OSD.00704")
        self.assertEqual(form.kode_dokumen, "OSD.00704")

    def test_export_code_701_is_offered_only_for_jkp(self):
        """OSD.00701 hanya sah untuk ekspor TD.00313: pilihan kode dokumen ekspor lain tetap OSD.00704/OSD.00705."""
        selection = dict(self.env["coretax.dokumen.lain"]._fields["kode_dokumen_ekspor"].selection)
        self.assertEqual(set(selection), {"OSD.00704", "OSD.00705"})

    def test_switching_jkp_to_delivery_drops_jkp_codes(self):
        """Ganti jenis dari ekspor JKP (TD.00313) ke penyerahan: kode bawaan TD.00313 tidak terbawa ke TD.00301."""
        form = self._form()
        form.detail_ekspor = "TD.00313"
        self.assertEqual(form.dokumen_transaksi, "OSD.00605")
        form.kd_keluaran = "DELIVERY"
        self.assertEqual(form.detail_penyerahan, "TD.00301")
        self.assertFalse(form.kode_dokumen_penyerahan)
        self.assertFalse(form.dokumen_transaksi)
        form.dokumen_transaksi = "OSD.00601"
        form.kd_keluaran = "EXPORT"
        # dokumen transaksi isian pengguna (bukan bawaan TD.00313) tetap
        self.assertEqual(form.dokumen_transaksi, "OSD.00601")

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

    # ── audit 10 Des 2026: paritas dengan dialog PajakMu ─────────────
    def test_domestic_partner_keeps_its_npwp_after_foreign_default(self):
        form = self._form()
        self.assertTrue(form.luar_negeri)
        form.partner_id = self.partner_a
        self.assertEqual(form.npwp_lawan, "1234567890123457")
        self.assertFalse(form.luar_negeri)

    def test_export_ppn_is_saved_as_zero_after_switching_from_delivery(self):
        form = self._form()
        form.kd_keluaran = "DELIVERY"
        form.nomor_dokumen = "INV-DL-EKSPOR"
        form.tanggal_dokumen = "2026-10-05"
        form.dokumen_transaksi = "OSD.00601"
        form.nama_lawan = "Google Inc"
        form.alamat_lawan = "Mountain View"
        form.jumlah_dpp = 1000000
        doc = form.save()
        self.assertEqual(doc.jumlah_ppn, 110000)
        with Form(doc) as edit:
            edit.kd_keluaran = "EXPORT"
        self.assertEqual((doc.kd_transaksi, doc.jumlah_ppn), ("EXPORT", 0))
        self.assertEqual(doc._payload()["jumlahPpn"], 0)

    def test_export_payload_never_carries_ppn(self):
        doc = self._doc()
        doc.write({"jumlah_ppn": 5000})
        self.assertEqual(doc._payload()["jumlahPpn"], 0)

    def test_extra_note_is_a_coretax_choice_for_td307_and_td308(self):
        labels = dict(self.env["coretax.dokumen.lain"]._selection_keterangan_07())
        self.assertTrue(labels["TD.00501"].startswith("1 - "))  # uraian dari l10n_id_efaktur_coretax 16 (label e-Faktur lama)
        form = self._form()
        form.kd_keluaran = "DELIVERY"
        form.detail_penyerahan = "TD.00307"
        form.keterangan_07 = "TD.00501"
        self.assertEqual(form.keterangan_tambahan, "TD.00501")
        form.detail_penyerahan = "TD.00308"
        self.assertFalse(form.keterangan_tambahan)
        form.keterangan_08 = "TD.00507"
        self.assertEqual(form.keterangan_tambahan, "TD.00507")

    def test_extra_note_outside_the_list_is_kept(self):
        doc = self._doc(detail_transaksi="TD.00307", kode_dokumen=False, objek_ids=False, jumlah_dpp=1000000,
                        keterangan_tambahan="TD.00599")
        self.assertEqual((doc.keterangan_07, doc.keterangan_tambahan), (False, "TD.00599"))
        doc.nama_lawan = "Google LLC"
        self.assertEqual(doc.keterangan_tambahan, "TD.00599")
        doc.keterangan_07 = "TD.00502"
        self.assertEqual(doc.keterangan_tambahan, "TD.00502")

    def test_delivery_details_use_coretax_labels(self):
        labels = dict(self.env["coretax.dokumen.lain"]._fields["detail_penyerahan"].selection)
        self.assertEqual(labels["TD.00302"], "TD.00302 Kepada Pemungut PPN Instansi Pemerintah")
        self.assertEqual(labels["TD.00310"], "TD.00310 Untuk penyerahan lainnya")

    def test_side_and_company_locked_once_the_draft_is_in_pajakmu(self):
        doc = self._doc(aksatax_id="dl-remote-lock")
        with self.assertRaisesRegex(UserError, "tidak bisa diubah"):
            doc.write({"sisi": "masukan", "detail_transaksi": "TD.00314"})
        doc.write({"sisi": "keluaran", "company_id": doc.company_id.id})  # nilai yang sama tetap boleh
        local = self._doc(nomor_dokumen="PEB-LOKAL")
        local.write({"sisi": "masukan", "detail_transaksi": "TD.00314", "objek_ids": [(5, 0, 0)]})
        self.assertEqual(local.sisi, "masukan")

    def test_new_object_line_defaults_follow_pajakmu(self):
        goods = self.env.ref("l10n_id_efaktur_coretax.product_code_000000_goods")
        service = self.env.ref("l10n_id_efaktur_coretax.product_code_000000_service")
        unit = self.env.ref("l10n_id_efaktur_coretax.uom_code_0018")
        form = self._form()
        form.detail_ekspor = "TD.00312"
        with form.objek_ids.new() as line:
            self.assertEqual((line.brg_jasa, line.kd_brg_jasa_id, line.satuan_id), ("goods", goods, unit))
            line.brg_jasa = "services"
            self.assertEqual(line.kd_brg_jasa_id, service)
            line.brg_jasa = "goods"
            self.assertEqual(line.kd_brg_jasa_id, goods)
            line.nama = "Lisensi"
            line.harga_satuan = 100
        form.detail_ekspor = "TD.00313"
        with form.objek_ids.new() as line:
            self.assertEqual((line.brg_jasa, line.kd_brg_jasa_id), ("services", service))
            line.nama = "Jasa"
            line.harga_satuan = 100

    def test_object_unit_follows_type_like_invoice_lines(self):
        """Satuan baris ikut jenisnya seperti baris faktur: jasa baru bersatuan Lainnya (UM.0033); saat jenis berganti,
        satuan yang tidak cocok diganti satuan bawaan jenis barunya, yang masih cocok tetap (DJP: "SatuanBrgJasa should
        be unit of SERVICES")."""
        unit = self.env.ref("l10n_id_efaktur_coretax.uom_code_0018")
        other = self.env.ref("l10n_id_efaktur_coretax.uom_code_0033")
        hour = self.env.ref("l10n_id_efaktur_coretax.uom_code_0027")
        goods = self.env.ref("l10n_id_efaktur_coretax.product_code_000000_goods")
        form = self._form()
        form.detail_ekspor = "TD.00313"
        with form.objek_ids.new() as line:
            self.assertEqual((line.brg_jasa, line.satuan_id), ("services", other))
            line.satuan_id = hour
            line.brg_jasa = "goods"
            self.assertEqual(line.satuan_id, unit)
            line.brg_jasa = "services"
            self.assertEqual(line.satuan_id, other)
            line.satuan_id = hour
            line.kd_brg_jasa_id = goods
            self.assertEqual((line.brg_jasa, line.satuan_id), ("goods", unit))
            line.satuan_id = other
            line.brg_jasa = "services"
            self.assertEqual(line.satuan_id, other)
            line.nama = "Jasa"
            line.harga_satuan = 100
        form.nomor_dokumen = "PEB-SATUAN"
        form.tanggal_dokumen = "2026-10-05"
        form.nama_lawan = "Google Inc"
        form.alamat_lawan = "Mountain View"
        doc = form.save()
        self.assertEqual(doc.objek_ids.satuan_id, other)
        self.assertEqual(self._errors(doc), [])

    def test_amounts_are_rupiah_whatever_the_company_currency(self):
        idr = self.env.ref("base.IDR")
        self.assertEqual(self._doc().currency_id, idr)
        for model in ("coretax.spt.tahunan", "coretax.spt", "coretax.retur", "coretax.faktur.masukan"):
            with self.subTest(model=model):
                self.assertEqual(self.env[model].new({}).currency_id, idr)
