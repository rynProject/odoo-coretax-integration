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

function pilihBerkas(nama, isiBerkas, tipe) {
    return function () {
        const input = this.$anchor[0].querySelector("input[type='file']");
        const data = new DataTransfer();
        data.items.add(new File([isiBerkas], nama, { type: tipe }));
        input.files = data.files;
        input.dispatchEvent(new Event("change", { bubbles: true }));
    };
}

function harus(syarat, pesan) {
    if (!syarat) {
        throw new Error(pesan);
    }
}

// Kolom pilihan berupa <select> berisi opsi dari definisi form (bukan kotak teks bebas).
function adaOpsi(...kode) {
    return function () {
        const ada = [...this.$anchor[0].options].map((o) => o.value);
        harus(kode.every((k) => ada.includes(k)), `opsi ${ada.join(",")} tidak memuat ${kode.join(",")}`);
    };
}

const TABEL = ".o_isi_tabel[data-bagian='L7FormData.List']";
const DIALOG_UBAHAN = ".modal:contains(Ada perubahan yang belum disimpan)";
// Runner tour Odoo 17 mencari pemicu di dalam modal yang terbuka; langkah yang pemicunya diawali `.modal` memakai
// `in_modal: false` agar dicari dari dokumen.

registry.category("web_tour.tours").add("coretax_spt_tahunan_isian_tour", {
    test: true,
    steps: () => [
        {
            content: "Catat pendengar beforeunload yang dipasang layar Isi SPT",
            trigger: ".o_form_view button[name='action_open_isian']",
            run() {
                const asli = window.addEventListener;
                window.__isiAddEventListenerAsli = asli;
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
                window.addEventListener = window.__isiAddEventListenerAsli;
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
                harus(ev.defaultPrevented, "beforeunload tidak dicegah padahal ada perubahan");
            },
        },
        {
            content: "Pindah tab saat ada perubahan: muncul konfirmasi",
            trigger: ".o_isi_tab[data-tab='lampiran']",
            run: "click",
        },
        {
            content: "Tutup konfirmasi: tetap di tab Induk",
            trigger: `${DIALOG_UBAHAN} .modal-header .btn-close`,
            in_modal: false,
            run: "click",
        },
        {
            content: "Perubahan masih ada di tab Induk",
            trigger: ".o_isi_tab.is-active[data-tab='induk']",
            isCheck: true,
        },
        {
            content: "Tombol Kembali saat ada perubahan: muncul konfirmasi",
            trigger: ".o_coretax_isian:not(:has(.modal)) .o_isi_kembali",
            run: "click",
        },
        {
            content: "Tutup konfirmasi: layar tidak ditinggalkan",
            trigger: `${DIALOG_UBAHAN} .modal-header .btn-close`,
            in_modal: false,
            run: "click",
        },
        {
            content: "Simpan isian induk",
            trigger: "body:not(:has(.modal)) .o_isi_simpan:enabled",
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
        // ── konflik versi: perubahan lokal tidak dibuang ──
        {
            content: "Jawab pertanyaan fasilitas",
            trigger: ".o_coretax_isian [data-kunci='MainForm.FgL7'] select:enabled",
            run: "text ya",
        },
        {
            content: "Simpan: isian sudah diubah di tempat lain",
            trigger: ".o_isi_simpan:enabled",
            run: "click",
        },
        {
            content: "Pilih Muat data terbaru",
            trigger: ".o_isi_galat .o_isi_muat_terbaru",
            run: "click",
        },
        {
            content: "Isian terbaru dimuat; jawaban yang juga berubah di PajakMu ditandai, nilai lokal tetap",
            trigger: ".o_isi_meta:contains(Versi isian 6)",
            run() {
                const kolom = document.querySelector(".o_coretax_isian [data-kunci='MainForm.FgL7']");
                harus(kolom.classList.contains("o_isi_galat"), "jawaban yang bentrok tidak ditandai");
                harus(kolom.querySelector("select").value === "ya", "nilai lokal jawaban hilang");
                harus(kolom.textContent.includes("nilai di PajakMu sekarang: tidak"), "pesan bentrok tidak tampil");
                const tarif = document.querySelector(".o_coretax_isian [data-kunci='MainForm.TaxRate'] select");
                harus(tarif.value === "A", "tarif terbaru dari PajakMu tidak tampil");
            },
        },
        {
            content: "Simpan lagi dengan versi terbaru",
            trigger: ".o_isi_simpan:enabled",
            run: "click",
        },
        {
            content: "Tersimpan",
            trigger: ".o_isi_meta:contains(Versi isian 7)",
            isCheck: true,
        },
        // ── lampiran ──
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
            content: "Ubah catatan lampiran",
            trigger: ".o_isi_lampiran_panel[data-lampiran='L7'] [data-kunci='L7FormData.Note'] input",
            run: isi("catatan sementara"),
        },
        {
            content: "Pindah lampiran saat ada perubahan: muncul konfirmasi",
            trigger: ".o_isi_lampiran_panel[data-lampiran='L7'] [data-kunci='L7FormData.Note'].o_isi_berubah",
            run() {
                document.querySelector(".o_isi_lampiran_item[data-lampiran='L1']").click();
            },
        },
        {
            content: "Buang perubahan",
            trigger: `${DIALOG_UBAHAN} .modal-footer .btn-secondary`,
            in_modal: false,
            run: "click",
        },
        {
            content: "Lampiran I terbuka",
            trigger: ".o_isi_lampiran_panel[data-lampiran='L1']",
            isCheck: true,
        },
        {
            content: "Kembali ke Lampiran VII",
            trigger: ".o_isi_lampiran_item[data-lampiran='L7']",
            run: "click",
        },
        {
            content: "Isian pilihan di lampiran tampil sebagai daftar pilihan",
            trigger: ".o_coretax_isian [data-kunci='L7FormData.Kind'] select",
            run: adaOpsi("A", "B"),
        },
        {
            content: "Kolom pilihan di grid tabel tampil sebagai daftar pilihan",
            trigger: `${TABEL} .o_isi_baris[data-baris='7'] [data-kunci='Kind'] select`,
            run: adaOpsi("A", "B"),
        },
        {
            content: "Kolom wajib bertanda * di kepala grid",
            trigger: `${TABEL} th:contains(Nama) .text-danger`,
            isCheck: true,
        },
        {
            content: "Tambah baris tabel",
            trigger: `${TABEL} .o_isi_tambah`,
            run: "click",
        },
        {
            content: "Isi nama di baris baru",
            trigger: ".o_isi_baris.is-baru [data-kunci='Name'] input",
            run: isi("PT B"),
        },
        {
            content: "Isi jumlah gaya Indonesia",
            trigger: ".o_isi_baris.is-baru [data-kunci='Amount'] input",
            run: isi("Rp 1.500,-"),
        },
        {
            content: "Jumlah terbaca 1.500",
            trigger: ".o_isi_baris.is-baru [data-kunci='Amount'].o_isi_berubah:not(.o_isi_galat) input",
            run() {
                harus(this.$anchor[0].value === "1.500", `jumlah terbaca ${this.$anchor[0].value}`);
            },
        },
        {
            content: "Tambah baris kedua tanpa nama",
            trigger: `${TABEL} .o_isi_tambah`,
            run: "click",
        },
        {
            content: "Isi jumlah saja di baris kedua (negatif dalam kurung)",
            trigger: `${TABEL} .o_isi_baris.is-baru:eq(1) [data-kunci='Amount'] input`,
            run: isi("(250)"),
        },
        {
            content: "Simpan tabel",
            trigger: `${TABEL} .o_isi_baris.is-baru:eq(1) [data-kunci='Amount'].o_isi_berubah`,
            run() {
                document.querySelector(`${TABEL} .o_isi_simpan_tabel`).click();
            },
        },
        {
            content: "Kolom wajib kosong ditolak sebelum dikirim",
            trigger: ".o_isi_galat:contains(lengkapi kolom wajib)",
            isCheck: true,
        },
        {
            content: "Sel nama yang wajib ditandai",
            trigger: `${TABEL} .o_isi_baris.is-baru:eq(1) [data-kunci='Name'].o_isi_galat`,
            isCheck: true,
        },
        {
            content: "Hapus baris kedua",
            trigger: `${TABEL} .o_isi_baris.is-baru:eq(1) .o_isi_hapus`,
            run: "click",
        },
        {
            content: "Simpan tabel: PajakMu menolak kolom yang hanya ada di Rinci",
            trigger: `${TABEL}:not(:has(.o_isi_baris.is-baru:eq(1))) .o_isi_simpan_tabel:enabled`,
            run: "click",
        },
        {
            content: "Galat kolom tersembunyi tampil di pesan umum dengan nomor baris",
            trigger: ".o_isi_galat li:contains(Daftar fasilitas baris 2, Tanggal: Tanggal wajib untuk fasilitas)",
            isCheck: true,
        },
        {
            content: "Baris itu ditandai merah",
            trigger: ".o_isi_baris.is-baru.is-galat",
            isCheck: true,
        },
        {
            content: "Buka Rinci baris baru",
            trigger: ".o_isi_baris.is-baru.is-galat .o_isi_rinci:enabled",
            run: "click",
        },
        {
            content: "Galat tampil di kolom Tanggal di Rinci",
            trigger: ".modal [data-kunci='Date'].o_isi_galat .o_isi_pesan:contains(Tanggal wajib untuk fasilitas)",
            in_modal: false,
            isCheck: true,
        },
        {
            content: "Kolom pilihan di Rinci tampil sebagai daftar pilihan",
            trigger: ".modal [data-kunci='Kind'] select",
            in_modal: false,
            run: adaOpsi("A", "B"),
        },
        {
            content: "Isi tanggal di Rinci",
            trigger: ".modal [data-kunci='Date'] input",
            in_modal: false,
            run: isi("2025-03-01"),
        },
        {
            content: "Terapkan",
            trigger: ".modal .o_isi_terapkan:enabled",
            in_modal: false,
            run: "click",
        },
        {
            content: "Baris tidak lagi bertanda galat",
            trigger: "body:not(:has(.modal)) .o_isi_baris.is-baru:not(.is-galat)",
            isCheck: true,
        },
        {
            content: "Simpan tabel lagi",
            trigger: `${TABEL} .o_isi_simpan_tabel:enabled`,
            run: "click",
        },
        {
            content: "Rinci nonaktif selama menyimpan",
            trigger: `${TABEL} .o_isi_baris.is-baru .o_isi_rinci:disabled`,
            isCheck: true,
        },
        {
            content: "Baris baru tersimpan",
            trigger: ".o_isi_meta:contains(Versi isian 8)",
            isCheck: true,
        },
        {
            content: "Ketik jumlah tak terbaca di baris tersimpan",
            trigger: `${TABEL} .o_isi_baris[data-baris='7'] [data-kunci='Amount'] input`,
            run: isi("abc"),
        },
        {
            content: "Teks tak terbaca ditandai",
            trigger: `${TABEL} .o_isi_baris[data-baris='7'] [data-kunci='Amount'].o_isi_galat`,
            isCheck: true,
        },
        {
            // tanda galat baris yang dihapus ikut dibersihkan: Simpan tidak terkunci olehnya
            content: "Tandai baris tersimpan dihapus",
            trigger: `${TABEL} .o_isi_baris[data-baris='7'] .o_isi_hapus:enabled`,
            run: "click",
        },
        {
            content: "Simpan penghapusan",
            trigger: `${TABEL}:has(.o_isi_baris.is-dihapus[data-baris='7']) .o_isi_simpan_tabel:enabled`,
            run: "click",
        },
        {
            content: "Penghapusan tersimpan",
            trigger: ".o_isi_meta:contains(Versi isian 9)",
            isCheck: true,
        },
        {
            content: "Tambah baris lalu biarkan kosong",
            trigger: `${TABEL} .o_isi_tambah`,
            run: "click",
        },
        {
            content: "Ubah catatan lampiran lagi",
            trigger: ".o_isi_lampiran_panel[data-lampiran='L7'] [data-kunci='L7FormData.Note'] input",
            run: isi("Catatan baru"),
        },
        {
            content: "Simpan di kepala layar",
            trigger: ".o_isi_simpan:enabled",
            run: "click",
        },
        {
            content: "Baris kosong dibuang saat menyimpan",
            trigger: ".o_isi_meta:contains(Versi isian 10)",
            run() {
                harus(!document.querySelector(`${TABEL} .o_isi_baris.is-baru`), "baris baru kosong masih tertinggal");
            },
        },
        // ── dokumen pendukung ──
        {
            content: "Buka tab Dokumen pendukung",
            trigger: ".o_isi_tab[data-tab='dokumen']",
            run: "click",
        },
        {
            content: "Berkas dengan jenis yang tidak diterima ditolak di layar",
            trigger: ".o_isi_dok[data-jns='IA1'] .o_isi_unggah:not(.disabled)",
            run: pilihBerkas("lk.docx", "isi", "application/octet-stream"),
        },
        {
            content: "Pesan jenis berkas",
            trigger: ".o_isi_dok[data-jns='IA1'] .o_isi_pesan:contains(tidak bisa diunggah ke slot ini)",
            isCheck: true,
        },
        {
            content: "Berkas lebih dari 10 MB ditolak di layar",
            trigger: ".o_isi_dok[data-jns='IA1'] .o_isi_unggah",
            run: pilihBerkas("besar.pdf", new Uint8Array(10 * 1024 * 1024 + 1), "application/pdf"),
        },
        {
            content: "Pesan ukuran berkas",
            trigger: ".o_isi_dok[data-jns='IA1'] .o_isi_pesan:contains(lebih dari 10 MB)",
            isCheck: true,
        },
        {
            content: "Unggah laporan keuangan (PDF)",
            trigger: ".o_isi_dok[data-jns='IA1'] .o_isi_unggah",
            run: pilihBerkas("lk.pdf", "%PDF-1.4 laporan", "application/pdf"),
        },
        {
            content: "Menutup tab browser selama unggahan berjalan meminta konfirmasi",
            trigger: ".o_isi_dok[data-jns='IA1'] .o_isi_unggah:contains(Memproses)",
            run() {
                const ev = new Event("beforeunload", { cancelable: true });
                for (const fn of window.__isiBeforeUnload || []) {
                    fn.call(window, ev);
                }
                harus(ev.defaultPrevented, "beforeunload tidak dicegah padahal unggahan masih berjalan");
            },
        },
        {
            content: "Unggahan habis waktu: berkas mungkin sudah terunggah",
            trigger: ".o_isi_dok[data-jns='IA1'] .o_isi_pesan:contains(mungkin sudah terunggah)",
            isCheck: true,
        },
        {
            // daftar berkas dibaca ulang otomatis: unggahan yang habis waktu ternyata sampai
            content: "Nama berkas tampil di slotnya",
            trigger: ".o_isi_dok[data-jns='IA1'] .o_isi_berkas:contains(lk.pdf)",
            isCheck: true,
        },
        {
            content: "Hapus berkas di slot",
            trigger: ".o_isi_dok[data-jns='IA1'] .o_isi_hapus:enabled",
            run: "click",
        },
        {
            content: "Konfirmasi hapus",
            trigger: ".modal:contains(Kosongkan Laporan keuangan) .modal-footer .btn-danger",
            in_modal: false,
            run: "click",
        },
        {
            content: "Slot kosong lagi",
            trigger: ".o_isi_dok[data-jns='IA1']:not(:has(.o_isi_berkas)):contains(Belum ada berkas)",
            isCheck: true,
        },
        {
            content: "Bersihkan catatan pendengar beforeunload",
            trigger: ".o_coretax_isian",
            run() {
                delete window.__isiAddEventListenerAsli;
                delete window.__isiBeforeUnload;
            },
        },
    ],
});

