from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import CoretaxTestCommon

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
        """Dokumen keluaran ekspor JKP (TD.00313) lengkap dengan satu objek."""
        defaults = {
            "sisi": "keluaran", "detail_transaksi": "TD.00313", "kode_dokumen": "OSD.00704",
            "dokumen_transaksi": "OSD.00601", "nomor_dokumen": "PEB-1", "tanggal_dokumen": "2026-10-05",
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
            "name": login, "login": login, "company_id": company.id, "company_ids": [(6, 0, company.ids)],
            "group_ids": [(6, 0, groups.ids)]})


@tagged("post_install", "-at_install")
class TestDokumenLain(DokumenLainCommon):
    """Model, isian, pemeriksaan, hak akses, dan klien Dokumen Lain."""

    def test_payload_keluaran_export_jasa(self):
        doc = self._doc()
        self.assertEqual(doc._payload(), {
            "sisi": "KELUARAN", "kdTransaksi": "EXPORT", "detailTransaksi": "TD.00313", "kodeDokumen": "OSD.00704",
            "dokumenTransaksi": "OSD.00601", "fgPengganti": "TD.00400", "nomorDokumen": "PEB-1",
            "tanggalDokumen": "2026-10-05", "masaPajak": 10, "tahunPajak": 2026,
            "referensi": f"odoo-dokumen-lain-{doc.id}", "npwpLawan": "0000000000000000", "namaLawan": "Google Inc",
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
            "referensi": "REF-9", "refDoc": "BL-77", "npwpLawan": "0000000000000000", "namaLawan": "Foreign Co",
            "jumlahDpp": 2000000, "jumlahPpn": 240000, "jumlahPpnbm": 0,
        })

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

    def test_totals_follow_objects(self):
        doc = self._doc(objek_ids=[self._objek(), self._objek(harga_satuan=250000, jumlah=1, diskon=10000, tarif_ppn=12, ppn=28800)])
        self.assertEqual(doc.jumlah_dpp, 1240000)
        self.assertEqual(doc.jumlah_ppn, 28800)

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
