// Uji helper layar Isi SPT di luar konversi nilai: indeks formulir, pemetaan galat, kolom wajib, konflik versi.
// node --test coretax_integration/tests/js/*.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
    indeksFormulir,
    kolomWajibKosong,
    rekonsiliasi,
    susunGalat,
    tanpaBarisKosong,
} from "../../static/src/spt_tahunan_isian/isian_nilai.js";

const isian = (kunci, label, jenis = "teks", extra = {}) => ({
    kunci, label, jenis, kerangka: jenis === "angka" ? "number" : "string", hitung: false, bacaSaja: false, ...extra });
const kolom = (kunci, label, jenis = "teks", extra = {}) => ({
    kunci, label, jenis, kerangka: jenis === "angka" ? "number" : "string", wajib: false, hitung: false, ringkas: false,
    bisaDiubah: true, ...extra });

const L7 = {
    bagian: "L7FormData.List", judul: "Daftar fasilitas", tetap: false, bacaSaja: false,
    kolom: [kolom("Name", "Nama", "teks", { wajib: true, ringkas: true }), kolom("Amount", "Jumlah", "angka", { ringkas: true }),
            kolom("Note", "Catatan"), kolom("Calc", "Hitungan", "angka", { wajib: true, hitung: true, bisaDiubah: false })],
};
const FORMULIR = {
    induk: {
        bagian: [{ kode: "B", judul: "B", butir: [{ no: "1", teks: "Tarif", isian: [isian("MainForm.TaxRate", "Tarif", "pilihan")] }] }],
        lainnya: [isian("MainForm.FgL7", "Ada fasilitas?", "yaTidak")],
    },
    lampiran: [
        { kode: "L7", no: "VII", judul: "Fasilitas", isian: [isian("L7FormData.Note", "Catatan lampiran")], tabel: [L7] },
    ],
};

test("indeksFormulir: definisi per kunci, kunci tab Induk, tabel, dan lokasi tiap kunci", () => {
    const ix = indeksFormulir(FORMULIR);
    assert.deepEqual(Object.keys(ix.defsInduk).sort(), ["MainForm.FgL7", "MainForm.TaxRate"]);
    assert.equal(ix.defs["L7FormData.Note"].label, "Catatan lampiran");
    assert.equal(ix.tabel["L7FormData.List"], L7);
    assert.equal(ix.lokasi["MainForm.TaxRate"], "tab Induk");
    assert.equal(ix.lokasi["L7FormData.Note"], "Lampiran VII");
});

test("susunGalat induk: kunci di luar tampilan masuk pesan umum dengan label dan lokasinya", () => {
    const ix = indeksFormulir(FORMULIR);
    const g = susunGalat({ code: "VALIDATION", message: "Isian tidak valid", details: [
        { path: "nilai.L7FormData.Note", message: "Terlalu panjang" },
        { path: "nilai.MainForm.TaxRate", message: "Tarif tidak dikenal" },
        { path: "nilai.Tidak.Dikenal", message: "Kunci tidak dikenal" },
    ] }, { indeks: ix, tampil: ["L7FormData.Note"] });
    assert.equal(g.kode, "VALIDATION");
    assert.equal(g.kolom["L7FormData.Note"], "Terlalu panjang");
    assert.deepEqual(g.umum, ["Tarif (tab Induk): Tarif tidak dikenal", "Tidak.Dikenal: Kunci tidak dikenal"]);
});

test("susunGalat tabel: sel di luar grid masuk pesan umum dengan label kolom dan nomor baris", () => {
    const ix = indeksFormulir(FORMULIR);
    const g = susunGalat({ code: "VALIDATION", message: "x", details: [
        { path: "baris.0.Name", message: "Wajib diisi" },
        { path: "baris.1.nilai.Note", message: "Terlalu panjang" },
        { path: "baris.9.Name", message: "Baris tak dikenal" },
    ] }, { indeks: ix, tabel: { bagian: "L7FormData.List", kunci: ["baru-1", "7"] }, nomor: { 7: 1, "baru-1": 3 },
           grid: ["Name", "Amount"] });
    assert.deepEqual(g.tabel["L7FormData.List"], { "baru-1:Name": "Wajib diisi", "7:Note": "Terlalu panjang" });
    assert.deepEqual(g.umum, ["Daftar fasilitas baris 1, Catatan: Terlalu panjang", "9:Name: Baris tak dikenal"]);
});

test("susunGalat versi berubah: pesan tetap, tanpa kolom", () => {
    const g = susunGalat({ code: "VERSI_BERUBAH", message: "Isian sudah berubah", details: { versiSpt: 5 } },
                         { indeks: indeksFormulir(FORMULIR), tampil: [] });
    assert.equal(g.kode, "VERSI_BERUBAH");
    assert.match(g.pesan, /tempat lain/);
    assert.deepEqual(g.kolom, {});
});

test("kolomWajibKosong: baris baru terisi dan baris diubah tanpa kolom wajib; kolom hitung dan baris dihapus dilewati", () => {
    const tersimpan = [{ id: "7", versi: 1, nilai: { Name: "PT A" } }, { id: "8", versi: 1, nilai: { Name: "PT C" } }];
    const lokal = {
        baru: [{ kunci: "baru-1", nilai: { Amount: 5 } }, { kunci: "baru-2", nilai: {} }],
        ubah: { 7: { Name: "" }, 8: { Name: "" } },
        hapus: ["8"],
    };
    assert.deepEqual(kolomWajibKosong(L7, tersimpan, lokal), [{ baris: "baru-1", kolom: "Name" }, { baris: "7", kolom: "Name" }]);
});

