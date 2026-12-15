from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import CoretaxTestCommon, FakeResponse

DL_ID = "33333333-3333-4333-8333-333333333333"


class DokumenLainCommon(CoretaxTestCommon):
    """Dokumen Lain (dipersamakan faktur pajak): bahan bersama kelas uji."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.code_service = cls.env.ref("l10n_id_efaktur_coretax.product_code_010101_service")
        cls.uom = cls.env.ref("l10n_id_efaktur_coretax.uom_code_0033")

    def _objek(self, **vals):
        return (0, 0, {"brg_jasa": "services", "kd_brg_jasa_id": self.code_service.id, "nama": "Jasa pemrograman",
                       "satuan_id": self.uom.id, "harga_satuan": 500000, "jumlah": 2, **vals})

    def _doc(self, **vals):
        """Dokumen keluaran ekspor JKP (TD.00313) lengkap dengan satu objek; kode yang diterima DJP untuk TD.00313."""
        defaults = {
            "sisi": "keluaran", "detail_transaksi": "TD.00313", "kode_dokumen": "OSD.00701",
            "dokumen_transaksi": "OSD.00605", "nomor_dokumen": "PEB-1", "tanggal_dokumen": "2026-10-05",
            "npwp_lawan": "0000000000000000", "nama_lawan": "Google Inc", "alamat_lawan": "Mountain View",
            "objek_ids": [self._objek()],
        }
        return self.env["coretax.dokumen.lain"].create({**defaults, **vals})

    def _masukan(self, **vals):
        defaults = {
            "sisi": "masukan", "detail_transaksi": "TD.00314", "nomor_dokumen": "PIB-1", "tanggal_dokumen": "2026-10-05",
            "npwp_lawan": "0000000000000000", "nama_lawan": "Foreign Co", "jumlah_dpp": 2000000, "jumlah_ppn": 240000,
            "ref_doc": "BL-77",
        }
        return self.env["coretax.dokumen.lain"].create({**defaults, **vals})

    def _errors(self, doc):
        return [message for level, message in doc._check() if level == "error"]

    def _user(self, login, *group_xmlids, company=None):
        groups = self.env["res.groups"]
        for xmlid in group_xmlids:
            groups |= self.env.ref(xmlid)
        company = company or self.env.company
        return self.env["res.users"].create({
            "name": login, "login": login, "email": f"{login}@example.com", "company_id": company.id, "company_ids": [(6, 0, company.ids)],
            "groups_id": [(6, 0, groups.ids)]})


@tagged("post_install", "-at_install")
class TestDokumenLain(DokumenLainCommon):
    """Model, isian, pemeriksaan, hak akses, dan klien Dokumen Lain."""

    def test_payload_keluaran_export_jasa(self):
        doc = self._doc()
        self.assertEqual(doc._payload(), {
            "sisi": "KELUARAN", "kdTransaksi": "EXPORT", "detailTransaksi": "TD.00313", "kodeDokumen": "OSD.00701",
            "dokumenTransaksi": "OSD.00605", "fgPengganti": "TD.00400", "nomorDokumen": "PEB-1",
            "tanggalDokumen": "2026-10-05", "masaPajak": 10, "tahunPajak": 2026,
            "npwpLawan": "0000000000000000", "namaLawan": "Google Inc",
            "alamatLawan": "Mountain View", "jumlahDpp": 1000000, "jumlahPpn": 0, "jumlahPpnbm": 0,
            "objekFaktur": [{
                "brgJasa": "SERVICES", "kdBrgJasa": "010101", "namaBrgJasa": "Jasa pemrograman",
                "satuanBrgJasa": "UM.0033", "hargaSatuan": 500000, "jmlBrgJasa": 2, "diskon": 0, "tarifPpn": 0,
                "ppn": 0, "tarifPpnbm": 0, "ppnbm": 0}],
        })

    def test_payload_masukan_import(self):
        doc = self._masukan(referensi="REF-9")
        self.assertEqual(doc._payload(), {
            "sisi": "MASUKAN", "kdTransaksi": "IMPORT", "detailTransaksi": "TD.00314", "fgPengganti": "TD.00400",
            "nomorDokumen": "PIB-1", "tanggalDokumen": "2026-10-05", "masaPajak": 10, "tahunPajak": 2026,
            "refDoc": "BL-77", "npwpLawan": "0000000000000000", "namaLawan": "Foreign Co",
            "jumlahDpp": 2000000, "jumlahPpn": 240000, "jumlahPpnbm": 0,
        })

    def test_referensi_is_sent_only_for_export_when_filled(self):
        """DJP menolak referensi pada penyerahan dan impor ("Referensi harus kosong."); tidak pernah diisi otomatis."""
        self.assertEqual(self._doc(referensi="INV-1")._payload()["referensi"], "INV-1")
        self.assertNotIn("referensi", self._doc(nomor_dokumen="PEB-2")._payload())
        delivery = self._doc(nomor_dokumen="D-R", detail_transaksi="TD.00301", kode_dokumen=False, objek_ids=False,
                             jumlah_dpp=1000, referensi="INV-2")
        self.assertNotIn("referensi", delivery._payload())
        self.assertNotIn("referensi", self._masukan(nomor_dokumen="PIB-R", referensi="REF-9")._payload())

    def test_detail_code_rules_follow_djp(self):
        """TD.00313: dokumen transaksi OSD.00605 dan kode dokumen OSD.00701; TD.00301: kode dokumen kosong."""
        doc = self._doc(nomor_dokumen="M1", dokumen_transaksi="OSD.00601")
        self.assertTrue(any("TD.00313" in m and "OSD.00605" in m for m in self._errors(doc)), self._errors(doc))
        doc = self._doc(nomor_dokumen="M2", kode_dokumen="OSD.00704")
        self.assertTrue(any("TD.00313" in m and "OSD.00701" in m for m in self._errors(doc)), self._errors(doc))
        delivery = self._doc(nomor_dokumen="M3", detail_transaksi="TD.00301", kode_dokumen="OSD.00701", objek_ids=False,
                             jumlah_dpp=1000)
        self.assertTrue(any("TD.00301" in m and "kosong" in m for m in self._errors(delivery)), self._errors(delivery))
        other = self._doc(nomor_dokumen="M4", detail_transaksi="TD.00302", kode_dokumen="OSD.00701", objek_ids=False,
                          jumlah_dpp=1000)
        self.assertEqual(self._errors(other), [])
        peb = self._doc(nomor_dokumen="M5", detail_transaksi="TD.00311", kode_dokumen="OSD.00701", objek_ids=False,
                        jumlah_dpp=1000, dokumen_transaksi="OSD.00601")
        self.assertTrue(any("OSD.00701" in m for m in self._errors(peb)), self._errors(peb))

    def test_codes_default_from_detail(self):
        """Tanpa kode: TD.00313 memakai OSD.00605 dan OSD.00701; penyerahan tanpa kode dokumen."""
        doc = self.env["coretax.dokumen.lain"].create({
            "sisi": "keluaran", "detail_transaksi": "TD.00313", "nomor_dokumen": "DEF-1", "tanggal_dokumen": "2026-10-05",
            "npwp_lawan": "0" * 16, "nama_lawan": "X", "alamat_lawan": "Y", "objek_ids": [self._objek()]})
        self.assertEqual((doc.dokumen_transaksi, doc.kode_dokumen), ("OSD.00605", "OSD.00701"))
        self.assertEqual(self._errors(doc), [])

    def test_amounts_must_be_whole_rupiah(self):
        """DJP: "JumlahDpp tidak boleh memiliki angka di belakang koma atau titik"."""
        for field in ("jumlah_dpp", "jumlah_ppn", "jumlah_ppnbm"):
            doc = self._masukan(nomor_dokumen=f"PIB-{field}", **{field: 1000.5})
            self.assertTrue(any("bulat" in m for m in self._errors(doc)), (field, self._errors(doc)))
        self.assertEqual(self._errors(self._masukan(nomor_dokumen="PIB-OK", jumlah_dpp=1000, jumlah_ppn=120)), [])

    def test_payload_pengganti_includes_replaced_document(self):
        doc = self._masukan(fg_pengganti="TD.00401", nomor_dokumen_diganti="PIB-0", tanggal_dokumen_diganti="2026-09-30")
        payload = doc._payload()
        self.assertEqual(payload["fgPengganti"], "TD.00401")
        self.assertEqual(payload["nomorDokumenDiganti"], "PIB-0")
        self.assertEqual(payload["tanggalDokumenDiganti"], "2026-09-30")
        self.assertNotIn("nomorDokumenDiganti", self._masukan(nomor_dokumen="PIB-2")._payload())

    def test_complete_documents_have_no_errors(self):
        self.assertEqual(self._errors(self._doc()), [])
        self.assertEqual(self._errors(self._masukan()), [])

    def test_masa_given_tahun_still_computed_from_date(self):
        doc = self.env["coretax.dokumen.lain"].create({
            "sisi": "masukan", "detail_transaksi": "TD.00314", "nomor_dokumen": "PIB-M", "tanggal_dokumen": "2026-10-05",
            "masa_pajak": 9, "npwp_lawan": "0" * 16, "nama_lawan": "X"})
        self.assertEqual((doc.masa_pajak, doc.tahun_pajak), (9, 2026))
        other = self.env["coretax.dokumen.lain"].create({
            "sisi": "masukan", "detail_transaksi": "TD.00314", "nomor_dokumen": "PIB-T", "tanggal_dokumen": "2026-10-05",
            "tahun_pajak": 2025, "npwp_lawan": "0" * 16, "nama_lawan": "X"})
        self.assertEqual((other.masa_pajak, other.tahun_pajak), (10, 2025))

    def test_totals_follow_objects(self):
        doc = self._doc(objek_ids=[self._objek(), self._objek(harga_satuan=250000, jumlah=1, diskon=10000, tarif_ppn=12, ppn=28800)])
        self.assertEqual(doc.jumlah_dpp, 1240000)
        self.assertEqual(doc.jumlah_ppn, 0)  # ekspor tidak terutang PPN (PajakMu mengirim 0), PPN baris tidak dijumlahkan

    def test_kd_transaksi_follows_detail(self):
        self.assertEqual(self._doc(detail_transaksi="TD.00311", objek_ids=False).kd_transaksi, "EXPORT")
        self.assertEqual(self._doc(nomor_dokumen="P2", detail_transaksi="TD.00301", kode_dokumen=False,
                                   objek_ids=False, jumlah_dpp=1).kd_transaksi, "DELIVERY")
        self.assertEqual(self._masukan().kd_transaksi, "IMPORT")

    def test_check_requires_object_for_td312_td313(self):
        for detail in ("TD.00312", "TD.00313"):
            doc = self._doc(nomor_dokumen=detail, detail_transaksi=detail, objek_ids=False, jumlah_dpp=1000)
            self.assertTrue(any("barang/jasa" in message.lower() for message in self._errors(doc)), detail)

    def test_check_rejects_objects_on_other_details(self):
        doc = self._doc(detail_transaksi="TD.00311")
        self.assertTrue(any("TD.00312 dan TD.00313" in message for message in self._errors(doc)))

    def test_check_detail_must_belong_to_sisi(self):
        doc = self._doc(detail_transaksi="TD.00314")
        self.assertTrue(any("TD.00314" in message and "keluaran" in message for message in self._errors(doc)))
        doc = self._masukan(nomor_dokumen="PIB-X", detail_transaksi="TD.00311")
        self.assertTrue(any("TD.00311" in message and "masukan" in message for message in self._errors(doc)))

    def test_check_kode_dokumen_rules(self):
        self.assertTrue(any("Kode dokumen" in m for m in self._errors(self._doc(kode_dokumen=False))))
        delivery = self._doc(nomor_dokumen="D1", detail_transaksi="TD.00301", kode_dokumen=False, objek_ids=False, jumlah_dpp=1)
        self.assertEqual(self._errors(delivery), [])
        wrong = self._doc(nomor_dokumen="D2", detail_transaksi="TD.00301", kode_dokumen="OSD.00704", objek_ids=False, jumlah_dpp=1)
        self.assertTrue(any("Kode dokumen" in m for m in self._errors(wrong)))

    def test_check_keterangan_tambahan(self):
        base = {"detail_transaksi": "TD.00307", "kode_dokumen": False, "objek_ids": False, "jumlah_dpp": 1}
        self.assertTrue(any("Keterangan tambahan" in m for m in self._errors(self._doc(nomor_dokumen="K1", **base))))
        self.assertEqual(self._errors(self._doc(nomor_dokumen="K2", keterangan_tambahan="TD.00501", **base)), [])
        other = self._doc(nomor_dokumen="K3", keterangan_tambahan="TD.00501", detail_transaksi="TD.00301",
                          kode_dokumen=False, objek_ids=False, jumlah_dpp=1)
        self.assertTrue(any("Keterangan tambahan" in m for m in self._errors(other)))

    def test_check_pengganti_requires_replaced_number_and_date(self):
        errors = self._errors(self._masukan(fg_pengganti="TD.00401"))
        self.assertTrue(any("Nomor dokumen yang diganti" in m for m in errors))
        self.assertTrue(any("Tanggal dokumen yang diganti" in m for m in errors))

    def test_check_npwp_must_be_16_digits(self):
        self.assertTrue(any("NPWP" in m for m in self._errors(self._masukan(npwp_lawan="123"))))
        old = self._masukan(nomor_dokumen="PIB-15", npwp_lawan="12.345.678.9-012.345")
        self.assertEqual(old._payload()["npwpLawan"], "0123456789012345")
        self.assertEqual(self._errors(old), [])

    def test_check_required_fields_and_ranges(self):
        doc = self._doc(nomor_dokumen="  ", nama_lawan=False, alamat_lawan=False, dokumen_transaksi="XYZ", masa_pajak=13)
        text = " ".join(self._errors(doc))
        for fragment in ("Nomor dokumen", "Nama lawan", "Alamat lawan", "OSD.006", "Masa pajak"):
            self.assertIn(fragment, text)

    def test_check_object_lines(self):
        bad = self._objek(kd_brg_jasa_id=False, nama=False, satuan_id=False, jumlah=0)
        text = " ".join(self._errors(self._doc(objek_ids=[bad])))
        for fragment in ("Kode barang/jasa", "Nama barang/jasa", "Satuan", "Jumlah"):
            self.assertIn(fragment, text)

    def test_check_object_unit_must_fit_type(self):
        """DJP menolak satuan barang pada jasa ("ObjekFaktur(1) SatuanBrgJasa should be unit of SERVICES") dan
        sebaliknya; aturannya sama dengan baris faktur (UM.0023-UM.0031 khusus jasa, UM.0033 untuk keduanya)."""
        unit = self.env.ref("l10n_id_efaktur_coretax.uom_code_0018")
        hour = self.env.ref("l10n_id_efaktur_coretax.uom_code_0027")
        doc = self._doc(objek_ids=[self._objek(satuan_id=unit.id)])
        text = " ".join(self._errors(doc))
        self.assertIn("Barang/jasa 1", text)
        self.assertIn("UM.0018", text)
        self.assertIn("jasa", text)
        goods = self._doc(nomor_dokumen="PEB-2", detail_transaksi="TD.00312", objek_ids=[
            self._objek(brg_jasa="goods", kd_brg_jasa_id=self.env.ref("l10n_id_efaktur_coretax.product_code_000000_goods").id,
                        satuan_id=hour.id)])
        self.assertIn("UM.0027", " ".join(self._errors(goods)))
        self.assertFalse(self._errors(self._doc(nomor_dokumen="PEB-3", objek_ids=[self._objek(satuan_id=hour.id)])))

    def test_object_unit_defaults_and_follows_type_outside_the_form(self):
        """Baris dibuat tanpa satuan (mis. impor, kode) mendapat satuan bawaan jenisnya; jenis yang diganti lewat write
        mengganti satuan yang tidak cocok, satuan yang diberikan bersama jenisnya tidak diubah."""
        unit = self.env.ref("l10n_id_efaktur_coretax.uom_code_0018")
        other = self.env.ref("l10n_id_efaktur_coretax.uom_code_0033")
        hour = self.env.ref("l10n_id_efaktur_coretax.uom_code_0027")
        def tanpa_satuan(**vals):
            values = self._objek(**vals)[2]
            del values["satuan_id"]
            return (0, 0, values)

        doc = self._doc(objek_ids=[tanpa_satuan()])
        line = doc.objek_ids
        self.assertEqual(line.satuan_id, other)
        goods_doc = self._doc(nomor_dokumen="PEB-2", objek_ids=[tanpa_satuan(brg_jasa="goods")])
        self.assertEqual(goods_doc.objek_ids.satuan_id, unit)
        line.satuan_id = hour
        line.brg_jasa = "goods"
        self.assertEqual(line.satuan_id, unit)
        line.write({"brg_jasa": "services", "satuan_id": hour.id})
        self.assertEqual(line.satuan_id, hour)
        line.write({"brg_jasa": "goods", "satuan_id": hour.id})
        self.assertEqual(line.satuan_id, hour, "satuan yang dipilih bersama jenisnya dibiarkan; pemeriksaan menolaknya")

    def test_copy_fits_object_unit_to_type(self):
        """Duplikat dokumen (mis. yang ditolak DJP karena satuan) memakai satuan yang cocok dengan jenis tiap baris."""
        unit = self.env.ref("l10n_id_efaktur_coretax.uom_code_0018")
        doc = self._doc(objek_ids=[self._objek(satuan_id=unit.id)])
        self.assertEqual(doc.copy({"nomor_dokumen": "PEB-COPY"}).objek_ids.satuan_id.code, "UM.0033")

    def test_upgrade_fits_units_of_draft_object_lines(self):
        """Migrasi 1.22.0: baris barang/jasa dokumen draft yang satuannya tidak cocok dengan jenisnya diganti satuan
        bawaan jenisnya; dokumen yang sudah dikirim tidak diubah."""
        import glob
        import importlib.util
        import os

        unit = self.env.ref("l10n_id_efaktur_coretax.uom_code_0018")
        hour = self.env.ref("l10n_id_efaktur_coretax.uom_code_0027")
        goods_code = self.env.ref("l10n_id_efaktur_coretax.product_code_000000_goods").id
        draft = self._doc(objek_ids=[self._objek(satuan_id=unit.id), self._objek(satuan_id=hour.id),
                                     self._objek(brg_jasa="goods", kd_brg_jasa_id=goods_code, satuan_id=hour.id)])
        sent = self._doc(nomor_dokumen="PEB-SENT", objek_ids=[self._objek(satuan_id=unit.id)])
        sent.write({"state": "submitted", "aksatax_id": DL_ID})
        [path] = glob.glob(os.path.join(os.path.dirname(__file__), "..", "migrations", "*.1.22.0", "post-migration.py"))
        spec = importlib.util.spec_from_file_location("coretax_integration_migration_1220c", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.env.flush_all()
        module.migrate(self.env.cr, "20.0.1.21.0")
        self.env.invalidate_all()
        self.assertEqual([line.satuan_id.code for line in draft.objek_ids.sorted("id")], ["UM.0033", "UM.0027", "UM.0018"])
        self.assertEqual(sent.objek_ids.satuan_id.code, "UM.0018")

    def test_partner_fills_counterparty_fields(self):
        doc = self._masukan(partner_id=self.partner_a.id, npwp_lawan=False, nama_lawan=False)
        doc._onchange_partner_id()
        self.assertEqual(doc.npwp_lawan, "1234567890123457")
        self.assertEqual(doc.nama_lawan, self.partner_a.name)
        old = self.env["res.partner"].with_context(no_vat_validation=True).create({
            "name": "PT Lama", "vat": "123456789012345", "country_id": self.env.ref("base.id").id})
        doc.partner_id = old
        doc._onchange_partner_id()
        self.assertEqual(doc.npwp_lawan, "0123456789012345")

    def test_foreign_partner_gets_zero_npwp(self):
        foreign = self.env["res.partner"].create({"name": "Google Inc", "country_id": self.env.ref("base.us").id,
                                                  "street": "1600 Amphitheatre", "city": "Mountain View"})
        doc = self._doc(partner_id=foreign.id, npwp_lawan=False, alamat_lawan=False)
        doc._onchange_partner_id()
        self.assertEqual(doc.npwp_lawan, "0000000000000000")
        self.assertIn("Mountain View", doc.alamat_lawan)

    def test_catalog_constants(self):
        from ..models import coretax_dokumen_lain as dl
        self.assertEqual([code for code, _label in dl.DL_DETAIL if code < "TD.00311"],
                         [f"TD.003{i:02d}" for i in range(1, 11)])
        self.assertEqual([code for code, _label in dl.DL_DETAIL if "TD.00311" <= code <= "TD.00313"],
                         ["TD.00311", "TD.00312", "TD.00313"])
        self.assertEqual([code for code, _label in dl.DL_DETAIL if code >= "TD.00314"], ["TD.00314", "TD.00315", "TD.00316"])
        self.assertEqual([code for code, _label in dl.DL_KODE_DOKUMEN], ["OSD.00701", "OSD.00702", "OSD.00703", "OSD.00704", "OSD.00705"])
        self.assertEqual([code for code, _label in dl.DL_FG_PENGGANTI], ["TD.00400", "TD.00401"])
        self.assertEqual(dl.DL_DETAIL_WAJIB_OBJEK, ("TD.00312", "TD.00313"))
        self.assertEqual(dl.DL_DETAIL_WAJIB_KETERANGAN, ("TD.00307", "TD.00308"))
        self.assertEqual(sorted(dl.DL_STATES), ["APPROVED", "CANCELLED", "CANCEL_REQUESTED", "DRAFT", "REJECTED", "SUBMITTED"])

    def test_unlink_only_draft(self):
        doc = self._masukan()
        doc.state = "submitted"
        with self.assertRaises(UserError):
            doc.unlink()
        doc.state = "draft"
        doc.unlink()
        self.assertFalse(doc.exists())

    def test_plain_coretax_user_can_create_and_read(self):
        user = self._user("dl_user", "coretax_integration.group_coretax_user")
        doc = self.env["coretax.dokumen.lain"].with_user(user).create({
            "sisi": "masukan", "detail_transaksi": "TD.00314", "nomor_dokumen": "PIB-U", "tanggal_dokumen": "2026-10-05",
            "npwp_lawan": "0000000000000000", "nama_lawan": "Foreign Co", "jumlah_dpp": 1000, "jumlah_ppn": 120})
        self.assertEqual(doc.with_user(user).name, "PIB-U")
        doc.with_user(user).write({"jumlah_dpp": 2000})
        doc.with_user(user).unlink()

    def test_company_rule(self):
        other = self.env["res.company"].create({"name": "Perusahaan Lain"})
        doc = self.env["coretax.dokumen.lain"].create({
            "company_id": other.id, "sisi": "masukan", "detail_transaksi": "TD.00314", "nomor_dokumen": "PIB-O",
            "tanggal_dokumen": "2026-10-05", "npwp_lawan": "0000000000000000", "nama_lawan": "Foreign Co"})
        user = self._user("dl_company_user", "coretax_integration.group_coretax_user")
        self.assertFalse(self.env["coretax.dokumen.lain"].with_user(user).search([("id", "=", doc.id)]))
        with self.assertRaises(AccessError):
            doc.with_user(user).read(["name"])

    def test_client_dokumen_lain_requests(self):
        fake, patcher = self._patch({
            ("GET", "/dokumen-lain"): (200, {"data": [], "total": 0}),
            ("POST", "/dokumen-lain"): (201, {"id": DL_ID, "status": "DRAFT"}),
            ("PUT", f"/dokumen-lain/{DL_ID}"): (200, {"id": DL_ID, "status": "DRAFT"}),
            ("GET", f"/dokumen-lain/{DL_ID}"): (200, {"id": DL_ID, "status": "DRAFT"}),
            ("DELETE", f"/dokumen-lain/{DL_ID}"): (204, None),
            ("POST", f"/dokumen-lain/{DL_ID}/kirim"): (202, {"id": DL_ID, "status": "SUBMITTED"}),
            ("POST", f"/dokumen-lain/{DL_ID}/segarkan"): (200, {"id": DL_ID, "status": "APPROVED"}),
            ("POST", f"/dokumen-lain/{DL_ID}/batal"): (202, {"id": DL_ID, "status": "CANCEL_REQUESTED"}),
            ("GET", f"/dokumen-lain/{DL_ID}/pdf"): (200, None),
        })
        client = self.connection._client()
        with patcher:
            client.list_dokumen_lain(sisi="KELUARAN", masa=10, tahun=2026)
            client.create_dokumen_lain({"sisi": "MASUKAN"}, "key-create")
            client.update_dokumen_lain(DL_ID, {"sisi": "MASUKAN"})
            client.get_dokumen_lain(DL_ID)
            self.assertEqual(client.delete_dokumen_lain(DL_ID), {})
            client.send_dokumen_lain(DL_ID, "key-kirim", lanjutkan_masa_berlaku=True)
            client.refresh_dokumen_lain(DL_ID)
            client.refresh_dokumen_lain(DL_ID)
            client.cancel_dokumen_lain(DL_ID, "Salah nomor dokumen", "key-batal")
        calls = [(c["method"], c["path"]) for c in fake.calls]
        self.assertEqual(calls[:5], [("GET", "/dokumen-lain"), ("POST", "/dokumen-lain"), ("PUT", f"/dokumen-lain/{DL_ID}"),
                                     ("GET", f"/dokumen-lain/{DL_ID}"), ("DELETE", f"/dokumen-lain/{DL_ID}")])
        self.assertEqual(fake.calls[0]["params"], {"limit": 25, "sisi": "KELUARAN", "masa": 10, "tahun": 2026})
        by_path = {c["path"]: c for c in fake.calls if c["method"] == "POST"}
        self.assertEqual(by_path["/dokumen-lain"]["headers"]["Idempotency-Key"], "key-create")
        self.assertEqual(by_path[f"/dokumen-lain/{DL_ID}/kirim"]["headers"]["Idempotency-Key"], "key-kirim")
        self.assertEqual(by_path[f"/dokumen-lain/{DL_ID}/kirim"]["json"], {"lanjutkanMasaBerlaku": True})
        self.assertEqual(by_path[f"/dokumen-lain/{DL_ID}/batal"]["json"], {"alasan": "Salah nomor dokumen"})
        refresh_keys = [c["headers"]["Idempotency-Key"] for c in fake.calls if c["path"].endswith("/segarkan")]
        self.assertEqual(len(refresh_keys), 2)
        self.assertNotEqual(refresh_keys[0], refresh_keys[1])
        self.assertNotIn("Idempotency-Key", fake.calls[2]["headers"])  # PUT idempoten


def dl_body(status="DRAFT", **extra):
    """Bentuk `publicDokumenLain` PajakMu."""
    return {"id": DL_ID, "sisi": "KELUARAN", "status": status, "nomorDokumen": "PEB-1", "referensi": "odoo-1",
            "kodeApproval": None, "statusKredit": None, "masaKredit": None, "tahunKredit": None, "alasanBatal": None,
            "lastError": None, **extra}


def dl_error(status, code, message, **extra):
    return (status, {"error": {"code": code, "message": message, **extra}})


@tagged("post_install", "-at_install")
class TestDokumenLainKirim(DokumenLainCommon):
    """Kirim ke DJP, perbarui status, hapus draf, dan penguncian dokumen yang sudah dikirim."""

    def _routes(self, overrides=None):
        routes = {
            ("POST", "/dokumen-lain"): (201, dl_body()),
            ("PUT", f"/dokumen-lain/{DL_ID}"): (200, dl_body()),
            ("POST", f"/dokumen-lain/{DL_ID}/kirim"): (202, {"id": DL_ID, "status": "SUBMITTED"}),
            ("POST", f"/dokumen-lain/{DL_ID}/segarkan"): (200, dl_body("APPROVED", kodeApproval="KA-1")),
            ("GET", f"/dokumen-lain/{DL_ID}"): (200, dl_body()),
            ("DELETE", f"/dokumen-lain/{DL_ID}"): (204, None),
        }
        routes.update(overrides or {})
        return routes

    def _send(self, doc, routes=None):
        fake, patcher = self._patch(routes or self._routes())
        with patcher:
            result = doc.action_send()
        return fake, result

    def _paths(self, fake):
        return [(c["method"], c["path"]) for c in fake.calls]

    def test_document_created_in_pajakmu_from_odoo_is_self_recorded(self):
        """Dokumen tarikan yang tautannya dilepas lalu dikirim dari Odoo menjadi rekaman sendiri di PajakMu."""
        doc = self._doc()
        doc.asal_dokumen = "prepopulated"
        fake, patcher = self._patch({
            ("POST", "/dokumen-lain"): (201, dl_body()),
            ("PUT", f"/dokumen-lain/{DL_ID}"): (200, dl_body()),
            ("POST", f"/dokumen-lain/{DL_ID}/kirim"): (202, {"id": DL_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            doc.action_send()
        self.assertEqual((doc.aksatax_id, doc.asal_dokumen), (DL_ID, "rekam"))

    def test_send_creates_then_submits(self):
        doc = self._doc()
        fake, _result = self._send(doc)
        self.assertEqual(self._paths(fake), [("POST", "/dokumen-lain"), ("POST", f"/dokumen-lain/{DL_ID}/kirim")])
        self.assertEqual(doc.aksatax_id, DL_ID)
        self.assertEqual(doc.state, "submitted")
        self.assertEqual(fake.calls[0]["json"], doc._payload())
        keys = [c["headers"]["Idempotency-Key"] for c in fake.calls]
        self.assertNotEqual(keys[0], keys[1])
        self.assertTrue(all(key.startswith("odoo-") and f"-dokumen-lain-{doc.id}-v1-" in key for key in keys))

    def test_idempotency_keys_are_stable_across_retries(self):
        doc = self._doc()
        fake_a, _r = self._send(doc, self._routes({("POST", f"/dokumen-lain/{DL_ID}/kirim"): dl_error(503, "UNAVAILABLE", "Mitra PJAP sibuk")}))
        self.assertEqual(doc.state, "draft")
        self.assertEqual(doc.aksatax_id, DL_ID)
        fake_b, _r = self._send(doc)
        key = lambda fake, path: next(c["headers"]["Idempotency-Key"] for c in fake.calls if c["path"] == path)  # noqa: E731
        self.assertEqual(key(fake_a, f"/dokumen-lain/{DL_ID}/kirim"), key(fake_b, f"/dokumen-lain/{DL_ID}/kirim"))

    def test_resend_after_failed_submit_updates_instead_of_creating(self):
        doc = self._doc()
        failing = self._routes({("POST", f"/dokumen-lain/{DL_ID}/kirim"): dl_error(503, "UNAVAILABLE", "Mitra PJAP sibuk")})
        fake_a, _r = self._send(doc, failing)
        paths = self._paths(fake_a)  # klien boleh mengulang kirim yang 503; yang penting draf dibuat sekali
        self.assertEqual(paths[0], ("POST", "/dokumen-lain"))
        self.assertEqual(set(paths[1:]), {("POST", f"/dokumen-lain/{DL_ID}/kirim")})
        fake_b, _r = self._send(doc)
        self.assertEqual(self._paths(fake_b), [("PUT", f"/dokumen-lain/{DL_ID}"), ("POST", f"/dokumen-lain/{DL_ID}/kirim")])
        self.assertEqual(doc.state, "submitted")

    def test_validation_error_keeps_draft_and_shows_message(self):
        doc = self._doc()
        routes = self._routes({("POST", "/dokumen-lain"): dl_error(422, "VALIDATION", "Kode dokumen OSD.00704 tidak berlaku")})
        fake, result = self._send(doc, routes)
        self.assertEqual(self._paths(fake), [("POST", "/dokumen-lain")])
        self.assertEqual(doc.state, "draft")
        self.assertFalse(doc.aksatax_id)
        self.assertIn("Kode dokumen OSD.00704 tidak berlaku", doc.last_error)
        self.assertEqual(result["tag"], "display_notification")
        self.assertEqual(result["params"]["type"], "danger")
        # perbaiki isian lalu kirim lagi: kunci idempotensi baru (isi berbeda tidak boleh memakai kunci lama)
        doc.write({"nama_lawan": "Google LLC"})
        fake2, _r = self._send(doc)
        self.assertNotEqual(fake.calls[0]["headers"]["Idempotency-Key"], fake2.calls[0]["headers"]["Idempotency-Key"])
        self.assertEqual(doc.state, "submitted")
        self.assertFalse(doc.last_error)

    def test_old_pajakmu_message_and_no_change(self):
        doc = self._doc()
        fake, patcher = self._patch({})  # rute tidak ada: 404 amplop NestJS
        with patcher, self.assertRaises(UserError) as caught:
            doc.action_send()
        self.assertIn("butuh PajakMu versi terbaru", str(caught.exception))
        self.assertEqual((doc.state, doc.aksatax_id, doc.last_error), ("draft", False, False))
        self.assertEqual(doc.version, 1)

    def test_send_blocked_by_check_errors(self):
        doc = self._doc(npwp_lawan="123")
        fake, patcher = self._patch(self._routes())
        with patcher, self.assertRaises(UserError) as caught:
            doc.action_send()
        self.assertIn("NPWP", str(caught.exception))
        self.assertEqual(fake.calls, [])

    def test_rate_limited_asks_to_retry_later_without_changing_document(self):
        doc = self._doc()
        routes = self._routes({("POST", "/dokumen-lain"): dl_error(429, "RATE_LIMITED", "Terlalu banyak")})
        _fake, patcher = self._patch(routes)
        with patcher, self.assertRaises(UserError) as caught:
            doc.action_send()
        self.assertIn("coba lagi", str(caught.exception).lower())
        self.assertEqual((doc.state, doc.aksatax_id), ("draft", False))

    def test_only_draft_can_be_sent(self):
        doc = self._doc()
        doc.state = "submitted"
        with self.assertRaises(UserError):
            doc.action_send()

    def test_apply_remote_approved(self):
        doc = self._doc()
        doc.write({"state": "submitted", "aksatax_id": DL_ID})
        doc._apply_remote(dl_body("APPROVED", kodeApproval="KA-9"))
        self.assertEqual(doc.state, "approved")
        self.assertEqual(doc.kode_approval, "KA-9")
        self.assertTrue(doc.last_sync)
        self.assertFalse(doc.last_error)
        self.assertTrue(any("disetujui DJP" in (m.body or "") for m in doc.message_ids))

    def test_apply_remote_rejected_stores_error(self):
        doc = self._doc()
        doc.write({"state": "submitted", "aksatax_id": DL_ID})
        doc._apply_remote(dl_body("REJECTED", lastError="Kode dokumen tidak berlaku"))
        self.assertEqual(doc.state, "rejected")
        self.assertEqual(doc.last_error, "Kode dokumen tidak berlaku")
        self.assertTrue(any("ditolak DJP" in (m.body or "") for m in doc.message_ids))

    def test_apply_remote_back_to_draft_explains_why(self):
        doc = self._doc()
        doc.write({"state": "submitted", "aksatax_id": DL_ID})
        doc._apply_remote(dl_body("DRAFT", lastError="Penandatangan belum diatur"))
        self.assertEqual(doc.state, "draft")
        self.assertTrue(any("Penandatangan belum diatur" in (m.body or "") for m in doc.message_ids))

    def test_apply_remote_cancel_rejected_by_djp(self):
        doc = self._doc()
        doc.write({"state": "cancel_requested", "aksatax_id": DL_ID})
        doc._apply_remote(dl_body("APPROVED", lastError="Pembatalan ditolak"))
        self.assertEqual(doc.state, "approved")
        self.assertTrue(any("Pembatalan" in (m.body or "") and "tetap berlaku" in (m.body or "") for m in doc.message_ids))

    def test_apply_remote_credit_fields(self):
        doc = self._masukan()
        doc.write({"state": "approved", "aksatax_id": DL_ID})
        doc._apply_remote(dl_body("APPROVED", sisi="MASUKAN", statusKredit="CREDITED", masaKredit=11, tahunKredit=2026))
        self.assertEqual((doc.status_kredit, doc.masa_kredit, doc.tahun_kredit), ("CREDITED", 11, 2026))

    def test_refresh_nudges_when_submitted_and_reads_when_draft(self):
        doc = self._doc()
        doc.write({"state": "submitted", "aksatax_id": DL_ID})
        fake, patcher = self._patch(self._routes())
        with patcher:
            result = doc.action_refresh()
        self.assertEqual(self._paths(fake), [("POST", f"/dokumen-lain/{DL_ID}/segarkan")])
        self.assertEqual(doc.state, "approved")
        self.assertEqual(result["tag"], "display_notification")
        draft = self._doc(nomor_dokumen="PEB-2")
        draft.aksatax_id = DL_ID
        fake2, patcher = self._patch(self._routes())
        with patcher:
            draft.action_refresh()
        self.assertEqual(self._paths(fake2), [("GET", f"/dokumen-lain/{DL_ID}")])

    def test_refresh_rejected_asks_pajakmu_to_recheck_djp(self):
        # Uji staging 14 Des 2026 (INV.001): Ditolak di PajakMu padahal DJP menyetujui kiriman pertama. "Perbarui status"
        # meminta PajakMu memeriksa ulang ke Coretax (segarkan), bukan hanya membaca ulang statusnya.
        doc = self._doc()
        doc.write({"state": "rejected", "aksatax_id": DL_ID, "last_error": "Dokumen sedang diproses"})
        fake, patcher = self._patch(self._routes())
        with patcher:
            doc.action_refresh()
        self.assertEqual(self._paths(fake), [("POST", f"/dokumen-lain/{DL_ID}/segarkan")])
        self.assertEqual(doc.state, "approved")
        self.assertFalse(doc.last_error)
        self.assertTrue(any("disetujui DJP" in (m.body or "") for m in doc.message_ids))

    def test_refresh_not_found_keeps_sent_document_and_flags_it(self):
        # 404 untuk dokumen yang sudah dikirim = beda entitas/NPWP/lingkungan PajakMu; dokumennya masih ada di DJP
        not_found = dl_error(404, "NOT_FOUND", "Dokumen lain tidak ditemukan")
        for state in ("submitted", "approved", "cancel_requested"):
            doc = self._doc(nomor_dokumen=f"PEB-{state}")
            doc.write({"state": state, "aksatax_id": DL_ID})
            routes = self._routes({("POST", f"/dokumen-lain/{DL_ID}/segarkan"): not_found, ("GET", f"/dokumen-lain/{DL_ID}"): not_found})
            _fake, patcher = self._patch(routes)
            with patcher:
                result = doc.action_refresh()
            self.assertEqual((doc.state, doc.aksatax_id, doc.version, doc.error_code), (state, DL_ID, 1, "NOT_FOUND"), state)
            self.assertIn("tidak ditemukan di PajakMu", doc.last_error)
            self.assertIn("NPWP", doc.last_error)
            self.assertIn("masih ada di DJP", doc.last_error)
            self.assertEqual(result["params"]["type"], "danger")
            self.assertTrue(any("tidak ditemukan di PajakMu" in (m.body or "") for m in doc.message_ids), state)
        feature = self.env["coretax.faktur"]._dashboard_features()
        self.assertEqual(next(f for f in feature if f["key"] == "dokumen_lain")["attention"], 3)

    def test_refresh_not_found_returns_draft_to_draft_without_remote_id(self):
        doc = self._doc()
        doc.write({"aksatax_id": DL_ID})
        routes = self._routes({("GET", f"/dokumen-lain/{DL_ID}"): dl_error(404, "NOT_FOUND", "Dokumen lain tidak ditemukan")})
        _fake, patcher = self._patch(routes)
        with patcher:
            doc.action_refresh()
        self.assertEqual((doc.state, doc.aksatax_id, doc.version, doc.error_code), ("draft", False, 2, False))
        self.assertIn("tidak ditemukan di PajakMu", doc.last_error)

    def test_found_again_clears_not_found_flag(self):
        doc = self._doc()
        doc.write({"state": "submitted", "aksatax_id": DL_ID, "error_code": "NOT_FOUND", "last_error": "x"})
        _fake, patcher = self._patch(self._routes())
        with patcher:
            doc.action_refresh()
        self.assertEqual((doc.state, doc.error_code, doc.last_error), ("approved", False, False))

    def test_release_link_is_manager_only_and_returns_to_draft(self):
        doc = self._doc()
        doc.write({"state": "approved", "aksatax_id": DL_ID, "error_code": "NOT_FOUND", "last_error": "tidak ditemukan"})
        user = self._user("dl_release_user", "coretax_integration.group_coretax_user", "base.group_user")
        with self.assertRaises(AccessError):
            doc.with_user(user).action_coretax_release_link()
        self.assertEqual((doc.state, doc.aksatax_id), ("approved", DL_ID))
        manager = self._user("dl_release_mgr", "coretax_integration.group_coretax_manager", "base.group_user")
        fake, patcher = self._patch({})
        with patcher:
            doc.with_user(manager).action_coretax_release_link()
        self.assertEqual(fake.calls, [])  # tidak menyentuh PajakMu
        self.assertEqual((doc.state, doc.aksatax_id, doc.error_code, doc.last_error, doc.version, doc.send_attempt),
                         ("draft", False, False, False, 2, 0))
        self.assertTrue(any(DL_ID in (m.body or "") and "dilepas" in (m.body or "") for m in doc.message_ids))

    def test_release_link_only_for_not_found_documents(self):
        doc = self._doc()
        doc.write({"state": "submitted", "aksatax_id": DL_ID})
        with self.assertRaises(UserError):
            doc.action_coretax_release_link()
        self.assertEqual((doc.state, doc.aksatax_id), ("submitted", DL_ID))

    def test_release_link_button_is_manager_only_with_confirm(self):
        from lxml import etree
        arch = self.env["coretax.dokumen.lain"].get_view(view_type="form")["arch"]
        button = etree.fromstring(arch).find(".//button[@name='action_coretax_release_link']")
        self.assertIsNotNone(button)
        self.assertEqual(button.get("string"), "Lepas tautan PajakMu")
        self.assertTrue(button.get("confirm"))
        import json  # Odoo 16: attrs -> modifiers (JSON)
        self.assertEqual(json.loads(button.get("modifiers"))["invisible"], [["error_code", "!=", "NOT_FOUND"]])
        user = self._user("dl_release_view", "coretax_integration.group_coretax_user", "base.group_user")
        arch = self.env["coretax.dokumen.lain"].with_user(user).get_view(view_type="form")["arch"]
        self.assertIsNone(etree.fromstring(arch).find(".//button[@name='action_coretax_release_link']"))

    def test_unlink_draft_deletes_remote_draft_and_ignores_missing(self):
        doc = self._doc()
        doc.aksatax_id = DL_ID
        fake, patcher = self._patch(self._routes())
        with patcher:
            doc.unlink()
        self.assertEqual(self._paths(fake), [("DELETE", f"/dokumen-lain/{DL_ID}")])
        gone = self._doc(nomor_dokumen="PEB-3")
        gone.aksatax_id = DL_ID
        routes = self._routes({("DELETE", f"/dokumen-lain/{DL_ID}"): dl_error(404, "NOT_FOUND", "Dokumen lain tidak ditemukan")})
        _fake, patcher = self._patch(routes)
        with patcher:
            gone.unlink()
        self.assertFalse(gone.exists())

    def test_unlink_keeps_document_when_remote_delete_fails(self):
        doc = self._doc()
        doc.aksatax_id = DL_ID
        routes = self._routes({("DELETE", f"/dokumen-lain/{DL_ID}"): dl_error(409, "DL_NOMOR", "Sudah diterima DJP")})
        _fake, patcher = self._patch(routes)
        with patcher, self.assertRaises(UserError):
            doc.unlink()
        self.assertTrue(doc.exists())

    def test_sent_document_cannot_be_edited(self):
        doc = self._doc()
        doc.state = "submitted"
        for vals in ({"nama_lawan": "X"}, {"jumlah_dpp": 5}, {"objek_ids": [(0, 0, {"nama": "Baru"})]}):
            with self.assertRaises(UserError, msg=str(vals)):
                doc.write(vals)
        with self.assertRaises(UserError):
            doc.objek_ids[0].write({"harga_satuan": 1})
        with self.assertRaises(UserError):
            doc.objek_ids[0].unlink()
        doc.write({"last_error": "boleh"})  # kolom status tetap bisa ditulis


@tagged("post_install", "-at_install")
class TestDokumenLainAksi(DokumenLainCommon):
    """Batalkan dan unduh PDF dokumen lain yang sudah disetujui DJP."""

    CANCEL = ("POST", f"/dokumen-lain/{DL_ID}/batal")
    PDF = ("GET", f"/dokumen-lain/{DL_ID}/pdf")

    def _approved(self, **vals):
        doc = self._doc(**vals)
        doc.write({"state": "approved", "aksatax_id": DL_ID})
        return doc

    def _wizard(self, doc, alasan):
        return self.env["coretax.dokumen.lain.cancel.wizard"].create({"dokumen_id": doc.id, "alasan": alasan})

    def _pdf_routes(self, content=b"%PDF-1.7 isi", status=200, body=None):
        from .common import FakeResponse
        if body is not None:
            return {self.PDF: (status, body)}
        return {self.PDF: FakeResponse(status, raw=content, headers={"Content-Type": "application/pdf"})}

    def test_cancel_requires_reason_and_sends_it(self):
        doc = self._approved()
        with self.assertRaises(UserError) as caught:
            self._wizard(doc, "abc").action_confirm()
        self.assertIn("minimal 5 karakter", str(caught.exception))
        fake, patcher = self._patch({self.CANCEL: (202, {"id": DL_ID, "status": "CANCEL_REQUESTED"})})
        with patcher:
            result = self._wizard(doc, "  Salah nomor dokumen  ").action_confirm()
        self.assertEqual(result, {"type": "ir.actions.act_window_close"})
        self.assertEqual(fake.calls[0]["json"], {"alasan": "Salah nomor dokumen"})
        self.assertTrue(fake.calls[0]["headers"]["Idempotency-Key"])
        self.assertEqual((doc.state, doc.alasan_batal, doc.cancel_attempt), ("cancel_requested", "Salah nomor dokumen", 1))
        self.assertTrue(any("Salah nomor dokumen" in (m.body or "") for m in doc.message_ids))

    def test_cancel_failure_keeps_state_and_shows_message(self):
        doc = self._approved()
        _fake, patcher = self._patch({self.CANCEL: (409, {"error": {"code": "DL_STATUS", "message": "Status dokumen tidak mengizinkan"}})})
        with patcher, self.assertRaises(UserError) as caught:
            self._wizard(doc, "Salah nomor dokumen").action_confirm()
        self.assertIn("Status dokumen tidak mengizinkan", str(caught.exception))
        self.assertEqual((doc.state, doc.cancel_attempt), ("approved", 0))

    def test_cancel_only_when_approved(self):
        for state in ("draft", "submitted", "rejected", "cancel_requested", "cancelled"):
            doc = self._doc(nomor_dokumen=f"PEB-{state}")
            doc.write({"state": state, "aksatax_id": DL_ID})
            with self.assertRaises(UserError, msg=state):
                self._wizard(doc, "Salah nomor dokumen").action_confirm()
        with self.assertRaises(UserError):
            self._doc(nomor_dokumen="PEB-Y").action_open_cancel_wizard()

    def test_open_cancel_wizard_action(self):
        doc = self._approved()
        action = doc.action_open_cancel_wizard()
        self.assertEqual(action["res_model"], "coretax.dokumen.lain.cancel.wizard")
        self.assertEqual(action["context"]["default_dokumen_id"], doc.id)
        self.assertEqual(action["target"], "new")

    def test_pdf_stored_once_and_overwritten(self):
        doc = self._approved()
        _fake, patcher = self._patch(self._pdf_routes(b"%PDF-1.7 satu"))
        with patcher:
            action = doc.action_download_pdf()
        attachment = doc.pdf_attachment_id
        self.assertEqual(attachment.name, "Dokumen Lain PEB-1.pdf")
        self.assertEqual((attachment.res_model, attachment.res_id), ("coretax.dokumen.lain", doc.id))
        self.assertEqual(action["url"], f"/web/content/{attachment.id}?download=true")
        self.assertEqual(bytes(attachment.raw), b"%PDF-1.7 satu")
        _fake, patcher = self._patch(self._pdf_routes(b"%PDF-1.7 dua"))
        with patcher:
            doc.action_download_pdf()
        self.assertEqual(doc.pdf_attachment_id, attachment)
        self.assertEqual(bytes(attachment.raw), b"%PDF-1.7 dua")
        count = self.env["ir.attachment"].search_count([("res_model", "=", "coretax.dokumen.lain"), ("res_id", "=", doc.id)])
        self.assertEqual(count, 1)

    def test_pdf_not_available_message(self):
        doc = self._approved()
        routes = self._pdf_routes(status=409, body={"error": {"code": "PDF_NOT_AVAILABLE", "message": "x"}})
        _fake, patcher = self._patch(routes)
        with patcher, self.assertRaises(UserError) as caught:
            doc.action_download_pdf()
        self.assertIn("PDF belum tersedia dari Coretax, coba lagi sebentar lagi", str(caught.exception))
        self.assertFalse(doc.pdf_attachment_id)

    def test_pdf_rejects_non_pdf(self):
        doc = self._approved()
        _fake, patcher = self._patch(self._pdf_routes(b"<html>galat</html>"))
        with patcher, self.assertRaises(UserError) as caught:
            doc.action_download_pdf()
        self.assertIn("bukan PDF", str(caught.exception))
        self.assertFalse(doc.pdf_attachment_id)

    def test_pdf_only_when_approved(self):
        doc = self._doc()
        doc.write({"state": "submitted", "aksatax_id": DL_ID})
        with self.assertRaises(UserError):
            doc.action_download_pdf()

    def test_wizards_as_plain_coretax_user(self):
        user = self._user("dl_plain", "coretax_integration.group_coretax_user", "base.group_user")
        doc = self._approved()
        fake, patcher = self._patch({
            self.CANCEL: (202, {"id": DL_ID, "status": "CANCEL_REQUESTED"}),
            **self._pdf_routes(b"%PDF-1.7 user")})
        with patcher:
            doc.with_user(user).action_download_pdf()
            self._wizard(doc.with_user(user), "Salah nomor dokumen").with_user(user).action_confirm()
        self.assertEqual(doc.state, "cancel_requested")
        self.assertEqual(bytes(doc.pdf_attachment_id.raw), b"%PDF-1.7 user")

    def test_view_buttons_visibility(self):
        from lxml import etree
        arch = self.env["coretax.dokumen.lain"].get_view(view_type="form")["arch"]
        tree = etree.fromstring(arch)
        buttons = {b.get("name"): b for b in tree.iter("button")}
        import json  # Odoo 16: attrs -> modifiers (JSON)
        invisible = lambda name: json.loads(buttons[name].get("modifiers"))["invisible"]  # noqa: E731
        self.assertEqual(invisible("action_send"), [["state", "!=", "draft"]])
        self.assertEqual(invisible("action_open_cancel_wizard"), [["state", "!=", "approved"]])
        self.assertEqual(invisible("action_download_pdf"), [["state", "!=", "approved"]])
        self.assertIn("action_refresh", buttons)
        self.assertEqual(invisible("action_open_credit_wizard"),
                         ["|", "|", ["state", "!=", "approved"], ["sisi", "!=", "masukan"], ["asal_dokumen", "=", "rekam"]])


@tagged("post_install", "-at_install")
class TestDokumenLainAdopsi(DokumenLainCommon):
    """Respons buat yang hilang meninggalkan draf yatim di PajakMu: Odoo mengadopsinya, bukan terblokir."""

    LIST = ("GET", "/dokumen-lain")

    def _routes(self, create, listing=None):
        return {
            ("POST", "/dokumen-lain"): create,
            ("PUT", f"/dokumen-lain/{DL_ID}"): (200, dl_body()),
            ("POST", f"/dokumen-lain/{DL_ID}/kirim"): (202, {"id": DL_ID, "status": "SUBMITTED"}),
            self.LIST: listing if listing is not None else (200, {"data": [], "total": 0, "page": 1, "limit": 200}),
        }

    def _orphan(self, doc, **extra):
        return (200, {"data": [dl_body("DRAFT", nomorDokumen=doc.nomor_dokumen,
                                       referensi=doc._payload().get("referensi"), **extra)],
                      "total": 1, "page": 1, "limit": 200})

    def test_duplicate_number_adopts_orphan_draft_then_updates_and_sends(self):
        doc = self._doc()
        duplicate = (409, {"error": {"code": "DL_DUPLIKAT", "message": "Nomor dokumen sudah dipakai"}})
        fake, patcher = self._patch(self._routes(duplicate, self._orphan(doc)))
        with patcher:
            doc.action_send()
        paths = [(c["method"], c["path"]) for c in fake.calls]
        self.assertEqual(paths[0], ("POST", "/dokumen-lain"))
        self.assertIn(("GET", "/dokumen-lain"), paths)
        self.assertEqual(paths[-2:], [("PUT", f"/dokumen-lain/{DL_ID}"), ("POST", f"/dokumen-lain/{DL_ID}/kirim")])
        self.assertEqual((doc.aksatax_id, doc.state), (DL_ID, "submitted"))
        listing = next(c for c in fake.calls if c["method"] == "GET")
        self.assertEqual(listing["params"]["status"], "DRAFT")
        self.assertEqual((listing["params"]["sisi"], listing["params"]["masa"], listing["params"]["tahun"]), ("KELUARAN", 10, 2026))

    def test_idempotency_conflict_also_adopts_orphan(self):
        doc = self._doc()
        conflict = (409, {"error": {"code": "IDEMPOTENCY_CONFLICT", "message": "x"}})
        _fake, patcher = self._patch(self._routes(conflict, self._orphan(doc)))
        with patcher:
            doc.action_send()
        self.assertEqual((doc.aksatax_id, doc.state), (DL_ID, "submitted"))

    def test_duplicate_without_matching_orphan_explains_and_stays_draft(self):
        doc = self._doc()
        duplicate = (409, {"error": {"code": "DL_DUPLIKAT", "message": "Nomor dokumen sudah dipakai"}})
        other = (200, {"data": [dl_body("DRAFT", nomorDokumen="LAIN", referensi="x")], "total": 1, "page": 1, "limit": 200})
        _fake, patcher = self._patch(self._routes(duplicate, other))
        with patcher:
            result = doc.action_send()
        self.assertEqual((doc.state, doc.aksatax_id), ("draft", False))
        self.assertIn("Nomor dokumen sudah dipakai", doc.last_error)
        self.assertEqual(result["params"]["type"], "danger")

    def test_orphan_with_other_referensi_is_not_adopted(self):
        doc = self._doc()
        duplicate = (409, {"error": {"code": "DL_DUPLIKAT", "message": "Nomor dokumen sudah dipakai"}})
        foreign = (200, {"data": [dl_body("DRAFT", nomorDokumen=doc.nomor_dokumen, referensi="dibuat-di-pajakmu")], "total": 1,
                         "page": 1, "limit": 200})
        _fake, patcher = self._patch(self._routes(duplicate, foreign))
        with patcher:
            doc.action_send()
        self.assertEqual((doc.state, doc.aksatax_id), ("draft", False))

    def test_orphan_without_referensi_is_adopted_by_number(self):
        """Referensi tidak lagi diisi otomatis: draf yatim dikenali dari nomor dokumen (unik di DJP) dan detailnya."""
        doc = self._masukan()
        duplicate = (409, {"error": {"code": "DL_DUPLIKAT", "message": "Nomor dokumen sudah dipakai"}})
        orphan = (200, {"data": [dl_body("DRAFT", sisi="MASUKAN", nomorDokumen="PIB-1", referensi=None,
                                         detailTransaksi="TD.00314")], "total": 1, "page": 1, "limit": 200})
        _fake, patcher = self._patch(self._routes(duplicate, orphan))
        with patcher:
            doc.action_send()
        self.assertEqual((doc.aksatax_id, doc.state), (DL_ID, "submitted"))

    def test_legacy_orphan_with_automatic_referensi_is_adopted(self):
        doc = self._masukan()
        duplicate = (409, {"error": {"code": "DL_DUPLIKAT", "message": "Nomor dokumen sudah dipakai"}})
        orphan = (200, {"data": [dl_body("DRAFT", sisi="MASUKAN", nomorDokumen="PIB-1",
                                         referensi=f"odoo-dokumen-lain-{doc.id}")], "total": 1, "page": 1, "limit": 200})
        _fake, patcher = self._patch(self._routes(duplicate, orphan))
        with patcher:
            doc.action_send()
        self.assertEqual((doc.aksatax_id, doc.state), (DL_ID, "submitted"))

    def test_orphan_with_other_detail_is_not_adopted(self):
        doc = self._masukan()
        duplicate = (409, {"error": {"code": "DL_DUPLIKAT", "message": "Nomor dokumen sudah dipakai"}})
        orphan = (200, {"data": [dl_body("DRAFT", sisi="MASUKAN", nomorDokumen="PIB-1", referensi=None,
                                         detailTransaksi="TD.00315")], "total": 1, "page": 1, "limit": 200})
        _fake, patcher = self._patch(self._routes(duplicate, orphan))
        with patcher:
            doc.action_send()
        self.assertEqual((doc.state, doc.aksatax_id), ("draft", False))

    def test_idempotency_conflict_text_is_not_about_efaktur(self):
        from ..tools.client import FRIENDLY_ERRORS
        self.assertNotIn("e-Faktur", FRIENDLY_ERRORS["IDEMPOTENCY_CONFLICT"])

    def test_objek_rule_isolates_companies(self):
        other = self.env["res.company"].create({"name": "Perusahaan Lain"})
        foreign = self.env["coretax.dokumen.lain"].sudo().create({
            "company_id": other.id, "sisi": "keluaran", "detail_transaksi": "TD.00313", "kode_dokumen": "OSD.00704",
            "nomor_dokumen": "ASING-1", "tanggal_dokumen": "2026-10-05", "npwp_lawan": "0" * 16, "nama_lawan": "X",
            "alamat_lawan": "Y", "objek_ids": [self._objek()]})
        mine = self._doc(nomor_dokumen="MILIK-1")
        user = self._user("rule_plain", "coretax_integration.group_coretax_user", "base.group_user")
        visible = self.env["coretax.dokumen.lain.objek"].with_user(user).search([])
        self.assertIn(mine.objek_ids, visible)
        self.assertFalse(visible & foreign.objek_ids)

    def test_send_throttled_raises_typed_error(self):
        from ..models.coretax_dokumen_lain import DokumenLainThrottled
        doc = self._doc()
        limited = FakeResponse(429, {"error": {"code": "RATE_LIMITED", "message": "x"}}, headers={"Retry-After": "0"})
        _fake, patcher = self._patch({("POST", "/dokumen-lain"): limited})
        with patcher, self.assertRaises(DokumenLainThrottled):
            doc.action_send()
