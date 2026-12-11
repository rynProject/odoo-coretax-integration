import json

from odoo.tests import tagged

from .common import CoretaxTestCommon, spt_formulir, spt_isian

SPT_ID = "0b6b3f4e-8d2a-4c1e-9f7a-2d5e6c7b8a90"
BASE = f"/spt-tahunan/{SPT_ID}"


def simpan(versi_spt=4):
    return {"isian": spt_isian(versi_spt=versi_spt), "catatanSimpan": {"kunciDiabaikan": [], "peringatan": []}}


@tagged("post_install", "-at_install")
class TestSptTahunanIsianClient(CoretaxTestCommon):
    """Klien PajakMu untuk isian SPT Tahunan: body yang dikirim dan Riwayat Sinkronisasi tanpa nilai isian."""

    def _last_log(self):
        return self.env["coretax.log"].search([("connection_id", "=", self.connection.id)], order="id desc", limit=1)

    def _run(self, routes, method, *args):
        fake, patcher = self._patch(routes)
        with patcher:
            result = getattr(self.connection._client(), method)(*args)
        return fake, result

    def test_save_induk_sends_body_and_logs_only_key_names(self):
        fake, result = self._run({("PUT", f"{BASE}/induk"): (200, simpan())}, "save_spt_tahunan_induk", SPT_ID, 3,
                                 {"MainForm.TaxRate": "RAHASIA-B"})
        call = fake.calls[-1]
        self.assertEqual(call["json"], {"versiSpt": 3, "nilai": {"MainForm.TaxRate": "RAHASIA-B"}})
        self.assertEqual(call["timeout"], 180)
        self.assertEqual(result["isian"]["versiSpt"], 4)
        log = self._last_log()
        self.assertIn("MainForm.TaxRate", log.payload)
        self.assertNotIn("RAHASIA-B", log.payload)
        self.assertEqual(json.loads(log.response).keys(), {"bytes"})

    def test_save_tabel_logs_counts(self):
        baris = [{"nilai": {"Name": "PT RAHASIA"}}, {"id": "7", "versi": 1, "nilai": {"Amount": 1}}]
        fake, _result = self._run({("PUT", f"{BASE}/tabel"): (200, simpan())}, "save_spt_tahunan_tabel", SPT_ID, 3,
                                  "L7FormData.List", baris, [{"id": "8", "versi": 2}])
        self.assertEqual(fake.calls[-1]["json"], {"versiSpt": 3, "bagian": "L7FormData.List", "baris": baris,
                                                  "hapus": [{"id": "8", "versi": 2}]})
        self.assertEqual(fake.calls[-1]["timeout"], 180)
        log = self._last_log()
        self.assertEqual(json.loads(log.payload), {"versiSpt": 3, "bagian": "L7FormData.List", "baris": 2, "hapus": 1})
        self.assertNotIn("RAHASIA", log.payload + log.response)

    def test_isian_and_formulir_responses_are_not_logged(self):
        isian = spt_isian()
        isian["induk"]["MainForm.Note"] = "NILAI-RAHASIA"
        _fake, result = self._run({("GET", f"{BASE}/isian"): (200, {"isian": isian})}, "spt_tahunan_isian", SPT_ID)
        self.assertEqual(result["induk"]["MainForm.Note"], "NILAI-RAHASIA")
        self.assertNotIn("NILAI-RAHASIA", self._last_log().response)
        _fake, formulir = self._run({("GET", "/spt-tahunan/formulir"): (200, {"formulir": spt_formulir()})},
                                    "spt_tahunan_formulir")
        self.assertEqual(formulir["versiFormulir"], "f1")
        self.assertNotIn("Sektor usaha", self._last_log().response)

    def test_upload_dokumen_is_multipart_with_key(self):
        fake, result = self._run({("POST", f"{BASE}/dokumen-pendukung/IA1"): (200, {"kolom": "IA1", "nama": "lk.pdf"})},
                                 "upload_spt_tahunan_dokumen", SPT_ID, "IA1", "lk.pdf", b"%PDF-1.4 isi", "application/pdf",
                                 "kunci-1")
        call = fake.calls[-1]
        self.assertEqual(call["files"]["file"][0], "lk.pdf")
        self.assertEqual(call["headers"]["Idempotency-Key"], "kunci-1")
        self.assertEqual(call["timeout"], 180)
        self.assertEqual(result, {"kolom": "IA1", "nama": "lk.pdf"})
        self.assertEqual(json.loads(self._last_log().payload), {"file": {"filename": "lk.pdf", "bytes": 12}})

    def test_list_and_delete_dokumen(self):
        fake, berkas = self._run({("GET", f"{BASE}/dokumen-pendukung"): (200, {"berkas": {"IA1": ["lk.pdf"]}})},
                                 "spt_tahunan_dokumen_pendukung", SPT_ID)
        self.assertEqual(berkas, {"IA1": ["lk.pdf"]})
        fake, result = self._run({("DELETE", f"{BASE}/dokumen-pendukung/IA1"): (200, {"kolom": "IA1", "nama": None})},
                                 "delete_spt_tahunan_dokumen", SPT_ID, "IA1")
        self.assertEqual(fake.calls[-1]["method"], "DELETE")
        self.assertEqual(result, {"kolom": "IA1", "nama": None})
