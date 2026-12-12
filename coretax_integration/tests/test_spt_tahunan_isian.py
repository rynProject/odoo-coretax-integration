import base64
import json

from freezegun import freeze_time
from psycopg2 import errors as pg_errors

import requests
from unittest.mock import patch
from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..tools.client import AksaTaxError
from .common import CoretaxTestCommon, FakeResponse, spt_formulir, spt_isian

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

    def test_save_tabel_is_not_retried_on_503(self):
        """Simpan tabel tidak idempoten (baris baru): jawaban 503 tidak diulang otomatis."""
        answer = FakeResponse(503, {"error": {"code": "PJAP_TIMEOUT", "message": "Mitra PJAP tidak merespons"}})
        fake, patcher = self._patch({("PUT", f"{BASE}/tabel"): answer})
        with patcher, self.assertRaises(AksaTaxError):
            self.connection._client().save_spt_tahunan_tabel(SPT_ID, 3, "L7FormData.List", [{"nilai": {"Name": "A"}}], [])
        self.assertEqual(len(fake.calls), 1)

    def test_save_induk_is_not_retried_on_502_503_504(self):
        """Simpan induk bisa sudah diproses PJAP walau jawabannya 5xx: tidak diulang otomatis, sama dengan simpan tabel."""
        for status in (502, 503, 504):
            with self.subTest(status=status):
                answer = FakeResponse(status, {"error": {"code": "PJAP_TIMEOUT", "message": "Mitra PJAP tidak merespons"}})
                fake, patcher = self._patch({("PUT", f"{BASE}/induk"): answer})
                with patcher, patch("time.sleep"), self.assertRaises(AksaTaxError):
                    self.connection._client().save_spt_tahunan_induk(SPT_ID, 3, {"MainForm.TaxRate": "B"})
                self.assertEqual(len(fake.calls), 1)

    def test_upload_and_delete_dokumen_are_not_retried_on_502_503_504(self):
        """Unggah/kosongkan bisa sudah diproses PJAP walau jawabannya 5xx: tidak diulang otomatis (dua kali 180 detik
        melewati batas waktu worker Odoo)."""
        for status in (502, 503, 504):
            answer = FakeResponse(status, {"error": {"code": "PJAP_TIMEOUT", "message": "Mitra PJAP tidak merespons"}})
            for method, verb, args in (
                    ("upload_spt_tahunan_dokumen", "POST", (SPT_ID, "IA1", "lk.pdf", b"%PDF-1.4", "application/pdf", "k")),
                    ("delete_spt_tahunan_dokumen", "DELETE", (SPT_ID, "IA1"))):
                with self.subTest(status=status, method=method):
                    fake, patcher = self._patch({(verb, f"{BASE}/dokumen-pendukung/IA1"): answer})
                    with patcher, patch("time.sleep"), self.assertRaises(AksaTaxError):
                        getattr(self.connection._client(), method)(*args)
                    self.assertEqual(len(fake.calls), 1)

    def test_delete_dokumen_uses_upload_timeout(self):
        fake, _result = self._run({("DELETE", f"{BASE}/dokumen-pendukung/IA1"): (200, {"kolom": "IA1", "nama": None})},
                                  "delete_spt_tahunan_dokumen", SPT_ID, "IA1")
        self.assertEqual(fake.calls[-1]["timeout"], 180)

    def test_incomplete_answers_are_readable_errors(self):
        for path, method, args in (("/spt-tahunan/formulir", "spt_tahunan_formulir", ()),
                                   (f"{BASE}/isian", "spt_tahunan_isian", (SPT_ID,)),
                                   (f"{BASE}/dokumen-pendukung", "spt_tahunan_dokumen_pendukung", (SPT_ID,))):
            with self.subTest(method=method):
                fake, patcher = self._patch({("GET", path): (200, {"lain": 1})})
                with patcher, self.assertRaisesRegex(AksaTaxError, "tidak lengkap"):
                    getattr(self.connection._client(), method)(*args)

    def test_dokumen_slot_is_quoted_in_path(self):
        fake, _result = self._run({("DELETE", f"{BASE}/dokumen-pendukung/..%2Fx"): (200, {"kolom": "x", "nama": None})},
                                  "delete_spt_tahunan_dokumen", SPT_ID, "../x")
        self.assertEqual(fake.calls[-1]["path"], f"{BASE}/dokumen-pendukung/..%2Fx")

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


