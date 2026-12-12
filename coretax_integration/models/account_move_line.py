from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import frozendict
from odoo.tools.sql import column_exists, create_column

from .coretax_faktur import RECREATE_STATES

# Satuan Coretax khusus jasa (Tahun, Bulan, Minggu, Hari, Jam, Menit, Persen, Kegiatan, Laporan); Lainnya (UM.0033)
# berlaku untuk barang dan jasa. Sama dengan satuanCocokJenis PajakMu (packages/shared/src/coretax.ts).
SERVICE_ONLY_UNITS = frozenset(f"UM.{n:04d}" for n in range(23, 32))
UNIT_FOR_BOTH = "UM.0033"
UNIT_DEFAULT_XMLID = "l10n_id_efaktur_coretax.uom_code_0018"  # Unit: bawaan Odoo untuk satuan tanpa kode Coretax
UNIT_FOR_BOTH_XMLID = "l10n_id_efaktur_coretax.uom_code_0033"


def _unit_fits(code, service):
    """Kode satuan Coretax cocok dengan jenis baris: UM.0023-UM.0031 khusus jasa, UM.0033 untuk keduanya."""
    return code == UNIT_FOR_BOTH or (code in SERVICE_ONLY_UNITS) == service


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    coretax_tax_object_id = fields.Many2one(
        "coretax.tax.object", string="Kode objek PPh (Coretax)",
        compute="_compute_coretax_tax_object_id", store=True, readonly=False, copy=True, index="btree_not_null",
        help="Kode objek pajak PPh baris ini. Terisi otomatis dari pajak PPh pada baris; "
             "dapat diganti bila kode objek berbeda.")

    coretax_item_type = fields.Selection(
        [("goods", "Barang"), ("service", "Jasa")], string="Jenis (Coretax)",
        compute="_compute_coretax_item", store=True, readonly=False, copy=True,
        help="Jenis baris di e-Faktur. Terisi dari produk; dapat diganti. Kosong = ikut produk.")
    coretax_product_code_id = fields.Many2one(
        "l10n_id_efaktur_coretax.product.code", string="Kode barang/jasa (Coretax)",
        compute="_compute_coretax_item", store=True, readonly=False, copy=True, index="btree_not_null",
        help="Kode barang/jasa baris di e-Faktur. Terisi dari produk; dapat diganti. Kosong = ikut produk.")
    coretax_uom_code_id = fields.Many2one(
        "l10n_id_efaktur_coretax.uom.code", string="Satuan (Coretax)",
        compute="_compute_coretax_uom_code", store=True, readonly=False, copy=True,
        help="Kode satuan baris di e-Faktur. Terisi dari kode Coretax satuan (UoM) baris; baris jasa dengan satuan "
             "barang (mis. Units, UM.0018) memakai Lainnya (UM.0033), yang sah untuk barang dan jasa. Dapat diganti.")
    coretax_unit_kind = fields.Selection(
        [("goods", "Barang"), ("service", "Jasa")], string="Jenis untuk satuan", compute="_compute_coretax_unit_kind",
        help="Jenis yang dikirim (pilihan baris, atau jenis produk bila kosong): menyaring pilihan Satuan (Coretax).")

    def _auto_init(self):
        # kolom dibuat langsung (kosong) agar upgrade tidak menghitung ulang seluruh journal item;
        # baris lama memang kosong dan memakai produknya.
        for name, kind in (("coretax_tax_object_id", "int4"), ("coretax_item_type", "varchar"),
                           ("coretax_product_code_id", "int4"), ("coretax_uom_code_id", "int4")):
            if not column_exists(self.env.cr, "account_move_line", name):
                create_column(self.env.cr, "account_move_line", name, kind)
        return super()._auto_init()

    def copy_data(self, default=None):
        # nilai False eksplisit (baris lama sebelum pajaknya diberi kode objek) jangan disalin,
        # agar compute mengisinya dari pajak.
        vals_list = super().copy_data(default)
        for vals in vals_list:
            for name in ("coretax_tax_object_id", "coretax_item_type", "coretax_product_code_id", "coretax_uom_code_id"):
                if name in vals and not vals[name]:
                    del vals[name]
        return vals_list

    @api.depends("product_id")
    def _compute_coretax_item(self):
        for line in self:
            if line.display_type == "product" and line.move_id.move_type == "out_invoice" and line.product_id:
                line.coretax_item_type = "service" if line.product_id.type == "service" else "goods"
                line.coretax_product_code_id = line.product_id.l10n_id_product_code
            else:
                # baris lain (atau tanpa produk) menyimpan pilihan yang sudah ada
                line.coretax_item_type = line.coretax_item_type
                line.coretax_product_code_id = line.coretax_product_code_id

    @api.depends("coretax_item_type", "product_id.type")
    def _compute_coretax_unit_kind(self):
        for line in self:
            line.coretax_unit_kind = "service" if line._coretax_is_service() else "goods"

    def _coretax_is_service(self):
        """Jenis yang dikirim: pilihan baris, atau jenis produk bila kosong."""
        self.ensure_one()
        return (self.coretax_item_type or ("service" if self.product_id.type == "service" else "goods")) == "service"

    def _coretax_default_uom_code(self):
        """Kode satuan Coretax dari satuan (UoM) baris (tanpa kode: Unit, UM.0018). Bila tidak cocok dengan jenis
        baris (mis. jasa bersatuan Units), Lainnya (UM.0033) yang sah untuk barang dan jasa."""
        self.ensure_one()
        unit = self.product_uom_id.l10n_id_uom_code or self.env.ref(UNIT_DEFAULT_XMLID, raise_if_not_found=False)
        if unit and not _unit_fits(unit.code, self._coretax_is_service()):
            return self.env.ref(UNIT_FOR_BOTH_XMLID, raise_if_not_found=False) or unit
        return unit or self.env["l10n_id_efaktur_coretax.uom.code"]

    def _coretax_uom_code(self):
        """Kode satuan yang dikirim: Satuan (Coretax) baris; baris lama yang kosong memakai bawaannya."""
        self.ensure_one()
        return self.coretax_uom_code_id or self._coretax_default_uom_code()

    @api.depends("product_uom_id", "product_id")
    def _compute_coretax_uom_code(self):
        # Ganti satuan (UoM) atau produk menghitung ulang. Ganti jenis tidak di sini (onchange/write di bawah): satuan
        # yang masih cocok dengan jenis baru dipertahankan, sama dengan wizard Atur barang/jasa.
        for line in self:
            if line.display_type == "product" and line.move_id.move_type == "out_invoice":
                line.coretax_uom_code_id = line._coretax_default_uom_code()
            else:
                line.coretax_uom_code_id = line.coretax_uom_code_id

    def _coretax_fit_unit_to_type(self):
        """Sesudah jenis berganti: Satuan (Coretax) yang tidak cocok dengan jenis baru diganti satuan bawaannya; yang
        masih cocok (mis. Lainnya, UM.0033) tetap."""
        for line in self:
            unit = line.coretax_uom_code_id
            if (line.display_type == "product" and line.move_id.move_type == "out_invoice" and unit
                    and not _unit_fits(unit.code, line._coretax_is_service())):
                line.coretax_uom_code_id = line._coretax_default_uom_code()

    @api.onchange("coretax_item_type")
    def _onchange_coretax_item_type_unit(self):
        self._coretax_fit_unit_to_type()

    def write(self, vals):
        result = super().write(vals)
        if "coretax_item_type" in vals and "coretax_uom_code_id" not in vals:
            self._coretax_fit_unit_to_type()
        return result

    @api.model
    def _coretax_fill_missing_uom_codes(self):
        """Migrasi 1.21.0: Satuan (Coretax) baris lama yang masih kosong (kolom dibuat kosong saat upgrade 1.20.0) diisi
        satuan yang akan dikirim, supaya tampil di daftar baris; hanya faktur pelanggan tanpa e-Faktur aktif."""
        lines = self.sudo().search([
            ("display_type", "=", "product"), ("coretax_uom_code_id", "=", False),
            ("move_id.move_type", "=", "out_invoice"), ("move_id.state", "!=", "cancel"),
            "|", ("move_id.coretax_faktur_id", "=", False), ("move_id.coretax_state", "in", list(RECREATE_STATES)),
        ])
        by_unit = {}
        for line in lines:
            unit = line._coretax_default_uom_code()
            if unit:
                by_unit.setdefault(unit, []).append(line.id)
        for unit, ids in by_unit.items():
            self.sudo().browse(ids).write({"coretax_uom_code_id": unit.id})

    def _coretax_item_mismatch(self):
        """Pesan galat bila kode barang/jasa pilihan tidak sejenis dengan jenis baris, selain itu False."""
        self.ensure_one()
        kind = self.coretax_product_code_id.coretax_kind
        if not (self.coretax_item_type and kind and kind != self.coretax_item_type):
            return False
        labels = {"goods": _("barang"), "service": _("jasa")}
        return _("Baris '%(baris)s': kode %(kode)s adalah kode %(jenis_kode)s, tetapi jenis baris dipilih %(jenis_baris)s. "
                 "Samakan jenis atau ganti kodenya.",
                 baris=self.name or self.display_name, kode=self.coretax_product_code_id.code,
                 jenis_kode=labels[kind], jenis_baris=labels[self.coretax_item_type])

    def _coretax_unit_mismatch(self):
        """Pesan galat bila Satuan (Coretax) baris tidak cocok dengan jenisnya (barang/jasa), selain itu False. Satuan
        dan jenis sama dengan yang dikirim."""
        self.ensure_one()
        if self.currency_id.compare_amounts(self.price_subtotal, 0) < 0:
            return False  # baris negatif (mis. diskon) bukan barang/jasa; Odoo 16 tidak membagikannya ke baris lain
        unit = self._coretax_uom_code()
        service = self._coretax_is_service()
        if not unit or _unit_fits(unit.code, service):
            return False
        values = {"baris": self.name or self.display_name, "nama": unit.name, "kode": unit.code}
        if service:
            return _("Baris '%(baris)s' berjenis jasa, tetapi Satuan (Coretax)-nya %(nama)s (%(kode)s) hanya untuk "
                     "barang: pilih Satuan (Coretax) di baris faktur (faktur terposting: lewat Atur barang/jasa), mis. "
                     "Jam (UM.0027), Hari (UM.0026), Kegiatan (UM.0030) atau Lainnya (UM.0033).", **values)
        return _("Baris '%(baris)s' berjenis barang, tetapi Satuan (Coretax)-nya %(nama)s (%(kode)s) khusus jasa: pilih "
                 "Satuan (Coretax) di baris faktur (faktur terposting: lewat Atur barang/jasa), mis. Unit (UM.0018) "
                 "atau Lainnya (UM.0033). Bila baris ini memang jasa, ubah jenisnya.", **values)

    @api.depends("tax_ids")
    def _compute_coretax_tax_object_id(self):
        for line in self:
            if line.display_type == "product":
                pph = line.tax_ids.filtered("coretax_tax_object_id")[:1]
                line.coretax_tax_object_id = pph.coretax_tax_object_id
            else:
                # journal item pajak menerima nilainya lewat grouping key; jangan dikosongkan
                line.coretax_tax_object_id = line.coretax_tax_object_id

    # ── journal item PPh per kode objek (mesin pajak Odoo 16) ──────────
    # Kunci pengelompokan journal item pajak (compute_all_tax di baris dasar, tax_key di baris pajak) diberi kode
    # objek PPh, sehingga satu pajak PPh dengan kode objek berbeda menjadi journal item terpisah. Kunci yang sama
    # menjadi nilai journal item pajak baru, jadi kode objeknya ikut tersimpan. Pajak selain PPh memakai False.
    @api.depends("coretax_tax_object_id")
    def _compute_all_tax(self):
        super()._compute_all_tax()
        Repartition = self.env["account.tax.repartition.line"]
        for line in self:
            if not line.compute_all_tax:
                continue
            values = {}
            for key, vals in line.compute_all_tax.items():
                if "tax_repartition_line_id" in key:
                    tax_object = False
                    tax = Repartition.browse(key["tax_repartition_line_id"]).tax_id
                    if tax.coretax_tax_object_id:
                        tax_object = (line.coretax_tax_object_id or tax.coretax_tax_object_id).id
                    key = frozendict({**key, "coretax_tax_object_id": tax_object})
                values[key] = vals
            line.compute_all_tax = values

    @api.depends("coretax_tax_object_id")
    def _compute_tax_key(self):
        super()._compute_tax_key()
        for line in self.filtered("tax_repartition_line_id"):
            line.tax_key = frozendict({**line.tax_key, "coretax_tax_object_id": line.coretax_tax_object_id.id or False})

    @api.constrains("tax_ids", "coretax_tax_object_id")
    def _check_coretax_pph_line(self):
        for line in self.filtered(lambda l: l.display_type == "product"):
            pph_taxes = line.tax_ids.filtered("coretax_tax_object_id")
            if len(pph_taxes) > 1:
                raise ValidationError(_("Satu baris hanya boleh memakai satu pajak PPh."))
            if pph_taxes and not line.coretax_tax_object_id:
                raise ValidationError(_(
                    "Baris dengan pajak PPh wajib punya kode objek pajak. "
                    "Pilih kode objek di kolom Kode objek."))
            if pph_taxes and line.coretax_tax_object_id \
                    and line.coretax_tax_object_id.jenis != pph_taxes.coretax_tax_object_id.jenis:
                raise ValidationError(_(
                    "Jenis kode objek pajak pada baris '%(line)s' harus sama dengan jenis kode objek pajak PPh-nya.",
                    line=line.name or line.display_name))
