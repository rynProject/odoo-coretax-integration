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

    def test_sync_tells_when_the_page_cap_cut_the_list(self):
        def answer(params, _body):
            return page([fm_body(f"{params['page']:08d}-0000-4000-8000-000000000000")], params["page"], 1)
        with patch(f"{MODEL}.PAGE_SIZE", 1), patch(f"{MODEL}.MAX_PAGES", 3):
            _fake, cut = self._sync({LIST: answer})
        self.assertEqual((cut, cut.truncated), (3, True))
        _fake, whole = self._sync({LIST: page([fm_body(FM1)])}, masa=10, tahun=2026)
        self.assertEqual((whole, whole.truncated), (1, False))

    def test_sync_wizard_warns_when_the_list_was_cut(self):
        def answer(params, _body):
            return page([fm_body(f"{params['page']:08d}-0000-4000-8000-000000000000")], params["page"], 1)
        wizard = self.env["coretax.faktur.masukan.sync.wizard"].create({"tahun": 0})
        fake, patcher = self._patch({LIST: answer})
        with patcher, patch(f"{MODEL}.PAGE_SIZE", 1), patch(f"{MODEL}.MAX_PAGES", 2):
            result = wizard.action_sync()
        self.assertEqual((result["params"]["type"], result["params"]["sticky"]), ("warning", True))
        self.assertIn("2", result["params"]["message"])
        self.assertIn("per masa", result["params"]["message"])

    def test_sync_wizard_is_plain_success_when_whole(self):
        wizard = self.env["coretax.faktur.masukan.sync.wizard"].create({"masa": "10", "tahun": 2026})
        _fake, patcher = self._patch({LIST: page([fm_body(FM1)])})
        with patcher:
            result = wizard.action_sync()
        self.assertEqual((result["params"]["type"], result["params"].get("sticky", False)), ("success", False))

    def test_decision_wizard_warns_that_decisions_cannot_be_withdrawn(self):
        arch = self.env["coretax.faktur.masukan.decision.wizard"].get_view(view_type="form")["arch"].lower()
        self.assertIn("tidak bisa ditarik kembali", arch)
        self.assertIn("tidak valid bersifat final", arch)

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
            "groups_id": [(6, 0, (self.env.ref("coretax_integration.group_coretax_user") | self.env.ref("base.group_user")).ids)]})
        self.assertEqual(self.FM.with_user(user).search([]), mine)


KREDIT = ("POST", "/faktur-masukan/kredit")
TIDAK = ("POST", "/faktur-masukan/tidak-dikreditkan")
INVALID = ("POST", "/faktur-masukan/tidak-valid")


def ok(updated=1, skipped=None, pembetulan=None):
    return (202, {"updated": updated, "skipped": skipped or [], "pembetulan": pembetulan or []})


