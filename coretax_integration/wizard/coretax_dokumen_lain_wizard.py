import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal

from odoo import _, fields, models
from odoo.exceptions import UserError

from ..models.coretax_dokumen_lain import (
    DL_ATURAN_DETAIL,
    DL_DETAIL,
    DL_FG_PENGGANTI,
    DL_KD_BY_DETAIL,
    DL_KODE_DOKUMEN,
    DL_SISI_BY_KD,
)
from .coretax_spt_tahunan_wizard import MAX_BYTES

# Kolom impor: (kunci, kepala kolom, nama alternatif). Kepala kolom sama dengan templat impor PajakMu; uji kontrak di
# PajakMu dan uji templat di modul ini mengunci kesamaannya.
COLUMNS = [
    ("nomor_dokumen", "Nomor Dokumen", ("no dokumen", "nomor peb", "nomor pib")),
    ("tanggal_dokumen", "Tanggal Dokumen", ("tgl dokumen",)),
    ("masa_pajak", "Masa Pajak", ("masa",)),
    ("tahun_pajak", "Tahun Pajak", ("tahun",)),
    ("detail_transaksi", "Detail Transaksi", ("kode transaksi",)),
    ("kode_dokumen", "Kode Dokumen", ("kode dokumen pendukung",)),
    ("dokumen_transaksi", "Dokumen Transaksi", ()),
    ("keterangan_tambahan", "Keterangan Tambahan", ()),
    ("npwp_lawan", "NPWP Lawan", ("npwp lawan transaksi", "npwp")),
    ("nama_lawan", "Nama Lawan", ("nama lawan transaksi", "nama")),
    ("alamat_lawan", "Alamat Lawan", ("alamat",)),
    ("jumlah_dpp", "Jumlah DPP", ("dpp",)),
    ("jumlah_ppn", "Jumlah PPN", ("ppn",)),
    ("jumlah_ppnbm", "Jumlah PPnBM", ("ppnbm",)),
    ("referensi", "Referensi", ()),
    ("ref_doc", "Dokumen Referensi", ("ref doc", "nomor referensi dokumen")),
    ("fg_pengganti", "Dokumen Pengganti", ("pengganti", "fg pengganti")),
    ("nomor_dokumen_diganti", "Nomor Dokumen Diganti", ()),
    ("tanggal_dokumen_diganti", "Tanggal Dokumen Diganti", ()),
    ("brg_jasa", "Barang/Jasa", ("jenis barang jasa",)),
    ("kd_brg_jasa", "Kode Barang/Jasa", ("kode barang", "kode jasa")),
    ("nama", "Nama Barang/Jasa", ("nama barang", "nama jasa")),
    ("satuan", "Satuan", ("kode satuan",)),
    ("harga_satuan", "Harga Satuan", ()),
    ("jumlah", "Jumlah Barang/Jasa", ("jumlah barang", "kuantitas")),
    ("diskon", "Diskon", ()),
    ("tarif_ppn", "Tarif PPN", ()),
    ("ppn_objek", "PPN Objek", ("ppn barang jasa",)),
    ("tarif_ppnbm", "Tarif PPnBM", ()),
    ("ppnbm_objek", "PPnBM Objek", ()),
]
LABEL = {key: label for key, label, _alias in COLUMNS}
KEYS_KELUARAN = [
    "nomor_dokumen", "tanggal_dokumen", "masa_pajak", "tahun_pajak", "detail_transaksi", "kode_dokumen",
    "dokumen_transaksi", "keterangan_tambahan", "npwp_lawan", "nama_lawan", "alamat_lawan", "jumlah_dpp", "jumlah_ppn",
    "jumlah_ppnbm", "referensi", "fg_pengganti", "nomor_dokumen_diganti", "tanggal_dokumen_diganti", "brg_jasa",
    "kd_brg_jasa", "nama", "satuan", "harga_satuan", "jumlah", "diskon", "tarif_ppn", "ppn_objek", "tarif_ppnbm",
    "ppnbm_objek",
]
KEYS_MASUKAN = [
    "nomor_dokumen", "tanggal_dokumen", "masa_pajak", "tahun_pajak", "detail_transaksi", "npwp_lawan", "nama_lawan",
    "jumlah_dpp", "jumlah_ppn", "jumlah_ppnbm", "referensi", "ref_doc", "fg_pengganti", "nomor_dokumen_diganti",
    "tanggal_dokumen_diganti",
]
OBJEK_KEYS = ("kd_brg_jasa", "nama", "harga_satuan", "jumlah")
HEADER_ONLY_KEYS = ("detail_transaksi", "tanggal_dokumen", "npwp_lawan", "nama_lawan")
# Sheet templat yang bukan data.
SKIP_SHEETS = ("petunjuk", "referensi")
MAX_ROWS = 2000
# Kolom pengenal berformat Teks di templat: Excel tidak membuang nol di depan atau mengubah digit ke-16 NPWP/NIK.
TEXT_KEYS = frozenset({"nomor_dokumen", "npwp_lawan", "nomor_dokumen_diganti", "referensi", "ref_doc", "kd_brg_jasa",
                       "satuan", "kode_dokumen", "dokumen_transaksi", "detail_transaksi"})
