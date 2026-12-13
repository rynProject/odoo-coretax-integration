import base64
import io
import sys
from datetime import date, datetime
from unittest.mock import patch

import psycopg2

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import FakeResponse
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
    "Nomor Dokumen": "PEB-1", "Tanggal Dokumen": "05/10/2026", "Detail Transaksi": "TD.00313", "Kode Dokumen": "OSD.00701",
    "Dokumen Transaksi": "OSD.00605", "NPWP Lawan": "0000000000000000", "Nama Lawan": "Google Inc",
    "Alamat Lawan": "Mountain View", "Barang/Jasa": "Jasa", "Kode Barang/Jasa": "010101", "Nama Barang/Jasa": "Jasa A",
    "Satuan": "UM.0033", "Harga Satuan": "500000", "Jumlah Barang/Jasa": "2",
}
IMPOR = {
    "Nomor Dokumen": "PIB-1", "Tanggal Dokumen": "05/10/2026", "Detail Transaksi": "TD.00314",
    "NPWP Lawan": "0000000000000000", "Nama Lawan": "Foreign Co", "Jumlah DPP": "2.000.000,00", "Jumlah PPN": "240.000",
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
        # dua pemisah: yang terakhir desimal; pemisah berulang: ribuan
        self.assertEqual(parse("1,234.56"), 1234.56)
        self.assertEqual(parse("1.234.567,89"), 1234567.89)
        self.assertEqual(parse("1,000,000"), 1000000)
        self.assertEqual(parse("0.500"), 0.5)  # nol di depan: bukan pemisah ribuan
        self.assertEqual(parse("Rp 1.500"), 1500)
        # satu pemisah + tepat tiga digit = ambigu: CSV ";" gaya Indonesia, CSV "," gaya Inggris, selain itu ditolak
        self.assertEqual(parse("1,500", style="id"), 1.5)
        self.assertEqual(parse("1.500", style="id"), 1500)
        self.assertEqual(parse("1,500", style="en"), 1500)
        self.assertEqual(parse("1.500", style="en"), 1.5)
        with self.assertRaisesRegex(ValueError, "1500 atau 1,5"):
            parse("1,500")
        with self.assertRaisesRegex(ValueError, "-1500 atau -1,5"):
            parse("-1,500")
        # tarif: "%" di belakang dibuang; pecahan 0 < tarif < 1 (sel persen Excel terbaca 0.12) ditolak
        self.assertEqual(parse("12%", tarif=True), 12)
        self.assertEqual(parse("12 %", tarif=True), 12)
        self.assertEqual(parse(12, tarif=True), 12)
        self.assertEqual(parse(0, tarif=True), 0)
        self.assertEqual(parse("0", tarif=True), 0)
        for fraction in (0.12, "0,12", "0.12%"):
            with self.assertRaisesRegex(ValueError, "persen", msg=fraction):
                parse(fraction, tarif=True)
        with self.assertRaises(ValueError):
            parse("12%")  # "%" hanya untuk kolom tarif
        self.assertEqual(parse(0.12), 0.12)  # sel angka di kolom lain dipakai apa adanya
        pdate = self.Wizard._parse_date
        for text in ("05/10/2026", "5-10-2026", "05.10.2026", "2026-10-05"):
            self.assertEqual(pdate(text), date(2026, 10, 5), text)
        self.assertEqual(pdate(date(2026, 10, 5)), date(2026, 10, 5))
        with self.assertRaises(ValueError):
            pdate("32/13/2026")

    def test_csv_semicolon_with_bom_and_decimal_comma(self):
        rows = self.Wizard._parse_csv(csv_bytes([IMPOR], HEAD_MASUKAN))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Jumlah DPP"], "2.000.000,00")
        self.assertEqual(rows[0]["Nomor Dokumen"], "PIB-1")  # BOM tidak ikut ke nama kolom pertama
        wiz = self._run(csv_bytes([IMPOR], HEAD_MASUKAN))
        doc = self._find("PIB-1")
        self.assertEqual((doc.sisi, doc.kd_transaksi, doc.jumlah_dpp, doc.jumlah_ppn), ("masukan", "IMPORT", 2000000, 240000))
        self.assertEqual((doc.ref_doc, doc.state, doc.masa_pajak, doc.tahun_pajak), ("BL-77", "draft", 10, 2026))
        self.assertEqual(self._levels(wiz), [("PIB-1", "ok")])

    def test_comma_delimiter_is_detected(self):
        raw = csv_bytes([{**IMPOR, "Jumlah DPP": "2000000.00", "Jumlah PPN": "240000"}], HEAD_MASUKAN, delimiter=",", bom=False)
        self._run(raw)
        self.assertEqual(self._find("PIB-1").jumlah_dpp, 2000000)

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
        self.assertEqual(doc.kode_dokumen, "OSD.00701")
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

    def test_import_object_unit_follows_type(self):
        """Satuan kosong diisi satuan bawaan jenisnya (jasa: Lainnya, UM.0033); satuan yang tidak cocok dengan jenisnya
        ditolak per baris seperti di pemeriksaan sebelum kirim (DJP: "SatuanBrgJasa should be unit of SERVICES")."""
        wiz = self._run(csv_bytes([{**EKSPOR, "Nomor Dokumen": "PEB-KOSONG", "Satuan": ""},
                                   {**EKSPOR, "Nomor Dokumen": "PEB-UNIT", "Satuan": "UM.0018"}]))
        levels = dict(self._levels(wiz))
        self.assertEqual((levels["PEB-KOSONG"], levels["PEB-UNIT"]), ("ok", "error"))
        self.assertEqual(self._find("PEB-KOSONG").objek_ids.satuan_id.code, "UM.0033")
        self.assertFalse(self._find("PEB-UNIT"))
        message = wiz.line_ids.filtered(lambda line: line.nomor_dokumen == "PEB-UNIT").message
        self.assertIn("UM.0018", message)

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
            ("Masukan", HEAD_MASUKAN, [{**IMPOR, "Jumlah DPP": 2000000.0, "Jumlah PPN": 240000}]),
            ("Referensi Kode", ["Jenis", "Kode", "Keterangan"], [{"Jenis": "x", "Kode": "y", "Keterangan": "z"}]),
        ])
        rows = self.Wizard._parse_xlsx(raw)
        self.assertEqual([(r["_sheet"], r["Nomor Dokumen"]) for r in rows], [("Keluaran", "PEB-1"), ("Masukan", "PIB-1")])
        wiz = self._run(raw, filename="impor.xlsx")
        self.assertEqual(sorted(self._levels(wiz)), [("PEB-1", "ok"), ("PIB-1", "ok")], wiz.line_ids.mapped("message"))
        ekspor = self._find("PEB-1")
        self.assertEqual((ekspor.tanggal_dokumen, ekspor.objek_ids.harga_satuan, ekspor.objek_ids.kd_brg_jasa_id.code),
                         (date(2026, 10, 5), 1234.5, "010101"))
        self.assertEqual(self._find("PIB-1").jumlah_dpp, 2000000)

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

    # ── temuan review 1.12: sel angka, angka ambigu, dan batas berkas ──
    def test_xlsx_numeric_npwp_and_document_number(self):
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest("openpyxl tidak terpasang")
        rows = [
            # NPWP/NIK 16 digit di sel angka: Excel hanya menyimpan 15 digit, jadi digit terakhirnya sudah berubah
            {**IMPOR, "Nomor Dokumen": "PIB-16", "NPWP Lawan": 3171234567890123},
            # nol di depan hilang: NPWP 15 digit (atau 16 nol luar negeri) tetap bisa dipulihkan
            {**IMPOR, "Nomor Dokumen": "PIB-15", "NPWP Lawan": 12345678901234},
            {**IMPOR, "Nomor Dokumen": "PIB-LN", "NPWP Lawan": 0},
            # nomor dokumen di sel angka: nol di depan sudah hilang
            {**IMPOR, "Nomor Dokumen": 1234567},
        ]
        raw = self._xlsx([("Masukan", HEAD_MASUKAN, [{**row, "Jumlah DPP": 2000000.0, "Jumlah PPN": 240000} for row in rows])])
        wiz = self._run(raw, filename="impor.xlsx")
        levels = dict(self._levels(wiz))
        self.assertEqual(levels, {"PIB-16": "error", "PIB-15": "ok", "PIB-LN": "ok", "1234567": "error"},
                         wiz.line_ids.mapped("message"))
        for nomor in ("PIB-16", "1234567"):
            message = wiz.line_ids.filtered(lambda l, n=nomor: l.nomor_dokumen == n).message
            self.assertIn("format kolom sebagai Teks", message, nomor)
        self.assertFalse(self._find("PIB-16") or self._find("1234567"))
        self.assertEqual(self._find("PIB-15").npwp_lawan, "0012345678901234")
        self.assertEqual(self._find("PIB-LN").npwp_lawan, "0000000000000000")

    def test_template_formats_identifier_columns_as_text(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl tidak terpasang")
        action = self.Wizard.create({}).action_download_template()
        attachment = self.env["ir.attachment"].browse(int(action["url"].split("/web/content/")[1].split("?")[0]))
        book = openpyxl.load_workbook(io.BytesIO(bytes(attachment.raw)))
        identifiers = {"Nomor Dokumen", "NPWP Lawan", "Nomor Dokumen Diganti", "Referensi", "Dokumen Referensi",
                       "Kode Barang/Jasa", "Satuan", "Kode Dokumen", "Dokumen Transaksi", "Detail Transaksi"}
        for name, head in (("Keluaran", HEAD_KELUARAN), ("Masukan", HEAD_MASUKAN)):
            sheet = book[name]

            def column_format(index):
                return next((dim.number_format for dim in sheet.column_dimensions.values()
                             if dim.min and dim.min <= index <= dim.max), "General")
            for index, label in enumerate(head, start=1):
                expected = "@" if label in identifiers else "General"
                self.assertEqual(column_format(index), expected, f"{name}: {label}")
                cell = sheet.cell(2, index)
                if label in identifiers and cell.value is not None:
                    self.assertIsInstance(cell.value, str, f"{name}: {label}")
                    self.assertEqual(cell.number_format, "@", f"{name}: {label}")
        self.assertEqual(book["Keluaran"].cell(2, HEAD_KELUARAN.index("Kode Barang/Jasa") + 1).value, "010101")
        self.assertEqual(book["Keluaran"].cell(2, HEAD_KELUARAN.index("Harga Satuan") + 1).value, 500000)

    def test_number_style_follows_csv_delimiter(self):
        import csv
        # jumlah Dokumen Lain harus rupiah bulat: "180,0" (gaya Indonesia) dan "180.0" (gaya Inggris) = 180
        semicolon = self._run(csv_bytes([{**IMPOR, "Jumlah DPP": "1.500", "Jumlah PPN": "180,0"}], HEAD_MASUKAN))
        self.assertEqual(self._levels(semicolon), [("PIB-1", "ok")])
        self.assertEqual((self._find("PIB-1").jumlah_dpp, self._find("PIB-1").jumlah_ppn), (1500, 180))
        out = io.StringIO()
        writer = csv.writer(out, delimiter=",", lineterminator="\r\n")
        writer.writerow(HEAD_MASUKAN)
        writer.writerow([{**IMPOR, "Nomor Dokumen": "PIB-EN", "Jumlah DPP": "1,500", "Jumlah PPN": "180.0"}.get(h, "")
                         for h in HEAD_MASUKAN])
        comma = self._run(out.getvalue().encode())
        self.assertEqual(self._levels(comma), [("PIB-EN", "ok")])
        self.assertEqual((self._find("PIB-EN").jumlah_dpp, self._find("PIB-EN").jumlah_ppn), (1500, 180))

    def test_ambiguous_number_and_percent_cell_in_xlsx_are_row_errors(self):
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest("openpyxl tidak terpasang")
        raw = self._xlsx([("Keluaran", HEAD_KELUARAN, [
            {**EKSPOR, "Nomor Dokumen": "PEB-AMBIGU", "Harga Satuan": "1,500"},
            {**EKSPOR, "Nomor Dokumen": "PEB-PERSEN", "Tarif PPN": 0.12},
            {**EKSPOR, "Nomor Dokumen": "PEB-OK", "Harga Satuan": "1.500", "Tarif PPN": "12%"},
        ])])
        wiz = self._run(raw, filename="impor.xlsx")
        self.assertEqual(dict(self._levels(wiz)), {"PEB-AMBIGU": "error", "PEB-PERSEN": "error", "PEB-OK": "ok"})
        messages = {line.nomor_dokumen: line.message for line in wiz.line_ids}
        self.assertIn("Harga Satuan", messages["PEB-AMBIGU"])
        self.assertIn("1500 atau 1,5", messages["PEB-AMBIGU"])
        self.assertIn("Tarif PPN", messages["PEB-PERSEN"])
        self.assertIn("persen", messages["PEB-PERSEN"])
        line = self._find("PEB-OK").objek_ids
        self.assertEqual((line.harga_satuan, line.tarif_ppn, line.ppn), (1500, 12, 360))

    def test_file_size_and_row_limits(self):
        with self.assertRaisesRegex(UserError, "10 MB"), \
                patch.object(type(self.Wizard), "_parse_csv", side_effect=AssertionError("tidak boleh diurai")):
            self._run(b"x" * (10 * 1024 * 1024 + 1))
        module = "odoo.addons.coretax_integration.wizard.coretax_dokumen_lain_wizard"
        with patch(f"{module}.MAX_ROWS", 3):
            # penguraian berhenti begitu baris melewati batas, tidak membaca seluruh berkas
            self.assertEqual(len(self.Wizard._parse_csv(self._bulk_csv(10))), 4)
            with self.assertRaisesRegex(UserError, "lebih dari 3 baris"):
                self._run(self._bulk_csv(10))
            try:
                import openpyxl  # noqa: F401
            except ImportError:
                return
            raw = self._xlsx([("Keluaran", HEAD_KELUARAN, [{**EKSPOR, "Nomor Dokumen": f"PEB-{n}"} for n in range(3)]),
                              ("Masukan", HEAD_MASUKAN, [{**IMPOR, "Nomor Dokumen": f"PIB-{n}"} for n in range(5)])])
            self.assertEqual(len(self.Wizard._parse_xlsx(raw)), 4)
            with self.assertRaisesRegex(UserError, "lebih dari 3 baris"):
                self._run(raw, filename="impor.xlsx")

    def _send_cron(self, commit_time=float("inf")):
        """Jalankan cron kirim antrean; commit per dokumen dilarang di dalam uji."""
        with patch.object(type(self.env["ir.cron"]), "_commit_progress", return_value=commit_time) as commit:
            self.env["coretax.dokumen.lain"]._cron_send_queued()
        return commit

    def test_queue_does_not_swallow_db_conflicts(self):
        """Galat konkurensi database saat mengirim dari antrean dilempar ulang (Odoo mengulang dengan kunci idempotensi
        yang sama), bukan dicatat sebagai "Galat tak terduga" sementara dokumennya mungkin sudah di DJP."""
        fake, patcher = self._patch({})
        with patcher:
            self._run(csv_bytes([EKSPOR]), send_after=True)
        doc = self._find("PEB-1")
        self.assertTrue(doc.send_queued)
        conflict = psycopg2.errors.SerializationFailure("could not serialize access due to concurrent update")
        with patch.object(type(doc), "_send_quietly", side_effect=conflict), \
                self.assertRaises(psycopg2.errors.SerializationFailure):
            self._send_cron()

    def test_send_after_only_queues_inside_import(self):
        cron = self.env.ref("coretax_integration.ir_cron_coretax_dokumen_lain_send")
        user = self._user("dl_import_send", "coretax_integration.group_coretax_user", "base.group_user")
        fake, patcher = self._patch({})
        with patcher:
            wiz = self._run(csv_bytes([EKSPOR, {**EKSPOR, "Nomor Dokumen": "PEB-2"}]), send_after=True,
                            wizard=self.Wizard.with_user(user))
        self.assertEqual(fake.calls, [])  # tidak ada kiriman di dalam transaksi impor
        docs = self._find("PEB-1") | self._find("PEB-2")
        self.assertEqual((docs.mapped("state"), docs.mapped("send_queued")), (["draft", "draft"], [True, True]))
        self.assertEqual(self._levels(wiz), [("PEB-1", "ok"), ("PEB-2", "ok")])
        self.assertTrue(all("dijadwalkan dikirim ke DJP" in message for message in wiz.line_ids.mapped("message")))
        self.assertTrue(self.env["ir.cron.trigger"].search([("cron_id", "=", cron.id)]))
        self.assertEqual(cron.code, "model._cron_send_queued()")
        plain = self._run(csv_bytes([{**EKSPOR, "Nomor Dokumen": "PEB-3"}]))
        self.assertFalse(self._find("PEB-3").send_queued)
        self.assertNotIn("dijadwalkan", plain.line_ids.message)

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
            self.assertEqual(state["n"], 0)
            commit = self._send_cron()
        self.assertEqual(state["n"], 2)
        self.assertEqual(commit.call_count, 2)  # disimpan per dokumen
        ok, no = self._find("PEB-OK"), self._find("PEB-TOLAK")
        self.assertEqual((ok.state, no.state), ("submitted", "draft"))
        self.assertEqual((ok.send_queued, no.send_queued), (False, False))
        self.assertIn("Kode dokumen OSD.00704 tidak berlaku", no.last_error)
        self.assertTrue(any("belum terkirim" in (m.body or "") for m in no.message_ids))
        self.assertEqual(wiz.line_ids.filtered(lambda l: l.nomor_dokumen == "PEB-OK").dokumen_id, ok)

    def test_send_after_failure_raised_as_user_error_keeps_draft(self):
        fake, patcher = self._patch({})  # PajakMu lama: rute tidak ada
        with patcher:
            wiz = self._run(csv_bytes([EKSPOR]), send_after=True)
            self._send_cron()
        doc = self._find("PEB-1")
        self.assertEqual((doc.state, doc.send_queued), ("draft", False))
        self.assertEqual(self._levels(wiz), [("PEB-1", "ok")])
        self.assertIn("butuh PajakMu versi terbaru", doc.last_error)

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
        # baris contoh templat ditandai, bukan diimpor sebagai dokumen sungguhan
        wiz2 = self._run(bytes(attachment.raw), filename="templat.xlsx")
        self.assertEqual({lvl for _n, lvl in self._levels(wiz2)}, {"error"})
        self.assertIn("contoh templat", " ".join(wiz2.line_ids.mapped("message")))
        self.assertFalse(self._find("PEB-2026-001") or self._find("PIB-2026-001"))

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
            self.assertEqual(self._run(raw).line_ids.mapped("level"), ["error"])  # baris contoh ditandai
            real = raw.replace(b"PEB-2026-001", b"PEB-REAL-1").replace(b"PIB-2026-001", b"PIB-REAL-1")
            self.assertEqual(self._run(real).line_ids.mapped("level"), ["ok"])

    # ── temuan review akhir Irisan 2 ──────────────────────────────────
    def test_bad_kode_dokumen_is_row_error_not_crash(self):
        bad = {**EKSPOR, "Nomor Dokumen": "PEB-BAD", "Kode Dokumen": "OSD.00799"}
        good = {**EKSPOR, "Nomor Dokumen": "PEB-OK"}
        wiz = self._run(csv_bytes([bad, good]))
        self.assertEqual(dict(self._levels(wiz)), {"PEB-BAD": "error", "PEB-OK": "ok"})
        self.assertIn("Kode Dokumen", wiz.line_ids.filtered(lambda l: l.nomor_dokumen == "PEB-BAD").message)
        self.assertFalse(self._find("PEB-BAD"))

    def test_unexpected_value_error_is_row_error(self):
        original = type(self.env["coretax.dokumen.lain"]).create

        def boom(records, vals_list):
            if any(v.get("nomor_dokumen") == "PEB-BOOM" for v in ([vals_list] if isinstance(vals_list, dict) else vals_list)):
                raise ValueError("nilai aneh")
            return original(records, vals_list)
        with patch.object(type(self.env["coretax.dokumen.lain"]), "create", boom):
            wiz = self._run(csv_bytes([{**EKSPOR, "Nomor Dokumen": "PEB-BOOM"}, {**EKSPOR, "Nomor Dokumen": "PEB-OK"}]))
        self.assertEqual(dict(self._levels(wiz)), {"PEB-BOOM": "error", "PEB-OK": "ok"})

    def test_blank_date_is_row_error(self):
        wiz = self._run(csv_bytes([{**EKSPOR, "Tanggal Dokumen": ""}]))
        self.assertEqual(self._levels(wiz), [("PEB-1", "error")])
        self.assertIn("Tanggal Dokumen wajib diisi", wiz.line_ids.message)
        self.assertFalse(self._find("PEB-1"))

    def test_repeated_number_without_objects_is_skipped_not_merged(self):
        first = {**IMPOR, "Nomor Dokumen": "PIB-5", "Jumlah PPN": "0"}
        second = {**IMPOR, "Nomor Dokumen": "PIB-5", "Jumlah PPN": "110"}
        wiz = self._run(csv_bytes([first, second], HEAD_MASUKAN))
        self.assertEqual([lvl for _n, lvl in self._levels(wiz)], ["ok", "skipped"])
        self.assertIn("kembar", wiz.line_ids.sorted("row")[1].message)
        self.assertEqual(self._find("PIB-5").jumlah_ppn, 0)

    def test_template_sample_uses_combination_accepted_by_djp(self):
        from ..wizard.coretax_dokumen_lain_wizard import SAMPLE_KELUARAN
        first = SAMPLE_KELUARAN[0]
        self.assertEqual((first["detail_transaksi"], first["dokumen_transaksi"], first["kode_dokumen"]),
                         ("TD.00313", "OSD.00605", "OSD.00701"))

    def test_referensi_on_import_row_is_dropped_with_warning(self):
        """Referensi hanya untuk ekspor: pada impor (masukan) diabaikan dengan peringatan, barisnya tetap diimpor."""
        wiz = self._run(csv_bytes([{**IMPOR, "Nomor Dokumen": "PIB-REF", "Referensi": "REF-1"}], HEAD_MASUKAN))
        self.assertEqual(self._levels(wiz), [("PIB-REF", "warning")])
        self.assertIn("Referensi", wiz.line_ids.message)
        self.assertNotIn("referensi", self._find("PIB-REF")._payload())

    def test_fractional_amount_row_is_rejected(self):
        wiz = self._run(csv_bytes([{**IMPOR, "Nomor Dokumen": "PIB-SEN", "Jumlah DPP": "2.000.000,50"}], HEAD_MASUKAN))
        self.assertEqual(self._levels(wiz), [("PIB-SEN", "error")])
        self.assertIn("bulat", wiz.line_ids.message)

    def test_template_sample_rows_are_flagged(self):
        wiz = self._run(csv_bytes([{**EKSPOR, "Nomor Dokumen": "PEB-2026-001"}, {**IMPOR, "Nomor Dokumen": "PIB-2026-001"}]))
        self.assertEqual({lvl for _n, lvl in self._levels(wiz)}, {"error"})
        self.assertIn("contoh templat", wiz.line_ids[0].message)

    def _bulk_csv(self, count):
        return csv_bytes([{**EKSPOR, "Nomor Dokumen": f"PEB-{n}"} for n in range(count)])

    def test_send_cron_stops_when_time_is_short(self):
        fake, patcher = self._patch({
            ("POST", "/dokumen-lain"): (201, dl_body()),
            ("POST", f"/dokumen-lain/{DL_ID}/kirim"): (202, {"id": DL_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            self._run(self._bulk_csv(4), send_after=True)
            commit = self._send_cron(commit_time=0.0)
        docs = self.env["coretax.dokumen.lain"].search([("nomor_dokumen", "like", "PEB-")], order="id")
        self.assertEqual(docs.mapped("state"), ["submitted", "draft", "draft", "draft"])
        self.assertEqual(docs.mapped("send_queued"), [False, True, True, True])  # sisanya dikirim putaran berikutnya
        commit.assert_called_once_with(1, remaining=3)
        with patcher:
            self._send_cron()
        self.assertEqual(set(docs.mapped("state")), {"submitted"})
        self.assertFalse(any(docs.mapped("send_queued")))

    def test_send_cron_skips_documents_no_longer_draft(self):
        with self._patch({})[1]:
            self._run(csv_bytes([EKSPOR]), send_after=True)
        doc = self._find("PEB-1")
        doc.write({"state": "submitted", "aksatax_id": DL_ID})  # sudah dikirim pengguna dari formulir
        fake, patcher = self._patch({})
        with patcher:
            self._send_cron()
        self.assertEqual((fake.calls, doc.state, doc.send_queued, doc.last_error), ([], "submitted", False, False))

    def test_send_after_stops_on_rate_limit(self):
        limited = FakeResponse(429, {"error": {"code": "RATE_LIMITED", "message": "x"}}, headers={"Retry-After": "0"})
        fake, patcher = self._patch({("POST", "/dokumen-lain"): limited})
        with patcher:
            self._run(self._bulk_csv(3), send_after=True)
            commit = self._send_cron()
        docs = self.env["coretax.dokumen.lain"].search([("nomor_dokumen", "like", "PEB-")])
        self.assertEqual(len(docs), 3)
        self.assertEqual(set(docs.mapped("state")), {"draft"})
        self.assertTrue(all(docs.mapped("send_queued")))  # tetap antre: dicoba lagi di putaran berikutnya
        self.assertTrue(all(c["path"] == "/dokumen-lain" for c in fake.calls))
        self.assertLessEqual(len(fake.calls), 2)  # klien mengulang 429 sekali; dokumen berikutnya tidak dicoba
        commit.assert_called_once_with(remaining=0)  # bukan "sebagian": tidak dijadwalkan ulang segera

    def test_send_after_stops_after_consecutive_failures(self):
        fake, patcher = self._patch({})  # PajakMu lama
        with patcher:
            self._run(self._bulk_csv(6), send_after=True)
            self._send_cron()
        self.assertEqual(len(fake.calls), 3)
        docs = self.env["coretax.dokumen.lain"].search([("nomor_dokumen", "like", "PEB-")], order="id")
        self.assertEqual(set(docs.mapped("state")), {"draft"})
        self.assertFalse(any(docs.mapped("send_queued")))
        self.assertTrue(all("butuh PajakMu versi terbaru" in doc.last_error for doc in docs[:3]))
        self.assertTrue(all("dihentikan setelah 3 kegagalan" in doc.last_error for doc in docs[3:]))

    def test_send_selected_from_list(self):
        docs = self._doc(nomor_dokumen="L-1") | self._doc(nomor_dokumen="L-2")
        fake, patcher = self._patch({
            ("POST", "/dokumen-lain"): (201, dl_body()),
            ("POST", f"/dokumen-lain/{DL_ID}/kirim"): (202, {"id": DL_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            result = docs.action_send_selected()
        self.assertEqual(result["tag"], "display_notification")
        self.assertEqual(set(docs.mapped("state")), {"submitted"})
        self.assertIn("2 dari 2", result["params"]["message"])

    def test_plain_coretax_user_can_import(self):
        user = self._user("dl_import", "coretax_integration.group_coretax_user", "base.group_user")
        wiz = self.Wizard.with_user(user).create({"file": base64.b64encode(csv_bytes([EKSPOR])).decode(), "filename": "x.csv"})
        wiz.action_import()
        self.assertEqual(self._levels(wiz), [("PEB-1", "ok")])
        self.assertEqual(wiz.step, "result")
        self.assertEqual(self._find("PEB-1").create_uid, user)
        self.assertEqual(wiz.action_open_documents()["domain"], [("id", "in", self._find("PEB-1").ids)])

