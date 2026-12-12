import uuid

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.coretax_spt import BULAN
from ..models.coretax_spt_tahunan import JNS_SPT, SEND_TIMEOUT_MESSAGE
from ..tools.client import AksaTaxError
from ..tools.kunci import db_uuid, ringkas

MAX_BYTES = 10 * 1024 * 1024  # sama dengan batas unggah di PajakMu


class CoretaxSptTahunanCreateWizard(models.TransientModel):
    """Buat SPT Tahunan PPh Badan di PajakMu untuk satu tahun buku yang sudah berakhir."""

    _name = "coretax.spt.tahunan.create.wizard"
    _description = "Buat SPT Tahunan Badan"

    jns_spt = fields.Selection(JNS_SPT, string="Jenis SPT", required=True, default="ICT_RCITR",
                               help="Pembukuan Rupiah (kebanyakan perusahaan), Dolar, dan masing-masing untuk migas.")
    bulan_awal = fields.Selection([(str(i + 1), name) for i, name in enumerate(BULAN)], string="Tahun buku mulai bulan",
                                  required=True, default="1")
    tahun_mulai = fields.Integer(string="Tahun mulai", required=True)
    fg_but = fields.Boolean(string="Bentuk Usaha Tetap (BUT)")

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        values.setdefault("tahun_mulai", fields.Date.context_today(self).year - 1)
        return values

    def action_create(self):
        self.ensure_one()
        connection = self.env["coretax.connection"]._for_company(self.env.company)
        payload = {"jnsSpt": self.jns_spt, "bulanAwal": int(self.bulan_awal), "tahunMulai": self.tahun_mulai,
                   "fgBut": bool(self.fg_but)}
        Spt = self.env["coretax.spt.tahunan"]
        try:
            result = connection._client().create_spt_tahunan(payload, f"odoo-spt-tahunan-buat-{uuid.uuid4().hex}")
        except AksaTaxError as exc:
            existing = (exc.data or {}).get("id") if exc.code == "SPT_TAHUNAN_SUDAH_ADA" else None
            if not existing:
                raise UserError(Spt._friendly(exc)) from exc
            # SPT tahun itu sudah ada di PajakMu (mungkin belum di Odoo, mis. dibuat langsung di PajakMu): baca lalu buka.
            try:
                row = (connection._client().get_spt_tahunan(existing) or {}).get("spt") or {}
            except AksaTaxError as read_exc:
                raise UserError(exc.full_message()) from read_exc
            if not isinstance(row, dict) or not row.get("id"):
                raise UserError(_("%s SPT itu belum bisa dibaca dari PajakMu sekarang. Klik Baca dari PajakMu di daftar SPT "
                                  "Tahunan, lalu buka SPT itu.", exc.user_message))
            spt = Spt._upsert(connection.company_id, row)
            return self._open(spt, _("%s sudah ada di PajakMu, jadi tidak dibuat lagi. SPT itu dibaca dan dibuka.", spt.name))
        spt = Spt._upsert(connection.company_id, result.get("spt") or {})
        message = _("%s dibuat di PajakMu. DJP menyiapkan konsepnya; segarkan sampai tahapnya siap dimuat.", spt.name)
        if result.get("ditautkan"):
            message = _("%s sudah ada di PajakMu dan ditautkan, bukan dibuat ulang.", spt.name)
        if result.get("butBeda"):
            message += " " + _("Status BUT SPT yang ada berbeda dari pilihanmu; periksa di PajakMu.")
        return self._open(spt, message)

    def _open(self, spt, message):
        form = {"type": "ir.actions.act_window", "res_model": "coretax.spt.tahunan", "res_id": spt.id,
                "view_mode": "form", "views": [(False, "form")]}
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"title": _("SPT Tahunan Badan"), "message": message, "type": "success", "next": form}}


