"""Kunci idempotensi tindakan tulis: dibentuk dari isi tindakan dan keadaan data sebelum tindakan.

Percobaan ulang sesudah waktu tunggu habis memakai kunci yang sama (PajakMu tidak memproses dua kali); keputusan baru
sesudah keadaannya berubah memakai kunci baru."""
import base64

import requests

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import CoretaxTestCommon
from .test_dokumen_lain import DL_ID, DokumenLainCommon
from .test_dokumen_lain_kredit import KREDIT as DL_KREDIT, masukan_body
from .test_faktur_masukan import FM1, FM2, KREDIT as FM_KREDIT, LIST as FM_LIST, fm_body, ok, page
from .test_spt_tahunan_isian import BASE, SPT_ID, IsianCommon

PDF = b"%PDF-1.4 lampiran"


def _timeout(_params, _body):
    raise requests.Timeout("lambat")


def _key(fake, method="POST"):
    return next(c for c in fake.calls if c["method"] == method)["headers"]["Idempotency-Key"]


@tagged("post_install", "-at_install")
class TestKunciFakturMasukan(CoretaxTestCommon):
    def _rows(self):
        return self.env["coretax.faktur.masukan"].sudo().create([
            {"company_id": self.connection.company_id.id, "aksatax_id": fid, "nomor_faktur": f"N{i}",
             "state": "prepopulated", "masa_pajak": 10, "tahun_pajak": 2026} for i, fid in enumerate((FM1, FM2))])

    def _send(self, rows, answer=None, **vals):
        wizard = self.env["coretax.faktur.masukan.decision.wizard"].create(
            {"mode": "kredit", "masukan_ids": [(6, 0, rows.ids)], "masa_kredit": "10", "tahun_kredit": 2026, **vals})
        fake, patcher = self._patch({FM_KREDIT: answer or ok(2),
                                     FM_LIST: page([fm_body(FM1), fm_body(FM2)])})
        with patcher:
            try:
                wizard.action_confirm()
            except UserError:
                pass
        return _key(fake)

    def test_retry_reuses_key_changed_state_or_decision_gets_new_key(self):
        rows = self._rows()
        first = self._send(rows, answer=_timeout)
        self.assertEqual(self._send(rows), first)
        self.assertNotEqual(self._send(rows, masa_kredit="11"), first)
        rows[0].state = "tidak_dikreditkan"
        self.assertNotEqual(self._send(rows), first)


@tagged("post_install", "-at_install")
class TestKunciDokumenLainKredit(DokumenLainCommon):
    def _send(self, doc, answer, **vals):
        wizard = self.env["coretax.dokumen.lain.credit.wizard"].create(
            {"dokumen_id": doc.id, "masa_kredit": "11", "tahun_kredit": 2026, **vals})
        fake, patcher = self._patch({DL_KREDIT: answer})
        with patcher:
            try:
                wizard.action_confirm()
            except UserError:
                pass
        return _key(fake)

    def test_retry_reuses_key_changed_credit_status_gets_new_key(self):
        doc = self._masukan()
        doc.write({"state": "approved", "aksatax_id": DL_ID})
        credited = (202, masukan_body(DL_ID, statusKredit="CREDITED", masaKredit=11, tahunKredit=2026))
        first = self._send(doc, _timeout)
        self.assertEqual(self._send(doc, credited), first)
        # sudah dikreditkan: permintaan yang sama sekarang keputusan baru
        self.assertNotEqual(self._send(doc, credited), first)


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

    def test_same_period_same_key_other_period_new_key(self):
        spt = self._spt()
        first = self._create(spt)
        self.assertEqual(self._create(spt), first)
        self.assertNotEqual(self._create(self._spt(masa=11)), first)


@tagged("post_install", "-at_install")
class TestKunciSptTahunan(IsianCommon):
    def _import(self, spt, content):
        wizard = self.env["coretax.spt.tahunan.import.wizard"].create(
            {"spt_id": spt.id, "file": base64.b64encode(content).decode(), "filename": "isian.xlsx"})
        fake, patcher = self._patch({("POST", f"{BASE}/impor"): _timeout})
        with patcher, self.assertRaises(UserError) as caught:
            wizard.action_import()
        return _key(fake), str(caught.exception)

    def test_import_key_follows_spt_version_and_file_content(self):
        spt = self._spt()
        first, message = self._import(spt, b"PK\x03\x04 isian")
        self.assertNotIn("menambah baris", message)
        self.assertEqual(self._import(spt, b"PK\x03\x04 isian")[0], first)
        self.assertNotEqual(self._import(spt, b"PK\x03\x04 isian lain")[0], first)
        spt.versi_spt = 4
        self.assertNotEqual(self._import(spt, b"PK\x03\x04 isian")[0], first)

    def _upload(self, spt, content, existing=()):
        routes = self._routes()
        routes.update({("POST", f"{BASE}/dokumen-pendukung/IA1"): _timeout,
                       ("GET", f"{BASE}/dokumen-pendukung"): (200, {"berkas": {"IA1": list(existing)}})})
        fake, patcher = self._patch(routes)
        with patcher, self.assertRaises(UserError) as caught:
            spt.isian_unggah_dokumen("IA1", "lk.pdf", base64.b64encode(content).decode())
        return _key(fake), str(caught.exception)

    def test_upload_key_follows_slot_files_and_content(self):
        spt = self._spt()
        first, message = self._upload(spt, PDF)
        self.assertIn("mungkin sudah terunggah", message)
        self.assertIn("muat ulang daftar dokumen", message.lower())
        self.assertEqual(self._upload(spt, PDF)[0], first)
        self.assertNotEqual(self._upload(spt, PDF + b" v2")[0], first)
        self.assertNotEqual(self._upload(spt, PDF, existing=["lk.pdf"])[0], first)
        self.assertIn(SPT_ID, first)
