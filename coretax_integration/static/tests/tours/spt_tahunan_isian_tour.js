/** @odoo-module **/
import { registry } from "@web/core/registry";

// Kolom isian menyimpan nilainya pada event change (saat kolom ditinggalkan), jadi langkah isi memicunya langsung.
function isi(nilai) {
    return function () {
        const input = this.$anchor[0];
        input.value = nilai;
        input.dispatchEvent(new Event("change", { bubbles: true }));
    };
}

registry.category("web_tour.tours").add("coretax_spt_tahunan_isian_tour", {
    test: true,
    steps: () => [
        {
            content: "Catat pendengar beforeunload yang dipasang layar Isi SPT",
            trigger: ".o_form_view button[name='action_open_isian']",
            run() {
                const asli = window.addEventListener;
                window.__isiAddEventListener = asli;
                window.__isiBeforeUnload = [];
                window.addEventListener = function (type, fn, ...rest) {
                    if (type === "beforeunload") {
                        window.__isiBeforeUnload.push(fn);
                    }
                    return asli.call(this, type, fn, ...rest);
                };
            },
        },
        {
            content: "Buka layar Isi SPT dari form SPT Tahunan",
            trigger: ".o_form_view button[name='action_open_isian']",
            run: "click",
        },
        {
            content: "Ubah tarif di tab Induk",
            trigger: ".o_coretax_isian [data-kunci='MainForm.TaxRate'] select",
            run: "text B",
        },
        {
            content: "Kolom yang berubah ditandai",
            trigger: ".o_coretax_isian [data-kunci='MainForm.TaxRate'].o_isi_berubah",
            isCheck: true,
        },
        {
            // Runner tour Odoo 17 memasang pendengar beforeunload sendiri sebelum menjalankan setiap `run`; pendengar
            // langkah berikutnya tidak boleh ikut tercatat (bila dipanggil, langkahnya dianggap memuat ulang halaman).
            content: "Berhenti mencatat pendengar beforeunload",
            trigger: ".o_coretax_isian [data-kunci='MainForm.TaxRate'].o_isi_berubah",
            run() {
                window.addEventListener = window.__isiAddEventListener;
            },
        },
        {
            content: "Menutup tab browser saat ada perubahan meminta konfirmasi",
            trigger: ".o_coretax_isian [data-kunci='MainForm.TaxRate'].o_isi_berubah",
            run() {
                // Tidak di-dispatch ke window: runner tour Odoo 17 lalu menganggap langkah ini memuat ulang halaman dan
                // tidak melanjutkan tour.
                const ev = new Event("beforeunload", { cancelable: true });
                for (const fn of window.__isiBeforeUnload || []) {
                    fn.call(window, ev);
                }
                if (!ev.defaultPrevented) {
                    throw new Error("beforeunload tidak dicegah padahal ada perubahan");
                }
            },
        },
        {
            content: "Simpan isian induk",
            trigger: ".o_isi_simpan:enabled",
            run: "click",
        },
        {
            content: "Isian terkunci selama menyimpan",
            trigger: ".o_coretax_isian [data-kunci='MainForm.TaxRate'] select:disabled",
            isCheck: true,
        },
        {
            content: "Versi isian baru dari PajakMu",
            trigger: ".o_isi_meta:contains(Versi isian 4)",
            isCheck: true,
        },
        {
            content: "Buka tab Lampiran",
            trigger: ".o_isi_tab[data-tab='lampiran']",
            run: "click",
        },
        {
            content: "Pilih Lampiran VII",
            trigger: ".o_isi_lampiran_item[data-lampiran='L7']",
            run: "click",
        },
        {
            content: "Tambah baris tabel",
            trigger: ".o_isi_tabel[data-bagian='L7FormData.List'] .o_isi_tambah",
            run: "click",
        },
        {
            content: "Isi nama di baris baru",
            trigger: ".o_isi_baris.is-baru [data-kunci='Name'] input",
            run: isi("PT B"),
        },
        {
            content: "Isi jumlah di baris baru",
            trigger: ".o_isi_baris.is-baru [data-kunci='Amount'] input",
            run: isi("1500"),
        },
        {
            content: "Simpan tabel",
            trigger: ".o_isi_tabel[data-bagian='L7FormData.List'] .o_isi_simpan_tabel:enabled",
            run: "click",
        },
        {
            content: "Baris baru tersimpan",
            trigger: ".o_isi_meta:contains(Versi isian 5)",
            isCheck: true,
        },
        {
            content: "Buka tab Dokumen pendukung",
            trigger: ".o_isi_tab[data-tab='dokumen']",
            run: "click",
        },
        {
            content: "Unggah laporan keuangan (PDF)",
            trigger: ".o_isi_dok[data-jns='IA1'] .o_isi_unggah",
            run() {
                const input = this.$anchor[0].querySelector("input[type='file']");
                const data = new DataTransfer();
                data.items.add(new File(["%PDF-1.4 laporan"], "lk.pdf", { type: "application/pdf" }));
                input.files = data.files;
                input.dispatchEvent(new Event("change", { bubbles: true }));
            },
        },
        {
            content: "Nama berkas tampil di slotnya",
            trigger: ".o_isi_dok[data-jns='IA1'] .o_isi_berkas:contains(lk.pdf)",
            isCheck: true,
        },
    ],
});