class CoretaxSptTahunanImportWizard(models.TransientModel):
    """Impor isian SPT Tahunan dari templat Excel PajakMu. Tiap lembar berisi data dikirim berurutan ke PajakMu."""

    _name = "coretax.spt.tahunan.import.wizard"
    _description = "Impor isian SPT Tahunan dari Excel"

    spt_id = fields.Many2one("coretax.spt.tahunan", string="SPT", required=True, ondelete="cascade")
    file = fields.Binary(string="Berkas Excel (xlsx)")
    filename = fields.Char(string="Nama berkas")

    def _read_file(self):
        self.ensure_one()
        if not self.file:
            raise UserError(_("Pilih berkas Excel isian (xlsx) dulu."))
        raw = bytes(self.file)  # Odoo 20: nilai Binary berupa BinaryValue, bukan base64
        if not raw.strip():
            raise UserError(_("Berkas kosong. Unduh templat, isi, lalu unggah lagi."))
        if not (self.filename or "").lower().endswith(".xlsx"):
            raise UserError(_("Berkas harus berformat xlsx. Unduh templat dari SPT ini, isi, lalu unggah lagi."))
        if len(raw) > MAX_BYTES:
            raise UserError(_("Berkas lebih dari 10 MB. Kurangi isinya atau pecah menjadi beberapa berkas."))
        if raw[:2] != b"PK":
            raise UserError(_("Isi berkas bukan berkas Excel (xlsx). Simpan dari Excel sebagai xlsx lalu unggah lagi."))
        return raw

    def action_import(self):
        self.ensure_one()
        spt = self.spt_id
        reason = spt._read_only_reason()
        if reason:
            raise UserError(_("Isian SPT ini belum bisa diubah: %s.", reason))
        raw = self._read_file()
        # Kunci dari SPT, urutan impor, dan isi berkas (bukan versi isian: versi berubah oleh Segarkan). Impor ulang berkas
        # yang sama sesudah waktu habis memakai kunci yang sama, juga sesudah Segarkan: PajakMu memutar ulang jawaban
        # impor pertama (body multipart, termasuk versiSpt, tidak ikut sidik jari kuncinya), tidak mengimpor dua kali.
        # Impor yang berhasil menaikkan urutan, jadi berkas yang sama sesudahnya menjadi impor baru.
        key = f"odoo-{db_uuid(self.env)}-spt-tahunan-{spt.aksatax_id}-impor-{spt.impor_seq}-{ringkas(raw)}"
        result = spt._call(
            "import_spt_tahunan", spt.aksatax_id, self.filename, raw, spt.versi_spt or 0, key,
            timeout_message=_("PajakMu belum menjawab. Impor mungkin masih berjalan di PajakMu. Tunggu sebentar, lalu "
                              "segarkan SPT atau impor lagi berkas yang sama: PajakMu tidak memprosesnya dua kali."))
        spt.sudo().write({"impor_seq": spt.impor_seq + 1})
        # Versi isian berganti oleh impor: baca ulang supaya impor berikutnya tidak memakai versi usang.
        try:
            spt._apply_spt((spt._call("get_spt_tahunan", spt.aksatax_id) or {}).get("spt") or {})
        except UserError:
            pass
        failed = result.get("gagal")
        sent_count = result.get("kiriman", 0)
        unreadable = sum(item.get("sel", 0) for item in result.get("tidakTerbaca") or [])
        lines = result.get("ringkasan") or []
        # Catatan "sel tidak terbaca" dihitung dari `tidakTerbaca`; sisanya yang berisi "dilewati" adalah lembar yang tidak dikirim.
        skipped = [line for line in lines if "dilewati" in line and "sel tidak terbaca" not in line]
        sent = [line for line in lines if "dilewati" not in line]
        message = _("%s lembar dikirim ke PajakMu", sent_count) + (f" ({'; '.join(sent)})" if sent else "") + "."
        if not sent_count and not failed:
            message += " " + _("Tidak ada lembar yang berisi data. Pakai templat dari SPT ini dan jangan ubah nama lembarnya.")
        if skipped:
            message += " " + _("Tidak dikirim: %s.", "; ".join(skipped))
        if failed:
            message += " " + _("Berhenti di lembar %s: %s. Lembar sebelumnya sudah tersimpan di PajakMu. Mengimpor ulang "
                               "berkas yang sama menambah baris tabelnya dua kali: kosongkan lembar yang sudah tersimpan "
                               "di berkas, lalu impor lagi.", failed.get("lembar"), failed.get("pesan"))
        if unreadable:
            message += " " + _("%s sel dilewati karena tidak terbaca sesuai jenis kolomnya.", unreadable)
        warn = bool(failed or unreadable or skipped or not sent_count)
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"title": _("Impor isian SPT Tahunan"), "message": message,
                           "type": "warning" if warn else "success", "sticky": warn,
                           "next": {"type": "ir.actions.client", "tag": "soft_reload"}}}


