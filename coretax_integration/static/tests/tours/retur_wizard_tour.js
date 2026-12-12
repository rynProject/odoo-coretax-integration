/** @odoo-module **/
import tour from "web_tour.tour";

// Wizard nota retur di browser: isian readonly hasil pencarian (ID faktur masukan, sisa) harus ikut tersimpan saat
// Kirim; web client tidak mengirim field readonly tanpa force_save.

// Langkah periksa: Odoo 16 mengklik pemicu langkah yang tidak punya `run`, jadi langkah periksa diberi run kosong.
function periksa() {}

tour.register("coretax_retur_wizard_tour", { test: true }, [
    {
        content: "Buka wizard nota retur dari nota kredit vendor",
        trigger: ".o_form_view button[name='action_coretax_open_retur_wizard']",
        run: "click",
    },
    {
        content: "Faktur masukan asal ditemukan, barang/jasanya tampil",
        trigger: ".modal .o_field_widget[name='line_ids'] .o_data_row:contains(product_a)",
        in_modal: false,
        run: periksa,
    },
    {
        content: "Faktur masukan asal tampil",
        trigger: ".modal .o_field_widget[name='faktur_masukan_info']:contains(PT Vendor)",
        in_modal: false,
        run: periksa,
    },
    {
        // langsung Kirim: hasil pencarian baru ada di layar, belum tersimpan di server
        content: "Kirim nota retur",
        trigger: ".modal-footer button[name='action_confirm']",
        in_modal: false,
        run: "click",
    },
    {
        content: "Nota retur terbuka sesudah terkirim",
        trigger: ".o_action_manager .o_form_view .o_field_widget[name='nomor_dokumen_retur']",
        in_modal: false,
        run: periksa,
    },
]);
