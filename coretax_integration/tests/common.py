import json
import math
import re
from unittest.mock import patch

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

FAKTUR_ID = "11111111-1111-4111-8111-111111111111"
CP_ID = "22222222-2222-4222-8222-222222222222"


class FakeResponse:
    def __init__(self, status, body=None, headers=None, raw=None):
        self.status_code = status
        self._body = body
        self.headers = {"X-Request-Id": "req-test", **(headers or {})}
        self._raw = raw
        if raw is not None:
            self.content = raw
        else:
            self.content = json.dumps(body).encode() if body is not None else b""
        self.text = self.content.decode(errors="replace")

    def json(self):
        if self._raw is not None or self._body is None:
            raise ValueError("no json")
        return self._body


class FakeAksaTax:
    """Pengganti server PajakMu: rute -> (status, isi). Mencatat setiap
    permintaan untuk diperiksa. PUT /faktur/{id} tanpa rute sendiri dijawab
    seperti PajakMu untuk draft yang diperbarui."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, session, method, url, params=None, data=None, headers=None, timeout=None, files=None):
        path = url.split("/api/v1/public", 1)[1]
        # Unggahan multipart: `data` adalah isian formulir (dict), bukan JSON; `files` {bidang: (nama, isi, tipe)}.
        body = None if files is not None else (json.loads(data) if data else None)
        self.calls.append({"method": method, "path": path, "params": params, "headers": headers, "json": body,
                           "files": files, "form": data if files is not None else None, "timeout": timeout})
        for (route_method, route_path), answer in self.routes.items():
            if route_method == method and route_path == path:
                if callable(answer):
                    answer = answer(params, body)
                if isinstance(answer, FakeResponse):
                    return answer
                status, answer_body = answer
                if isinstance(answer_body, FakturBody) and isinstance(body, dict) and body.get("items"):
                    # seperti PajakMu: total faktur dihitung dari baris yang dikirim
                    answer_body = {**answer_body, **pajakmu_totals(body)}
                return FakeResponse(status, answer_body)
        if method == "PUT" and re.fullmatch(r"/faktur/[^/]+", path) and isinstance(body, dict) and body.get("items"):
            # PUT /faktur/{id} PajakMu untuk draft: isi diganti penuh, status kembali DRAFT, total dihitung ulang
            return FakeResponse(200, {**faktur_body(id=path.rsplit("/", 1)[1]), **pajakmu_totals(body)})
        # Rute tidak dikenal: amplop PajakMu asli (AllExceptionsFilter atas NotFoundException NestJS).
        return FakeResponse(404, {"error": {"code": "NOT_FOUND", "message": f"Cannot {method} /api/v1/public{path}"}})


def chart_ref(env, company, xmlid, raise_if_not_found=True):
    """Pengganti account.chart.template.ref (Odoo 17+): pajak/akun per perusahaan atau grup pajak global."""
    for name in (f"l10n_id.{company.id}_{xmlid}", f"coretax_integration.{company.id}_{xmlid}"):
        record = env.ref(name, raise_if_not_found=False)
        if record:
            return record
    for name in (f"l10n_id.{xmlid}", f"coretax_integration.{xmlid}"):
        record = env.ref(name, raise_if_not_found=False)
        if record and record._name == "account.tax.group":
            return record
    if raise_if_not_found:
        raise ValueError(f"xmlid chart {xmlid} tidak ditemukan")
    return None


TOTAL_KEYS = {"totalDpp", "totalDppNilaiLain", "totalPpn", "totalPpnbm"}


class FakturBody(dict):
    """Isi faktur PajakMu tiruan tanpa total tetap: sebagai jawaban POST/PUT /faktur totalnya dihitung dari baris
    yang dikirim (`pajakmu_totals`)."""


def pajakmu_totals(payload):
    """Total faktur keluaran seperti `hitungFaktur` PajakMu (packages/shared/src/ppn.ts, aturan 2025: PPN 12%,
    DPP nilai lain bawaan 11/12 hanya untuk kode 04, presisi sen per baris, total dibulatkan ke rupiah)."""
    def sen(value):
        return math.floor(value * 100 + 0.5 + 1e-9) / 100

    def floor(value):
        return math.floor(value + 1e-9)

    kode = payload.get("kdJenisTransaksi") or "01"
    sums = dict.fromkeys(TOTAL_KEYS, 0.0)
    for item in payload["items"]:
        dpp = max(0, floor(item["hargaSatuan"] * item["jumlahBarang"]) - floor(item.get("diskon") or 0))
        dpp_lain = dpp
        if kode == "04" or item.get("cekDppLain") is True:
            manual = item.get("dppNilaiLain")
            dpp_lain = sen(manual) if manual is not None else sen(dpp * 11 / 12) if kode == "04" else dpp
        sums["totalDpp"] += dpp
        sums["totalDppNilaiLain"] += dpp_lain
        sums["totalPpn"] += sen(dpp_lain * 12 / 100)
        sums["totalPpnbm"] += sen(dpp * (item.get("tarifPpnbm") or 0) / 100)
    return {key: math.floor(sen(value) + 0.5) for key, value in sums.items()}


def faktur_body(status="DRAFT", **extra):
    body = {"id": FAKTUR_ID, "status": status, "nomorFaktur": None, "referensi": "INV/1", "tanggalFaktur": "2026-10-01",
            "masaPajak": 10, "tahunPajak": 2026, "kdJenisTransaksi": "04",
            "pembeli": {"counterpartyId": CP_ID, "nama": "PT Pelanggan", "npwp": "1234567890123457"},
            "totalDpp": 100000, "totalDppNilaiLain": 91667, "totalPpn": 11000, "totalPpnbm": 0,
            "kodeApproval": None, "tanggalApproval": None, "lastError": None, **extra}
    # total yang diisi tes dipakai apa adanya (mis. untuk menguji total PajakMu yang berbeda dengan Odoo)
    return body if TOTAL_KEYS & extra.keys() else FakturBody(body)


class CoretaxTestCommon(AccountTestInvoicingCommon):
    """Perusahaan Indonesia, pelanggan ber-NPWP, dan koneksi PajakMu uji."""

    @classmethod
    def setUpClass(cls, chart_template_ref="l10n_id.l10n_id_chart"):
        super().setUpClass(chart_template_ref=chart_template_ref)
        company = cls.company_data["company"]
        company.write({"vat": "1234567890123456", "street": "Jl. Uji", "phone": "123"})
        cls.partner_a.write({"vat": "1234567890123457", "l10n_id_pkp": True, "l10n_id_kode_transaksi": "04",
                             "country_id": cls.env.ref("base.id").id, "is_company": True})
        cls.tax_sale_a.amount = 12.0
        cls.connection = cls.env["coretax.connection"].create({
            "company_id": company.id, "base_url": "https://aksatax.test", "api_key": "ak_test_" + "x" * 32,
        })

    @classmethod
    def setup_other_currency(cls, code, rates):
        """Odoo 16 belum punya setup_other_currency: aktifkan mata uang `code` dan isi kurs perusahaan uji."""
        currency = cls.env.ref(f"base.{code}")
        currency.active = True
        cls.env["res.currency.rate"].create([{"name": name, "rate": rate, "currency_id": currency.id,
                                              "company_id": cls.company_data["company"].id} for name, rate in rates])
        return currency

    @classmethod
    def _chart_ref(cls, xmlid, raise_if_not_found=True):
        return chart_ref(cls.env, cls.company_data["company"], xmlid, raise_if_not_found)

    def _invoice(self, **vals):
        move = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": self.partner_a.id, "invoice_date": "2026-10-01",
            "invoice_line_ids": [(0, 0, {"product_id": self.product_a.id, "quantity": 2, "price_unit": 50000,
                                         "discount": 10, "tax_ids": [(6, 0, self.tax_sale_a.ids)]})],
            **vals,
        })
        move.action_post()
        return move

    def _patch(self, routes):
        fake = FakeAksaTax(routes)
        return fake, patch("requests.Session.request", new=lambda session, *a, **kw: fake(session, *a, **kw))


class PphTestCommon(CoretaxTestCommon):
    """Pajak PPh dari template l10n_id dan helper tagihan vendor ber-PPh."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pph23 = cls._chart_ref("tax_pph23_2")
        cls.pph23_skb = cls._chart_ref("tax_pph23_skb")
        cls.pph42 = cls._chart_ref("tax_pph42_sewa_10")
        cls.ppn = cls._chart_ref("tax_PT1")  # Odoo 16: PPN 11% pembelian
        cls.obj_teknik = cls.env.ref("coretax_integration.tax_object_24_104_01")
        cls.obj_konsultan = cls.env.ref("coretax_integration.tax_object_24_104_03")
        cls.obj_sewa = cls.env.ref("coretax_integration.tax_object_28_402_01")

    def _bill(self, lines, post=True, **vals):
        """lines: list (price_unit, taxes) atau (price_unit, taxes, tax_object)."""
        line_vals = []
        for line in lines:
            price, taxes = line[0], line[1]
            vals_line = {"product_id": self.product_a.id, "quantity": 1, "price_unit": price,
                         "tax_ids": [(6, 0, taxes.ids)]}
            if len(line) > 2:
                vals_line["coretax_tax_object_id"] = line[2].id
            line_vals.append((0, 0, vals_line))
        move = self.env["account.move"].create({
            "move_type": "in_invoice", "partner_id": self.partner_a.id, "invoice_date": "2026-10-01",
            "invoice_line_ids": line_vals, **vals,
        })
        if post:
            move.action_post()
        return move