registry.category("web_tour.tours").add("coretax_spt_tahunan_isian_baca_saja_tour", {
    test: true,
    steps: () => [
        {
            content: "Buka layar Isi SPT dari SPT yang sudah dikirim",
            trigger: ".o_form_view button[name='action_open_isian']",
            run: "click",
        },
        {
            content: "Pemberitahuan baca-saja",
            trigger: ".o_isi_baca_saja:contains(SPT sudah dikirim ke DJP)",
            isCheck: true,
        },
        {
            content: "Isian induk terkunci dan Simpan nonaktif",
            trigger: ".o_isi_baca_saja",
            run() {
                harus(document.querySelector("[data-kunci='MainForm.TaxRate'] select").disabled, "tarif bisa diubah");
                harus(document.querySelector(".o_isi_simpan").disabled, "Simpan aktif pada SPT baca-saja");
            },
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
            content: "Tambah baris, hapus baris, dan sel tabel terkunci",
            trigger: `${TABEL} .o_isi_baris[data-baris='7']`,
            run() {
                harus(document.querySelector(`${TABEL} .o_isi_tambah`).disabled, "Tambah baris aktif");
                harus(document.querySelector(`${TABEL} .o_isi_hapus`).disabled, "Hapus baris aktif");
                harus(document.querySelector(`${TABEL} [data-kunci='Name'] input`).disabled, "sel tabel bisa diubah");
            },
        },
        {
            content: "Buka tab Dokumen pendukung",
            trigger: ".o_isi_tab[data-tab='dokumen']",
            run: "click",
        },
        {
            content: "Unggah nonaktif",
            trigger: ".o_isi_dok[data-jns='IA1'] .o_isi_berkas:contains(lk.pdf)",
            run() {
                harus(document.querySelector(".o_isi_dok[data-jns='IA1'] input[type='file']").disabled, "unggah aktif");
                harus(document.querySelector(".o_isi_dok[data-jns='IA1'] .o_isi_hapus").disabled, "hapus berkas aktif");
            },
        },
    ],
});
