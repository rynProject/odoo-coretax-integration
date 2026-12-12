import uuid
from datetime import datetime, timedelta, timezone

import requests
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import CoretaxTestCommon, FakeResponse
from .test_spt_tahunan import SPT_ID, tahunan

SIGNER_1 = "5d1f0a10-0000-4000-8000-000000000001"
SIGNER_2 = "5d1f0a10-0000-4000-8000-000000000002"
SIGNERS = [{"id": SIGNER_1, "nama": "Budi Santoso", "jabatan": "Direktur", "bawaan": False},
           {"id": SIGNER_2, "nama": "Sari Dewi", "jabatan": "Direktur Keuangan", "bawaan": True}]
BILLING_ID = "6e2a1b20-0000-4000-8000-000000000001"
DETAIL = f"/spt-tahunan/{SPT_ID}"


def detail(stage="DRAF", **extra):
    """Detail SPT dari PajakMu: daftar SPT ditambah dasar, penandatangan, dan billing."""
    return tahunan(stage, **{"dasar": None, "penandatangan": SIGNERS, "billing": [], **extra})


def route(path, status=200, body=None):
    return {("POST", f"{DETAIL}/{path}"): (status, body or {})}


@tagged("post_install", "-at_install")
class TestSptTahunanKirim(CoretaxTestCommon):
    """SPT Tahunan dari Odoo: keputusan data DJP, kirim ke DJP, cek hasil, dan ID billing PPh Pasal 29."""

    @property
    def Spt(self):
        return self.env["coretax.spt.tahunan"]

    def _spt(self, **vals):
        spt = self.Spt.sudo().create({"company_id": self.connection.company_id.id, "aksatax_id": SPT_ID, "jns_spt": "ICT_RCITR",
                                      "masa_pajak": "0112", "tahun_pajak": 2025, "bulan_awal": 1, "tahun_mulai": 2025,
                                      "stage": "DRAF", "versi_spt": 3, "boleh_edit": True, "kurang_bayar": 1500000, **vals})
        return spt

    def _with_signers(self, spt):
        spt._apply_spt(detail(spt.stage))
        return spt

    def _user(self, *groups):
        return self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Pengguna uji", "login": f"u_{uuid.uuid4().hex[:8]}", "company_id": self.connection.company_id.id,
            "company_ids": [(6, 0, self.connection.company_id.ids)],
            "group_ids" if "group_ids" in self.env["res.users"]._fields else "groups_id":
                [(6, 0, sum((self.env.ref(g) for g in groups), self.env["res.groups"]).ids)]})

    def _plain_user(self):
        return self._user("coretax_integration.group_coretax_user", "base.group_user")

    # ── baca: dasar, penandatangan, billing ───────────────────────────
    def test_detail_fills_base_decision_signers_and_billing(self):
        spt = self._spt()
        dasar = {"status": "SESUAI", "cadanganAda": True, "jumlahIsianCadangan": 7, "keputusanPilihan": "DJP_TERBARU",
                 "keputusanPada": "2026-12-09T03:00:00.000Z"}
        billing = [{"id": BILLING_ID, "kodeBilling": "123456789012345", "jumlah": 1500000, "status": "UNPAID"}]
        spt._apply_spt(tahunan("BAYAR", dasar=dasar, penandatangan=SIGNERS, billing=billing))
        self.assertEqual((spt.cadangan_ada, spt.jumlah_isian_cadangan, spt.keputusan_pilihan), (True, 7, "DJP_TERBARU"))
        self.assertTrue(spt.keputusan_pada)
        self.assertEqual(sorted(spt.signer_ids.mapped("aksatax_id")), sorted([SIGNER_1, SIGNER_2]))
        self.assertEqual(spt.signer_ids.filtered("bawaan").aksatax_id, SIGNER_2)
        self.assertEqual(spt.signer_ids.filtered(lambda s: s.aksatax_id == SIGNER_1).name, "Budi Santoso – Direktur")
        line = spt.billing_ids
        self.assertEqual((line.kode_billing, line.kode_label, line.jumlah, line.status_label), ("123456789012345", "1234 5678 9012 345", 1500000, "Belum dibayar"))
        self.assertTrue(spt.billing_active)

    def test_lines_are_updated_in_place_and_removed_when_gone(self):
        spt = self._spt()
        spt._apply_spt(detail())
        first = spt.signer_ids.filtered(lambda s: s.aksatax_id == SIGNER_1)
        spt._apply_spt(tahunan("DRAF", dasar=None, billing=[],
                               penandatangan=[{"id": SIGNER_1, "nama": "Budi S.", "jabatan": "Direktur", "bawaan": True}]))
        self.assertEqual(spt.signer_ids, first)  # baris yang sama, bukan dibuat ulang
        self.assertEqual((first.name, first.bawaan), ("Budi S. – Direktur", True))
        spt._apply_spt(tahunan("DRAF", dasar=None, billing=[], penandatangan=[]))
        self.assertFalse(spt.signer_ids)

    def test_list_rows_leave_signers_and_billing_alone(self):
        spt = self._spt()
        spt._apply_spt(detail("BAYAR", billing=[{"id": BILLING_ID, "kodeBilling": "123", "jumlah": 5, "status": "PAID"}]))
        spt._apply_spt(tahunan("BAYAR"))  # baris daftar: tanpa dasar, penandatangan, billing
        self.assertEqual((len(spt.signer_ids), len(spt.billing_ids)), (2, 1))

    def test_billing_status_labels(self):
        spt = self._spt()
        rows = [{"id": f"{i}", "kodeBilling": None, "jumlah": 1000, "status": code}
                for i, code in enumerate(("UNPAID", "PAID", "EXPIRED", "FAILED", "PENDING", "ANEH"))]
        spt._apply_spt(detail("BAYAR", billing=rows))
        self.assertEqual(spt.billing_ids.mapped("status_label"), ["Belum dibayar", "Lunas", "Kedaluwarsa", "Gagal dibuat", "Menunggu PJAP", "ANEH"])
        self.assertEqual(spt.billing_ids[0].kode_label, "Belum terbit")
        self.assertTrue(spt.billing_active)  # UNPAID dan PENDING aktif

    def test_unpaid_billing_past_its_deadline_counts_as_expired_without_refresh(self):
        spt = self._spt()
        past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat().replace("+00:00", "Z")
        spt._apply_spt(detail("BAYAR", billing=[{"id": BILLING_ID, "kodeBilling": "123456789012345", "jumlah": 1500000,
                                                 "status": "UNPAID", "kedaluwarsaPada": future}]))
        self.assertTrue(spt.billing_active)
        self.assertEqual(spt.billing_ids.status_label, "Belum dibayar")
        self.assertTrue(spt.billing_ids.kedaluwarsa_pada)
        # Batas bayar lewat tanpa Segarkan: tombol Buat ID billing muncul lagi, status tampil Kedaluwarsa.
        spt._apply_spt(detail("BAYAR", billing=[{"id": BILLING_ID, "kodeBilling": "123456789012345", "jumlah": 1500000,
                                                 "status": "UNPAID", "kedaluwarsaPada": past}]))
        spt.invalidate_recordset() if hasattr(spt, "invalidate_recordset") else spt.invalidate_cache()
        self.assertFalse(spt.billing_active)
        self.assertEqual(spt.billing_ids.status_label, "Kedaluwarsa")
        # PajakMu lama tanpa kedaluwarsaPada: tetap aktif seperti sebelumnya; PENDING tidak ikut kedaluwarsa.
        spt._apply_spt(detail("BAYAR", billing=[{"id": BILLING_ID, "kodeBilling": "123", "jumlah": 5, "status": "UNPAID"},
                                                {"id": "p", "kodeBilling": None, "jumlah": 5, "status": "PENDING", "kedaluwarsaPada": past}]))
        spt.invalidate_recordset() if hasattr(spt, "invalidate_recordset") else spt.invalidate_cache()
        self.assertFalse(spt.billing_ids[0].kedaluwarsa_pada)
        self.assertTrue(spt.billing_active)
        self.assertEqual(spt.billing_ids.mapped("status_label"), ["Belum dibayar", "Menunggu PJAP"])

    def test_can_send_by_stage(self):
        for stage, form_api, base_pending, expected in (
                ("DRAF", True, False, True), ("TOLAK", True, False, True), ("KONSEP_SIAP", True, False, False),
                ("KONSEP_SIAP", False, False, True), ("TERKIRIM", True, False, False), ("BAYAR", True, False, False),
                ("LAPOR", False, False, False), ("DRAF", True, True, False), ("KONSEP_PROSES", False, False, False)):
            with self.subTest(stage=stage, form_api=form_api, base_pending=base_pending):
                spt = self._spt(stage=stage, isian_tersedia=form_api, perlu_keputusan_dasar=base_pending, aksatax_id=uuid.uuid4().hex)
                self.assertEqual(spt.can_send, expected)

    # ── keputusan data DJP ────────────────────────────────────────────
    def test_use_djp_data_posts_choice_and_applies_the_result(self):
        spt = self._spt(perlu_keputusan_dasar=True, boleh_edit=False, alasan_baca_saja="KEPUTUSAN_DASAR")
        dasar = {"status": "DIPERBARUI", "cadanganAda": True, "jumlahIsianCadangan": 12, "keputusanPilihan": "DJP_TERBARU", "keputusanPada": None}
        body = {"spt": detail("DRAF", dasar=dasar, perluKeputusanDasar=False), "hasil": {"isianDibawa": 0, "isianTidakDipakai": 12, "konflik": 0}}
        fake, patcher = self._patch(route("keputusan-dasar", 200, body))
        with patcher:
            result = spt.action_use_djp_data()
        call = fake.calls[0]
        self.assertEqual(call["json"], {"pilihan": "DJP_TERBARU"})
        self.assertTrue(call["headers"].get("Idempotency-Key"))
        self.assertEqual(call["timeout"], 180)
        self.assertEqual((spt.perlu_keputusan_dasar, spt.cadangan_ada, spt.jumlah_isian_cadangan), (False, True, 12))
        self.assertIn("cadangan", result["params"]["message"])
        self.assertEqual(result["params"]["type"], "success")

    def test_keep_my_data_reports_counts_and_conflicts_stay_visible(self):
        spt = self._spt(perlu_keputusan_dasar=True)
        body = {"spt": detail(), "hasil": {"isianDibawa": 30, "isianTidakDipakai": 2, "konflik": 1}}
        fake, patcher = self._patch(route("keputusan-dasar", 200, body))
        with patcher:
            result = spt.action_keep_my_data()
        self.assertEqual(fake.calls[0]["json"], {"pilihan": "ISIAN_SAYA"})
        message = result["params"]["message"]
        self.assertTrue(all(token in message for token in ("30 isian dibawa", "2 tidak dipakai", "1 bentrok")))
        self.assertEqual((result["params"]["type"], result["params"]["sticky"]), ("warning", True))

    def test_decision_only_when_djp_data_changed(self):
        spt = self._spt(perlu_keputusan_dasar=False)
        fake, patcher = self._patch({})
        with patcher, self.assertRaisesRegex(UserError, "tidak sedang menunggu keputusan"):
            spt.action_use_djp_data()
        self.assertEqual(fake.calls, [])

    def test_decision_shows_pajakmu_refusal_and_timeout_hint(self):
        spt = self._spt(perlu_keputusan_dasar=True)
        refusal = (409, {"error": {"code": "SPT_TAHUNAN_TERKUNCI", "message": "SPT ini sudah dikirim ke DJP."}})
        _fake, patcher = self._patch(route("keputusan-dasar", *refusal))
        with patcher, self.assertRaisesRegex(UserError, "sudah dikirim"):
            spt.action_keep_my_data()
        with patch("requests.Session.request", side_effect=requests.Timeout("lambat")), \
                self.assertRaisesRegex(UserError, "mungkin masih berjalan"):
            spt.action_keep_my_data()

    def test_apply_backup(self):
        spt = self._spt(cadangan_ada=True, jumlah_isian_cadangan=12)
        body = {"spt": detail(dasar={"status": "DIPERBARUI", "cadanganAda": True, "jumlahIsianCadangan": 12,
                                     "keputusanPilihan": "DJP_TERBARU", "keputusanPada": None}),
                "hasil": {"isianDibawa": 12, "isianTidakDipakai": 0, "konflik": 0}}
        fake, patcher = self._patch(route("terapkan-cadangan", 200, body))
        with patcher:
            result = spt.action_apply_backup()
        self.assertTrue(fake.calls[0]["headers"].get("Idempotency-Key"))
        self.assertIn("12 isian dibawa", result["params"]["message"])
        self.assertEqual(result["params"]["type"], "success")

    def test_decision_and_backup_keys_are_stable_for_retries(self):
        """Klik ulang sesudah waktu habis memakai kunci yang sama (PajakMu memutar ulang); keputusan berikutnya sesudah
        keputusan yang berhasil mendapat kunci baru walau versi isian tidak berubah (Pertahankan isian tidak menaikkan
        versi, jadi tanpa penghitung PajakMu memutar ulang keputusan lama selama 24 jam)."""
        from ..tools.kunci import db_uuid
        spt = self._spt(perlu_keputusan_dasar=True, cadangan_ada=True)
        base = f"odoo-{db_uuid(self.env)}-spt-tahunan-{SPT_ID}"

        def timeout(_params, _body):
            raise requests.Timeout("lambat")

        keys = []
        for _attempt in range(2):
            fake, patcher = self._patch({("POST", f"{DETAIL}/keputusan-dasar"): timeout})
            with patcher, self.assertRaises(UserError):
                spt.action_keep_my_data()
            keys.append(fake.calls[0]["headers"]["Idempotency-Key"])
        self.assertEqual(keys, [f"{base}-dasar-ISIAN_SAYA-v3-k0"] * 2)
        for expected in (f"{base}-dasar-ISIAN_SAYA-v3-k0", f"{base}-dasar-ISIAN_SAYA-v3-k1"):
            fake, patcher = self._patch(route("keputusan-dasar", 200, {"spt": detail(perluKeputusanDasar=True)}))
            with patcher:
                spt.action_keep_my_data()
            self.assertEqual(fake.calls[0]["headers"]["Idempotency-Key"], expected)
        self.assertEqual(spt.versi_spt, 3)
        spt.write({"cadangan_ada": True})
        fake, patcher = self._patch(route("terapkan-cadangan", 200, {"spt": detail(versiSpt=3)}))
        with patcher:
            spt.action_apply_backup()
        self.assertEqual(fake.calls[0]["headers"]["Idempotency-Key"], f"{base}-cadangan-v3-k2")

    def test_apply_backup_needs_a_backup(self):
        spt = self._spt(cadangan_ada=False)
        with self.assertRaisesRegex(UserError, "Tidak ada isian cadangan"):
            spt.action_apply_backup()

    def test_decisions_and_sending_are_for_administrators(self):
        spt = self._spt(perlu_keputusan_dasar=True, cadangan_ada=True)
        self._with_signers(spt)
        user = self._plain_user()
        for method in ("action_use_djp_data", "action_keep_my_data", "action_apply_backup", "action_open_send", "action_open_billing"):
            with self.subTest(method=method):
                fake, patcher = self._patch({})
                with patcher, self.assertRaisesRegex(UserError, "Administrator Coretax"):
                    getattr(spt.with_user(user), method)()
                self.assertEqual(fake.calls, [])

    # ── buka konfirmasi kirim ─────────────────────────────────────────
    def test_open_send_rereads_the_detail_first(self):
        spt = self._spt(versi_spt=3)
        fake, patcher = self._patch({("GET", DETAIL): (200, {"spt": detail("DRAF", versiSpt=4)})})
        with patcher:
            action = spt.action_open_send()
        self.assertEqual([(c["method"], c["path"]) for c in fake.calls], [("GET", DETAIL)])
        self.assertEqual(spt.versi_spt, 4)
        self.assertEqual((action["res_model"], action["context"]["default_spt_id"], action["target"]), ("coretax.spt.tahunan.send.wizard", spt.id, "new"))

    def test_open_send_explains_why_it_is_blocked(self):
        for stage, extra, pattern in (("TERKIRIM", {}, "sudah dikirim"), ("DRAF", {"perluKeputusanDasar": True}, "Data DJP berubah"),
                                      ("KONSEP_SIAP", {}, "muat data awal"), ("KONSEP_PROSES", {}, "Konsep belum siap")):
            with self.subTest(stage=stage):
                spt = self._spt(stage="DRAF", aksatax_id=uuid.uuid4().hex)
                _fake, patcher = self._patch({("GET", f"/spt-tahunan/{spt.aksatax_id}"): (200, {"spt": detail(stage, id=spt.aksatax_id, **extra)})})
                with patcher, self.assertRaisesRegex(UserError, pattern):
                    spt.action_open_send()

    def test_open_send_needs_a_signer(self):
        spt = self._spt()
        _fake, patcher = self._patch({("GET", DETAIL): (200, {"spt": tahunan("DRAF", dasar=None, penandatangan=[], billing=[])})})
        with patcher, self.assertRaisesRegex(UserError, "penandatangan"):
            spt.action_open_send()

    # ── kirim ke DJP ──────────────────────────────────────────────────
    def _wizard(self, spt, **vals):
        return self.env["coretax.spt.tahunan.send.wizard"].with_context(default_spt_id=spt.id).create({"spt_id": spt.id, **vals})

    def test_send_wizard_defaults_to_the_default_signer(self):
        spt = self._with_signers(self._spt())
        with Form(self.env["coretax.spt.tahunan.send.wizard"].with_context(default_spt_id=spt.id)) as form:
            self.assertEqual(form.signer_id.aksatax_id, SIGNER_2)
            self.assertEqual((form.versi_spt, form.agree, form.confirm_as_is), (3, False, False))
            form.agree = True

    def test_send_posts_signer_version_and_statement_then_applies_the_stage(self):
        spt = self._with_signers(self._spt())
        wizard = self._wizard(spt, agree=True)
        sent = detail("TERKIRIM", submittedAt="2026-12-10T03:00:00.000Z")
        fake, patcher = self._patch(route("kirim", 200, {"spt": sent}))
        with patcher:
            result = wizard.action_send()
        call = fake.calls[0]
        self.assertEqual(call["json"], {"penandatanganId": SIGNER_2, "setuju": True, "versiSpt": 3})
        self.assertEqual(call["headers"]["Idempotency-Key"], f"odoo-spt-tahunan-kirim-{wizard.token}")
        self.assertEqual(call["timeout"], 200)
        self.assertEqual(spt.stage, "TERKIRIM")
        self.assertTrue(spt.submitted_at)
        self.assertEqual(result["params"]["type"], "success")
        self.assertIn("Cek hasil DJP", result["params"]["message"])

    def test_send_uses_the_chosen_signer(self):
        spt = self._with_signers(self._spt())
        first = spt.signer_ids.filtered(lambda s: s.aksatax_id == SIGNER_1)
        wizard = self._wizard(spt, agree=True, signer_id=first.id)
        fake, patcher = self._patch(route("kirim", 200, {"spt": detail("TERKIRIM")}))
        with patcher:
            wizard.action_send()
        self.assertEqual(fake.calls[0]["json"]["penandatanganId"], SIGNER_1)

    def test_send_needs_the_statement_and_a_signer_of_this_spt(self):
        spt = self._with_signers(self._spt())
        other = self._with_signers(self._spt(aksatax_id=uuid.uuid4().hex))
        fake, patcher = self._patch({})
        with patcher:
            with self.assertRaisesRegex(UserError, "tidak bisa ditarik kembali"):
                self._wizard(spt, agree=False).action_send()
            with self.assertRaisesRegex(UserError, "dari daftar SPT ini"):
                self._wizard(spt, agree=True, signer_id=other.signer_ids[0].id).action_send()
        self.assertEqual(fake.calls, [])

    def test_send_is_blocked_when_the_state_changed_since_the_dialog_opened(self):
        spt = self._with_signers(self._spt())
        wizard = self._wizard(spt, agree=True)
        spt.write({"stage": "TERKIRIM"})
        fake, patcher = self._patch({})
        with patcher, self.assertRaisesRegex(UserError, "sudah dikirim"):
            wizard.action_send()
        self.assertEqual(fake.calls, [])

    def test_send_by_a_plain_user_is_refused(self):
        spt = self._with_signers(self._spt())
        wizard = self._wizard(spt, agree=True)
        fake, patcher = self._patch({})
        # Ditolak oleh ACL wizard (AccessError) atau pemeriksaan grup (UserError): keduanya UserError.
        with patcher, self.assertRaises(UserError):
            wizard.with_user(self._plain_user()).action_send()
        self.assertEqual(fake.calls, [])

    def test_direct_send_needs_confirmation_and_sends_the_payment_choice(self):
        spt = self._with_signers(self._spt(stage="KONSEP_SIAP", isian_tersedia=False, versi_spt=0))
        spt.write({"isian_tersedia": False})
        wizard = self._wizard(spt, agree=True, pay_method="billing")
        fake, patcher = self._patch(route("kirim", 200, {"spt": detail("TERKIRIM", isianTersedia=False)}))
        with patcher:
            with self.assertRaisesRegex(UserError, "konsep DJP apa adanya"):
                wizard.action_send()
            self.assertEqual(fake.calls, [])
            wizard.confirm_as_is = True
            wizard.action_send()
        self.assertEqual(fake.calls[0]["json"], {"penandatanganId": SIGNER_2, "setuju": True, "kirimKonsepApaAdanya": True,
                                                  "bayarDenganDeposit": False})

    def test_direct_send_pays_from_deposit_by_default_and_not_when_nothing_is_due(self):
        spt = self._with_signers(self._spt(stage="KONSEP_SIAP", versi_spt=0))
        spt.write({"isian_tersedia": False})
        wizard = self._wizard(spt, agree=True, confirm_as_is=True)
        self.assertEqual(wizard._payload()["bayarDenganDeposit"], True)
        spt.write({"kurang_bayar": 0})
        self.assertNotIn("bayarDenganDeposit", wizard._payload())

    def test_expired_authorization_asks_for_confirmation_then_sends_again(self):
        spt = self._with_signers(self._spt())
        wizard = self._wizard(spt, agree=True)
        expired = (422, {"error": {"code": "PENANDATANGAN_MASA_BERLAKU", "message": "Kode Otorisasi Budi habis 1 Des 2026."}})
        _fake, patcher = self._patch(route("kirim", *expired))
        with patcher:
            action = wizard.action_send()
        self.assertEqual((action["res_model"], action["res_id"], action["target"]), (wizard._name, wizard.id, "new"))
        self.assertIn("Kode Otorisasi", wizard.expired_note)
        self.assertEqual(spt.stage, "DRAF")
        wizard.renew_expired = True
        fake, patcher = self._patch(route("kirim", 200, {"spt": detail("TERKIRIM")}))
        with patcher:
            wizard.action_send()
        self.assertEqual(fake.calls[0]["json"]["lanjutkanMasaBerlaku"], True)
        self.assertEqual(spt.stage, "TERKIRIM")

    def test_incomplete_spt_lists_the_failed_checks(self):
        spt = self._with_signers(self._spt())
        wizard = self._wizard(spt, agree=True)
        refusal = (422, {"error": {"code": "SPT_TAHUNAN_BELUM_LENGKAP", "message": "SPT belum bisa dikirim. Lengkapi butir pemeriksaan yang belum lolos.",
                                   "details": [{"id": "wajib:L1", "label": "Lampiran I terisi", "status": "gagal", "detail": "3 kolom wajib kosong."},
                                               {"id": "tersimpan", "label": "Perubahan tersimpan", "status": "gagal"}]}})
        _fake, patcher = self._patch(route("kirim", *refusal))
        with patcher:
            result = wizard.action_send()
        message = result["params"]["message"]
        self.assertEqual((result["params"]["type"], result["params"]["sticky"]), ("danger", True))
        self.assertIn("belum bisa dikirim", message)
        self.assertIn("• Lampiran I terisi: 3 kolom wajib kosong.", message)
        self.assertIn("• Perubahan tersimpan", message)
        self.assertEqual(spt.stage, "DRAF")

    def test_stale_version_is_shown_as_pajakmu_says_it(self):
        spt = self._with_signers(self._spt())
        refusal = (409, {"error": {"code": "VERSI_BERUBAH", "message": "SPT ini sudah diubah di sesi lain. Muat ulang data terbaru, lalu simpan lagi."}})
        _fake, patcher = self._patch(route("kirim", *refusal))
        with patcher:
            result = self._wizard(spt, agree=True).action_send()
        self.assertIn("diubah di sesi lain", result["params"]["message"])

    def test_send_timeout_says_it_may_have_arrived_and_resending_is_safe(self):
        spt = self._with_signers(self._spt())
        wizard = self._wizard(spt, agree=True)
        with patch("requests.Session.request", side_effect=requests.Timeout("lambat")), \
                self.assertRaisesRegex(UserError, "mungkin sudah sampai ke DJP"):
            wizard.action_send()
        self.assertEqual(spt.stage, "DRAF")

    def test_send_refused_by_pajakmu_rereads_the_spt_and_explains_the_next_step(self):
        """PajakMu menolak kiriman (409/422): SPT dibaca ulang dan disimpan (tombol keputusan data DJP muncul), lalu
        notifikasi, bukan galat yang membatalkan pembaruan status."""
        spt = self._with_signers(self._spt())
        wizard = self._wizard(spt, agree=True)
        refusal = (409, {"error": {"code": "KEPUTUSAN_DASAR_BELUM",
                                   "message": "Data dari DJP berubah. Pilih sumber data sebelum menyimpan."}})
        fake, patcher = self._patch({**route("kirim", *refusal),
                                     ("GET", DETAIL): (200, {"spt": detail(perluKeputusanDasar=True)})})
        with patcher:
            result = wizard.action_send()
        self.assertIn(("GET", DETAIL), [(c["method"], c["path"]) for c in fake.calls])
        self.assertTrue(spt.perlu_keputusan_dasar)
        self.assertEqual((result["params"]["type"], result["params"]["sticky"]), ("danger", True))
        self.assertIn("Data dari DJP berubah", result["params"]["message"])
        self.assertIn("Pakai data DJP terbaru", result["params"]["message"])

    def test_send_never_carries_nik_or_passphrase(self):
        self.assertFalse([f for f in self.env["coretax.spt.tahunan.signer"]._fields if "nik" in f or "passphrase" in f])
        self.assertFalse([f for f in self.Spt._fields if "nik" in f or "passphrase" in f])
        wizard_fields = self.env["coretax.spt.tahunan.send.wizard"]._fields
        self.assertFalse([f for f in wizard_fields if "nik" in f or "passphrase" in f])

    def test_old_pajakmu_without_the_send_route(self):
        spt = self._with_signers(self._spt())
        _fake, patcher = self._patch({})
        with patcher, self.assertRaisesRegex(UserError, "PajakMu versi terbaru"):
            self._wizard(spt, agree=True).action_send()

    # ── cek hasil ─────────────────────────────────────────────────────
    def _check(self, before, answer_stage, **extra):
        spt = self._spt(stage=before, aksatax_id=uuid.uuid4().hex)
        path = f"/spt-tahunan/{spt.aksatax_id}/cek-hasil"
        fake, patcher = self._patch({("POST", path): (200, {"spt": detail(answer_stage, id=spt.aksatax_id, **extra)})})
        with patcher:
            result = spt.action_check_result()
        return spt, fake, result

    def test_check_result_reported(self):
        spt, fake, result = self._check("TERKIRIM", "LAPOR", ntte="NTTE-9", adaBpe=True)
        self.assertTrue(fake.calls[0]["headers"].get("Idempotency-Key"))
        self.assertEqual((spt.stage, spt.ntte, spt.ada_bpe), ("LAPOR", "NTTE-9", True))
        self.assertIn("dilaporkan", result["params"]["message"])
        self.assertEqual(result["params"]["type"], "success")

    def test_check_result_waiting_for_payment_before_and_after_paying(self):
        spt, _fake, result = self._check("TERKIRIM", "BAYAR")
        self.assertIn("diterima DJP", result["params"]["message"])
        spt, _fake, result = self._check("BAYAR", "BAYAR")
        self.assertIn("Pembayaran belum tercatat", result["params"]["message"])
        self.assertEqual(result["params"]["type"], "warning")

    def test_check_result_rejected_keeps_the_djp_message_on_screen(self):
        spt, _fake, result = self._check("TERKIRIM", "TOLAK", pesan="NPWP penandatangan tidak cocok")
        self.assertEqual((spt.stage, result["params"]["type"], result["params"]["sticky"]), ("TOLAK", "danger", True))
        self.assertIn("NPWP penandatangan tidak cocok", result["params"]["message"])

    def test_check_result_still_processing(self):
        _spt, _fake, result = self._check("TERKIRIM", "TERKIRIM")
        self.assertIn("masih memproses", result["params"]["message"])

    def test_check_result_only_after_sending(self):
        spt = self._spt(stage="DRAF")
        with self.assertRaisesRegex(UserError, "sudah dikirim"):
            spt.action_check_result()

    # ── ID billing ────────────────────────────────────────────────────
    def test_open_billing_needs_a_spt_waiting_for_payment(self):
        spt = self._spt(stage="DRAF")
        _fake, patcher = self._patch({("GET", DETAIL): (200, {"spt": detail("DRAF")})})
        with patcher, self.assertRaisesRegex(UserError, "menunggu pembayaran"):
            spt.action_open_billing()

    def test_open_billing_refuses_a_second_billing_while_one_is_active_or_paid(self):
        spt = self._spt(stage="BAYAR")
        active = {"id": BILLING_ID, "kodeBilling": "123456789012345", "jumlah": 1500000, "status": "UNPAID"}
        _fake, patcher = self._patch({("GET", DETAIL): (200, {"spt": detail("BAYAR", billing=[active])})})
        with patcher, self.assertRaisesRegex(UserError, "1234 5678 9012 345"):
            spt.action_open_billing()
        paid = {**active, "status": "PAID"}
        _fake, patcher = self._patch({("GET", DETAIL): (200, {"spt": detail("BAYAR", billing=[paid])})})
        with patcher, self.assertRaisesRegex(UserError, "sudah dibayar"):
            spt.action_open_billing()

    def test_open_billing_allows_a_new_one_after_expiry(self):
        spt = self._spt(stage="BAYAR")
        expired = {"id": BILLING_ID, "kodeBilling": "123456789012345", "jumlah": 1500000, "status": "EXPIRED"}
        _fake, patcher = self._patch({("GET", DETAIL): (200, {"spt": detail("BAYAR", billing=[expired])})})
        with patcher:
            action = spt.action_open_billing()
        self.assertEqual(action["res_model"], "coretax.spt.tahunan.billing.wizard")

    def test_billing_wizard_defaults_to_the_amount_due_and_posts_whole_rupiah(self):
        spt = self._spt(stage="BAYAR", kurang_bayar=1500000)
        with Form(self.env["coretax.spt.tahunan.billing.wizard"].with_context(default_spt_id=spt.id)) as form:
            self.assertEqual(form.jumlah, 1500000)
            form.jumlah = 1250000
        wizard = self.env["coretax.spt.tahunan.billing.wizard"].search([("spt_id", "=", spt.id)], limit=1)
        issued = [{"id": BILLING_ID, "kodeBilling": "123456789012345", "jumlah": 1250000, "status": "UNPAID"}]
        fake, patcher = self._patch(route("billing", 200, {"spt": detail("BAYAR", billing=issued)}))
        with patcher:
            result = wizard.action_create()
        call = fake.calls[0]
        self.assertEqual(call["json"], {"jumlah": 1250000})
        self.assertEqual(call["headers"]["Idempotency-Key"], f"odoo-spt-tahunan-billing-{wizard.token}")
        self.assertIn("1234 5678 9012 345", result["params"]["message"])
        self.assertEqual(spt.billing_ids.kode_billing, "123456789012345")
        self.assertTrue(spt.billing_active)

    def test_billing_wizard_rejects_small_amounts_and_wrong_stage(self):
        spt = self._spt(stage="BAYAR")
        wizard = self.env["coretax.spt.tahunan.billing.wizard"].create({"spt_id": spt.id, "jumlah": 900})
        fake, patcher = self._patch({})
        with patcher:
            with self.assertRaisesRegex(UserError, "minimal Rp 1.000"):
                wizard.action_create()
            spt.write({"stage": "LAPOR"})
            wizard.jumlah = 1500000
            with self.assertRaisesRegex(UserError, "menunggu pembayaran"):
                wizard.action_create()
        self.assertEqual(fake.calls, [])

    def test_billing_wizard_shows_pajakmu_refusal(self):
        spt = self._spt(stage="BAYAR")
        wizard = self.env["coretax.spt.tahunan.billing.wizard"].create({"spt_id": spt.id, "jumlah": 1500000})
        refusal = (409, {"error": {"code": "DUPLICATE_ACTIVE", "message": "Sudah ada ID billing aktif untuk setoran ini."}})
        _fake, patcher = self._patch(route("billing", *refusal))
        with patcher, self.assertRaisesRegex(UserError, "Sudah ada ID billing aktif"):
            wizard.action_create()

    def test_billing_pending_at_pjap_points_to_refresh(self):
        spt = self._spt(stage="BAYAR")
        wizard = self.env["coretax.spt.tahunan.billing.wizard"].create({"spt_id": spt.id, "jumlah": 1500000})
        pending = [{"id": BILLING_ID, "kodeBilling": None, "jumlah": 1500000, "status": "PENDING"}]
        _fake, patcher = self._patch(route("billing", 200, {"spt": detail("BAYAR", billing=pending)}))
        with patcher:
            result = wizard.action_create()
        self.assertIn("Segarkan", result["params"]["message"])

    def test_download_billing_pdf(self):
        spt = self._spt(stage="BAYAR")
        pdf = FakeResponse(200, raw=b"%PDF-1.4 billing", headers={"Content-Type": "application/pdf"})
        fake, patcher = self._patch({("GET", f"{DETAIL}/dokumen/billing"): pdf})
        with patcher:
            action = spt.action_download_billing()
        self.assertEqual(action["type"], "ir.actions.act_url")
        attachment = self.env["ir.attachment"].search([("res_model", "=", "coretax.spt.tahunan"), ("res_id", "=", spt.id)])
        self.assertTrue(attachment.name.startswith("Billing"))

    def test_download_billing_before_djp_issued_it(self):
        spt = self._spt(stage="BAYAR")
        refusal = (409, {"error": {"code": "DOKUMEN_BELUM_ADA", "message": "Billing SPT belum tersedia dari DJP."}})
        _fake, patcher = self._patch({("GET", f"{DETAIL}/dokumen/billing"): refusal})
        with patcher, self.assertRaisesRegex(UserError, "belum tersedia dari DJP"):
            spt.action_download_billing()

    # ── formulir ──────────────────────────────────────────────────────
    def _buttons(self, spt, user=None):
        record = spt.with_user(user) if user else spt
        arch = record.get_view(view_type="form")["arch"]
        import re
        return set(re.findall(r'<button name="(\w+)"', arch))

    def test_buttons_follow_the_stage_and_the_role(self):
        spt = self._spt()
        names = self._buttons(spt)
        for name in ("action_open_send", "action_use_djp_data", "action_keep_my_data", "action_apply_backup", "action_open_billing",
                     "action_check_result", "action_download_billing"):
            self.assertIn(name, names)
        user = self._plain_user()
        plain = self._buttons(spt, user)
        for name in ("action_open_send", "action_use_djp_data", "action_keep_my_data", "action_apply_backup", "action_open_billing"):
            self.assertNotIn(name, plain)
        self.assertIn("action_check_result", plain)

    def test_form_shows_signers_and_billing_read_only(self):
        spt = self._spt(stage="BAYAR")
        spt._apply_spt(detail("BAYAR", billing=[{"id": BILLING_ID, "kodeBilling": "123456789012345", "jumlah": 1500000, "status": "UNPAID"}]))
        with Form(spt) as form:
            self.assertEqual(len(form.billing_ids), 1)
            self.assertEqual(len(form.signer_ids), 2)
            self.assertTrue(form.billing_active)

    # ── audit 10 Des 2026: PajakMu lama, konfirmasi per penandatangan, IDEMPOTENCY_CONFLICT ──

    def test_open_send_with_old_pajakmu_detail_without_signers(self):
        spt = self._spt()
        old = tahunan("DRAF")  # PajakMu lama: detail tanpa kunci penandatangan
        _fake, patcher = self._patch({("GET", DETAIL): (200, {"spt": old})})
        with patcher, self.assertRaisesRegex(UserError, "PajakMu versi terbaru"):
            spt.action_open_send()

    def test_changing_signer_drops_the_expired_confirmation(self):
        spt = self._with_signers(self._spt())
        wizard = self._wizard(spt, agree=True, expired_note="Kode Otorisasi Sari habis.", renew_expired=True)
        with Form(wizard) as form:
            form.signer_id = spt.signer_ids.filtered(lambda s: s.aksatax_id == SIGNER_1)
            self.assertFalse(form.renew_expired)
            self.assertFalse(form.expired_note)
        self.assertFalse(wizard.renew_expired)
        self.assertNotIn("lanjutkanMasaBerlaku", wizard._payload())

    def test_idempotency_conflict_asks_to_refresh_first(self):
        """409 IDEMPOTENCY_* bukan penolakan isi SPT: pesan ramah, bukan "ditolak PajakMu" (kirim sebelumnya mungkin
        sudah atau masih diproses)."""
        spt = self._with_signers(self._spt())
        conflict = (409, {"error": {"code": "IDEMPOTENCY_CONFLICT", "message": "Idempotency-Key sudah dipakai untuk isi permintaan yang berbeda"}})
        _fake, patcher = self._patch(route("kirim", *conflict))
        with patcher, self.assertRaisesRegex(UserError, "Segarkan SPT"):
            self._wizard(spt, agree=True).action_send()

    def test_send_still_in_progress_is_not_reported_as_refused(self):
        """Kirim ulang selagi kiriman sebelumnya (habis waktu) masih berjalan: 409 IDEMPOTENCY_IN_PROGRESS bukan
        penolakan; pengguna diminta menunggu, SPT tidak dibaca ulang sebagai "ditolak"."""
        spt = self._with_signers(self._spt())
        busy = (409, {"error": {"code": "IDEMPOTENCY_IN_PROGRESS",
                                "message": "Permintaan dengan Idempotency-Key ini masih diproses; coba lagi sebentar lagi"}})
        fake, patcher = self._patch({**route("kirim", *busy), ("GET", DETAIL): (200, {"spt": detail()})})
        with patcher, self.assertRaisesRegex(UserError, "masih diproses"):
            self._wizard(spt, agree=True).action_send()
        self.assertNotIn(("GET", DETAIL), [(c["method"], c["path"]) for c in fake.calls])
