import base64
import io
import sys
from datetime import date, datetime
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_dokumen_lain import DL_ID, DokumenLainCommon, dl_body

HEAD_KELUARAN = [
    "Nomor Dokumen", "Tanggal Dokumen", "Masa Pajak", "Tahun Pajak", "Detail Transaksi", "Kode Dokumen",
    "Dokumen Transaksi", "Keterangan Tambahan", "NPWP Lawan", "Nama Lawan", "Alamat Lawan", "Jumlah DPP", "Jumlah PPN",
    "Jumlah PPnBM", "Referensi", "Dokumen Pengganti", "Nomor Dokumen Diganti", "Tanggal Dokumen Diganti", "Barang/Jasa",
    "Kode Barang/Jasa", "Nama Barang/Jasa", "Satuan", "Harga Satuan", "Jumlah Barang/Jasa", "Diskon", "Tarif PPN",
    "PPN Objek", "Tarif PPnBM", "PPnBM Objek",
]
HEAD_MASUKAN = [
    "Nomor Dokumen", "Tanggal Dokumen", "Masa Pajak", "Tahun Pajak", "Detail Transaksi", "NPWP Lawan", "Nama Lawan",
    "Jumlah DPP", "Jumlah PPN", "Jumlah PPnBM", "Referensi", "Dokumen Referensi", "Dokumen Pengganti",
    "Nomor Dokumen Diganti", "Tanggal Dokumen Diganti",
]
EKSPOR = {
    "Nomor Dokumen": "PEB-1", "Tanggal Dokumen": "05/10/2026", "Detail Transaksi": "TD.00313", "Kode Dokumen": "OSD.00704",
    "Dokumen Transaksi": "OSD.00601", "NPWP Lawan": "0000000000000000", "Nama Lawan": "Google Inc",
    "Alamat Lawan": "Mountain View", "Barang/Jasa": "Jasa", "Kode Barang/Jasa": "010101", "Nama Barang/Jasa": "Jasa A",
    "Satuan": "UM.0033", "Harga Satuan": "500000", "Jumlah Barang/Jasa": "2",
}
IMPOR = {
    "Nomor Dokumen": "PIB-1", "Tanggal Dokumen": "05/10/2026", "Detail Transaksi": "TD.00314",
    "NPWP Lawan": "0000000000000000", "Nama Lawan": "Foreign Co", "Jumlah DPP": "2.000.000,50", "Jumlah PPN": "240.000",
    "Dokumen Referensi": "BL-77",
}


def csv_bytes(rows, head=None, delimiter=";", bom=True):
    head = head or HEAD_KELUARAN
    lines = [delimiter.join(head)]
    for row in rows:
        lines.append(delimiter.join(str(row.get(h, "")) for h in head))
    raw = ("\r\n".join(lines) + "\r\n").encode("utf-8")
    return (b"\xef\xbb\xbf" + raw) if bom else raw


