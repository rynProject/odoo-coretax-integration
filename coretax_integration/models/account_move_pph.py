from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_round

from .coretax_bupot import EDITABLE_STATES, INACTIVE_STATES


class AccountMove(models.Model):
    _inherit = "account.move"

    coretax_bupot_ids = fields.One2many("coretax.bupot", "move_id", string="Bukti potong PPh")
    coretax_bupot_count = fields.Integer(compute="_compute_coretax_bupot_count", compute_sudo=True, string="Jumlah bukti potong")
    coretax_has_pph = fields.Boolean(compute="_compute_coretax_has_pph", compute_sudo=True, string="Punya baris PPh")

    @api.depends("coretax_bupot_ids")
    def _compute_coretax_bupot_count(self):
        for move in self:
            move.coretax_bupot_count = len(move.coretax_bupot_ids)

    @api.depends("invoice_line_ids.tax_ids", "invoice_line_ids.coretax_tax_object_id")
    def _compute_coretax_has_pph(self):
        for move in self:
            move.coretax_has_pph = any(
                line.display_type == "product" and line.coretax_tax_object_id
                and line.tax_ids.filtered("coretax_tax_object_id")
                for line in move.invoice_line_ids)

    def action_coretax_view_bupot(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("coretax_integration.action_coretax_bupot")
        action["domain"] = [("move_id", "=", self.id)]
        action["context"] = {"active_test": False}
        if self.coretax_bupot_count == 1:
            action.update(views=[[False, "form"]], res_id=self.coretax_bupot_ids.id)
        return action

    def _get_invoice_counterpart_amls_for_early_payment_discount_per_payment_term_line(self):
        # EXTENDS 'account': Odoo 16 menyimpan jumlah pajak tanpa diskon dalam dict per repartition line, sehingga
        # journal item PPh yang dipecah per kode objek saling menimpa (hanya baris terakhir yang terhitung).
        # Odoo 16 lalu menaruh selisihnya (koreksi pembulatan) di baris pajak terakhir. Selisih pajak diskon PPh
        # dikoreksi dengan bagian yang hilang itu dan kebalikannya dikembalikan ke baris pajak terakhir, sehingga
        # total tetap sama dengan termin. Odoo 16 bisa punya beberapa baris termin berdiskon, jadi per termin.
        res = super()._get_invoice_counterpart_amls_for_early_payment_discount_per_payment_term_line()
        if not self.amount_total:
            return res
        missing = {}  # id repartition refund -> [amount_currency, balance] yang hilang karena ditimpa
        by_rep = defaultdict(list)
        for line in self.line_ids.filtered(lambda l: l.display_type == "tax"):
            tax_rep = line.tax_repartition_line_id
            tax = tax_rep.tax_id
            index = list(tax.invoice_repartition_line_ids).index(tax_rep)
            by_rep[tax.refund_repartition_line_ids[index].id].append(line)
        for rep_id, lines in by_rep.items():
            if len(lines) > 1:
                missing[rep_id] = [sum(l.amount_currency for l in lines[:-1]), sum(l.balance for l in lines[:-1])]
        if not missing:
            return res
        for term_line in self.line_ids.filtered(lambda l: l.display_type == "payment_term"):
            tax_entries = res["tax_lines"].get(term_line)
            if not tax_entries:
                continue
            percentage_paid = abs(term_line.amount_residual_currency / self.amount_total)
            shift_currency = shift_balance = 0.0
            for key, vals in tax_entries.items():
                if key.get("tax_repartition_line_id") not in missing:
                    continue
                amount_currency, balance = missing[key["tax_repartition_line_id"]]
                fix_currency = term_line.currency_id.round(amount_currency * percentage_paid)
                fix_balance = term_line.company_currency_id.round(balance * percentage_paid)
                vals["amount_currency"] -= fix_currency
                vals["balance"] -= fix_balance
                shift_currency += fix_currency
                shift_balance += fix_balance
            if shift_currency or shift_balance:
                last = list(tax_entries.values())[-1]
                last["amount_currency"] += shift_currency
                last["balance"] += shift_balance
        return res

    def _coretax_pph_family(self):
        """Tagihan ini beserta nota debit/kredit pembelian (in_refund) terposting yang membaliknya."""
        self.ensure_one()
        return self | self.reversal_move_id.filtered(lambda m: m.move_type == "in_refund" and m.state == "posted")

    def _coretax_pph_groups(self):
        """{kode objek: baris produk ber-PPh} dari tagihan dan nota kreditnya."""
        self.ensure_one()
        groups = defaultdict(lambda: self.env["account.move.line"])
        for line in self._coretax_pph_family().line_ids:
            if line.display_type == "product" and line.tax_ids.filtered("coretax_tax_object_id") \
                    and line.coretax_tax_object_id:
                groups[line.coretax_tax_object_id] |= line
        return dict(groups)

    def _coretax_is_foreign_currency(self):
        return bool(self) and self.currency_id != self.company_currency_id

    def _coretax_kurs_tagihan(self):
        """Kurs tagihan dalam Rupiah per 1 unit mata uang tagihan: kurs pajak awal bupot tagihan valas. Odoo 16 belum
        punya invoice_currency_rate; kurs dihitung seperti currency_rate baris jurnal (tanggal tagihan)."""
        self.ensure_one()
        rate = self.env["res.currency"]._get_conversion_rate(
            self.company_currency_id, self.currency_id, self.company_id,
            self.invoice_date or self.date or fields.Date.context_today(self))
        return 1 / rate if rate else 0.0

    def _coretax_bupot_dpp(self, lines, kurs_pajak=0.0):
        """DPP bukti potong dari baris ber-PPh `lines`: Rupiah utuh, dibulatkan setengah ke atas. Tagihan valas memakai
        kurs pajak bupot (nilai baris dalam mata uang tagihan x kurs), bukan kurs jurnal."""
        self.ensure_one()
        if self._coretax_is_foreign_currency() and kurs_pajak:
            amount = sum(line.amount_currency * kurs_pajak if line.currency_id == self.currency_id else line.balance
                         for line in lines)
        else:
            amount = sum(lines.mapped("balance"))
        return float_round(amount, precision_digits=0, rounding_method="HALF-UP")

    def _coretax_sync_bupot(self):
        """Samakan bukti potong otomatis (satu per kode objek) dengan baris PPh tagihan terposting."""
        # sinkronisasi memakai sudo: pengguna tanpa grup Coretax tetap harus bisa memposting/mereset tagihan
        Bupot = self.env["coretax.bupot"].sudo().with_context(coretax_bupot_sync=True)
        # state yang baru berubah (mis. ditolak) harus sudah di DB sebelum INSERT, agar unique index melihatnya
        Bupot.flush_model(["state"])
        for bill in self.filtered(lambda m: m.state == "posted"):
            groups = bill._coretax_pph_groups()
            rates = {}
            for tax_object, lines in groups.items():
                rates[tax_object] = sorted({abs(t.amount) for t in lines.tax_ids.filtered("coretax_tax_object_id")})
                if len(rates[tax_object]) > 1:
                    raise UserError(_(
                        "Baris dengan kode objek %(code)s memakai tarif PPh berbeda (%(rates)s). "
                        "Samakan pajaknya atau pisahkan ke tagihan lain.",
                        code=tax_object.code, rates=", ".join(f"{r:g}%" for r in rates[tax_object])))
            active = bill.sudo().coretax_bupot_ids.filtered(
                lambda b: b.origin == "bill" and b.state not in INACTIVE_STATES)
            # bupot yang dihapus dikumpulkan dulu; unlink mengosongkan cache sehingga `active` tidak boleh dipakai lagi
            to_delete = []  # [(bupot, catatan)]
            foreign = bill._coretax_is_foreign_currency()
            for tax_object, lines in groups.items():
                tarif = rates[tax_object][0]
                bupot = active.filtered(lambda b: b.tax_object_id == tax_object)
                # kurs pajak bupot tidak pernah ditimpa; yang masih kosong diisi kurs tagihan
                kurs = (bupot.kurs_pajak or bill._coretax_kurs_tagihan()) if foreign else 0.0
                dpp = bill._coretax_bupot_dpp(lines, kurs)
                vals = {"partner_id": bill.commercial_partner_id.id, "jenis": tax_object.jenis, "tarif": tarif,
                        "jumlah_bruto": dpp}
                if not bupot:
                    if dpp > 0:
                        # tanggal pemotongan dan dokumen dasar hanya diisi saat dibuat: pengguna boleh mengubahnya
                        date = bill.invoice_date or bill.date
                        Bupot.create({**vals, "move_id": bill.id, "company_id": bill.company_id.id, "origin": "bill",
                                      "tax_object_id": tax_object.id, "fasilitas": "SKB" if tarif == 0 else "NONE",
                                      "tanggal_pemotongan": date, "dok_jenis": "02",
                                      "dok_nomor": (bill.ref or bill.name or "")[:100], "dok_tanggal": date,
                                      "kurs_pajak": kurs})
                elif bupot.state in EDITABLE_STATES:
                    if dpp > 0:
                        if foreign and not bupot.kurs_pajak:
                            vals["kurs_pajak"] = kurs
                        if tarif == 0 and bupot.fasilitas == "NONE":
                            vals["fasilitas"] = "SKB"
                        elif tarif > 0 and bupot.fasilitas in ("SKB", "DTP"):
                            vals.update(fasilitas="NONE", nomor_fasilitas=False)
                        bupot.with_context(coretax_bupot_sync=True).write(vals)
                    else:
                        to_delete.append((bupot, _("Bukti potong kode objek %s dihapus karena DPP-nya menjadi 0 "
                                                   "setelah nota kredit.", tax_object.code)))
                elif bupot._bruto_rupiah() != dpp:
                    # sudah di PajakMu: jangan diubah, beri peringatan dan aktivitas pembetulan
                    bill._coretax_warn_sent_bupot(bupot, dpp)
                else:
                    # DPP kembali sama dengan bupot di PajakMu: peringatan pembetulan selesai
                    bill._coretax_clear_bupot_warning(bupot)
            for bupot in active.filtered(lambda b: b.state in EDITABLE_STATES and b.tax_object_id not in groups):
                to_delete.append((bupot, _("Bukti potong kode objek %s dihapus karena tagihan tidak lagi memuat "
                                           "PPh tersebut.", bupot.tax_object_id.code)))
            for bupot, note in to_delete:
                bupot.with_context(coretax_bupot_sync=True).unlink()
                bill._message_log(body=note)

    def _coretax_bupot_warning_summary(self, bupot):
        return _("Pembetulan bukti potong %(code)s (%(name)s)", code=bupot.tax_object_id.code, name=bupot.name)

    def _coretax_warn_sent_bupot(self, bupot, new_dpp):
        """Catat dan jadwalkan aktivitas saat DPP bupot yang sudah di PajakMu berubah. Setiap DPP baru dicatat sekali di
        chatter bupot; aktivitas yang sudah ada diperbarui dengan angka terbaru (tidak ditambah)."""
        self.ensure_one()
        if bupot.pembetulan_perlu and bupot.pembetulan_dpp == new_dpp:
            return  # DPP ini sudah dicatat
        currency = self.company_currency_id
        old_text = currency.format(bupot.jumlah_bruto)
        new_text = currency.format(new_dpp)
        bupot.with_context(coretax_bupot_sync=True).write({"pembetulan_perlu": True, "pembetulan_dpp": new_dpp})
        bupot._message_log(body=_(
            "DPP tagihan berubah dari %(old)s menjadi %(new)s, tetapi bukti potong ini sudah ada di PajakMu "
            "dan tidak diubah otomatis.", old=old_text, new=new_text))
        note = _("DPP tagihan %(bill)s berubah dari %(old)s menjadi %(new)s, sedangkan bukti potong %(bupot)s "
                 "sudah ada di PajakMu. Lakukan pembetulan atau pembatalan bukti potong di PajakMu.",
                 bill=self.name, old=old_text, new=new_text, bupot=bupot.name)
        summary = self._coretax_bupot_warning_summary(bupot)
        activity = self.activity_ids.filtered(lambda a: a.summary == summary)
        if activity:
            activity.write({"note": note})
            return
        user = self.invoice_user_id or self.create_uid
        if not user or user == self.env.ref("base.user_root"):
            return
        self.activity_schedule("mail.mail_activity_data_todo", user_id=user.id,
                               summary=summary, note=note)

    def _coretax_clear_bupot_warning(self, bupot):
        """DPP tagihan kembali sama dengan bupot di PajakMu: aktivitas pembetulan selesai dan dicatat."""
        self.ensure_one()
        summary = self._coretax_bupot_warning_summary(bupot)
        activity = self.activity_ids.filtered(lambda a: a.summary == summary)
        if not bupot.pembetulan_perlu and not activity:
            return
        bupot.with_context(coretax_bupot_sync=True).write({"pembetulan_perlu": False, "pembetulan_dpp": 0})
        message = _("DPP tagihan kembali sama dengan bukti potong di PajakMu (%s); pembetulan tidak diperlukan lagi.",
                    self.company_currency_id.format(bupot.jumlah_bruto))
        bupot._message_log(body=message)
        activity.action_feedback(feedback=message)

    def _coretax_bupot_guard(self, action_label):
        sent = self.filtered(lambda m: m.move_type in ("in_invoice", "in_receipt")).sudo().coretax_bupot_ids.filtered(lambda b: b.origin == "bill" and b._coretax_is_at_aksatax())
        if sent:
            raise UserError(_(
                "Tagihan %(moves)s punya bukti potong yang sudah ada di PajakMu (%(bupots)s). Batalkan dulu "
                "bukti potongnya di PajakMu sebelum %(action)s tagihan ini.",
                moves=", ".join(sent.move_id.mapped("name")), bupots=", ".join(sent.mapped("name")),
                action=action_label))

    def _coretax_refund_parents(self):
        """Tagihan induk terposting dari nota kredit/debit pembelian di `self`."""
        parents = self.filtered(lambda m: m.move_type == "in_refund").reversed_entry_id
        return parents.filtered(lambda m: m.state == "posted" and m.move_type in ("in_invoice", "in_receipt"))

    def _coretax_delete_editable_bupots(self, note=None):
        editable = self.filtered(lambda m: m.move_type in ("in_invoice", "in_receipt")).sudo().coretax_bupot_ids.filtered(lambda b: b.origin == "bill" and b.state in EDITABLE_STATES)
        moves = editable.move_id.with_env(self.env)
        editable.with_context(coretax_bupot_sync=True).unlink()
        if note:
            for move in moves:
                move._message_log(body=note)

    def button_draft(self):
        self._coretax_bupot_guard(_("mengembalikan ke draft"))
        parents = self._coretax_refund_parents()
        res = super().button_draft()
        parents._coretax_sync_bupot()
        return res

    def button_cancel(self):
        self._coretax_bupot_guard(_("membatalkan"))
        # Odoo 16 membatalkan dokumen terposting langsung (tanpa button_draft), jadi induk nota kredit
        # terposting disinkronkan di sini; induk nota kredit draft sudah disinkronkan saat reset ke draft.
        parents = self.filtered(lambda m: m.state == "posted")._coretax_refund_parents()
        res = super().button_cancel()
        self._coretax_delete_editable_bupots(_("Bukti potong yang belum dikirim dihapus karena tagihan dibatalkan."))
        parents._coretax_sync_bupot()
        return res

    def unlink(self):
        self._coretax_bupot_guard(_("menghapus"))
        self._coretax_delete_editable_bupots()
        return super().unlink()

    def _post(self, soft=True):
        posted = super()._post(soft=soft)
        bills = posted.filtered(lambda m: m.move_type in ("in_invoice", "in_receipt"))
        for refund in posted.filtered(lambda m: m.move_type == "in_refund"):
            origin = refund.reversed_entry_id
            if origin.state == "posted" and origin.move_type in ("in_invoice", "in_receipt"):
                bills |= origin
        bills._coretax_sync_bupot()
        return posted