class CoretaxSptTahunanSyncWizard(models.TransientModel):
    """Baca daftar SPT Tahunan PPh Badan dari PajakMu. Bawaan: tahun pajak yang baru berakhir."""

    _name = "coretax.spt.tahunan.sync.wizard"
    _description = "Baca SPT Tahunan dari PajakMu"

    tahun = fields.Integer(string="Tahun pajak", required=True, help="Isi 0 untuk membaca semua tahun pajak.")

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        values.setdefault("tahun", fields.Date.context_today(self).year - 1)
        return values

    def action_sync(self):
        self.ensure_one()
        connection = self.env["coretax.connection"]._for_company(self.env.company)
        count = self.env["coretax.spt.tahunan"]._sync_year(connection, self.tahun or None)
        action = self.env["ir.actions.act_window"]._for_xml_id("coretax_integration.action_coretax_spt_tahunan")
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"title": _("SPT Tahunan Badan"), "type": "success", "next": action,
                           "message": _("%s SPT dibaca dari PajakMu.", count)}}


class CoretaxSptTahunanSendWizard(models.TransientModel):
    """Konfirmasi dan kirim SPT Tahunan ke DJP. Pengiriman tidak bisa ditarik kembali."""

    _name = "coretax.spt.tahunan.send.wizard"
    _description = "Kirim SPT Tahunan ke DJP"

    spt_id = fields.Many2one("coretax.spt.tahunan", string="SPT", required=True, ondelete="cascade")
    currency_id = fields.Many2one(related="spt_id.currency_id")
    kurang_bayar = fields.Monetary(related="spt_id.kurang_bayar", currency_field="currency_id")
    versi_spt = fields.Integer(related="spt_id.versi_spt", aggregator=False)
    isian_tersedia = fields.Boolean(related="spt_id.isian_tersedia")
    signer_id = fields.Many2one("coretax.spt.tahunan.signer", string="Penandatangan", required=True,
                                domain="[('spt_id', '=', spt_id)]",
                                help="Penandatangan terdaftar di PajakMu (Pengguna & peran › Akses Coretax). NIK-nya tidak "
                                     "pernah dikirim lewat Odoo.")
    pay_method = fields.Selection(
        [("deposit", "Bayar dari deposit di mitra PJAP"), ("billing", "Pakai ID billing DJP (bayar sendiri setelah SPT diterima)")],
        string="Cara bayar kurang bayar", default="deposit")
    confirm_as_is = fields.Boolean(string="Konsep DJP apa adanya sudah benar")
    expired_note = fields.Text(string="Catatan masa berlaku", readonly=True)
    renew_expired = fields.Boolean(string="Lanjutkan walau Kode Otorisasi habis")
    agree = fields.Boolean(string="Saya mengerti pengiriman ke DJP tidak bisa ditarik kembali")
    token = fields.Char(default=lambda self: uuid.uuid4().hex)

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        spt = self.env["coretax.spt.tahunan"].browse(values.get("spt_id") or self.env.context.get("default_spt_id"))
        if spt.exists() and not values.get("signer_id"):
            signer = spt.signer_ids.filtered("bawaan")[:1] or spt.signer_ids[:1]
            values["signer_id"] = signer.id
        return values

    @api.onchange("signer_id")
    def _onchange_signer_id(self):
        # Konfirmasi Kode Otorisasi habis berlaku untuk penandatangan yang pesannya ditampilkan, bukan orang lain.
        self.expired_note = False
        self.renew_expired = False

    def _payload(self):
        self.ensure_one()
        spt = self.spt_id
        payload = {"penandatanganId": self.signer_id.aksatax_id, "setuju": True}
        if spt.isian_tersedia:
            if spt.versi_spt:
                payload["versiSpt"] = spt.versi_spt
        else:
            payload["kirimKonsepApaAdanya"] = True
            if (spt.kurang_bayar or 0) > 0:
                payload["bayarDenganDeposit"] = self.pay_method != "billing"
        if self.renew_expired:
            payload["lanjutkanMasaBerlaku"] = True
        return payload

    def action_send(self):
        self.ensure_one()
        spt = self.spt_id
        spt._check_manager()
        if not self.agree:
            raise UserError(_("Centang pernyataan bahwa pengiriman ke DJP tidak bisa ditarik kembali."))
        if self.signer_id.spt_id != spt:
            raise UserError(_("Pilih penandatangan dari daftar SPT ini."))
        if not spt.can_send:
            raise UserError(spt._send_blocked_reason())
        if not spt.isian_tersedia and not self.confirm_as_is:
            raise UserError(_("Isian form SPT belum bisa dikirim lewat PajakMu, jadi yang dikirim ke DJP adalah konsep DJP "
                              "apa adanya. Centang konfirmasi bahwa konsep itu sudah benar."))
        try:
            result = spt._client().send_spt_tahunan(spt.aksatax_id, self._payload(), f"odoo-spt-tahunan-kirim-{self.token}")
        except AksaTaxError as exc:
            if exc.code == "PENANDATANGAN_MASA_BERLAKU" and not self.renew_expired:
                # Kode Otorisasi penandatangan habis: pengguna harus menyatakan lanjut (dicatat di PajakMu), lalu kirim lagi.
                self.write({"expired_note": exc.user_message})
                return {"type": "ir.actions.act_window", "name": _("Kirim SPT Tahunan ke DJP"), "res_model": self._name,
                        "res_id": self.id, "view_mode": "form", "views": [(False, "form")], "target": "new"}
            if exc.code == "TIMEOUT":
                raise UserError(SEND_TIMEOUT_MESSAGE) from exc
            # 409 IDEMPOTENCY_*: kiriman sebelumnya masih atau sudah diproses (bukan penolakan isi SPT)
            if exc.status in (409, 422) and not (exc.code or "").startswith("IDEMPOTENCY_"):
                return self._refused(exc)
            raise UserError(spt._friendly(exc)) from exc
        spt._apply_spt(result.get("spt") or {})
        if spt.stage == "TERKIRIM":
            message = _("%s dikirim ke DJP. Hasilnya biasanya keluar dalam beberapa menit: pakai Cek hasil DJP.", spt.name)
        else:
            message = _("%(spt)s: %(tahap)s.", spt=spt.name, tahap=dict(spt._fields["stage"].selection).get(spt.stage, spt.stage))
        return spt._notify(message, kind="success" if spt.stage != "TOLAK" else "danger", sticky=spt.stage == "TOLAK")


    def _refused(self, exc):
        """PajakMu menolak kiriman (mis. data DJP berubah): SPT dibaca ulang dan disimpan supaya tombol keputusan yang
        tepat muncul, lalu notifikasi (galat membatalkan pembaruan status itu)."""
        spt = self.spt_id
        try:
            spt._apply_spt((spt._client().get_spt_tahunan(spt.aksatax_id) or {}).get("spt") or {})
        except AksaTaxError:
            pass
        step = spt._send_blocked_reason() if not spt.can_send else _(
            "Segarkan SPT ini dan periksa isiannya, lalu kirim lagi.")
        return spt._notify(_("Kirim %(spt)s ditolak PajakMu: %(pesan)s %(langkah)s", spt=spt.name,
                             pesan=spt._friendly(exc), langkah=step), kind="danger", sticky=True)


