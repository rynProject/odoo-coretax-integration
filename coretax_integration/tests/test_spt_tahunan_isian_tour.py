import time
from unittest.mock import patch

import requests

from odoo.tests import HttpCase, tagged

from .common import FakeAksaTax, FakeResponse, spt_formulir, spt_isian
from .test_spt_tahunan_isian import BASE, IsianCommon

REAL_REQUEST = requests.Session.request


def simpan(versi_spt, **induk):
    isian = spt_isian(versi_spt=versi_spt)
    isian["induk"].update(induk)
    return (200, {"isian": isian, "catatanSimpan": {"kunciDiabaikan": [], "peringatan": []}})


def urut(*jawaban):
    """Jawaban berurutan untuk satu rute; jawaban terakhir dipakai untuk panggilan berikutnya."""
    sisa = list(jawaban)

    def answer(params, body):
        item = sisa.pop(0) if len(sisa) > 1 else sisa[0]
        return item(params, body) if callable(item) else item
    return answer


@tagged("post_install", "-at_install")
class TestSptTahunanIsianTour(IsianCommon, HttpCase):
    """Layar Isi SPT di browser: konfirmasi perubahan, konflik versi, galat per sel, Rinci, hapus baris, angka gaya
    Indonesia, kolom wajib, dokumen pendukung (unggah, tolak, hapus), dan mode baca-saja."""

    def _admin(self):
        """Admin di perusahaan uji, Pengguna Coretax, dengan bahasa Indonesia (angka 1.500,25)."""
        company = self.connection.company_id
        self.env["res.lang"]._activate_lang("id_ID")
        self.env.ref("base.user_admin").write({
            "company_ids": [(4, company.id)], "company_id": company.id, "lang": "id_ID",
            "groups_id": [(4, self.env.ref("coretax_integration.group_coretax_user").id)]})

    def _run(self, spt, routes, tour):
        fake = FakeAksaTax(routes)

        def route(session, method, url, *args, **kwargs):
            # Chrome DevTools juga dipanggil lewat requests: hanya PajakMu yang dipalsukan.
            if url.startswith(self.connection.base_url):
                return fake(session, method, url, *args, **kwargs)
            return REAL_REQUEST(session, method, url, *args, **kwargs)

        with patch("requests.Session.request", new=route):
            action = self.env.ref("coretax_integration.action_coretax_spt_tahunan")
            self.start_tour(f"/web#action={action.id}&model=coretax.spt.tahunan&view_type=form&id={spt.id}", tour,
                            login="admin", timeout=180)
        return fake

    def test_isian_tour(self):
        spt = self._spt()
        self._admin()
        berkas = []

        def dokumen(_params, _body):
            return 200, {"berkas": {"IA1": list(berkas), "IJ": []}}

        def unggah(_params, _body):
            # unggahan sampai di PajakMu tetapi jawabannya habis waktu (lambat: tour memeriksa pengaman tutup layar)
            time.sleep(2)
            berkas.append("lk.pdf")
            raise requests.Timeout("lambat")

        def hapus(_params, _body):
            berkas.clear()
            return 200, {"kolom": "IA1", "nama": None}

        def tabel_lambat(_params, _body):
            time.sleep(2)  # simpan tabel lambat: tour memeriksa Rinci nonaktif selama menyimpan
            return simpan(8)

        def lambat(_params, _body):
            time.sleep(2)  # simpan lambat: tour memeriksa isian terkunci selama menyimpan
            return simpan(4, **{"MainForm.TaxRate": "B"})

        conflict = FakeResponse(409, {"error": {"code": "VERSI_BERUBAH", "message": "Isian sudah berubah",
                                                "details": {"versiSpt": 6}}})
        terbaru = spt_isian(versi_spt=6)
        terbaru["induk"].update({"MainForm.TaxRate": "A", "MainForm.FgL7": 0})
        tanggal = FakeResponse(422, {"error": {"code": "VALIDATION", "message": "Isian tidak valid", "details": [
            {"path": "baris.0.nilai.Date", "message": "Tanggal wajib untuk fasilitas"}]}})
        # isian dan kolom tabel berjenis pilihan di lampiran: tampil sebagai daftar pilihan, bukan teks bebas
        formulir = spt_formulir()
        l7 = next(lamp for lamp in formulir["lampiran"] if lamp["kode"] == "L7")
        l7["isian"].append({"kunci": "L7FormData.Kind", "label": "Jenis fasilitas", "jenis": "pilihan",
                            "kerangka": "string", "hitung": False, "bacaSaja": False, "pilihan": "tarif"})
        l7["tabel"][0]["kolom"].append({"kunci": "Kind", "label": "Jenis", "jenis": "pilihan", "kerangka": "string",
                                        "wajib": False, "hitung": False, "ringkas": True, "bisaDiubah": True,
                                        "pilihan": "tarif"})
        routes = self._routes(formulir=formulir)
        routes.update({
            ("GET", f"{BASE}/isian"): urut((200, {"isian": spt_isian()}), (200, {"isian": terbaru})),
            ("PUT", f"{BASE}/induk"): urut(lambat, conflict, simpan(7, **{"MainForm.FgL7": 1}),
                                           simpan(10, **{"L7FormData.Note": "Catatan baru"})),
            ("PUT", f"{BASE}/tabel"): urut(tanggal, tabel_lambat, simpan(9)),
            ("GET", f"{BASE}/dokumen-pendukung"): dokumen,
            ("POST", f"{BASE}/dokumen-pendukung/IA1"): unggah,
            ("DELETE", f"{BASE}/dokumen-pendukung/IA1"): hapus,
        })
        fake = self._run(spt, routes, "coretax_spt_tahunan_isian_tour")

        induk = [c["json"] for c in fake.calls if c["method"] == "PUT" and c["path"] == f"{BASE}/induk"]
        self.assertEqual(induk, [{"versiSpt": 3, "nilai": {"MainForm.TaxRate": "B"}},
                                 {"versiSpt": 4, "nilai": {"MainForm.FgL7": 1}},
                                 {"versiSpt": 6, "nilai": {"MainForm.FgL7": 1}},
                                 {"versiSpt": 9, "nilai": {"L7FormData.Note": "Catatan baru"}}])
        tabel = [c["json"] for c in fake.calls if c["method"] == "PUT" and c["path"] == f"{BASE}/tabel"]
        self.assertEqual(tabel, [
            {"versiSpt": 7, "bagian": "L7FormData.List", "baris": [{"nilai": {"Name": "PT B", "Amount": 1500}}], "hapus": []},
            {"versiSpt": 7, "bagian": "L7FormData.List",
             "baris": [{"nilai": {"Name": "PT B", "Amount": 1500, "Date": "2025-03-01"}}], "hapus": []},
            {"versiSpt": 8, "bagian": "L7FormData.List", "baris": [], "hapus": [{"id": "7", "versi": 1}]},
        ])
        post = [c for c in fake.calls if c["method"] == "POST"]
        self.assertEqual(len(post), 1)
        self.assertEqual(post[0]["path"], f"{BASE}/dokumen-pendukung/IA1")
        self.assertEqual(post[0]["files"]["file"][0], "lk.pdf")
        self.assertEqual(len([c for c in fake.calls if c["method"] == "DELETE"]), 1)

    def test_isian_baca_saja_tour(self):
        spt = self._spt(stage="TERKIRIM", boleh_edit=False)
        self._admin()
        routes = self._routes(isian=spt_isian(stage="TERKIRIM", bolehEdit=False))
        routes[("GET", f"{BASE}/dokumen-pendukung")] = (200, {"berkas": {"IA1": ["lk.pdf"], "IJ": []}})
        fake = self._run(spt, routes, "coretax_spt_tahunan_isian_baca_saja_tour")
        self.assertFalse([c for c in fake.calls if c["method"] in ("PUT", "POST", "DELETE")])
