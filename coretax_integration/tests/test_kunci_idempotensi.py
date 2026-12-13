"""Kunci idempotensi tindakan tulis.

Percobaan ulang sesudah waktu tunggu habis memakai kunci yang sama (PajakMu tidak memproses dua kali); tindakan baru
memakai kunci baru walau isinya sama dengan tindakan lama, karena PajakMu memutar ulang jawaban sukses selama 24 jam."""
import base64

import requests

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import CoretaxTestCommon, FakeResponse
from .test_dokumen_lain import DL_ID, DokumenLainCommon
from .test_dokumen_lain_kredit import KREDIT as DL_KREDIT, masukan_body
from .test_faktur_masukan import FM1, FM2, KREDIT as FM_KREDIT, LIST as FM_LIST, fm_body, ok, page
from .test_spt_tahunan import tahunan
from .test_spt_tahunan_isian import BASE, SPT_ID, IsianCommon

PDF = b"%PDF-1.4 lampiran"


def _timeout(_params, _body):
    raise requests.Timeout("lambat")


def _key(fake, method="POST"):
    return next(c for c in fake.calls if c["method"] == method)["headers"]["Idempotency-Key"]


@tagged("post_install", "-at_install")
class TestKunciFakturMasukan(CoretaxTestCommon):
    """Kunci per wizard keputusan: klik ulang Konfirmasi sesudah waktu habis memakai kunci yang sama; keputusan di wizard
    baru selalu diproses, walau isinya sama dengan keputusan lama (PajakMu memutar ulang jawaban sukses selama 24 jam,
    termasuk jawaban "dilewati" saat faktur masih diproses DJP)."""

    def _rows(self):
        return self.env["coretax.faktur.masukan"].sudo().create([
            {"company_id": self.connection.company_id.id, "aksatax_id": fid, "nomor_faktur": f"N{i}",
             "state": "prepopulated", "masa_pajak": 10, "tahun_pajak": 2026} for i, fid in enumerate((FM1, FM2))])

    def _wizard(self, rows, **vals):
        return self.env["coretax.faktur.masukan.decision.wizard"].create(
            {"mode": "kredit", "masukan_ids": [(6, 0, rows.ids)], "masa_kredit": "10", "tahun_kredit": 2026, **vals})

    def _send(self, wizard, answer=None):
        fake, patcher = self._patch({FM_KREDIT: answer or ok(2),
                                     FM_LIST: page([fm_body(FM1), fm_body(FM2)])})
        with patcher:
            try:
                wizard.action_confirm()
            except UserError:
                pass
        return _key(fake)

    def test_retry_in_same_wizard_reuses_key(self):
        wizard = self._wizard(self._rows())
        first = self._send(wizard, answer=_timeout)
        self.assertEqual(self._send(wizard), first)

    def test_same_decision_in_new_wizard_gets_new_key(self):
        """Siklus kredit masa 10 -> 11 -> 10: keputusan ketiga sama dengan yang pertama tetapi harus diproses lagi."""
        rows = self._rows()
        first = self._send(self._wizard(rows))
        self.assertNotEqual(self._send(self._wizard(rows, masa_kredit="11")), first)
        self.assertNotEqual(self._send(self._wizard(rows)), first)

    def test_timeout_says_to_retry_from_this_window(self):
        """Kunci hanya sama di jendela yang sama: pesan waktu habis menyuruh mengulang dari jendela ini."""
        fake, patcher = self._patch({FM_KREDIT: _timeout, FM_LIST: page([fm_body(FM1), fm_body(FM2)])})
        with patcher, self.assertRaisesRegex(UserError, "dari jendela ini"):
            self._wizard(self._rows()).action_confirm()

    def test_changed_decision_in_same_wizard_gets_new_key(self):
        wizard = self._wizard(self._rows())
        first = self._send(wizard, answer=_timeout)
        wizard.masa_kredit = "11"
        self.assertNotEqual(self._send(wizard), first)