@tagged("post_install", "-at_install")
class TestDokumenLainImport(DokumenLainCommon):
    """Impor CSV/XLSX Dokumen Lain dari Odoo: penguraian, penggabungan baris, pemeriksaan, dan opsi langsung kirim."""

    @property
    def Wizard(self):
        return self.env["coretax.dokumen.lain.import.wizard"]

    def _run(self, raw, filename="impor.csv", send_after=False, wizard=None):
        wizard = wizard or self.Wizard
        wiz = wizard.create({"file": base64.b64encode(raw).decode(), "filename": filename, "send_after": send_after})
        wiz.action_import()
        return wiz

    def _levels(self, wiz):
        return [(line.nomor_dokumen, line.level) for line in wiz.line_ids.sorted("row")]

    def _find(self, nomor):
        return self.env["coretax.dokumen.lain"].search([("nomor_dokumen", "=", nomor)])

    def test_number_and_date_parsing(self):
        parse = self.Wizard._parse_number
        self.assertEqual(parse("1.234,56"), 1234.56)
        self.assertEqual(parse("1234.56"), 1234.56)
        self.assertEqual(parse("2.000.000"), 2000000)
        self.assertEqual(parse("1.500"), 1500)
        self.assertEqual(parse("0.5"), 0.5)
        self.assertEqual(parse("12,5"), 12.5)
        self.assertEqual(parse(7), 7)
        self.assertEqual(parse(1.234), 1.234)
        self.assertIsNone(parse("  "))
        with self.assertRaises(ValueError):
            parse("banyak")
        pdate = self.Wizard._parse_date
        for text in ("05/10/2026", "5-10-2026", "05.10.2026", "2026-10-05"):
            self.assertEqual(pdate(text), date(2026, 10, 5), text)
        self.assertEqual(pdate(date(2026, 10, 5)), date(2026, 10, 5))
        with self.assertRaises(ValueError):
            pdate("32/13/2026")

    def test_csv_semicolon_with_bom_and_decimal_comma(self):
        rows = self.Wizard._parse_csv(csv_bytes([IMPOR], HEAD_MASUKAN))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Jumlah DPP"], "2.000.000,50")
        self.assertEqual(rows[0]["Nomor Dokumen"], "PIB-1")  # BOM tidak ikut ke nama kolom pertama
        wiz = self._run(csv_bytes([IMPOR], HEAD_MASUKAN))
        doc = self._find("PIB-1")
        self.assertEqual((doc.sisi, doc.kd_transaksi, doc.jumlah_dpp, doc.jumlah_ppn), ("masukan", "IMPORT", 2000000.5, 240000))
        self.assertEqual((doc.ref_doc, doc.state, doc.masa_pajak, doc.tahun_pajak), ("BL-77", "draft", 10, 2026))
        self.assertEqual(self._levels(wiz), [("PIB-1", "ok")])

    def test_comma_delimiter_is_detected(self):
        raw = csv_bytes([{**IMPOR, "Jumlah DPP": "2000000.50", "Jumlah PPN": "240000"}], HEAD_MASUKAN, delimiter=",", bom=False)
        self._run(raw)
        self.assertEqual(self._find("PIB-1").jumlah_dpp, 2000000.5)

    def test_rows_with_same_number_merge_objects(self):
        second = {"Nomor Dokumen": "PEB-1", "Barang/Jasa": "Jasa", "Kode Barang/Jasa": "010101", "Nama Barang/Jasa": "Jasa B",
                  "Satuan": "0033", "Harga Satuan": "250000", "Jumlah Barang/Jasa": "1"}
        third = {**second, "Nomor Dokumen": "", "Nama Barang/Jasa": "Jasa C", "Harga Satuan": "100.000,00"}  # baris lanjutan
        wiz = self._run(csv_bytes([EKSPOR, second, third]))
        doc = self._find("PEB-1")
        self.assertEqual(len(doc), 1)
        self.assertEqual(doc.objek_ids.sorted("sequence").mapped("nama"), ["Jasa A", "Jasa B", "Jasa C"])
        self.assertEqual(doc.jumlah_dpp, 1000000 + 250000 + 100000)  # dihitung dari objek
        self.assertEqual(doc.objek_ids[1].satuan_id.code, "UM.0033")
        self.assertEqual(doc.kode_dokumen, "OSD.00704")
        self.assertEqual(self._levels(wiz), [("PEB-1", "ok")])

    def test_invalid_row_does_not_stop_others(self):
        bad = {**EKSPOR, "Nomor Dokumen": "PEB-X", "Detail Transaksi": "TD.00314"}  # impor di lembar keluaran
        good = {**EKSPOR, "Nomor Dokumen": "PEB-OK"}
        no_obj = {**EKSPOR, "Nomor Dokumen": "PEB-NO", "Barang/Jasa": "", "Kode Barang/Jasa": "", "Nama Barang/Jasa": "",
                  "Satuan": "", "Harga Satuan": "", "Jumlah Barang/Jasa": "", "Jumlah DPP": "100"}
        wiz = self._run(csv_bytes([bad, good, no_obj]))
        levels = dict(self._levels(wiz))
        self.assertEqual(levels["PEB-OK"], "ok")
        self.assertEqual(levels["PEB-X"], "error")
        self.assertEqual(levels["PEB-NO"], "error")
        self.assertTrue(self._find("PEB-OK"))
        self.assertFalse(self._find("PEB-X") or self._find("PEB-NO"))
        messages = {line.nomor_dokumen: line.message for line in wiz.line_ids}
        self.assertIn("Barang/jasa wajib diisi", messages["PEB-NO"])
        self.assertTrue(messages["PEB-X"])

    def test_unparseable_values_are_reported_per_row(self):
        wiz = self._run(csv_bytes([{**EKSPOR, "Harga Satuan": "banyak"}, {**EKSPOR, "Nomor Dokumen": "PEB-2", "Tanggal Dokumen": "31/02/2026"},
                                   {**EKSPOR, "Nomor Dokumen": "PEB-3", "Kode Barang/Jasa": "999999"},
                                   {**EKSPOR, "Nomor Dokumen": "PEB-4", "Barang/Jasa": "Alat"}]))
        self.assertEqual({lvl for _n, lvl in self._levels(wiz)}, {"error"})
        text = " ".join(wiz.line_ids.mapped("message"))
        for expected in ("Harga Satuan", "bukan angka", "Tanggal Dokumen", "tidak ada di daftar", "tidak dikenal"):
            self.assertIn(expected, text)

    def test_duplicate_number_in_file_and_existing_are_skipped(self):
        existing = self._doc(nomor_dokumen="PEB-DB")
        rows = [EKSPOR, {**EKSPOR, "Nama Barang/Jasa": "Jasa kembar"}, {**EKSPOR, "Nomor Dokumen": "PEB-DB"}]
        # baris kedua bernomor sama berurutan = objek tambahan; kembar sungguhan: nomor yang sama di lembar lain
        wiz = self._run(csv_bytes(rows))
        levels = dict(self._levels(wiz))
        self.assertEqual(levels["PEB-1"], "ok")
        self.assertEqual(len(self._find("PEB-1").objek_ids), 2)
        self.assertEqual(levels["PEB-DB"], "skipped")
        self.assertEqual(self._find("PEB-DB"), existing)
        self.assertIn("sudah ada", wiz.line_ids.filtered(lambda l: l.nomor_dokumen == "PEB-DB").message)
        # impor ulang berkas yang sama: semuanya dilewati
        again = self._run(csv_bytes([EKSPOR]))
        self.assertEqual(self._levels(again), [("PEB-1", "skipped")])
        self.assertEqual(len(self._find("PEB-1")), 1)

    def test_cancelled_or_rejected_number_can_be_imported_again(self):
        old = self._doc(nomor_dokumen="PEB-1")
        old.state = "rejected"
        wiz = self._run(csv_bytes([EKSPOR]))
        self.assertEqual(self._levels(wiz), [("PEB-1", "ok")])
        self.assertEqual(len(self._find("PEB-1")), 2)

    def test_unknown_columns_and_empty_file_messages(self):
        with self.assertRaises(UserError) as caught:
            self._run(b"Kolom A;Kolom B\r\n1;2\r\n")
        self.assertIn("Nomor Dokumen", str(caught.exception))
        self.assertIn("Unduh templat", str(caught.exception))
        with self.assertRaises(UserError) as caught:
            self._run(b"\r\n  \r\n")
        self.assertIn("kosong", str(caught.exception))
        with self.assertRaises(UserError) as caught:
            self._run((";".join(HEAD_KELUARAN) + "\r\n").encode())
        self.assertIn("tidak berisi baris data", str(caught.exception))
        wiz = self.Wizard.create({})
        with self.assertRaises(UserError):
            wiz.action_import()
        with self.assertRaises(UserError) as caught:
            self._run(b"x", filename="impor.xls")
        self.assertIn("XLSX atau CSV", str(caught.exception))

    def _xlsx(self, sheets):
        import xlsxwriter
        out = io.BytesIO()
        book = xlsxwriter.Workbook(out, {"in_memory": True})
        date_format = book.add_format({"num_format": "dd/mm/yyyy"})
        for name, head, rows in sheets:
            sheet = book.add_worksheet(name)
            for col, label in enumerate(head):
                sheet.write(0, col, label)
            for index, row in enumerate(rows, start=1):
                for col, label in enumerate(head):
                    value = row.get(label)
                    if isinstance(value, date):
                        sheet.write_datetime(index, col, datetime(value.year, value.month, value.day), date_format)
                    elif value is not None:
                        sheet.write(index, col, value)
        book.close()
        return out.getvalue()

    def test_xlsx_roundtrip(self):
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest("openpyxl tidak terpasang")
        raw = self._xlsx([
            ("Petunjuk", ["Catatan"], [{"Catatan": "abaikan"}]),
            ("Keluaran", HEAD_KELUARAN, [{**EKSPOR, "Tanggal Dokumen": date(2026, 10, 5), "Harga Satuan": 1234.5,
                                          "Jumlah Barang/Jasa": 2, "Kode Barang/Jasa": 10101, "Masa Pajak": 10}]),
            ("Masukan", HEAD_MASUKAN, [{**IMPOR, "Jumlah DPP": 2000000.5, "Jumlah PPN": 240000}]),
            ("Referensi Kode", ["Jenis", "Kode", "Keterangan"], [{"Jenis": "x", "Kode": "y", "Keterangan": "z"}]),
        ])
        rows = self.Wizard._parse_xlsx(raw)
        self.assertEqual([(r["_sheet"], r["Nomor Dokumen"]) for r in rows], [("Keluaran", "PEB-1"), ("Masukan", "PIB-1")])
        wiz = self._run(raw, filename="impor.xlsx")
        self.assertEqual(sorted(self._levels(wiz)), [("PEB-1", "ok"), ("PIB-1", "ok")], wiz.line_ids.mapped("message"))
        ekspor = self._find("PEB-1")
        self.assertEqual((ekspor.tanggal_dokumen, ekspor.objek_ids.harga_satuan, ekspor.objek_ids.kd_brg_jasa_id.code),
                         (date(2026, 10, 5), 1234.5, "010101"))
        self.assertEqual(self._find("PIB-1").jumlah_dpp, 2000000.5)

    def test_xlsx_sheet_side_conflicts_with_detail(self):
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest("openpyxl tidak terpasang")
        raw = self._xlsx([("Masukan", HEAD_KELUARAN, [EKSPOR])])
        wiz = self._run(raw, filename="impor.xlsx")
        self.assertEqual(self._levels(wiz), [("PEB-1", "error")])
        self.assertIn("sheet Keluaran", wiz.line_ids.message)

    def test_xlsx_without_openpyxl_message(self):
        raw = self._xlsx([("Keluaran", HEAD_KELUARAN, [EKSPOR])])
        with patch.dict(sys.modules, {"openpyxl": None}), self.assertRaises(UserError) as caught:
            self._run(raw, filename="impor.xlsx")
        self.assertEqual(str(caught.exception), "Berkas XLSX butuh pustaka openpyxl di server Odoo. Simpan berkas sebagai "
                         "CSV lalu unggah lagi, atau minta administrator memasang openpyxl.")

    def test_send_after_uses_send_flow_with_savepoint(self):
        good, rejected = {**EKSPOR, "Nomor Dokumen": "PEB-OK"}, {**EKSPOR, "Nomor Dokumen": "PEB-TOLAK"}
        state = {"n": 0}

        def create(params, payload):
            state["n"] += 1
            if payload["nomorDokumen"] == "PEB-TOLAK":
                return (422, {"error": {"code": "VALIDATION", "message": "Kode dokumen OSD.00704 tidak berlaku"}})
            return (201, dl_body())
        fake, patcher = self._patch({
            ("POST", "/dokumen-lain"): create,
            ("POST", f"/dokumen-lain/{DL_ID}/kirim"): (202, {"id": DL_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            wiz = self._run(csv_bytes([good, rejected]), send_after=True)
        self.assertEqual(state["n"], 2)
        ok, no = self._find("PEB-OK"), self._find("PEB-TOLAK")
        self.assertEqual((ok.state, no.state), ("submitted", "draft"))
        self.assertIn("Kode dokumen OSD.00704 tidak berlaku", no.last_error)
        levels = dict(self._levels(wiz))
        self.assertEqual((levels["PEB-OK"], levels["PEB-TOLAK"]), ("ok", "warning"))
        self.assertIn("Kode dokumen OSD.00704 tidak berlaku", wiz.line_ids.filtered(lambda l: l.nomor_dokumen == "PEB-TOLAK").message)
        self.assertEqual(wiz.line_ids.filtered(lambda l: l.nomor_dokumen == "PEB-OK").dokumen_id, ok)

    def test_send_after_failure_raised_as_user_error_keeps_draft(self):
        fake, patcher = self._patch({})  # PajakMu lama: rute tidak ada
        with patcher:
            wiz = self._run(csv_bytes([EKSPOR]), send_after=True)
        doc = self._find("PEB-1")
        self.assertEqual(doc.state, "draft")
        self.assertEqual(self._levels(wiz), [("PEB-1", "warning")])
        self.assertIn("butuh PajakMu versi terbaru", wiz.line_ids.message)

    def test_template_has_expected_headers(self):
        wiz = self.Wizard.create({})
        action = wiz.action_download_template()
        self.assertIn("/web/content/", action["url"])
        attachment = self.env["ir.attachment"].browse(int(action["url"].split("/web/content/")[1].split("?")[0]))
        self.assertTrue(attachment.name.endswith(".xlsx"))
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl tidak terpasang")
        book = openpyxl.load_workbook(io.BytesIO(bytes(attachment.raw)))
        self.assertEqual(book.sheetnames, ["Petunjuk", "Keluaran", "Masukan", "Referensi Kode"])
        self.assertEqual([c.value for c in book["Keluaran"][1]], HEAD_KELUARAN)
        self.assertEqual([c.value for c in book["Masukan"][1]], HEAD_MASUKAN)
        # templat bisa diimpor balik apa adanya (contoh bernomor PEB-2026-001 dan PIB-2026-001)
        wiz2 = self._run(bytes(attachment.raw), filename="templat.xlsx")
        self.assertEqual({lvl for _n, lvl in self._levels(wiz2)}, {"ok"})

    def test_template_csv_for_each_side(self):
        for sisi, head in (("keluaran", HEAD_KELUARAN), ("masukan", HEAD_MASUKAN)):
            wiz = self.Wizard.create({"sisi": sisi})
            action = wiz.action_download_template_csv()
            attachment = self.env["ir.attachment"].browse(int(action["url"].split("/web/content/")[1].split("?")[0]))
            raw = bytes(attachment.raw)
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            self.assertEqual(raw.decode("utf-8-sig").splitlines()[0].split(";"), head)
            rows = self.Wizard._parse_csv(raw)
            self.assertTrue(rows)
            self.assertEqual(self._run(raw).line_ids.mapped("level"), ["ok"])

    def test_plain_coretax_user_can_import(self):
        user = self._user("dl_import", "coretax_integration.group_coretax_user", "base.group_user")
        wiz = self.Wizard.with_user(user).create({"file": base64.b64encode(csv_bytes([EKSPOR])).decode(), "filename": "x.csv"})
        wiz.action_import()
        self.assertEqual(self._levels(wiz), [("PEB-1", "ok")])
        self.assertEqual(wiz.step, "result")
        self.assertEqual(self._find("PEB-1").create_uid, user)
        self.assertEqual(wiz.action_open_documents()["domain"], [("id", "in", self._find("PEB-1").ids)])