test("tanpaBarisKosong: baris baru tanpa isian dibuang", () => {
    const lokal = { baru: [{ kunci: "baru-1", nilai: { Name: "" } }, { kunci: "baru-2", nilai: { Amount: 0 } }], ubah: {}, hapus: [] };
    assert.deepEqual(tanpaBarisKosong(L7, lokal).baru.map((r) => r.kunci), ["baru-2"]);
});

test("rekonsiliasi: perubahan lokal dipertahankan kecuali baris yang versinya berubah; kunci yang diubah orang lain ditandai", () => {
    const lama = { induk: { "MainForm.TaxRate": "A", "MainForm.FgL7": 0 }, tabel: { "L7FormData.List": { baris: [
        { id: "7", versi: 1, nilai: { Name: "PT A" } }, { id: "8", versi: 1, nilai: { Name: "PT C" } },
        { id: "9", versi: 1, nilai: { Name: "PT D" } }] } } };
    const baru = { induk: { "MainForm.TaxRate": "C", "MainForm.FgL7": 0 }, tabel: { "L7FormData.List": { baris: [
        { id: "7", versi: 2, nilai: { Name: "PT A2" } }, { id: "8", versi: 1, nilai: { Name: "PT C" } }] } } };
    const lokalInduk = { "MainForm.TaxRate": "B", "MainForm.FgL7": 1 };
    const lokalTabel = { "L7FormData.List": { baru: [{ kunci: "baru-1", nilai: { Name: "PT B" } }],
                                              ubah: { 7: { Name: "PT X" }, 8: { Name: "PT Y" } }, hapus: ["9"] } };
    const r = rekonsiliasi(lama, baru, lokalInduk, lokalTabel);
    assert.deepEqual(r.bentrok, { "MainForm.TaxRate": "C" });
    assert.deepEqual(r.lokalTabel["L7FormData.List"], { baru: [{ kunci: "baru-1", nilai: { Name: "PT B" } }],
                                                        ubah: { 8: { Name: "PT Y" } }, hapus: [] });
    assert.deepEqual(r.dibuang, [{ bagian: "L7FormData.List", baris: "7" }, { bagian: "L7FormData.List", baris: "9" }]);
});

test("rekonsiliasi: isian induk yang nilainya sama dengan nilai tersimpan lama dibuang, tidak menimpa isian orang lain", () => {
    const defs = { "MainForm.Amount": isian("MainForm.Amount", "Jumlah", "angka"),
                   "MainForm.TaxRate": isian("MainForm.TaxRate", "Tarif", "pilihan") };
    const lama = { induk: { "MainForm.Amount": 1000, "MainForm.TaxRate": "A" }, tabel: {} };
    const baru = { induk: { "MainForm.Amount": 2000, "MainForm.TaxRate": "C" }, tabel: {} };
    // "1000" diketik ulang untuk 1.000: bukan perubahan
    const r = rekonsiliasi(lama, baru, { "MainForm.Amount": "1000", "MainForm.TaxRate": "B" }, {}, defs);
    assert.deepEqual(r.lokalInduk, { "MainForm.TaxRate": "B" });
    assert.deepEqual(r.bentrok, { "MainForm.TaxRate": "C" });
});

test("kolomWajibKosong: baris tersimpan yang isiannya tidak benar-benar berubah tidak dikirim, jadi tidak diperiksa", () => {
    // baris dari DJP dengan kolom wajib kosong; pengguna mengetik ulang jumlah yang sama
    const tersimpan = [{ id: "7", versi: 1, nilai: { Name: "", Amount: 5 } }];
    const lokal = { baru: [], ubah: { 7: { Amount: "5" } }, hapus: [] };
    assert.deepEqual(kolomWajibKosong(L7, tersimpan, lokal), []);
    lokal.ubah[7].Amount = 6;
    assert.deepEqual(kolomWajibKosong(L7, tersimpan, lokal), [{ baris: "7", kolom: "Name" }]);
});

test("rekonsiliasi: baris baru yang ternyata sudah tersimpan di PajakMu (simpan sebelumnya tidak pasti) tidak ditambahkan lagi", () => {
    const lama = { induk: {}, tabel: { "L7FormData.List": { baris: [{ id: "7", versi: 1, nilai: { Name: "PT A" } }] } } };
    // simpan yang habis waktu ternyata tersimpan: baris 10 muncul dengan isi baris baru lokal
    const baru = { induk: {}, tabel: { "L7FormData.List": { baris: [
        { id: "7", versi: 1, nilai: { Name: "PT A" } }, { id: "10", versi: 1, nilai: { Name: "PT B", Amount: 1500, Calc: 9 } }] } } };
    const lokalTabel = { "L7FormData.List": { baru: [
        { kunci: "baru-1", nilai: { Name: "PT B", Amount: "1500" } },
        { kunci: "baru-2", nilai: { Name: "PT E" } },
        { kunci: "baru-3", nilai: { Name: "PT A" } }], ubah: {}, hapus: [] } };
    const r = rekonsiliasi(lama, baru, {}, lokalTabel, {}, { "L7FormData.List": L7 });
    // baris 7 sudah ada sebelum simpan: "PT A" lokal tetap baris baru yang disengaja
    assert.deepEqual(r.lokalTabel["L7FormData.List"].baru.map((row) => row.kunci), ["baru-2", "baru-3"]);
    assert.deepEqual(r.sudahAda, [{ bagian: "L7FormData.List", kunci: "baru-1" }]);
    // tanpa definisi tabel: dibandingkan apa adanya
    const tanpaDef = rekonsiliasi(lama, baru, {}, lokalTabel);
    assert.deepEqual(tanpaDef.sudahAda, []);
});