@tagged("post_install", "-at_install")
class TestKunciDokumenLainKredit(DokumenLainCommon):
    def _wizard(self, doc, **vals):
        return self.env["coretax.dokumen.lain.credit.wizard"].create(
            {"dokumen_id": doc.id, "masa_kredit": "11", "tahun_kredit": 2026, **vals})

    def _send(self, wizard, answer):
        fake, patcher = self._patch({DL_KREDIT: answer})
        with patcher:
            try:
                wizard.action_confirm()
            except UserError:
                pass
        return _key(fake)

    def test_timeout_says_to_retry_from_this_window(self):
        doc = self._masukan()
        doc.write({"state": "approved", "aksatax_id": DL_ID, "asal_dokumen": "prepopulated"})
        fake, patcher = self._patch({DL_KREDIT: _timeout})
        with patcher, self.assertRaisesRegex(UserError, "dari jendela ini"):
            self._wizard(doc).action_confirm()

    def test_changed_decision_in_same_wizard_gets_new_key(self):
        doc = self._masukan()
        doc.write({"state": "approved", "aksatax_id": DL_ID, "asal_dokumen": "prepopulated"})
        wizard = self._wizard(doc)
        first = self._send(wizard, _timeout)
        wizard.masa_kredit = "12"
        self.assertNotEqual(self._send(wizard, _timeout), first)

    def test_retry_in_same_wizard_reuses_key_new_wizard_gets_new_key(self):
        doc = self._masukan()
        doc.write({"state": "approved", "aksatax_id": DL_ID, "asal_dokumen": "prepopulated"})
        credited = (202, masukan_body(DL_ID, statusKredit="CREDITED", masaKredit=11, tahunKredit=2026))
        wizard = self._wizard(doc)
        first = self._send(wizard, _timeout)
        self.assertEqual(self._send(wizard, credited), first)
        # keputusan yang sama di wizard baru (mis. siklus dikreditkan -> tidak -> dikreditkan) diproses lagi
        self.assertNotEqual(self._send(self._wizard(doc), credited), first)


@tagged("post_install", "-at_install")
class TestKunciSptMasa(CoretaxTestCommon):
    def _spt(self, **vals):
        return self.env["coretax.spt"].sudo().create(
            {"company_id": self.connection.company_id.id, "jenis": "ppn", "masa": 10, "tahun": 2026, **vals})

    def _create(self, spt):
        fake, patcher = self._patch({("POST", "/spt/ppn/buat"): _timeout})
        with patcher, self.assertRaises(UserError):
            spt.action_create()
        return _key(fake)

    def test_same_record_same_key_recreated_record_new_key(self):
        spt = self._spt()
        first = self._create(spt)
        self.assertEqual(self._create(spt), first)
        self.assertNotEqual(self._create(self._spt(masa=11)), first)
        # SPT dihapus di Odoo lalu dibuat lagi: konsep baru, bukan jawaban lama yang diputar ulang
        spt.unlink()
        self.assertNotEqual(self._create(self._spt()), first)


