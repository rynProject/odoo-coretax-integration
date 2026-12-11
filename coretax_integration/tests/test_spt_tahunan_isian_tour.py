import time
from unittest.mock import patch

import requests

from odoo.tests import HttpCase, tagged

from .common import FakeAksaTax, spt_isian
from .test_spt_tahunan_isian import BASE, IsianCommon

REAL_REQUEST = requests.Session.request


def simpan(versi_spt):
    return (200, {"isian": spt_isian(versi_spt=versi_spt), "catatanSimpan": {"kunciDiabaikan": [], "peringatan": []}})


@tagged("post_install", "-at_install")
class TestSptTahunanIsianTour(IsianCommon, HttpCase):
    """Layar Isi SPT di browser: ubah induk, tambah baris tabel lampiran, unggah dokumen pendukung."""

    def test_isian_tour(self):
        spt = self._spt()
        company = self.connection.company_id
        self.env.ref("base.user_admin").write({
            "company_ids": [(4, company.id)], "company_id": company.id,
            "groups_id": [(4, self.env.ref("coretax_integration.group_coretax_user").id)]})
        uploaded = []

        def dokumen(_params, _body):
            return 200, {"berkas": {"IA1": ["lk.pdf"] if uploaded else [], "IJ": []}}

        def unggah(_params, _body):
            uploaded.append(True)
            return 200, {"kolom": "IA1", "nama": "lk.pdf"}

        def induk(_params, _body):
            time.sleep(2)  # simpan lambat: tour memeriksa isian terkunci selama menyimpan
            return simpan(4)

        routes = self._routes()
        routes.update({
            ("PUT", f"{BASE}/induk"): induk,
            ("PUT", f"{BASE}/tabel"): simpan(5),
            ("GET", f"{BASE}/dokumen-pendukung"): dokumen,
            ("POST", f"{BASE}/dokumen-pendukung/IA1"): unggah,
        })
        fake = FakeAksaTax(routes)

        def route(session, method, url, *args, **kwargs):
            # Chrome DevTools juga dipanggil lewat requests: hanya PajakMu yang dipalsukan.
            if url.startswith(self.connection.base_url):
                return fake(session, method, url, *args, **kwargs)
            return REAL_REQUEST(session, method, url, *args, **kwargs)

        with patch("requests.Session.request", new=route):
            action = self.env.ref("coretax_integration.action_coretax_spt_tahunan")
            self.start_tour(f"/web#action={action.id}&model=coretax.spt.tahunan&view_type=form&id={spt.id}",
                            "coretax_spt_tahunan_isian_tour", login="admin", timeout=120)

        puts = {c["path"]: c["json"] for c in fake.calls if c["method"] == "PUT"}
        self.assertEqual(puts[f"{BASE}/induk"], {"versiSpt": 3, "nilai": {"MainForm.TaxRate": "B"}})
        self.assertEqual(puts[f"{BASE}/tabel"], {"versiSpt": 4, "bagian": "L7FormData.List",
                                                 "baris": [{"nilai": {"Name": "PT B", "Amount": 1500}}], "hapus": []})
        post = [c for c in fake.calls if c["method"] == "POST"]
        self.assertEqual(len(post), 1)
        self.assertEqual(post[0]["path"], f"{BASE}/dokumen-pendukung/IA1")
        self.assertEqual(post[0]["files"]["file"][0], "lk.pdf")
