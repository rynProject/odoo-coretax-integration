from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import CP_ID, FAKTUR_ID, CoretaxTestCommon, faktur_body

NEW_ID = "00000000-0000-4000-8000-0000000000b2"
OLD_NUMBER = "0400260000000001"
NEW_NUMBER = "0400260000000002"


@tagged("post_install", "-at_install", "post_install_l10n")
class TestPenggantian(CoretaxTestCommon):
    """Tanda status penggantian e-Faktur: dibuka, diproses DJP, selesai, ditolak."""

    def _approved_with_number(self):
        move = self._invoice()
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        _fake, patcher = self._patch({
            ("POST", "/faktur"): (201, faktur_body()),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
        faktur.write({"state": "approved", "aksatax_id": FAKTUR_ID, "nomor_faktur": OLD_NUMBER})
        return move, faktur

    def _routes(self, status="SUBMITTED", extra=None):
        return {
            ("POST", "/faktur"): (201, faktur_body(id=NEW_ID)),
            ("POST", f"/faktur/{NEW_ID}/kirim"): (202, {"id": NEW_ID, "status": status}),
            ("GET", f"/faktur/{NEW_ID}"): (200, faktur_body("APPROVED", id=NEW_ID, nomorFaktur=NEW_NUMBER)),
            **(extra or {}),
        }

    def _run_send_cron(self):
        # cron kirim otomatis menyimpan per faktur lewat ir.cron._commit_progress; commit dilarang di dalam uji
        with patch.object(type(self.env["ir.cron"]), "_commit_progress", return_value=float("inf")):
            self.env["account.move"]._cron_coretax_send_queued()

    def _event(self, kind, status, seq):
        return {"id": f"evt_{seq}", "sequence": seq, "type": kind,
                "object": {"type": "faktur", "id": NEW_ID}, "data": {"id": NEW_ID, "status": status}}

    def _replacement_sent(self):
        """Faktur asli disetujui, penggantian dibuka, faktur diperbaiki dan pengganti sudah dikirim (submitted)."""
        move, old = self._approved_with_number()
        old.action_request_replacement()
        move.button_draft()
        move.action_post()
        _fake, patcher = self._patch(self._routes())
        with patcher:
            new = move._coretax_create_faktur(mode="send", connection=self.connection)
        return move, old, new

    def test_state_open_after_request(self):
        _move, old = self._approved_with_number()
        self.assertFalse(old.replacement_state)
        old.action_request_replacement()
        self.assertEqual(old.replacement_state, "open")
        old.action_cancel_replacement()
        self.assertFalse(old.replacement_state)

    def test_state_processing_then_done(self):
        _move, old, new = self._replacement_sent()
        self.assertEqual(new.state, "submitted")
        self.assertEqual(new.replacement_state, "processing")
        self.assertEqual(old.replacement_state, "open")
        _fake, patcher = self._patch(self._routes())
        with patcher:
            self.connection._process_event(self._event("faktur.approved", "APPROVED", 200))
        self.assertEqual(new.replacement_state, "done")
        self.assertEqual(old.replacement_state, "done")
        self.assertTrue(new.replacement_done_at)

    def test_state_failed_then_processing_on_resend(self):
        move, _old, new = self._replacement_sent()
        _fake, patcher = self._patch(self._routes(extra={("GET", f"/faktur/{NEW_ID}"): (
            200, faktur_body("REJECTED", id=NEW_ID, lastError="Ditolak"))}))
        with patcher:
            self.connection._process_event(self._event("faktur.rejected", "REJECTED", 201))
        self.assertEqual(new.state, "rejected")
        self.assertEqual(new.replacement_state, "failed")
        _fake, patcher = self._patch(self._routes())
        with patcher:
            resent = move._coretax_create_faktur(mode="send", connection=self.connection)
        self.assertNotEqual(resent, new)
        self.assertEqual(resent.replacement_state, "processing")

    def test_done_posts_chatter_and_notifies(self):
        move, _old, new = self._replacement_sent()
        _fake, patcher = self._patch(self._routes())
        with patcher, patch.object(type(self.env["coretax.faktur"]), "_notify_responsible") as notify:
            self.connection._process_event(self._event("faktur.approved", "APPROVED", 202))
        notify.assert_called_once()
        body = " ".join(move.message_ids.mapped("body"))
        self.assertIn("Penggantian selesai", body)
        self.assertIn(OLD_NUMBER, body)

    def test_move_related_state(self):
        move, _old, _new = self._replacement_sent()
        self.assertEqual(move.coretax_replacement_state, "processing")
        _fake, patcher = self._patch(self._routes())
        with patcher:
            self.connection._process_event(self._event("faktur.approved", "APPROVED", 203))
        self.assertEqual(move.coretax_replacement_state, "done")

    # ── Ganti e-Faktur sekali klik ────────────────────────────────────
    def test_replace_in_one_click_resets_to_draft(self):
        move, old = self._approved_with_number()
        action = old.action_replace()
        self.assertTrue(old.replace_requested)
        self.assertEqual(old.replacement_state, "open")
        self.assertEqual(move.state, "draft")
        self.assertEqual((action["res_model"], action["res_id"]), ("account.move", move.id))

    def test_replace_rolls_back_when_reset_fails(self):
        _move, old = self._approved_with_number()
        with self.assertRaises(UserError), self.env.cr.savepoint(), patch.object(
                type(self.env["account.move"]), "button_draft", side_effect=UserError("Periode dikunci")):
            old.action_replace()
        old.invalidate_recordset()
        self.assertFalse(old.replace_requested)

    def test_reposted_replacement_is_autosent(self):
        self.connection.auto_mode = "send"
        move, old = self._approved_with_number()
        old.action_replace()
        move.invoice_line_ids.price_unit = 60000
        fake, patcher = self._patch(self._routes())
        with patcher:
            move.action_post()
            self.assertEqual(fake.calls, [], "dikirim cron sesudah posting, bukan di dalam transaksi posting")
            self.assertTrue(move.coretax_send_queued)
            self._run_send_cron()
        self.assertFalse(move.coretax_send_queued)
        posts = [c for c in fake.calls if c["method"] == "POST" and c["path"] == "/faktur"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["json"]["fgPengganti"], "1")
        self.assertEqual(posts[0]["json"]["nomorFakturDiganti"], OLD_NUMBER)

    def _user(self, login, *group_xmlids):
        groups = self.env["res.groups"]
        for xmlid in group_xmlids:
            groups |= self.env.ref(xmlid)
        company = self.env.company
        return self.env["res.users"].create({
            "name": login, "login": login, "email": f"{login}@example.com", "company_id": company.id, "company_ids": [(6, 0, company.ids)],
            "groups_id": [(6, 0, groups.ids)]})

    def test_replace_denied_without_write_access_to_invoice(self):
        """Tombol Ganti e-Faktur tidak boleh mereset faktur dengan hak superuser."""
        move, old = self._approved_with_number()
        user = self._user("replace_reader", "account.group_account_readonly", "coretax_integration.group_coretax_user")
        with self.assertRaises(AccessError):
            move.with_user(user).action_coretax_replace()
        self.env.invalidate_all()
        self.assertEqual(move.state, "posted")
        self.assertFalse(old.replace_requested)

    def test_replace_works_for_accountant_with_coretax_group(self):
        move, old = self._approved_with_number()
        user = self._user("replace_accountant", "account.group_account_invoice", "coretax_integration.group_coretax_user")
        action = move.with_user(user).action_coretax_replace()
        self.env.invalidate_all()
        self.assertEqual((move.state, old.replace_requested), ("draft", True))
        self.assertEqual(action["res_id"], move.id)

    def test_cancel_replacement_from_draft_does_not_autosend(self):
        """Setelah Ganti e-Faktur sekali klik (faktur draft), Batalkan penggantian tidak boleh memicu kirim otomatis."""
        self.connection.auto_mode = "send"
        move, old = self._approved_with_number()
        old.action_replace()
        self.assertEqual(move.state, "draft")
        fake, patcher = self._patch(self._routes())
        with patcher:
            old.action_cancel_replacement()
            self.assertFalse(move.coretax_send_queued, "posting ulang ini tidak masuk antrean kirim otomatis")
            self._run_send_cron()
        self.assertEqual((move.state, old.replace_requested), ("posted", False))
        self.assertEqual([c for c in fake.calls if c["method"] == "POST"], [])
        self.assertIn("Penggantian e-Faktur dibatalkan", " ".join(move.message_ids.mapped("body")))

    def test_move_button_delegates(self):
        move, old = self._approved_with_number()
        action = move.action_coretax_replace()
        self.assertTrue(old.replace_requested)
        self.assertEqual(move.state, "draft")
        self.assertEqual(action["res_id"], move.id)
        other = self._invoice()
        with self.assertRaisesRegex(UserError, "belum punya e-Faktur"):
            other.action_coretax_replace()