@tagged("post_install", "-at_install")
class TestFakturMasukanKeputusan(CoretaxTestCommon):
    """Keputusan pengkreditan dari Odoo: kreditkan, tidak dikreditkan, tidak valid; hasil dibaca ulang dari PajakMu."""

    @property
    def FM(self):
        return self.env["coretax.faktur.masukan"]

    def _rows(self, *states):
        ids = (FM1, FM2, FM3)
        return self.FM.sudo().create([
            {"company_id": self.connection.company_id.id, "aksatax_id": ids[i], "nomor_faktur": f"N{i}", "state": state,
             "masa_pajak": 10, "tahun_pajak": 2026} for i, state in enumerate(states)])

    def _wizard(self, mode, rows, **vals):
        return self.env["coretax.faktur.masukan.decision.wizard"].create(
            {"mode": mode, "masukan_ids": [(6, 0, rows.ids)], **vals})

    def _confirm(self, wizard, routes):
        fake, patcher = self._patch({LIST: page([]), **routes})
        with patcher:
            result = wizard.action_confirm()
        return fake, result

    def test_credit_sends_ids_and_period_then_resyncs(self):
        rows = self._rows("prepopulated", "prepopulated")
        wizard = self._wizard("kredit", rows, masa_kredit="10", tahun_kredit=2026)
        fake, result = self._confirm(wizard, {KREDIT: ok(2), LIST: page([
            fm_body(FM1, "DIKREDITKAN", masaKredit=10, tahunKredit=2026), fm_body(FM2, "DIKREDITKAN", masaKredit=10, tahunKredit=2026)])})
        post = next(c for c in fake.calls if c["method"] == "POST")
        self.assertEqual(post["json"], {"ids": [FM1, FM2], "masaKredit": 10, "tahunKredit": 2026})
        self.assertTrue(post["headers"].get("Idempotency-Key"))
        get = next(c for c in fake.calls if c["method"] == "GET")
        self.assertEqual((get["params"]["masa"], get["params"]["tahun"]), (10, 2026))
        self.assertEqual(rows.mapped("state"), ["dikreditkan", "dikreditkan"])
        self.assertEqual(result["params"]["type"], "success")
        self.assertIn("2 faktur masukan", result["params"]["message"])

    def test_skipped_rows_are_reported_not_counted_as_done(self):
        rows = self._rows("prepopulated", "prepopulated")
        skipped = [{"id": FM2, "nomorFaktur": "N1", "alasan": "Masih diproses ke DJP"}]
        _fake, result = self._confirm(self._wizard("kredit", rows, masa_kredit="10", tahun_kredit=2026), {KREDIT: ok(1, skipped)})
        self.assertEqual(result["params"]["type"], "warning")
        self.assertIn("1 faktur masukan", result["params"]["message"])
        self.assertIn("N1: Masih diproses ke DJP", result["params"]["message"])

    def test_pembetulan_notice(self):
        rows = self._rows("prepopulated")
        rows.sudo().write({"masa_pajak": 9})  # masa kredit 9 tidak boleh sebelum masa faktur
        pembetulan = [{"id": FM1, "nomorFaktur": "N0", "menunggu": {"masa": 9, "tahun": 2026}, "dilepas": None, "dipulihkan": False}]
        _fake, result = self._confirm(self._wizard("kredit", rows, masa_kredit="9", tahun_kredit=2026), {KREDIT: ok(1, None, pembetulan)})
        self.assertEqual(result["params"]["type"], "warning")
        self.assertIn("pembetulan SPT Masa PPN", result["params"]["message"])

    def test_default_period_comes_from_first_row(self):
        rows = self._rows("prepopulated")
        rows.sudo().write({"masa_pajak": 7, "tahun_pajak": 2026})
        wizard = self.env["coretax.faktur.masukan.decision.wizard"].with_context(
            default_mode="kredit", default_masukan_ids=[(6, 0, rows.ids)]).create({})
        self.assertEqual((wizard.masa_kredit, wizard.tahun_kredit), ("7", 2026))

    def test_uncredit_requires_reason_of_three_characters(self):
        rows = self._rows("prepopulated")
        fake, patcher = self._patch({TIDAK: ok()})
        with patcher, self.assertRaisesRegex(UserError, "Alasan"):
            self._wizard("tidak", rows, alasan="ab").action_confirm()
        self.assertFalse(fake.calls)

    def test_uncredit_sends_reason(self):
        rows = self._rows("prepopulated")
        fake, _result = self._confirm(self._wizard("tidak", rows, alasan="Bukan untuk kegiatan usaha"), {TIDAK: ok()})
        post = next(c for c in fake.calls if c["method"] == "POST")
        self.assertEqual(post["json"], {"ids": [FM1], "alasan": "Bukan untuk kegiatan usaha"})

    def test_invalid_requires_reason_and_ten_character_note(self):
        rows = self._rows("prepopulated")
        fake, patcher = self._patch({INVALID: ok()})
        with patcher:
            with self.assertRaisesRegex(UserError, "Alasan"):
                self._wizard("invalid", rows, keterangan="Tidak ada transaksi sama sekali").action_confirm()
            with self.assertRaisesRegex(UserError, "10 karakter"):
                self._wizard("invalid", rows, alasan_invalid="Tidak ada transaksi (faktur fiktif)", keterangan="singkat").action_confirm()
        self.assertFalse(fake.calls)

    def test_invalid_sends_payload(self):
        rows = self._rows("prepopulated")
        wizard = self._wizard("invalid", rows, alasan_invalid="Transaksi tidak sesuai faktur (TBTS)", keterangan="Barang tidak pernah diterima")
        fake, _result = self._confirm(wizard, {INVALID: ok()})
        post = next(c for c in fake.calls if c["method"] == "POST")
        self.assertEqual(post["json"], {"ids": [FM1], "alasan": "Transaksi tidak sesuai faktur (TBTS)",
                                        "keterangan": "Barang tidak pernah diterima"})

    def test_void_rows_are_not_sent(self):
        rows = self._rows("prepopulated", "batal")
        fake, _result = self._confirm(self._wizard("kredit", rows, masa_kredit="10", tahun_kredit=2026), {KREDIT: ok()})
        post = next(c for c in fake.calls if c["method"] == "POST")
        self.assertEqual(post["json"]["ids"], [FM1])
        only_void = rows.filtered(lambda r: r.state == "batal")
        _fake, patcher = self._patch({KREDIT: ok()})
        with patcher, self.assertRaisesRegex(UserError, "tidak bisa diputuskan"):
            self._wizard("kredit", only_void, masa_kredit="10", tahun_kredit=2026).action_confirm()

    def test_list_buttons_open_wizard_with_mode(self):
        rows = self._rows("prepopulated")
        for method, mode in (("action_decide_kredit", "kredit"), ("action_decide_tidak", "tidak"), ("action_decide_invalid", "invalid")):
            action = getattr(rows, method)()
            self.assertEqual(action["res_model"], "coretax.faktur.masukan.decision.wizard")
            self.assertEqual(action["context"]["default_mode"], mode)
            self.assertEqual(action["context"]["default_masukan_ids"], [(6, 0, rows.ids)])

    def test_api_error_is_shown_and_nothing_is_resynced(self):
        rows = self._rows("prepopulated")
        denied = (403, {"error": {"code": "FORBIDDEN", "message": "Scope faktur:kredit tidak dimiliki"}})
        fake, patcher = self._patch({KREDIT: denied})
        with patcher, self.assertRaises(UserError):
            self._wizard("kredit", rows, masa_kredit="10", tahun_kredit=2026).action_confirm()
        self.assertEqual([c["method"] for c in fake.calls], ["POST"])

    def test_credit_period_outside_three_masa_is_refused_before_pajakmu(self):
        rows = self._rows("prepopulated", "prepopulated", "prepopulated")
        rows[1].sudo().write({"masa_pajak": 6})   # 10/2026 - 6/2026 = 4 masa
        rows[2].sudo().write({"masa_pajak": 12})  # 10/2026 sebelum 12/2026
        fake, patcher = self._patch({KREDIT: ok(3)})
        with patcher, self.assertRaises(UserError) as caught:
            self._wizard("kredit", rows, masa_kredit="10", tahun_kredit=2026).action_confirm()
        message = str(caught.exception)
        self.assertIn("N1", message)
        self.assertIn("melewati batas 3 masa", message)
        self.assertIn("N2", message)
        self.assertIn("tidak boleh sebelum masa faktur", message)
        self.assertNotIn("N0", message)
        self.assertFalse(fake.calls)

    def test_credit_period_counts_masa_across_the_year(self):
        rows = self._rows("prepopulated")  # masa 10/2026: 1/2027 = 3 masa sesudahnya, masih boleh
        fake, _result = self._confirm(self._wizard("kredit", rows, masa_kredit="1", tahun_kredit=2027), {KREDIT: ok()})
        post = next(c for c in fake.calls if c["method"] == "POST")
        self.assertEqual((post["json"]["masaKredit"], post["json"]["tahunKredit"]), (1, 2027))
        _fake, patcher = self._patch({KREDIT: ok()})
        with patcher, self.assertRaisesRegex(UserError, "melewati batas 3 masa"):
            self._wizard("kredit", rows, masa_kredit="2", tahun_kredit=2027).action_confirm()

    def test_selection_across_companies_uses_each_company_connection(self):
        other = self.env["res.company"].create({"name": "Perusahaan Lain"})
        self.env["coretax.connection"].create({"company_id": other.id, "base_url": "https://aksatax.test",
                                               "api_key": "ak_test_" + "y" * 32})
        mine = self._rows("prepopulated")
        theirs = self.FM.sudo().create({"company_id": other.id, "aksatax_id": FM3, "nomor_faktur": "L0",
                                        "state": "prepopulated", "masa_pajak": 9, "tahun_pajak": 2026})
        fake, result = self._confirm(self._wizard("kredit", mine | theirs, masa_kredit="10", tahun_kredit=2026),
                                     {KREDIT: ok(1)})
        key = {"Bearer ak_test_" + "x" * 32: "mine", "Bearer ak_test_" + "y" * 32: "theirs"}
        posts = {key[c["headers"]["Authorization"]]: c["json"]["ids"] for c in fake.calls if c["method"] == "POST"}
        self.assertEqual(posts, {"mine": [FM1], "theirs": [FM3]})
        resyncs = sorted((key[c["headers"]["Authorization"]], c["params"]["masa"])
                         for c in fake.calls if c["method"] == "GET")
        self.assertEqual(resyncs, [("mine", 10), ("theirs", 9)])
        self.assertIn("2 faktur masukan", result["params"]["message"])

    def test_missing_connection_is_explained(self):
        rows = self._rows("prepopulated")
        wizard = self._wizard("kredit", rows, masa_kredit="10", tahun_kredit=2026)
        self.connection.unlink()
        with self.assertRaisesRegex(UserError, "Koneksi PajakMu"):
            wizard.action_confirm()