class IsianCommon(CoretaxTestCommon):
    @property
    def Spt(self):
        return self.env["coretax.spt.tahunan"]

    def _spt(self, company=None, **vals):
        return self.Spt.sudo().create({"company_id": (company or self.connection.company_id).id, "aksatax_id": SPT_ID,
                                       "jns_spt": "ICT_RCITR", "masa_pajak": "0112", "tahun_pajak": 2025, "bulan_awal": 1,
                                       "tahun_mulai": 2025, "stage": "DRAF", "versi_spt": 3, "boleh_edit": True, **vals})

    def _user(self, login, *xmlids, company=None):
        company = company or self.connection.company_id
        groups = self.env.ref("base.group_user")
        for xmlid in xmlids:
            groups |= self.env.ref(xmlid)
        return self.env["res.users"].create({"name": login, "login": login, "company_id": company.id,
                                             "company_ids": [(6, 0, company.ids)], "groups_id": [(6, 0, groups.ids)]})

    def _routes(self, isian=None, formulir=None):
        return {("GET", f"{BASE}/isian"): (200, {"isian": isian or spt_isian()}),
                ("GET", "/spt-tahunan/formulir"): (200, {"formulir": formulir or spt_formulir()})}

    def _call(self, routes, record, method, *args):
        fake, patcher = self._patch(routes)
        with patcher:
            result = getattr(record, method)(*args)
        return fake, result


@tagged("post_install", "-at_install")
class TestSptTahunanIsian(IsianCommon):
    """Layar Isi SPT: baca isian, cache definisi form, hak akses."""

    def test_open_returns_form_isian_and_updates_header(self):
        spt = self._spt(versi_spt=3, boleh_edit=False)
        _fake, result = self._call(self._routes(isian=spt_isian(versi_spt=4)), spt, "isian_buka")
        self.assertEqual(spt.versi_spt, 4)
        self.assertTrue(spt.boleh_edit)
        self.assertEqual(result["formulir"]["versiFormulir"], "f1")
        self.assertEqual(result["isian"]["induk"]["MainForm.TaxRate"], "A")
        self.assertEqual(result["spt"]["id"], spt.id)
        self.assertEqual(result["spt"]["stage"], "DRAF")
        self.assertFalse(result["spt"]["baca_saja"])

    def test_read_only_reason_is_in_header(self):
        spt = self._spt()
        _fake, result = self._call(self._routes(isian=spt_isian(stage="TERKIRIM", bolehEdit=False)), spt, "isian_buka")
        self.assertEqual(spt.stage, "TERKIRIM")
        self.assertIn("dikirim", result["spt"]["baca_saja"])

    def test_form_cache_reused_until_version_changes(self):
        spt = self._spt()
        fake, patcher = self._patch(self._routes())
        with patcher:
            spt.isian_buka()
            spt.isian_buka()
        self.assertEqual(sum(1 for c in fake.calls if c["path"] == "/spt-tahunan/formulir"), 1)
        fake, patcher = self._patch(self._routes(isian=spt_isian(versi_formulir="f2"), formulir=spt_formulir("f2")))
        with patcher:
            result = spt.isian_buka()
            again = spt.isian_buka()
        self.assertEqual(sum(1 for c in fake.calls if c["path"] == "/spt-tahunan/formulir"), 1)
        self.assertEqual(result["formulir"]["versiFormulir"], "f2")
        self.assertEqual(again["formulir"]["versiFormulir"], "f2")

    def _count_writes(self, model):
        writes = []
        cls = type(self.env[model])
        original = cls.write

        def spy(records, vals):
            if records._name == model:
                writes.append(dict(vals))
            return original(records, vals)
        return writes, patch.object(cls, "write", spy)

    def test_form_without_version_is_cached_a_day_and_not_rewritten(self):
        """Tanpa versiFormulir: cache berlaku sehari; isi yang sama tidak ditulis ulang, dan koneksi tidak pernah ditulis
        (cron per menit menulis koneksi; tulisan di sini bisa bentrok)."""
        spt = self._spt()
        isian = spt_isian(versi_formulir=None)
        formulir = spt_formulir()
        formulir.pop("versiFormulir")
        connection_writes, connection_spy = self._count_writes("coretax.connection")
        attachment_writes, attachment_spy = self._count_writes("ir.attachment")
        fake, patcher = self._patch(self._routes(isian=isian, formulir=formulir))
        with patcher, connection_spy, attachment_spy:
            with freeze_time("2026-12-12 08:00:00"):
                spt.isian_buka()
                spt.isian_buka()
            self.assertEqual(sum(1 for c in fake.calls if c["path"] == "/spt-tahunan/formulir"), 1)
            with freeze_time("2026-12-13 09:00:00"):
                result = spt.isian_buka()
        self.assertEqual(sum(1 for c in fake.calls if c["path"] == "/spt-tahunan/formulir"), 2)
        self.assertEqual(result["formulir"]["induk"], formulir["induk"])
        self.assertEqual(connection_writes, [])
        self.assertFalse([vals for vals in attachment_writes if {"raw", "datas"} & vals.keys()])

    def test_versioned_cache_is_rechecked_after_a_day(self):
        """Versi cocok tetapi cache lebih dari sehari: definisi form diambil ulang (PajakMu bisa mengubah form tanpa
        menaikkan versi); unggah/hapus (tanpa versi) sesudahnya memakai cache yang baru diperiksa."""
        spt = self._spt()
        fake, patcher = self._patch(self._routes())
        with patcher:
            with freeze_time("2026-12-12 08:00:00"):
                spt.isian_buka()
                spt.isian_buka()
            with freeze_time("2026-12-14 08:00:00"):
                spt.isian_buka()
                spt._isian_formulir()
        self.assertEqual(sum(1 for c in fake.calls if c["path"] == "/spt-tahunan/formulir"), 2)

    def test_form_cache_is_not_listed_on_the_connection(self):
        """Cache definisi form tidak tampil sebagai lampiran di chatter koneksi, dan tetap dipakai."""
        spt = self._spt()
        fake, patcher = self._patch(self._routes())
        with patcher:
            spt.isian_buka()
            spt.isian_buka()
        self.assertEqual(sum(1 for c in fake.calls if c["path"] == "/spt-tahunan/formulir"), 1)
        self.assertFalse(self.env["ir.attachment"].search(
            [("res_model", "=", "coretax.connection"), ("res_id", "=", self.connection.id)]))

    def test_old_pajakmu_shows_upgrade_message(self):
        spt = self._spt()
        with self.assertRaisesRegex(UserError, "PajakMu versi terbaru"):
            self._call({}, spt, "isian_buka")

    def test_user_without_coretax_group_is_refused(self):
        spt = self._spt()
        user = self._user("isian_plain")
        with self.assertRaises(AccessError):
            self._call(self._routes(), spt.with_user(user), "isian_buka")

    def test_coretax_user_can_open(self):
        spt = self._spt()
        user = self._user("isian_user", "coretax_integration.group_coretax_user")
        _fake, result = self._call(self._routes(), spt.with_user(user), "isian_buka")
        self.assertEqual(result["isian"]["versiSpt"], 3)

    def test_other_company_record_is_refused(self):
        other = self.env["res.company"].create({"name": "PT Lain"})
        spt = self._spt(company=other)
        user = self._user("isian_mine", "coretax_integration.group_coretax_user")
        with self.assertRaises(AccessError):
            self._call(self._routes(), spt.with_user(user), "isian_buka")


