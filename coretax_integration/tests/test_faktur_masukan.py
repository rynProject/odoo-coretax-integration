from unittest.mock import patch

from freezegun import freeze_time

from odoo.exceptions import UserError
from odoo.tests import tagged

from ..models.coretax_connection import EVENT_TYPES
from .common import CoretaxTestCommon

FM1 = "11111111-1111-4111-8111-111111111111"
FM2 = "22222222-2222-4222-8222-222222222222"
FM3 = "33333333-3333-4333-8333-333333333333"
LIST = ("GET", "/faktur-masukan")
MODEL = "odoo.addons.coretax_integration.models.coretax_faktur_masukan"


def fm_body(fid=FM1, status="PREPOPULATED", **extra):
    return {"id": fid, "nomorFaktur": f"0400{fid[:4]}12345678", "kdJenisTransaksi": "04", "fgPengganti": "0",
            "tanggalFaktur": "2026-10-03", "penjual": {"npwp": "0123456789012345", "nama": "PT Penjual"},
            "masaPajak": 10, "tahunPajak": 2026, "nilaiDpp": 1000000, "nilaiPpn": 110000, "nilaiPpnbm": 0,
            "status": status, "isCreditable": True, "masaKredit": None, "tahunKredit": None, "sumber": "TARIK",
            "syncedAt": "2026-10-05T01:00:00.000Z", "prosesStatus": None, "lastError": None, **extra}


def page(rows, number=1, limit=100):
    return (200, {"data": rows, "page": number, "limit": limit})


@tagged("post_install", "-at_install")
class TestFakturMasukan(CoretaxTestCommon):
    """Cermin Faktur Masukan dari PajakMu: tarik daftar per masa/tahun dan event `faktur_masukan.prepopulated`."""

    @property
    def FM(self):
        return self.env["coretax.faktur.masukan"]

    def _sync(self, routes, **kwargs):
        fake, patcher = self._patch(routes)
        with patcher:
            count = self.FM._sync_period(self.connection, **kwargs)
        return fake, count

    def test_sync_creates_and_updates_by_aksatax_id(self):
        _fake, count = self._sync({LIST: page([fm_body(FM1), fm_body(FM2)])}, masa=10, tahun=2026)
        self.assertEqual(count, 2)
        row = self.FM.search([("aksatax_id", "=", FM1)])
        self.assertEqual((row.state, row.nama_penjual, row.nilai_ppn, row.masa_pajak), ("prepopulated", "PT Penjual", 110000, 10))
        self.assertEqual(row.company_id, self.connection.company_id)
        self._sync({LIST: page([fm_body(FM1, "DIKREDITKAN", masaKredit=10, tahunKredit=2026), fm_body(FM2)])}, masa=10, tahun=2026)
        self.assertEqual(self.FM.search_count([("company_id", "=", self.connection.company_id.id)]), 2)
        self.assertEqual((row.state, row.masa_kredit, row.tahun_kredit), ("dikreditkan", 10, 2026))

    def test_sync_sends_period_filter(self):
        fake, _count = self._sync({LIST: page([])}, masa=10, tahun=2026)
        params = fake.calls[0]["params"]
        self.assertEqual((params["masa"], params["tahun"], params["limit"], params["page"]), (10, 2026, 100, 1))

    def test_sync_pages_until_short_page(self):
        def answer(params, _body):
            rows = {1: [fm_body(FM1), fm_body(FM2)], 2: [fm_body(FM3)]}[params["page"]]
            return page(rows, params["page"], 2)
        with patch(f"{MODEL}.PAGE_SIZE", 2):
            fake, count = self._sync({LIST: answer}, masa=10, tahun=2026)
        self.assertEqual((count, len(fake.calls)), (3, 2))

    def test_sync_stops_at_page_cap(self):
        def answer(params, _body):
            return page([fm_body(f"{params['page']:08d}-0000-4000-8000-000000000000")], params["page"], 1)
        with patch(f"{MODEL}.PAGE_SIZE", 1), patch(f"{MODEL}.MAX_PAGES", 3):
            fake, count = self._sync({LIST: answer})
        self.assertEqual((count, len(fake.calls)), (3, 3))

    def test_sync_keeps_rows_missing_from_pajakmu(self):
        self._sync({LIST: page([fm_body(FM1), fm_body(FM2)])}, masa=10, tahun=2026)
        self._sync({LIST: page([fm_body(FM1)])}, masa=10, tahun=2026)
        self.assertTrue(self.FM.search([("aksatax_id", "=", FM2)]))

    def test_unknown_status_is_kept_as_prepopulated_without_crash(self):
        self._sync({LIST: page([fm_body(FM1, "STATUS_BARU")])}, masa=10, tahun=2026)
        self.assertEqual(self.FM.search([("aksatax_id", "=", FM1)]).state, "prepopulated")

    def test_event_prepopulated_syncs_period(self):
        self.assertIn("faktur_masukan.prepopulated", EVENT_TYPES)
        event = {"id": "evt_1", "type": "faktur_masukan.prepopulated", "object": {"type": "faktur_masukan", "id": "tenant-1"},
                 "data": {"masa": 10, "tahun": 2026, "jumlah": 2, "baru": 2, "batal": 0, "pemicu": "JADWAL"}}
        fake, patcher = self._patch({LIST: page([fm_body(FM1)])})
        with patcher:
            handled = self.connection._process_event(event)
        self.assertTrue(handled)
        self.assertEqual((fake.calls[0]["params"]["masa"], fake.calls[0]["params"]["tahun"]), (10, 2026))
        self.assertTrue(self.FM.search([("aksatax_id", "=", FM1)]))

    def test_old_pajakmu_gives_clear_message(self):
        _fake, patcher = self._patch({})
        with patcher, self.assertRaisesRegex(UserError, "PajakMu versi terbaru"):
            self.FM._sync_period(self.connection, masa=10, tahun=2026)

    @freeze_time("2026-10-25")
    def test_sync_wizard_defaults_to_current_period_and_reports_count(self):
        wizard = self.env["coretax.faktur.masukan.sync.wizard"].create({})
        self.assertEqual((wizard.masa, wizard.tahun), ("10", 2026))
        fake, patcher = self._patch({LIST: page([fm_body(FM1), fm_body(FM2)])})
        with patcher:
            result = wizard.action_sync()
        self.assertEqual(result["tag"], "display_notification")
        self.assertIn("2 faktur masukan", result["params"]["message"])
        self.assertEqual(fake.calls[0]["params"]["masa"], 10)

    def test_company_rule_isolates(self):
        other = self.env["res.company"].create({"name": "Perusahaan Lain"})
        self.FM.sudo().create({"company_id": other.id, "aksatax_id": FM3, "nomor_faktur": "X"})
        mine = self.FM.sudo().create({"company_id": self.connection.company_id.id, "aksatax_id": FM1, "nomor_faktur": "Y"})
        user = self.env["res.users"].create({
            "name": "fm", "login": "fm_user", "company_id": mine.company_id.id, "company_ids": [(6, 0, mine.company_id.ids)],
            "group_ids": [(6, 0, (self.env.ref("coretax_integration.group_coretax_user") | self.env.ref("base.group_user")).ids)]})
        self.assertEqual(self.FM.with_user(user).search([]), mine)