def spt_formulir(versi="f1"):
    """Formulir isian SPT Tahunan PajakMu yang kecil tapi lengkap: butir induk berpilihan dan berhitung, isian lain,
    lampiran dengan tabel biasa, tabel tetap Lampiran I satu sektor, dan dua slot dokumen."""
    isian = lambda kunci, label, jenis, kerangka="string", **extra: {  # noqa: E731
        "kunci": kunci, "label": label, "jenis": jenis, "kerangka": kerangka, "hitung": False, "bacaSaja": False, **extra}
    kolom = lambda kunci, label, jenis, kerangka="string", **extra: {  # noqa: E731
        "kunci": kunci, "label": label, "jenis": jenis, "kerangka": kerangka, "wajib": False, "hitung": False, "ringkas": True,
        "bisaDiubah": True, **extra}
    return {
        "versiFormulir": versi,
        "induk": {
            "bagian": [{"kode": "B", "judul": "Informasi laporan keuangan", "butir": [
                {"no": "1", "teks": "Sektor usaha", "isian": [
                    isian("MainForm.BusinessClassification", "Sektor usaha", "pilihan", pilihan="sektorUsaha")]},
                {"no": "2", "teks": "Tarif dan penghasilan neto", "rumus": "(4 - 5)", "isian": [
                    isian("MainForm.TaxRate", "Tarif", "pilihan", pilihan="tarif"),
                    isian("MainForm.NetIncome", "Penghasilan neto", "angka", "number", hitung=True)]},
            ]}],
            "lainnya": [isian("MainForm.FgL7", "Ada fasilitas penanaman modal?", "yaTidak", "number")],
        },
        "pertanyaan": [{"kunci": "MainForm.FgL7", "teks": "Ada fasilitas penanaman modal?", "kelompok": "Fasilitas",
                        "lampiran": ["L7"]}],
        "lampiran": [
            {"kode": "L1", "no": "I", "judul": "Rekonsiliasi laporan keuangan", "pertanyaan": [], "isian": [], "tabel": [
                {"bagian": "L1aFormData.L1aTreeData", "judul": "Pohon akun", "sektor": "BC01", "tetap": True, "bacaSaja": False,
                 "kolom": [kolom("Data.AccountCode", "Kode akun", "teks", bisaDiubah=False),
                           kolom("Data.Amount", "Nilai komersial", "angka", "number")]}]},
            {"kode": "L7", "no": "VII", "judul": "Fasilitas penanaman modal", "pertanyaan": ["MainForm.FgL7"],
             "isian": [isian("L7FormData.Note", "Catatan", "teks")],
             "tabel": [{"bagian": "L7FormData.List", "judul": "Daftar fasilitas", "tetap": False, "bacaSaja": False,
                        "kolom": [kolom("Name", "Nama", "teks", wajib=True), kolom("Amount", "Jumlah", "angka", "number"),
                                  kolom("Date", "Tanggal", "tanggal", ringkas=False)]}]},
        ],
        "pilihan": {"sektorUsaha": [{"kode": "BC01", "label": "Dagang", "lampiran": "L1aFormData"}],
                    "tarif": [{"kode": "A", "label": "Tarif umum"}, {"kode": "B", "label": "Tarif fasilitas"}]},
        "dokumen": [
            {"jns": "IA1", "no": "a.1", "label": "Laporan keuangan", "syarat": "Wajib", "ekstensi": ["pdf"], "banyak": False},
            {"jns": "IJ", "no": "j", "label": "Dokumen lainnya", "syarat": "Opsional",
             "ekstensi": ["pdf", "xlsx", "csv", "docx", "jpg", "jpeg", "png"], "banyak": True},
        ],
    }


def spt_isian(versi_spt=3, versi_formulir="f1", **extra):
    """Isian SPT Tahunan PajakMu (`GET /spt-tahunan/{id}/isian`)."""
    return {
        "versiSpt": versi_spt, "versiFormulir": versi_formulir, "stage": "DRAF", "bolehEdit": True, "alasanBacaSaja": None,
        "perluKeputusanDasar": False, "fgBut": False, "sektor": "BC01",
        "induk": {"MainForm.BusinessClassification": "BC01", "MainForm.TaxRate": "A", "MainForm.NetIncome": 1000000},
        "tabel": {"L7FormData.List": {"baris": [{"id": "7", "versi": 1, "nilai": {"Name": "PT A", "Amount": 500000}}],
                                      "footer": None}},
        "lampiranDikirim": {"L1": True, "L7": False}, "tabelDikirim": {"L1aFormData.L1aTreeData": True, "L7FormData.List": False},
        **extra,
    }