@tagged("post_install", "-at_install")
class TestKunciSptTahunan(IsianCommon):
    """Impor dan unggah memakai penghitung per SPT yang naik hanya sesudah tindakan berhasil: percobaan ulang sesudah
    waktu habis memakai kunci yang sama apa pun yang dibaca sesudahnya (versi isian, daftar berkas)."""

    def _import(self, spt, content, answer=None):
        wizard = self.env["coretax.spt.tahunan.import.wizard"].create(
            {"spt_id": spt.id, "file": base64.b64encode(content).decode(), "filename": "isian.xlsx"})
        fake, patcher = self._patch({("POST", f"{BASE}/impor"): answer or _timeout,
                                     ("GET", BASE): (200, {"spt": tahunan("DRAF", versiSpt=5)})})
        message = ""
        with patcher:
            try:
                wizard.action_import()
            except UserError as exc:
                message = str(exc)
        return _key(fake), message

    def test_import_key_survives_refresh_until_import_succeeds(self):
        spt = self._spt()
        content = b"PK\x03\x04 isian"
        first, message = self._import(spt, content)
        self.assertNotIn("menambah baris", message)
        self.assertEqual(self._import(spt, content)[0], first)
        # Segarkan sesudah impor yang habis waktu (versi isian naik): kunci tetap, PajakMu tidak mengimpor dua kali
        spt.versi_spt = 4
        self.assertEqual(self._import(spt, content)[0], first)
        self.assertNotEqual(self._import(spt, content + b" lain")[0], first)
        # impor yang berhasil: berkas yang sama sesudahnya impor baru
        self._import(spt, content, answer=(200, {"kiriman": 1, "versiSpt": 5, "ringkasan": ["INDUK-1"], "gagal": None,
                                                 "tidakTerbaca": []}))
        self.assertNotEqual(self._import(spt, content)[0], first)

    def _upload(self, spt, content, answer=None, existing=()):
        routes = self._routes()
        routes.update({("POST", f"{BASE}/dokumen-pendukung/IA1"): answer or _timeout,
                       ("DELETE", f"{BASE}/dokumen-pendukung/IA1"): (200, {"kolom": "IA1", "nama": None}),
                       ("GET", f"{BASE}/dokumen-pendukung"): (200, {"berkas": {"IA1": list(existing)}})})
        fake, patcher = self._patch(routes)
        message = ""
        with patcher:
            try:
                spt.isian_unggah_dokumen("IA1", "lk.pdf", base64.b64encode(content).decode())
            except UserError as exc:
                message = str(exc)
        return _key(fake), message

    def _replay_routes(self, slot_after_replay, stored="lk.pdf", with_name=True):
        """Unggah pertama dijawab sebagai putar ulang (Idempotent-Replayed); unggah berikutnya diproses biasa. `stored` =
        nama yang disimpan PajakMu (namaBerkasAman), `with_name` = jawaban membawa `nama`."""
        listing = list(slot_after_replay)
        posts = []
        answer = {"kolom": "IA1", "nama": stored} if with_name else {"kolom": "IA1"}

        def upload(_params, _body):
            posts.append(1)
            if len(posts) == 1:
                return FakeResponse(200, answer, headers={"Idempotent-Replayed": "true"})
            listing.append(stored)
            return FakeResponse(200, answer)

        routes = self._routes()
        routes.update({("POST", f"{BASE}/dokumen-pendukung/IA1"): upload,
                       ("GET", f"{BASE}/dokumen-pendukung"): lambda _p, _b: (200, {"berkas": {"IA1": list(listing)}})})
        return routes

    def test_replayed_upload_with_file_still_in_slot_is_not_repeated(self):
        """Unggahan yang habis waktu ternyata tersimpan: percobaan ulang diputar ulang PajakMu dan berkasnya ada di
        slot, jadi tidak diunggah lagi."""
        spt = self._spt()
        fake, patcher = self._patch(self._replay_routes(["lk.pdf"]))
        with patcher:
            result = spt.isian_unggah_dokumen("IA1", "lk.pdf", base64.b64encode(PDF).decode())
        self.assertEqual(len([c for c in fake.calls if c["method"] == "POST"]), 1)
        self.assertEqual(result["berkas"]["IA1"], ["lk.pdf"])

    def test_replayed_upload_compares_the_name_pajakmu_stored(self):
        """PajakMu menyimpan nama yang dibersihkan (koma, #, garis miring, dan karakter kontrol menjadi "_"): putar ulang
        dengan berkas yang masih ada tidak dianggap hilang, baik jawabannya membawa `nama` maupun tidak."""
        raw, stored = "lap, keu#2025\\a.pdf", "lap_ keu_2025_a.pdf"
        for with_name in (True, False):
            with self.subTest(with_name=with_name):
                spt = self._spt()
                fake, patcher = self._patch(self._replay_routes([stored], stored=stored, with_name=with_name))
                with patcher:
                    spt.isian_unggah_dokumen("IA1", raw, base64.b64encode(PDF).decode())
                self.assertEqual(len([c for c in fake.calls if c["method"] == "POST"]), 1)
                spt.unlink()

    def test_replayed_upload_with_file_gone_is_uploaded_again_with_a_new_key(self):
        """Unggahan lama dengan kunci yang sama pernah berhasil lalu berkasnya dihapus langsung di PajakMu: jawaban putar
        ulang dikenali, slot dibaca ulang, dan berkas diunggah lagi dengan kunci baru."""
        spt = self._spt()
        fake, patcher = self._patch(self._replay_routes([]))
        with patcher:
            result = spt.isian_unggah_dokumen("IA1", "lk.pdf", base64.b64encode(PDF).decode())
        posts = [c for c in fake.calls if c["method"] == "POST"]
        self.assertEqual(len(posts), 2)
        self.assertNotEqual(posts[0]["headers"]["Idempotency-Key"], posts[1]["headers"]["Idempotency-Key"])
        self.assertEqual(result["berkas"]["IA1"], ["lk.pdf"])

    def test_upload_key_stable_until_slot_changes_from_odoo(self):
        spt = self._spt()
        first, message = self._upload(spt, PDF)
        self.assertIn("mungkin sudah terunggah", message)
        self.assertIn("daftar dokumen dibaca ulang", message.lower())
        self.assertIn(SPT_ID, first)
        # unggahan yang habis waktu ternyata tersimpan: daftar slot kini memuat berkasnya, kunci tetap
        self.assertEqual(self._upload(spt, PDF, existing=["lk.pdf"])[0], first)
        self.assertNotEqual(self._upload(spt, PDF + b" v2")[0], first)
        # unggah berhasil, slot dikosongkan, lalu berkas yang sama diunggah lagi: kunci baru
        ok_answer = (200, {"kolom": "IA1", "nama": "lk.pdf"})
        self._upload(spt, PDF, answer=ok_answer)
        after_upload = self._upload(spt, PDF)[0]
        self.assertNotEqual(after_upload, first)
        fake, patcher = self._patch({**self._routes(), ("DELETE", f"{BASE}/dokumen-pendukung/IA1"): (200, {"kolom": "IA1"}),
                                     ("GET", f"{BASE}/dokumen-pendukung"): (200, {"berkas": {}})})
        with patcher:
            spt.isian_hapus_dokumen("IA1")
        self.assertNotEqual(self._upload(spt, PDF)[0], after_upload)