class CoretaxSptTahunanBillingWizard(models.TransientModel):
    """Buat ID billing PPh Pasal 29 untuk kurang bayar SPT Tahunan (KAP 411126, KJS 200; masa dan tahun dari SPT)."""

    _name = "coretax.spt.tahunan.billing.wizard"
    _description = "Buat ID billing SPT Tahunan"

    spt_id = fields.Many2one("coretax.spt.tahunan", string="SPT", required=True, ondelete="cascade")
    currency_id = fields.Many2one(related="spt_id.currency_id")
    kurang_bayar = fields.Monetary(related="spt_id.kurang_bayar", currency_field="currency_id")
    jumlah = fields.Monetary(string="Jumlah setor", required=True, currency_field="currency_id")
    token = fields.Char(default=lambda self: uuid.uuid4().hex)

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        spt = self.env["coretax.spt.tahunan"].browse(values.get("spt_id") or self.env.context.get("default_spt_id"))
        if spt.exists() and (spt.kurang_bayar or 0) > 0:
            values.setdefault("jumlah", spt.kurang_bayar)
        return values

    def action_create(self):
        self.ensure_one()
        spt = self.spt_id
        spt._check_manager()
        if spt.stage != "BAYAR":
            raise UserError(_("ID billing dibuat setelah SPT diterima DJP dan menunggu pembayaran."))
        amount = int(round(self.jumlah or 0))
        if amount < 1000:
            raise UserError(_("Jumlah setor minimal Rp 1.000."))
        result = spt._call("create_spt_tahunan_billing", spt.aksatax_id, amount, f"odoo-spt-tahunan-billing-{self.token}")
        spt._apply_spt(result.get("spt") or {})
        latest = spt.billing_ids[:1]
        if latest.status == "PENDING":
            message = _("ID billing untuk %s diminta, tetapi statusnya di PJAP belum pasti. Segarkan SPT ini beberapa saat "
                        "lagi sebelum membayar; jangan buat ID billing baru.", spt.name)
            return spt._notify(message, kind="warning")
        if latest and latest.kode_billing:
            message = _("ID billing %(kode)s dibuat untuk %(spt)s. Bayar dengan kode itu, lalu cek hasil DJP.",
                        kode=latest.kode_label, spt=spt.name)
        else:
            message = _("ID billing untuk %s diminta ke DJP. Segarkan SPT ini untuk melihat kodenya.", spt.name)
        return spt._notify(message)