TARIF_KEYS = ("tarif_ppn", "tarif_ppnbm")
# Pemisah ribuan menurut pemisah CSV: titik koma = gaya Indonesia (1.500,50), koma = gaya Inggris (1,500.50).
CSV_NUMBER_STYLE = {";": "id", ",": "en"}

SAMPLE_KELUARAN = [
    {"nomor_dokumen": "PEB-2026-001", "tanggal_dokumen": "05/10/2026", "masa_pajak": 10, "tahun_pajak": 2026,
     "detail_transaksi": "TD.00313", "kode_dokumen": "OSD.00701", "dokumen_transaksi": "OSD.00605",
     "npwp_lawan": "0000000000000000", "nama_lawan": "Google Inc", "alamat_lawan": "Mountain View, USA",
     "referensi": "INV-001", "fg_pengganti": "Tidak", "brg_jasa": "Jasa", "kd_brg_jasa": "010101",
     "nama": "Jasa pemrograman", "satuan": "UM.0033", "harga_satuan": 500000, "jumlah": 2},
    {"nomor_dokumen": "PEB-2026-001", "brg_jasa": "Jasa", "kd_brg_jasa": "010101", "nama": "Jasa konsultasi",
     "satuan": "UM.0033", "harga_satuan": 250000, "jumlah": 1},
]
SAMPLE_MASUKAN = [
    {"nomor_dokumen": "PIB-2026-001", "tanggal_dokumen": "05/10/2026", "masa_pajak": 10, "tahun_pajak": 2026,
     "detail_transaksi": "TD.00314", "npwp_lawan": "0000000000000000", "nama_lawan": "Foreign Co",
     "jumlah_dpp": 2000000, "jumlah_ppn": 240000, "ref_doc": "BL-77", "fg_pengganti": "Tidak"},
]
# Baris contoh templat (nomor, nama lawan): ditolak bila diimpor apa adanya, supaya contoh tidak jadi dokumen sungguhan.
SAMPLE_ROWS = {(rows[0]["nomor_dokumen"], rows[0]["nama_lawan"]) for rows in (SAMPLE_KELUARAN, SAMPLE_MASUKAN)}
INSTRUCTIONS = [
    "Templat impor Dokumen Lain",
    "Isi sheet Keluaran untuk ekspor dan penyerahan, sheet Masukan untuk impor. Jenis transaksi diturunkan dari Detail "
    "Transaksi (TD.00301 sampai TD.00316).",
    "Setiap nomor dokumen menjadi satu draf. Untuk TD.00312 dan TD.00313, ulangi Nomor Dokumen pada baris berikutnya "
    "(atau kosongkan) untuk menambah barang/jasa; kolom dokumen cukup diisi di baris pertama.",
    "Jumlah DPP, PPN, dan PPnBM boleh dikosongkan bila ada barang/jasa: dihitung dari harga satuan x jumlah - diskon. "
    "Jumlahnya harus rupiah bulat (DJP menolak angka di belakang koma).",
    "Ekspor JKP (TD.00313): Dokumen Transaksi OSD.00605 dan Kode Dokumen OSD.00701. Penyerahan TD.00301: Kode Dokumen "
    "dikosongkan. Referensi hanya untuk ekspor; pada penyerahan dan impor diabaikan karena DJP menolaknya.",
    "Tanggal: DD/MM/YYYY. NPWP Lawan 16 digit (0000000000000000 untuk luar negeri); NPWP 15 digit otomatis ditambah "
    "nol di depan. Kolom nomor, NPWP, dan kode berformat Teks: jangan diubah ke Angka, supaya nol di depan dan digit "
    "terakhir NPWP/NIK tidak hilang.",
    "Hapus baris contoh (PEB-2026-001 dan PIB-2026-001) sebelum mengisi; baris contoh yang tidak diubah ditolak saat "
    "impor.",
    "Hasilnya draf. Periksa lalu kirim ke DJP, atau centang Langsung kirim ke DJP saat impor: draf dikirim satu per satu "
    "di latar belakang setelah impor selesai, dan hasilnya tampil di tiap dokumen. Nomor dokumen yang sudah ada dilewati.",
]


class _RowRejected(Exception):
    """Baris ditolak pemeriksaan: membatalkan savepoint pembuatan draf."""


class _NumberError(ValueError):
    """Angka ditolak dengan pesan untuk pengguna (bukan sekadar "bukan angka")."""


def _is_number_cell(value):
    """Sel XLSX berisi angka (bukan teks)."""
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _norm(text):
    return re.sub(r"\s+", " ", str(text or "").replace("﻿", "")).strip().lower()


