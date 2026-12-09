from . import controllers, models, tools, wizard


def _coretax_post_init(env):
    """Isi jenis kode barang/jasa, lalu muat pajak PPh untuk perusahaan yang sudah memakai chart template `id`."""
    env["l10n_id_efaktur_coretax.product.code"]._coretax_fill_kind()
    companies = env["res.company"].search([("chart_template", "=", "id"), ("parent_id", "=", False)],
                                          order="parent_path")
    for company in companies:
        # sudo: di Odoo 17 env.company menolak perusahaan yang tidak bisa diakses pengguna aktif
        Template = env["account.chart.template"].sudo().with_company(company)
        data = {
            "account.account": {
                xmlid: values for xmlid, values in Template._get_id_coretax_account_account().items()
                if not Template.ref(xmlid, raise_if_not_found=False)
            },
            "account.tax.group": {
                xmlid: values for xmlid, values in Template._get_id_coretax_account_tax_group().items()
                if not Template.ref(xmlid, raise_if_not_found=False)
            },
            "account.tax": {
                xmlid: values for xmlid, values in Template._get_id_coretax_account_tax().items()
                if not Template.ref(xmlid, raise_if_not_found=False)
            },
        }
        Template._load_data(data)
