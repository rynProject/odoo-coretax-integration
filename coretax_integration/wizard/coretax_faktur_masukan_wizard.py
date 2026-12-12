from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..tools.client import AksaTaxError
from ..tools.kunci import db_uuid, ringkas
from .coretax_faktur_masukan_sync_wizard import BULAN

# Sama dengan FM_ALASAN_INVALID di paket shared PajakMu (efaktur-ext.ts).
ALASAN_INVALID = [
    ("Tidak ada transaksi (faktur fiktif)", "Tidak ada transaksi (faktur fiktif)"),
    ("Transaksi tidak sesuai faktur (TBTS)", "Transaksi tidak sesuai faktur (TBTS)"),
    ("Pembeli pada faktur bukan entitas ini", "Pembeli pada faktur bukan entitas ini"),
]
VOID_STATES = ("batal", "invalid")
CHUNK = 500  # batas ids per permintaan PajakMu
MIN_ALASAN = 3
MIN_KETERANGAN = 10
SKIPPED_SHOWN = 5
MAX_MASA_KREDIT = 3  # Pasal 9 ayat (9) UU PPN: masa faktur s.d. 3 masa sesudahnya (alasanTolakKredit PajakMu)


class CoretaxFakturMasukanDecisionWizard(models.TransientModel):
    """Keputusan pengkreditan faktur masukan: kreditkan, tidak dikreditkan, atau tandai tidak valid.

    PajakMu menyimpan keputusan lalu mengonfirmasinya ke DJP lewat antrean. Faktur yang dilewati PajakMu ditampilkan
    dengan alasannya; daftar masa terkait dibaca ulang setelahnya."""

    _name = "coretax.faktur.masukan.decision.wizard"
    _description = "Keputusan pengkreditan faktur masukan"

    mode = fields.Selection([("kredit", "Kreditkan"), ("tidak", "Tidak dikreditkan"), ("invalid", "Tidak valid")],
                            string="Keputusan", required=True, default="kredit")
    masukan_ids = fields.Many2many("coretax.faktur.masukan", "coretax_fm_decision_rel", "wizard_id", "masukan_id",
                                  string="Faktur masukan")
    count = fields.Integer(string="Jumlah faktur", compute="_compute_count")
    masa_kredit = fields.Selection([(str(i + 1), name) for i, name in enumerate(BULAN)], string="Masa kredit",
                                   compute="_compute_period", store=True, readonly=False)
    tahun_kredit = fields.Integer(string="Tahun kredit", compute="_compute_period", store=True, readonly=False)
    alasan = fields.Char(string="Alasan")
    alasan_invalid = fields.Selection(ALASAN_INVALID, string="Alasan penandaan")
    keterangan = fields.Text(string="Keterangan")

    @api.depends("masukan_ids")
    def _compute_count(self):
        for wiz in self:
            wiz.count = len(wiz.masukan_ids)

    @api.depends("masukan_ids")
    def _compute_period(self):
        for wiz in self:
            first = wiz.masukan_ids[:1]
            wiz.masa_kredit = str(first.masa_pajak) if first.masa_pajak else False
            wiz.tahun_kredit = first.tahun_pajak or fields.Date.context_today(wiz).year

    def _validate(self, rows):
        self.ensure_one()
        if self.mode == "kredit":
            if not self.masa_kredit:
                raise UserError(_("Pilih masa kredit."))
            if not 2020 <= (self.tahun_kredit or 0) <= 2100:
                raise UserError(_("Tahun kredit harus antara 2020 dan 2100."))
            self._validate_period(rows)
        elif self.mode == "tidak":
            if len((self.alasan or "").strip()) < MIN_ALASAN:
                raise UserError(_("Alasan minimal %s karakter, agar keputusan tercatat di log audit.", MIN_ALASAN))
        else:
            if not self.alasan_invalid:
                raise UserError(_("Alasan penandaan wajib dipilih."))
            if len((self.keterangan or "").strip()) < MIN_KETERANGAN:
                raise UserError(_("Keterangan minimal %s karakter.", MIN_KETERANGAN))

    def _validate_period(self, rows):
        """Masa kredit dihitung dari masa faktur, sama dengan PajakMu; ditolak sebelum ada yang dikirim."""
        problems = []
        for rec in rows.filtered(lambda r: r.masa_pajak and r.tahun_pajak):
            gap = (self.tahun_kredit - rec.tahun_pajak) * 12 + (int(self.masa_kredit) - rec.masa_pajak)
            nomor = rec.nomor_faktur or rec.aksatax_id
            if gap < 0:
                problems.append(_("%s: masa pengkreditan tidak boleh sebelum masa faktur", nomor))
            elif gap > MAX_MASA_KREDIT:
                problems.append(_("%s: melewati batas 3 masa setelah masa faktur", nomor))
        if problems:
            raise UserError("\n".join([_("Masa kredit %(masa)s/%(tahun)s tidak bisa dipakai untuk %(count)s faktur:",
                                          masa=self.masa_kredit, tahun=self.tahun_kredit, count=len(problems))]
                                       + problems))

    def _key(self, rows):
        """Kunci per wizard, keputusan, dan faktur: klik ulang Konfirmasi sesudah waktu habis memakai kunci yang sama.
        Keputusan di wizard baru selalu mendapat kunci baru walau isinya sama dengan keputusan lama (siklus kredit masa
        10 -> 11 -> 10, atau keputusan yang dulu dilewati karena masih diproses DJP): PajakMu memutar ulang jawaban
        sukses selama 24 jam."""
        decision = [self.mode, self.masa_kredit or "", self.tahun_kredit or 0, (self.alasan or "").strip(),
                    self.alasan_invalid or "", (self.keterangan or "").strip()]
        return (f"odoo-{db_uuid(self.env)}-faktur-masukan-{self.id}-{self.mode}-"
                f"{ringkas(decision, rows.mapped('aksatax_id'))}")

    def _post(self, client, rows):
        ids = rows.mapped("aksatax_id")
        key = self._key(rows)
        if self.mode == "kredit":
            return client.credit_faktur_masukan(ids, int(self.masa_kredit), self.tahun_kredit, key)
        if self.mode == "tidak":
            return client.uncredit_faktur_masukan(ids, self.alasan.strip(), key)
        return client.invalid_faktur_masukan(ids, self.alasan_invalid, self.keterangan.strip(), key)

    def action_confirm(self):
        self.ensure_one()
        rows = self.masukan_ids.filtered(lambda rec: rec.state not in VOID_STATES)
        if not rows:
            raise UserError(_("Faktur masukan yang dipilih tidak bisa diputuskan: sudah batal atau ditandai tidak valid."))
        self._validate(rows)
        # Tiap perusahaan punya koneksi (NPWP) PajakMu sendiri: kirim dan baca ulang per perusahaan.
        # Odoo 16 belum punya recordset.grouped()
        batches = [(self.env["coretax.connection"]._for_company(company),
                    rows.filtered(lambda rec, company=company: rec.company_id == company))
                   for company in rows.company_id]
        updated, skipped, pembetulan, notes, sent = 0, [], [], [], []
        for connection, company_rows in batches:
            client = connection._client()
            for start in range(0, len(company_rows), CHUNK):
                try:
                    result = self._post(client, company_rows[start:start + CHUNK])
                except AksaTaxError as exc:
                    message = exc.full_message()
                    if exc.code == "TIMEOUT" or exc.status in (502, 503, 504):
                        message += " " + _("Keputusan mungkin sudah diterima PajakMu. Ulangi dengan tombol yang sama dari "
                                           "jendela ini (bukan jendela baru), supaya tidak diproses dua kali.")
                    if len(batches) > 1:
                        message = f"{connection.company_id.name}: {message}"
                    if sent:
                        message += "\n" + _("Keputusan untuk %s sudah diantrekan ke DJP.", ", ".join(sent))
                    raise UserError(message) from exc
                updated += result.get("updated") or 0
                skipped += result.get("skipped") or []
                pembetulan += result.get("pembetulan") or []
            sent.append(connection.company_id.name)
            for masa, tahun in sorted({(rec.masa_pajak, rec.tahun_pajak) for rec in company_rows}):
                try:
                    self.env["coretax.faktur.masukan"]._sync_period(connection, masa or None, tahun or None)
                except UserError:
                    notes.append(_("Daftar belum bisa dibaca ulang dari PajakMu; segarkan manual.") if len(batches) == 1
                                 else _("Daftar %s belum bisa dibaca ulang dari PajakMu; segarkan manual.",
                                        connection.company_id.name))
                    break
        message = [_("%(done)s faktur masukan diputuskan dan diantrekan ke DJP.", done=updated)]
        if skipped:
            message.append(_("%s faktur dilewati PajakMu:", len(skipped)))
            message += [f"{item.get('nomorFaktur') or item.get('id')}: {item.get('alasan')}" for item in skipped[:SKIPPED_SHOWN]]
            if len(skipped) > SKIPPED_SHOWN:
                message.append("...")
        if pembetulan:
            message.append(_("%s faktur menyentuh SPT Masa PPN yang sudah dilaporkan: perlu pembetulan SPT Masa PPN.",
                             len(pembetulan)))
        message += notes
        kind = "warning" if skipped or pembetulan or notes else "success"
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"title": _("Faktur Masukan"), "message": "\n".join(message), "type": kind,
                           "sticky": kind != "success", "next": {"type": "ir.actions.client", "tag": "soft_reload"}}}