def galat(status, code, message="Ditolak", details=None):
    return FakeResponse(status, {"error": {"code": code, "message": message, "details": details or []}})


@tagged("post_install", "-at_install")
class TestSptTahunanIsianSimpan(IsianCommon):
    """Simpan isian induk dan tabel: galat 409/422 kembali sebagai data supaya layar menyimpan perubahan lokal."""

    def test_save_induk_forwards_and_applies_new_version(self):
        spt = self._spt()
        catatan = {"kunciDiabaikan": [{"kunci": "MainForm.NetIncome", "alasan": "TERHITUNG"}], "peringatan": []}
        fake, result = self._call({("PUT", f"{BASE}/induk"): (200, {"isian": spt_isian(versi_spt=4), "catatanSimpan": catatan})},
                                  spt, "isian_simpan_induk", 3, {"MainForm.TaxRate": "B"})
        self.assertEqual(fake.calls[-1]["json"], {"versiSpt": 3, "nilai": {"MainForm.TaxRate": "B"}})
        self.assertEqual(spt.versi_spt, 4)
        self.assertEqual(result["catatan"], catatan)
        self.assertEqual(result["isian"]["versiSpt"], 4)
        self.assertEqual(result["spt"]["versi_spt"], 4)

    def test_version_conflict_is_returned_as_data(self):
        spt = self._spt()
        _fake, result = self._call({("PUT", f"{BASE}/induk"): galat(409, "VERSI_BERUBAH", "Isian sudah berubah", {"versiSpt": 5})},
                                   spt, "isian_simpan_induk", 3, {"MainForm.TaxRate": "B"})
        self.assertEqual(result["galat"]["code"], "VERSI_BERUBAH")
        self.assertEqual(result["galat"]["details"], {"versiSpt": 5})
        self.assertNotIn("isian", result)

    def test_retry_after_timeout_gets_version_conflict(self):
        """Simpan pertama habis waktu (mungkin tersimpan di PajakMu); simpan ulang dengan versi lama dijawab VERSI_BERUBAH."""
        spt = self._spt()

        def timeout(_params, _body):
            raise requests.Timeout("lambat")

        with self.assertRaisesRegex(UserError, "mungkin sudah tersimpan.*Muat ulang"):
            self._call({("PUT", f"{BASE}/tabel"): timeout}, spt, "isian_simpan_tabel", 3, "L7FormData.List",
                       [{"nilai": {"Name": "PT B"}}], [])
        _fake, result = self._call({("PUT", f"{BASE}/tabel"): galat(409, "VERSI_BERUBAH", "Isian sudah berubah", {"versiSpt": 4})},
                                   spt, "isian_simpan_tabel", 3, "L7FormData.List", [{"nilai": {"Name": "PT B"}}], [])
        self.assertEqual(result["galat"]["code"], "VERSI_BERUBAH")

    def test_pjap_timeout_asks_to_reload_before_saving_again(self):
        spt = self._spt()
        answer = FakeResponse(503, {"error": {"code": "PJAP_TIMEOUT", "message": "Mitra PJAP tidak merespons"}})
        for method, args in (("isian_simpan_tabel", (3, "L7FormData.List", [{"nilai": {"Name": "PT B"}}], [])),
                             ("isian_simpan_induk", (3, {"MainForm.TaxRate": "B"}))):
            with self.subTest(method=method):
                path = f"{BASE}/tabel" if method == "isian_simpan_tabel" else f"{BASE}/induk"
                fake, patcher = self._patch({("PUT", path): answer})
                with patcher, patch("time.sleep"), self.assertRaisesRegex(UserError, "mungkin sudah tersimpan.*Muat ulang"):
                    getattr(spt, method)(*args)
                # PajakMu dipanggil sekali: simpan yang mungkin sudah diproses tidak diulang otomatis
                self.assertEqual(len([c for c in fake.calls if c["method"] == "PUT"]), 1)

    def test_locked_spt_is_returned_as_data(self):
        spt = self._spt()
        _fake, result = self._call({("PUT", f"{BASE}/induk"): galat(409, "SPT_TAHUNAN_TERKUNCI", "SPT sudah dikirim")},
                                   spt, "isian_simpan_induk", 3, {"MainForm.TaxRate": "B"})
        self.assertEqual(result["galat"]["code"], "SPT_TAHUNAN_TERKUNCI")
        self.assertIn("SPT sudah dikirim", result["galat"]["message"])

    def test_validation_details_are_kept(self):
        spt = self._spt()
        details = [{"path": "nilai.MainForm.TaxRate", "message": "Tarif tidak dikenal"}]
        _fake, result = self._call({("PUT", f"{BASE}/induk"): galat(422, "VALIDATION", "Isian tidak valid", details)},
                                   spt, "isian_simpan_induk", 3, {"MainForm.TaxRate": "Z"})
        self.assertEqual(result["galat"]["code"], "VALIDATION")
        self.assertEqual(result["galat"]["details"], details)

    def test_server_error_is_a_user_error(self):
        spt = self._spt()
        with self.assertRaises(UserError):
            self._call({("PUT", f"{BASE}/induk"): galat(400, "BAD_REQUEST")}, spt, "isian_simpan_induk", 3, {"MainForm.TaxRate": "B"})

    def test_bad_values_are_refused_before_calling_pajakmu(self):
        spt = self._spt()
        cases = [
            ("isian_simpan_induk", (3, {})),
            ("isian_simpan_induk", (3, {"MainForm.TaxRate": {"a": 1}})),
            ("isian_simpan_induk", (3, {"MainForm.Note": "x" * 2001})),
            ("isian_simpan_induk", ("3", {"MainForm.TaxRate": "B"})),
            ("isian_simpan_tabel", (3, "L7FormData.List", [], [])),
            ("isian_simpan_tabel", (3, "L7FormData.List", [{"nilai": {"Name": "x"}}] * 501, [])),
            ("isian_simpan_tabel", (3, "L7FormData.List", [{"id": 7, "versi": 1, "nilai": {}}], [])),
            ("isian_simpan_tabel", (3, "L7FormData.List", [], [{"id": "7"}])),
            ("isian_simpan_tabel", (3, "", [{"nilai": {"Name": "x"}}], [])),
        ]
        for method, args in cases:
            with self.subTest(method=method, args=str(args)[:60]):
                fake, patcher = self._patch({})
                with patcher, self.assertRaises(UserError):
                    getattr(spt, method)(*args)
                self.assertEqual(fake.calls, [])

    def test_save_tabel_body(self):
        spt = self._spt()
        baris = [{"nilai": {"Name": "PT B", "Amount": 1500.5}}, {"id": "7", "versi": 1, "nilai": {"Amount": 600000}}]
        fake, result = self._call({("PUT", f"{BASE}/tabel"): (200, {"isian": spt_isian(versi_spt=5), "catatanSimpan": {}})},
                                  spt, "isian_simpan_tabel", 3, "L7FormData.List", baris, [{"id": "8", "versi": 2}])
        self.assertEqual(fake.calls[-1]["json"], {"versiSpt": 3, "bagian": "L7FormData.List", "baris": baris,
                                                  "hapus": [{"id": "8", "versi": 2}]})
        self.assertEqual(spt.versi_spt, 5)
        self.assertEqual(result["catatan"], {})

    def test_save_requires_coretax_user(self):
        spt = self._spt()
        user = self._user("isian_simpan_plain")
        with self.assertRaises(AccessError):
            self._call({}, spt.with_user(user), "isian_simpan_induk", 3, {"MainForm.TaxRate": "B"})