def _text(value):
    """Isi sel sebagai teks bersih; sel angka bulat tidak diberi ".0"."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Ya" if value else "Tidak"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


class CoretaxDokumenLainImportLine(models.TransientModel):
    _name = "coretax.dokumen.lain.import.line"
    _description = "Hasil impor Dokumen Lain per dokumen"
    _order = "row, id"

    wizard_id = fields.Many2one("coretax.dokumen.lain.import.wizard", required=True, ondelete="cascade")
    row = fields.Integer(string="Baris")
    sheet = fields.Char(string="Sheet")
    nomor_dokumen = fields.Char(string="Nomor dokumen")
    level = fields.Selection([("ok", "Berhasil"), ("warning", "Perhatian"), ("error", "Gagal"), ("skipped", "Dilewati")],
                             string="Hasil", required=True)
    message = fields.Text(string="Keterangan")
    dokumen_id = fields.Many2one("coretax.dokumen.lain", string="Dokumen", ondelete="set null")


class CoretaxDokumenLainImportWizard(models.TransientModel):
    """Impor Dokumen Lain dari CSV atau XLSX (templat sama dengan impor di PajakMu). Hasilnya draf di Odoo; opsional
    langsung dikirim ke DJP. Satu baris bermasalah tidak menghentikan baris lain."""

    _name = "coretax.dokumen.lain.import.wizard"
    _description = "Impor Dokumen Lain"

    step = fields.Selection([("upload", "Unggah"), ("result", "Hasil")], default="upload", required=True)
    file = fields.Binary(string="Berkas CSV atau XLSX", attachment=False)
    filename = fields.Char(string="Nama berkas")
    sisi = fields.Selection([("keluaran", "Keluaran"), ("masukan", "Masukan")], string="Templat CSV untuk", default="keluaran",
                            help="Templat CSV berisi satu sisi saja. Templat XLSX berisi keduanya.")
    send_after = fields.Boolean(string="Langsung kirim ke DJP",
                                help="Draf yang berhasil dibuat dijadwalkan dikirim ke DJP di latar belakang, satu per "
                                     "satu. Yang ditolak tetap menjadi draf lengkap dengan alasannya.")
    line_ids = fields.One2many("coretax.dokumen.lain.import.line", "wizard_id", string="Hasil")
    summary = fields.Char(string="Ringkasan", readonly=True)

    # ── templat ───────────────────────────────────────────────────────
    def _download(self, name, content, mimetype):
        attachment = self.env["ir.attachment"].sudo().create({
            "name": name, "raw": content, "mimetype": mimetype, "res_model": self._name, "res_id": self.id})
        return {"type": "ir.actions.act_url", "url": f"/web/content/{attachment.id}?download=true", "target": "self"}

    @staticmethod
    def _sample_value(value):
        return "" if value is None else value

    def action_download_template(self):
        """Templat XLSX: Petunjuk, Keluaran, Masukan, dan Referensi Kode."""
        self.ensure_one()
        import xlsxwriter

        out = io.BytesIO()
        book = xlsxwriter.Workbook(out, {"in_memory": True})
        head_format = book.add_format({"bold": True, "bg_color": "#E7F0FD", "border": 1, "text_wrap": True})
        title_format = book.add_format({"bold": True, "font_size": 14})
        wrap = book.add_format({"text_wrap": True, "valign": "top"})

        guide = book.add_worksheet("Petunjuk")
        guide.set_column(0, 0, 110)
        for index, line in enumerate(INSTRUCTIONS):
            guide.write(index, 0, line, title_format if index == 0 else wrap)

        text_format = book.add_format({"num_format": "@"})
        for name, keys, rows in (("Keluaran", KEYS_KELUARAN, SAMPLE_KELUARAN), ("Masukan", KEYS_MASUKAN, SAMPLE_MASUKAN)):
            sheet = book.add_worksheet(name)
            sheet.freeze_panes(1, 1)
            for col, key in enumerate(keys):
                sheet.write(0, col, LABEL[key], head_format)
                sheet.set_column(col, col, max(12, len(LABEL[key]) + 4), text_format if key in TEXT_KEYS else None)
            for index, row in enumerate(rows, start=1):
                for col, key in enumerate(keys):
                    if row.get(key) is None:
                        continue
                    if key in TEXT_KEYS:
                        sheet.write_string(index, col, str(row[key]), text_format)
                    else:
                        sheet.write(index, col, row[key])

        ref = book.add_worksheet("Referensi Kode")
        ref.set_column(0, 0, 20)
        ref.set_column(1, 1, 14)
        ref.set_column(2, 2, 70)
        for col, label in enumerate(("Jenis", "Kode", "Keterangan")):
            ref.write(0, col, label, head_format)
        lines = [("Detail Transaksi", code, label) for code, label in DL_DETAIL]
        lines += [("Kode Dokumen", code, label) for code, label in DL_KODE_DOKUMEN]
        lines += [("Dokumen Pengganti", code, label) for code, label in DL_FG_PENGGANTI]
        for detail, rule in DL_ATURAN_DETAIL.items():
            if rule.get("dokumen_transaksi"):
                lines.append(("Aturan DJP", detail, _("Dokumen Transaksi %s", rule["dokumen_transaksi"])))
            if "kode_dokumen" in rule:
                lines.append(("Aturan DJP", detail, _("Kode Dokumen %s", rule["kode_dokumen"]) if rule["kode_dokumen"]
                              else _("Kode Dokumen dikosongkan")))
        for index, line in enumerate(lines, start=1):
            for col, value in enumerate(line):
                ref.write(index, col, value)
        book.close()
        return self._download("Templat Impor Dokumen Lain.xlsx", out.getvalue(),
                              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    def action_download_template_csv(self):
        """Templat CSV satu sisi (pemisah titik koma, UTF-8), untuk server tanpa openpyxl."""
        self.ensure_one()
        keluaran = (self.sisi or "keluaran") == "keluaran"
        keys, rows = (KEYS_KELUARAN, SAMPLE_KELUARAN) if keluaran else (KEYS_MASUKAN, SAMPLE_MASUKAN)
        out = io.StringIO()
        writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
        writer.writerow([LABEL[key] for key in keys])
        for row in rows:
            writer.writerow([self._sample_value(row.get(key)) for key in keys])
        name = "Templat Impor Dokumen Lain %s.csv" % ("Keluaran" if keluaran else "Masukan")
        return self._download(name, b"\xef\xbb\xbf" + out.getvalue().encode("utf-8"), "text/csv")

    # ── penguraian berkas ─────────────────────────────────────────────
    def _parse_csv(self, raw):
        """CSV -> daftar baris `{"_row": n, "_sheet": "CSV", "_style": gaya angka, <kepala kolom>: teks}`. Pemisah (titik
        koma, koma, tab) dikenali dari baris pertama; BOM UTF-8 dibuang; baris kosong dilewati. Berhenti begitu baris
        melewati MAX_ROWS."""
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            content = raw.decode("cp1252", errors="replace")
        first = next((line for line in content.splitlines() if line.strip()), "")
        delimiter = max(";,\t", key=first.count) if first else ";"
        rows = []
        reader = csv.reader(io.StringIO(content), delimiter=delimiter)
        header = None
        for number, cells in enumerate(reader, start=1):
            if not any(cell.strip() for cell in cells):
                continue
            if header is None:
                header = [cell.replace("﻿", "").strip() for cell in cells]
                continue
            row = {"_row": number, "_sheet": "CSV", "_style": CSV_NUMBER_STYLE.get(delimiter)}
            for position, label in enumerate(header):
                if label:
                    row[label] = cells[position].strip() if position < len(cells) else ""
            rows.append(row)
            if len(rows) > MAX_ROWS:
                break
        return rows

    def _parse_xlsx(self, raw):
        """XLSX -> baris seperti `_parse_csv`, per sheet (Petunjuk dan Referensi Kode diabaikan). Memakai openpyxl.
        Berhenti begitu baris melewati MAX_ROWS."""
        try:
            import openpyxl
        except ImportError as exc:
            raise UserError(_("Berkas XLSX butuh pustaka openpyxl di server Odoo. Simpan berkas sebagai CSV lalu unggah "
                              "lagi, atau minta administrator memasang openpyxl.")) from exc
        try:
            book = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001 - berkas rusak atau bukan XLSX
            raise UserError(_("Berkas XLSX tidak bisa dibaca. Pastikan berkasnya utuh, atau simpan sebagai CSV.")) from exc
        rows = []
        for sheet in book.worksheets:
            if _norm(sheet.title).startswith(SKIP_SHEETS):
                continue
            header = None
            for number, cells in enumerate(sheet.iter_rows(values_only=True), start=1):
                if not any(_text(cell) for cell in cells):
                    continue
                if header is None:
                    header = [_text(cell) for cell in cells]
                    continue
                row = {"_row": number, "_sheet": sheet.title}
                for position, label in enumerate(header):
                    if label:
                        row[label] = cells[position] if position < len(cells) else None
                rows.append(row)
                if len(rows) > MAX_ROWS:
                    break
            if len(rows) > MAX_ROWS:
                break
        book.close()
        return rows

    @staticmethod
    def _parse_number(value, tarif=False, style=None):
        """Angka dari sel atau teks. `None` bila kosong; `ValueError` bila bukan angka (`_NumberError` berpesan).

        Sel angka XLSX dipakai apa adanya. Teks: bila ada titik dan koma, yang terakhir desimal; pemisah yang berulang
        adalah ribuan; satu pemisah diikuti tepat tiga digit (`1.500`, `1,500`) ambigu, jadi mengikuti gaya berkas:
        `style` "id" (CSV titik koma: titik ribuan), "en" (CSV koma: koma ribuan), atau tanpa gaya: `1.500` = 1500 dan
        `1,500` ditolak. Kolom tarif (`tarif`): "%" di belakang dibuang; pecahan 0 < tarif < 1 (sel persen Excel
        terbaca 0.12) ditolak."""
        if isinstance(value, bool):
            raise ValueError(value)
        if value is None:
            return None
        if _is_number_cell(value):
            number = float(value)
        else:
            text = re.sub(r"(?i)^rp\.?|\s", "", str(value))
            if tarif:
                text = text.removesuffix("%")
            if not text:
                return None
            sign, body = ("-", text[1:]) if text.startswith("-") else ("", text)
            if "," in body and "." in body:
                decimal = "," if body.rfind(",") > body.rfind(".") else "."
                body = body.replace("." if decimal == "," else ",", "").replace(decimal, ".")
            elif body.count(",") > 1 or body.count(".") > 1:
                body = body.replace(",", "").replace(".", "")
            elif re.fullmatch(r"[1-9]\d{0,2}[.,]\d{3}", body):
                separator = "," if "," in body else "."
                if separator == {"en": ","}.get(style, "."):
                    body = body.replace(separator, "")
                elif style:
                    body = body.replace(separator, ".")
                else:
                    raise _NumberError(_('"%(value)s" ambigu (pemisah ribuan atau desimal?). Tulis %(whole)s atau '
                                         '%(decimal)s.', value=text, whole=sign + body.replace(",", ""),
                                         decimal=sign + body.rstrip("0").rstrip(",")))
            else:
                body = body.replace(",", ".")
            if not re.fullmatch(r"\d+(\.\d+)?", body):
                raise ValueError(value)
            number = float(sign + body)
        if tarif and 0 < number < 1:
            raise _NumberError(_("%s terbaca sebagai pecahan (sel berformat persen?); tulis tarif dalam persen, mis. 12 "
                                 "atau 12%%.", f"{number:g}"))
        return number

    @staticmethod
    def _parse_date(value):
        """Tanggal dari DD/MM/YYYY, DD-MM-YYYY, DD.MM.YYYY, atau YYYY-MM-DD. `ValueError` bila tidak sah."""
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        text = _text(value)
        match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T].*)?", text) or re.fullmatch(
            r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", text)
        if not match:
            raise ValueError(value)
        a, b, c = (int(group) for group in match.groups())
        year, month, day = (a, b, c) if a > 31 else (c, b, a)
        return date(year, month, day)  # ValueError bila bulan/hari tidak sah

    # ── pembentukan draf ──────────────────────────────────────────────
    @staticmethod
    def _columns_of(row):
        """Peta kunci kolom -> kepala kolom asli pada baris ini."""
        wanted = {}
        for key, label, aliases in COLUMNS:
            for name in (label, *aliases):
                wanted[_norm(name)] = key
        found = {}
        for header in row:
            if not header.startswith("_"):
                key = wanted.get(_norm(header))
                if key and key not in found:
                    found[key] = header
        return found

    def _candidates(self, rows):
        """Kelompokkan baris menjadi kandidat dokumen: satu per (sisi, nomor dokumen); baris bernomor sama atau tanpa
        nomor (lanjutan) menjadi objek tambahan. Mengembalikan daftar kandidat berurutan menurut berkas."""
        sheets = {}
        for row in rows:
            sheets.setdefault(row["_sheet"], []).append(row)
        candidates, index = [], {}
        for sheet, sheet_rows in sheets.items():
            columns = self._columns_of(sheet_rows[0])
            missing = [LABEL[key] for key in ("nomor_dokumen", "detail_transaksi") if key not in columns]
            if missing:
                raise UserError(_('Sheet "%(sheet)s": kolom %(columns)s tidak ditemukan. Unduh templat lalu isi sesuai kolomnya.',
                                  sheet=sheet, columns=" dan ".join('"%s"' % name for name in missing)))
            sheet_side = "keluaran" if _norm(sheet).startswith("keluaran") else "masukan" if _norm(sheet).startswith("masukan") else None
            last = None
            for row in sheet_rows:
                values = {key: row.get(header) for key, header in columns.items()}
                number = _text(values.get("nomor_dokumen"))
                has_object = any(_text(values.get(key)) for key in OBJEK_KEYS)
                if not number:
                    if last and has_object and not any(_text(values.get(key)) for key in HEADER_ONLY_KEYS):
                        last["objek"].append((row["_row"], values))
                        continue
                    candidates.append({"row": row["_row"], "sheet": sheet, "nomor": "", "side": sheet_side, "values": values,
                                       "objek": [], "errors": [_("Nomor Dokumen wajib diisi.")], "warnings": [],
                                       "style": row.get("_style")})
                    last = None
                    continue
                detail = self._normalize_detail(_text(values.get("detail_transaksi")))
                side = sheet_side or (DL_SISI_BY_KD.get(DL_KD_BY_DETAIL.get(detail)) if detail else None)
                key = (side, number)
                existing = index.get(key)
                if not existing and not detail:
                    # Baris tanpa Detail Transaksi dengan nomor yang sudah dipakai di sheet ini: objek tambahan.
                    existing = next((c for (_side, nomor), c in index.items() if nomor == number and c["sheet"] == sheet), None)
                if existing and existing["sheet"] == sheet:
                    for field in ("tanggal_dokumen", "detail_transaksi", "npwp_lawan", "nama_lawan", "jumlah_dpp"):
                        new, old = _text(values.get(field)), _text(existing["values"].get(field))
                        if new and old and new != old:
                            existing["warnings"].append(_('Baris %(row)s: "%(field)s" berbeda dari baris %(first)s; memakai '
                                                          'isian baris %(first)s.', row=row["_row"], field=LABEL[field],
                                                          first=existing["row"]))
                    if has_object:
                        existing["objek"].append((row["_row"], values))
                        last = existing
                        continue
                    # Tanpa kolom barang/jasa, nomor yang berulang adalah dokumen kembar, bukan lanjutan.
                candidate = {"row": row["_row"], "sheet": sheet, "nomor": number, "side": side, "values": values,
                             "objek": [(row["_row"], values)] if has_object else [], "errors": [], "warnings": [],
                             "style": row.get("_style")}
                if existing:
                    candidate["duplicate_of"] = existing
                    candidate["errors"].append(_("Nomor dokumen %(nomor)s kembar dengan baris %(row)s (sheet %(sheet)s).",
                                                 nomor=number, row=existing["row"], sheet=existing["sheet"]))
                else:
                    index[key] = candidate
                candidates.append(candidate)
                last = candidate
        return candidates

    @staticmethod
    def _normalize_detail(text):
        code = re.sub(r"\s+", "", text or "").upper()
        return re.sub(r"^TD(\d)", r"TD.\1", code)

    def _number(self, values, key, errors, label=None, style=None):
        try:
            return self._parse_number(values.get(key), tarif=key in TARIF_KEYS, style=style)
        except _NumberError as exc:
            errors.append(_("%(label)s: %(message)s", label=label or LABEL[key], message=exc.args[0]))
        except ValueError:
            errors.append(_('%(label)s bukan angka: "%(value)s".', label=label or LABEL[key], value=_text(values.get(key))))
        return None

    def _date(self, values, key, errors):
        text = _text(values.get(key))
        if not text and not isinstance(values.get(key), (date, datetime)):
            return None
        try:
            return self._parse_date(values.get(key))
        except ValueError:
            errors.append(_('%(label)s tidak sah: "%(value)s". Tulis DD/MM/YYYY.', label=LABEL[key], value=text))
            return None

    def _object_vals(self, row, values, errors, style=None):
        """Isian satu barang/jasa dari baris berkas; masalah masuk `errors` dengan nomor baris."""
        problems = []
        vals = {}
        kind = _text(values.get("brg_jasa"))
        if re.fullmatch(r"(?i)barang|goods", kind):
            vals["brg_jasa"] = "goods"
        elif re.fullmatch(r"(?i)jasa|services?", kind):
            vals["brg_jasa"] = "services"
        elif kind:
            problems.append(_('Barang/Jasa "%s" tidak dikenal: isi Barang atau Jasa.', kind))
        digits = re.sub(r"\D", "", _text(values.get("kd_brg_jasa")))
        if digits:
            code = self.env["l10n_id_efaktur_coretax.product.code"].search([("code", "=", digits.zfill(6))], limit=1)
            if code:
                vals["kd_brg_jasa_id"] = code.id
            else:
                problems.append(_("Kode Barang/Jasa %s tidak ada di daftar kode Coretax.", digits.zfill(6)))
        unit = re.sub(r"\s+", "", _text(values.get("satuan"))).upper()
        if unit:
            unit = "UM." + unit if re.fullmatch(r"\d{4}", unit) else unit
            uom = self.env["l10n_id_efaktur_coretax.uom.code"].search([("code", "=", unit)], limit=1)
            if uom:
                vals["satuan_id"] = uom.id
            else:
                problems.append(_("Satuan %s tidak ada di daftar satuan Coretax.", unit))
        if _text(values.get("nama")):
            vals["nama"] = _text(values.get("nama"))
        for key, field in (("harga_satuan", "harga_satuan"), ("jumlah", "jumlah"), ("diskon", "diskon"),
                           ("tarif_ppn", "tarif_ppn"), ("ppn_objek", "ppn"), ("tarif_ppnbm", "tarif_ppnbm"),
                           ("ppnbm_objek", "ppnbm")):
            number = self._number(values, key, problems, style=style)
            if number is not None:
                vals[field] = number
        # PPN/PPnBM objek yang dikosongkan dihitung dari tarifnya (harga x jumlah - diskon).
        base = vals.get("harga_satuan", 0) * vals.get("jumlah", 1) - vals.get("diskon", 0)
        if "ppn" not in vals and vals.get("tarif_ppn"):
            vals["ppn"] = round(base * vals["tarif_ppn"] / 100, 2)
        if "ppnbm" not in vals and vals.get("tarif_ppnbm"):
            vals["ppnbm"] = round(base * vals["tarif_ppnbm"] / 100, 2)
        errors.extend(_("Baris %(row)s: %(message)s", row=row, message=message) for message in problems)
        return vals

    def _document_vals(self, candidate):
        """Isian `coretax.dokumen.lain` dari kandidat; galat pembacaan masuk `candidate["errors"]`."""
        values, errors = candidate["values"], candidate["errors"]
        detail = self._normalize_detail(_text(values.get("detail_transaksi")))
        kd = DL_KD_BY_DETAIL.get(detail)
        side = candidate["side"]
        if not detail:
            errors.append(_("Detail Transaksi wajib diisi."))
        elif not kd:
            errors.append(_('Detail Transaksi "%s" tidak dikenal (TD.00301 sampai TD.00316).', _text(values.get("detail_transaksi"))))
        elif side and DL_SISI_BY_KD[kd] != side:
            wanted = "Keluaran" if DL_SISI_BY_KD[kd] == "keluaran" else "Masukan"
            errors.append(_("Detail %(detail)s untuk dokumen %(side)s; letakkan di sheet %(sheet)s.",
                            detail=detail, side=DL_SISI_BY_KD[kd], sheet=wanted))
        side = side or (DL_SISI_BY_KD.get(kd) if kd else None)
        vals = {"sisi": side or "keluaran", "detail_transaksi": detail if kd else False,
                "nomor_dokumen": candidate["nomor"], "company_id": self.env.company.id}
        # Sel angka XLSX: Excel sudah membuang nol di depan dan hanya menyimpan 15 digit angka.
        if _is_number_cell(values.get("nomor_dokumen")):
            errors.append(_("Nomor Dokumen %s terbaca sebagai angka, jadi nol di depan atau digit akhirnya bisa sudah "
                            "hilang. Di Excel, format kolom sebagai Teks, ketik ulang nomornya, lalu impor lagi.",
                            candidate["nomor"]))
        npwp = values.get("npwp_lawan")
        npwp_text = None
        if _is_number_cell(npwp) and npwp >= 0 and float(npwp).is_integer():
            npwp_text = str(int(npwp))
            if len(npwp_text) >= 16:
                errors.append(_("NPWP Lawan %s terbaca sebagai angka, padahal Excel hanya menyimpan 15 digit angka: digit "
                                "terakhirnya bisa sudah berubah. Di Excel, format kolom sebagai Teks, ketik ulang "
                                "NPWP/NIK-nya, lalu impor lagi.", npwp_text))
            else:
                npwp_text = npwp_text.zfill(16)  # nol di depan yang dibuang Excel (NPWP 15 digit, 16 nol luar negeri)
        for key in ("npwp_lawan", "nama_lawan", "alamat_lawan", "referensi", "nomor_dokumen_diganti", "keterangan_tambahan",
                    "ref_doc", "kode_dokumen", "dokumen_transaksi"):
            text = npwp_text if key == "npwp_lawan" and npwp_text is not None else _text(values.get(key))
            if text:
                vals[key] = text.upper() if key in ("kode_dokumen", "dokumen_transaksi", "keterangan_tambahan") else text
        if vals.get("referensi") and kd and kd != "EXPORT":
            # DJP menolak referensi pada penyerahan dan impor; isian lain di baris tetap diimpor
            vals.pop("referensi")
            candidate["warnings"].append(_("Referensi diabaikan: hanya dikirim untuk ekspor, DJP menolaknya pada "
                                           "penyerahan dan impor."))
        kode = vals.get("kode_dokumen")
        if kode and kode not in dict(DL_KODE_DOKUMEN):
            errors.append(_('Kode Dokumen "%s" tidak dikenal (OSD.00701 sampai OSD.00705).', kode))
        for key in ("tanggal_dokumen", "tanggal_dokumen_diganti"):
            parsed = self._date(values, key, errors)
            if parsed:
                vals[key] = parsed
        if not _text(values.get("tanggal_dokumen")) and not isinstance(values.get("tanggal_dokumen"), (date, datetime)):
            errors.append(_("Tanggal Dokumen wajib diisi."))
        if (candidate["nomor"], _text(values.get("nama_lawan"))) in SAMPLE_ROWS:
            errors.append(_('"%s" adalah baris contoh templat. Ganti dengan dokumen sebenarnya atau hapus barisnya.',
                            candidate["nomor"]))
        month = _text(values.get("masa_pajak"))
        match = re.fullmatch(r"(\d{1,2})(?:[/.-](\d{4}))?", month)
        if month and not match:
            errors.append(_('Masa Pajak "%s" harus 1 sampai 12.', month))
        elif match:
            vals["masa_pajak"] = int(match.group(1))
            if match.group(2) and not _text(values.get("tahun_pajak")):
                vals["tahun_pajak"] = int(match.group(2))
        year = _text(values.get("tahun_pajak"))
        if year:
            if re.fullmatch(r"\d{4}", year):
                vals["tahun_pajak"] = int(year)
            else:
                errors.append(_('Tahun Pajak "%s" harus 4 digit.', year))
        pengganti = _text(values.get("fg_pengganti")).lower()
        if re.fullmatch(r"ya|y|pengganti|1|td\.?00401", pengganti):
            vals["fg_pengganti"] = "TD.00401"
        elif pengganti and not re.fullmatch(r"tidak|t|normal|0|td\.?00400", pengganti):
            errors.append(_('Dokumen Pengganti "%s" harus Ya atau Tidak.', _text(values.get("fg_pengganti"))))
        style = candidate.get("style")
        for key, field in (("jumlah_dpp", "jumlah_dpp"), ("jumlah_ppn", "jumlah_ppn"), ("jumlah_ppnbm", "jumlah_ppnbm")):
            number = self._number(values, key, errors, style=style)
            if number is not None:
                vals[field] = number
        objects = [self._object_vals(row, obj, errors, style) for row, obj in candidate["objek"]]
        if objects:
            # Jumlah header yang dikosongkan dihitung model dari objek (harga x jumlah - diskon, PPN, PPnBM).
            vals["objek_ids"] = [(0, 0, dict(obj, sequence=10 * (index + 1))) for index, obj in enumerate(objects)]
        return vals

    def _find_existing(self, vals):
        """Dokumen lain berlaku (bukan ditolak/dibatalkan) dengan sisi, nomor, masa, dan tahun yang sama."""
        tanggal = vals.get("tanggal_dokumen")
        masa = vals.get("masa_pajak") or (tanggal.month if tanggal else 0)
        tahun = vals.get("tahun_pajak") or (tanggal.year if tanggal else 0)
        return self.env["coretax.dokumen.lain"].search([
            ("company_id", "=", vals["company_id"]), ("sisi", "=", vals["sisi"]),
            ("nomor_dokumen", "=", vals["nomor_dokumen"]), ("masa_pajak", "=", masa), ("tahun_pajak", "=", tahun),
            ("state", "not in", ["rejected", "cancelled"])], limit=1)

    def _read_file(self):
        self.ensure_one()
        if not self.file:
            raise UserError(_("Pilih berkas CSV atau XLSX dulu."))
        raw = bytes(self.file)  # Odoo 20: nilai Binary berupa BinaryValue, bukan base64
        if len(raw) > MAX_BYTES:
            raise UserError(_("Berkas lebih dari 10 MB. Pecah menjadi beberapa berkas lalu unggah lagi."))
        if not raw.strip():
            raise UserError(_("Berkas kosong. Unduh templat, isi, lalu unggah lagi."))
        name = (self.filename or "").lower()
        if name.endswith(".xls"):
            raise UserError(_("Format XLS lama tidak didukung. Simpan berkas sebagai XLSX atau CSV lalu unggah lagi."))
        rows = self._parse_xlsx(raw) if name.endswith(".xlsx") or (not name.endswith((".csv", ".txt")) and raw[:2] == b"PK") \
            else self._parse_csv(raw)
        if not rows:
            raise UserError(_("Berkas tidak berisi baris data. Isi baris di bawah kepala kolom, lalu unggah lagi."))
        if len(rows) > MAX_ROWS:
            raise UserError(_("Berkas berisi lebih dari %s baris. Pecah menjadi beberapa berkas.", MAX_ROWS))
        return rows

    def action_import(self):
        """Buat draf dari berkas. Tiap dokumen diperiksa dan dibuat dalam savepoint sendiri."""
        self.ensure_one()
        candidates = self._candidates(self._read_file())
        Doc = self.env["coretax.dokumen.lain"]
        lines, created = [], Doc
        done = _("Draf dibuat dan dijadwalkan dikirim ke DJP; hasilnya tampil di dokumen.") if self.send_after \
            else _("Draf dibuat.")
        for candidate in candidates:
            line = {"wizard_id": self.id, "row": candidate["row"], "sheet": candidate["sheet"], "nomor_dokumen": candidate["nomor"]}
            lines.append(line)
            if candidate.get("duplicate_of"):
                line.update(level="skipped", message="\n".join(candidate["errors"]))
                continue
            if not candidate["nomor"]:
                line.update(level="error", message="\n".join(candidate["errors"]))
                continue
            vals = self._document_vals(candidate)
            if candidate["errors"]:
                line.update(level="error", message="\n".join(candidate["errors"]))
                continue
            existing = self._find_existing(vals)
            if existing:
                state = dict(existing._fields["state"].selection)[existing.state]
                line.update(level="skipped", message=_("Nomor dokumen %(nomor)s sudah ada di Odoo (status %(state)s); dilewati.",
                                                       nomor=candidate["nomor"], state=state))
                continue
            doc, message = self._create_checked(vals)
            if not doc:
                line.update(level="error", message=message)
                continue
            created |= doc
            line.update(level="warning" if candidate["warnings"] else "ok", dokumen_id=doc.id,
                        message="\n".join(candidate["warnings"] + [done]))
        if self.send_after and created:
            # Dikirim cron di luar transaksi impor, satu dokumen per commit: kegagalan atau batas waktu saat mengirim tidak
            # boleh membuat draf hilang sementara dokumennya sudah ada di DJP.
            created.write({"send_queued": True})
            cron = self.env.ref("coretax_integration.ir_cron_coretax_dokumen_lain_send", raise_if_not_found=False)
            if cron:
                cron.sudo()._trigger()
        self.env["coretax.dokumen.lain.import.line"].create(lines)
        counts = {level: sum(1 for line in lines if line["level"] == level) for level in ("ok", "warning", "error", "skipped")}
        self.write({"step": "result", "summary": _(
            "%(ok)s berhasil, %(warning)s perlu perhatian, %(skipped)s dilewati, %(error)s gagal dari %(total)s dokumen.",
            ok=counts["ok"], warning=counts["warning"], skipped=counts["skipped"], error=counts["error"], total=len(lines))})
        return self._reopen()

    def _create_checked(self, vals):
        """Buat draf dalam savepoint; ditolak (dan dibatalkan) bila pemeriksaan sebelum kirim menemukan galat."""
        try:
            with self.env.cr.savepoint():
                doc = self.env["coretax.dokumen.lain"].create(vals)
                errors = [message for level, message in doc._check() if level == "error"]
                if errors:
                    raise _RowRejected("\n".join(errors))
                return doc, None
        except _RowRejected as exc:
            return None, str(exc)
        except UserError as exc:
            return None, exc.args[0] if exc.args else str(exc)
        except ValueError as exc:
            return None, _("Isian tidak sah: %s", exc)

    def _reopen(self):
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id, "view_mode": "form",
                "target": "new", "name": _("Hasil impor Dokumen Lain")}

    def action_open_documents(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("coretax_integration.action_coretax_dokumen_lain")
        action["domain"] = [("id", "in", self.line_ids.dokumen_id.ids)]
        return action
