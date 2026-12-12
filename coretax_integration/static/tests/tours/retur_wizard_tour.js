/** @odoo-module **/
import { registry } from "@web/core/registry";

// Wizard nota retur di browser: isian readonly hasil pencarian (ID faktur masukan, sisa) harus ikut tersimpan saat
// Kirim; web client tidak mengirim field readonly tanpa force_save.
// Runner tour Odoo 17 mencari pemicu di dalam modal yang terbuka; pemicu yang diawali `.modal` memakai
// `in_modal: false` agar dicari dari dokumen.
registry.category("web_tour.tours").add("coretax_retur_wizard_tour", {
    test: true,
    steps: () => [
        {
            content: "Buka wizard nota retur dari nota kredit vendor",
            trigger: ".o_form_view button[name='action_coretax_open_retur_wizard']",
            run: "click",
        },
        {
            content: "Faktur masukan asal ditemukan, barang/jasanya tampil",
            trigger: ".modal .o_field_widget[name='line_ids'] .o_data_row:contains(product_a)",
            in_modal: false,
            isCheck: true,
        },
        {
            content: "Faktur masukan asal tampil",
            trigger: ".modal .o_field_widget[name='faktur_masukan_info']:contains(PT Vendor)",
            in_modal: false,
            isCheck: true,
        },
        {
            // langsung Kirim: hasil pencarian baru ada di layar, belum tersimpan di server
            content: "Kirim nota retur",
            trigger: ".modal .modal-footer button[name='action_confirm']",
            in_modal: false,
            run: "click",
        },
        {
            content: "Nota retur terbuka sesudah terkirim",
            trigger: ".o_action_manager .o_form_view .o_field_widget[name='nomor_dokumen_retur']",
            isCheck: true,
        },
    ],
});