PDF = b"%PDF-1.4 laporan"


@tagged("post_install", "-at_install")
class TestSptTahunanIsianDokumen(IsianCommon):
    """Dokumen pendukung dari layar Isi SPT: slot dan ekstensi dari definisi form, ukuran, dan daftar yang dibaca ulang."""

    def _upload(self, spt, jns, nama, isi, answer=None):
        routes = self._routes()
        routes.update({
            ("POST", f"{BASE}/dokumen-pendukung/{jns}"): answer or (200, {"kolom": jns, "nama": nama}),
            ("GET", f"{BASE}/dokumen-pendukung"): (200, {"berkas": {jns: [nama]}}),
        })
        return self._call(routes, spt, "isian_unggah_dokumen", jns, nama, base64.b64encode(isi).decode())

    def test_confirmed_upload_with_unreadable_list_is_not_an_error(self):
        """Unggahan terkonfirmasi tetapi daftar berkas gagal dibaca sesudahnya: bukan galat (urutan dokumen tetap naik,
        jadi berkas yang sama sesudahnya unggahan baru), dengan catatan supaya daftar dibaca ulang."""
        spt = self._spt()
        routes = self._routes()
        routes.update({
            ("POST", f"{BASE}/dokumen-pendukung/IA1"): (200, {"kolom": "IA1", "nama": "lk.pdf"}),
            ("GET", f"{BASE}/dokumen-pendukung"): FakeResponse(503, {"error": {"code": "UNAVAILABLE", "message": "Sibuk"}}),
        })
        with patch("time.sleep"):
            _fake, result = self._call(routes, spt, "isian_unggah_dokumen", "IA1", "lk.pdf", base64.b64encode(PDF).decode())
        self.assertEqual(spt.dokumen_seq, 1)
        self.assertIn("tersimpan", result["catatan"])
        self.assertNotIn("galat", result)

    def _refused(self, spt, jns, nama, isi, pattern):
        fake, patcher = self._patch(self._routes())
        with patcher, self.assertRaisesRegex(UserError, pattern):
            spt.isian_unggah_dokumen(jns, nama, base64.b64encode(isi).decode())
        self.assertFalse([c for c in fake.calls if c["method"] == "POST"])

    def test_list_dokumen(self):
        spt = self._spt()
        _fake, result = self._call({("GET", f"{BASE}/dokumen-pendukung"): (200, {"berkas": {"IA1": ["lk.pdf"], "IJ": []}})},
                                   spt, "isian_dokumen")
        self.assertEqual(result, {"berkas": {"IA1": ["lk.pdf"], "IJ": []}})

    def test_upload_pdf_then_lists_again(self):
        spt = self._spt()
        fake, result = self._upload(spt, "IA1", "lk.pdf", PDF)
        post = [c for c in fake.calls if c["method"] == "POST"][0]
        self.assertEqual(post["files"]["file"], ("lk.pdf", PDF, "application/pdf"))
        self.assertTrue(post["headers"]["Idempotency-Key"])
        self.assertEqual(fake.calls[-1]["path"], f"{BASE}/dokumen-pendukung")
        self.assertEqual(result, {"berkas": {"IA1": ["lk.pdf"]}})

    def test_uppercase_extension_is_accepted(self):
        spt = self._spt()
        fake, _result = self._upload(spt, "IA1", "LAPORAN.PDF", PDF)
        self.assertEqual([c for c in fake.calls if c["method"] == "POST"][0]["files"]["file"][2], "application/pdf")

    def test_file_without_extension_is_refused(self):
        self._refused(self._spt(), "IA1", "laporan", PDF, "pdf")

    def test_xlsx_only_allowed_in_ij(self):
        spt = self._spt()
        self._refused(spt, "IA1", "lk.xlsx", b"PK\x03\x04", "pdf")
        fake, _result = self._upload(spt, "IJ", "rincian.xlsx", b"PK\x03\x04")
        self.assertEqual([c for c in fake.calls if c["method"] == "POST"][0]["files"]["file"][2],
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    def test_empty_and_oversized_files_are_refused(self):
        spt = self._spt()
        self._refused(spt, "IA1", "kosong.pdf", b"", "kosong")
        self._refused(spt, "IA1", "besar.pdf", b"x" * (10 * 1024 * 1024 + 1), "10 MB")

    def test_unknown_slot_is_refused(self):
        self._refused(self._spt(), "IX", "lk.pdf", PDF, "tidak dikenal")

    def test_upload_refusal_is_returned_as_data(self):
        spt = self._spt()
        _fake, result = self._upload(spt, "IA1", "lk.pdf", PDF, answer=galat(422, "VALIDATION", "Isi berkas bukan PDF"))
        self.assertEqual(result["galat"]["code"], "VALIDATION")
        self.assertIn("bukan PDF", result["galat"]["message"])

    def test_delete_clears_slot_and_lists_again(self):
        spt = self._spt()
        routes = self._routes()
        routes.update({("DELETE", f"{BASE}/dokumen-pendukung/IA1"): (200, {"kolom": "IA1", "nama": None}),
                       ("GET", f"{BASE}/dokumen-pendukung"): (200, {"berkas": {"IA1": []}})})
        fake, result = self._call(routes, spt, "isian_hapus_dokumen", "IA1")
        self.assertEqual([c["method"] for c in fake.calls if "/dokumen-pendukung" in c["path"]], ["DELETE", "GET"])
        self.assertEqual(result, {"berkas": {"IA1": []}})

    def test_delete_unknown_slot_is_refused(self):
        spt = self._spt()
        for jns in ("../../dokumen-lain/0b6b3f4e", "IX", "II"):
            with self.subTest(jns=jns):
                fake, patcher = self._patch(self._routes())
                with patcher, self.assertRaisesRegex(UserError, "tidak dikenal"):
                    spt.isian_hapus_dokumen(jns)
                self.assertFalse([c for c in fake.calls if c["method"] == "DELETE"])

    def test_upload_rejection_shows_reason(self):
        spt = self._spt()
        details = [{"path": "file", "message": "Isi berkas bukan PDF yang sah."}]
        _fake, result = self._upload(spt, "IA1", "lk.pdf", PDF, answer=galat(422, "VALIDATION", "Data tidak valid", details))
        self.assertIn("bukan PDF yang sah", result["galat"]["message"])

    def test_dokumen_requires_coretax_user(self):
        user = self._user("isian_dok_plain")
        with self.assertRaises(AccessError):
            self._call({}, self._spt().with_user(user), "isian_hapus_dokumen", "IA1")


@tagged("post_install", "-at_install")
class TestSptTahunanIsianAksi(IsianCommon):
    """Tombol Isi SPT di form SPT Tahunan."""

    def test_open_isian_action(self):
        spt = self._spt()
        action = spt.action_open_isian()
        self.assertEqual(action["type"], "ir.actions.client")
        self.assertEqual(action["tag"], "coretax_spt_tahunan_isian")
        self.assertEqual(action["params"], {"spt_id": spt.id})

    def test_isi_spt_button_hidden_before_load(self):
        arch = etree.fromstring(self.Spt.get_view(view_type="form")["arch"])
        button = arch.xpath("//header/button[@name='action_open_isian']")
        self.assertEqual(len(button), 1)
        # Odoo 16: attrs -> modifiers (JSON)
        self.assertEqual(json.loads(button[0].get("modifiers"))["invisible"],
                         ["|", ["isian_tersedia", "=", False], ["stage", "in", ["KONSEP_PROSES", "KONSEP_GAGAL", "KONSEP_SIAP"]]])
        self.assertEqual(button[0].get("string"), "Isi SPT")


@tagged("post_install", "-at_install")
class TestSptTahunanIsianKoneksi(IsianCommon):
    def test_for_company_stays_model_method(self):
        """_spt_formulir disisipkan di atas _for_company: dekoratornya tidak boleh berpindah."""
        Connection = type(self.env["coretax.connection"])

        def is_model(method):  # Odoo 20: _api_model; 16–19: _api == "model"
            return bool(getattr(method, "_api_model", False) or getattr(method, "_api", None) == "model")

        self.assertTrue(is_model(Connection._for_company))
        self.assertFalse(is_model(Connection._spt_formulir))


@tagged("post_install", "-at_install")
class TestSptTahunanIsianPenjagaan(IsianCommon):
    """Penjagaan server layar Isi SPT: status SPT, kunci baris SPT, input abnormal, dan jawaban PajakMu tak lengkap."""

    WRITES = (("isian_simpan_induk", (3, {"MainForm.TaxRate": "B"})),
              ("isian_simpan_tabel", (3, "L7FormData.List", [{"nilai": {"Name": "PT B"}}], [])),
              ("isian_unggah_dokumen", ("IA1", "lk.pdf", base64.b64encode(PDF).decode())),
              ("isian_hapus_dokumen", ("IA1",)))

    def test_spt_that_pajakmu_marks_read_only_is_refused(self):
        spt = self._spt()
        spt.write({"boleh_edit": False, "alasan_baca_saja": False})
        for method, args in self.WRITES:
            with self.subTest(method=method):
                fake, patcher = self._patch(self._routes())
                with patcher, self.assertRaisesRegex(UserError, "tidak bisa diubah saat ini"):
                    getattr(spt, method)(*args)
                self.assertEqual(fake.calls, [])

    def test_row_locked_by_another_save_is_refused_before_calling_pajakmu(self):
        """Baris SPT sedang dikunci simpanan lain: ditolak dengan pesan, tidak menunggu dan tidak memanggil PajakMu."""
        spt = self._spt()
        cursor = type(self.env.cr)
        execute = cursor.execute

        def locked(cr, query, *args, **kwargs):
            if "NOWAIT" in str(getattr(query, "code", query)).upper():
                raise pg_errors.LockNotAvailable("could not obtain lock on row")
            return execute(cr, query, *args, **kwargs)

        for method, args in self.WRITES:
            with self.subTest(method=method):
                fake, patcher = self._patch(self._routes())
                with patcher, patch.object(cursor, "execute", locked), \
                        self.assertRaisesRegex(UserError, "sedang diperbarui proses lain"):
                    getattr(spt, method)(*args)
                self.assertFalse([c for c in fake.calls if c["method"] != "GET"])

    def test_table_save_with_too_many_cells_is_refused(self):
        spt = self._spt()
        baris = [{"nilai": {f"K{i}": 1 for i in range(2000)}} for _row in range(11)]
        fake, patcher = self._patch(self._routes())
        with patcher, self.assertRaisesRegex(UserError, "sel per simpan"):
            spt.isian_simpan_tabel(3, "L7FormData.List", baris, [])
        self.assertEqual(fake.calls, [])

    def test_locked_or_concept_spt_is_refused_before_calling_pajakmu(self):
        spt = self._spt()
        for stage, pattern in (("TERKIRIM", "sudah dikirim"), ("BAYAR", "sudah dikirim"), ("LAPOR", "sudah dikirim"),
                               ("KONSEP_PROSES", "konsep belum siap")):
            spt.stage = stage
            for method, args in self.WRITES:
                with self.subTest(stage=stage, method=method):
                    fake, patcher = self._patch(self._routes())
                    with patcher, self.assertRaisesRegex(UserError, pattern):
                        getattr(spt, method)(*args)
                    self.assertEqual(fake.calls, [])

    def test_save_locks_spt_row_before_calling_pajakmu(self):
        spt = self._spt()
        events = []
        cursor = type(self.env.cr)
        execute = cursor.execute

        def spy(cr, query, *args, **kwargs):
            text = str(getattr(query, "code", query))
            if "FOR UPDATE" in text.upper() and spt._table in text:
                events.append("lock")
            return execute(cr, query, *args, **kwargs)

        def answer(_params, _body):
            events.append("PUT")
            return (200, simpan())
        with patch.object(cursor, "execute", spy):
            self._call({("PUT", f"{BASE}/induk"): answer}, spt, "isian_simpan_induk", 3, {"MainForm.TaxRate": "B"})
        self.assertEqual(events[:2], ["lock", "PUT"])

    def test_save_writes_only_changed_header_and_no_last_sync(self):
        spt = self._spt(versi_spt=4, last_sync="2026-01-01 00:00:00")
        writes = []
        cls = type(self.Spt)
        original = cls.write

        def spy(records, vals):
            if records._name == spt._name:
                writes.append(dict(vals))
            return original(records, vals)
        with patch.object(cls, "write", spy):
            self._call({("PUT", f"{BASE}/induk"): (200, simpan(versi_spt=4))}, spt, "isian_simpan_induk", 4,
                       {"MainForm.TaxRate": "B"})
            self.assertEqual(writes, [])
            self._call({("PUT", f"{BASE}/induk"): (200, simpan(versi_spt=5))}, spt, "isian_simpan_induk", 4,
                       {"MainForm.TaxRate": "C"})
        self.assertEqual(writes, [{"versi_spt": 5}])
        self.assertEqual(str(spt.last_sync), "2026-01-01 00:00:00")

    def test_abnormal_input_is_refused_before_calling_pajakmu(self):
        spt = self._spt()
        pdf = base64.b64encode(PDF).decode()
        cases = [
            ("isian_simpan_induk", (3, {"MainForm.Amount": float("nan")})),
            ("isian_simpan_induk", (3, {"MainForm.Amount": float("inf")})),
            ("isian_simpan_induk", (3, {"MainForm.Amount": 2 ** 53})),
            ("isian_simpan_induk", (3, {"MainForm.Amount": -1e300})),
            ("isian_simpan_induk", (3, {f"MainForm.K{i}": 1 for i in range(2001)})),
            ("isian_simpan_induk", (3, {"K" * 201: 1})),
            ("isian_simpan_tabel", (3, "L7FormData.List", [{"nilai": {"Amount": float("-inf")}}], [])),
            ("isian_simpan_tabel", (3, "L7FormData.List", [{"nilai": {"Amount": -(2 ** 53)}}], [])),
            ("isian_simpan_tabel", (3, "L7FormData.List", [{"nilai": {f"K{i}": 1 for i in range(2001)}}], [])),
            ("isian_unggah_dokumen", ("IA1", ["lk.pdf"], pdf)),
            ("isian_unggah_dokumen", ("IA1", "lk.pdf", 123)),
            ("isian_unggah_dokumen", (["IA1"], "lk.pdf", pdf)),
            ("isian_unggah_dokumen", ("IA1", "x" * 252 + ".pdf", pdf)),
            ("isian_hapus_dokumen", (None,)),
        ]
        for method, args in cases:
            with self.subTest(method=method, args=str(args)[:60]):
                fake, patcher = self._patch(self._routes())
                with patcher, self.assertRaises(UserError):
                    getattr(spt, method)(*args)
                self.assertEqual([c for c in fake.calls if c["method"] != "GET"], [])

    def test_oversized_base64_is_refused_before_decoding(self):
        spt = self._spt()
        big = "A" * (10 * 1024 * 1024 * 4 // 3 + 8)
        fake, patcher = self._patch(self._routes())
        with patcher, patch("base64.b64decode") as decode, self.assertRaisesRegex(UserError, "10 MB"):
            spt.isian_unggah_dokumen("IA1", "lk.pdf", big)
        decode.assert_not_called()

    def test_pending_writes_reach_database_before_pajakmu_is_called(self):
        """Tulisan tertunda (mis. tanda periksa cache definisi form) dikirim ke database sebelum PajakMu dipanggil:
        bentrok dengan tulisan lain gagal sebelum unggahan, bukan sesudahnya (Odoo lalu mengulang seluruh permintaan
        dan berkas terunggah lagi)."""
        spt = self._spt()
        seen = []

        def upload(_params, _body):
            self.env.cr.execute("SELECT description FROM ir_attachment WHERE name = %s",
                                ["coretax_spt_tahunan_formulir.json"])
            seen.append(self.env.cr.fetchone()[0])
            return 200, {"kolom": "IA1", "nama": "lk.pdf"}

        routes = self._routes()
        routes.update({("POST", f"{BASE}/dokumen-pendukung/IA1"): upload,
                       ("GET", f"{BASE}/dokumen-pendukung"): (200, {"berkas": {"IA1": ["lk.pdf"]}})})
        fake, patcher = self._patch(routes)
        with patcher:
            with freeze_time("2026-12-12 08:00:00"):
                spt._isian_formulir()
            with freeze_time("2026-12-14 08:00:00"):
                spt.isian_unggah_dokumen("IA1", "lk.pdf", base64.b64encode(b"%PDF-1.4 isi").decode())
        self.assertIn("2026-12-14", seen[0])

    def test_save_answer_without_isian_reloads_isian(self):
        spt = self._spt()
        routes = self._routes(isian=spt_isian(versi_spt=6))
        routes[("PUT", f"{BASE}/induk")] = (200, {"catatanSimpan": {}})
        fake, result = self._call(routes, spt, "isian_simpan_induk", 3, {"MainForm.TaxRate": "B"})
        self.assertEqual([c["method"] for c in fake.calls], ["PUT", "GET"])
        self.assertEqual(result["isian"]["versiSpt"], 6)
        self.assertEqual(spt.versi_spt, 6)
