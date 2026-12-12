// Uji helper nilai layar Isi SPT (JS murni, tanpa Odoo): node --test coretax_integration/tests/js/*.test.mjs
// (Node 24 tidak lagi menerima folder sebagai argumen --test; tests/test_isian_js.py menjalankannya di suite Odoo.)
import assert from "node:assert/strict";
import { test } from "node:test";

import {
    bacaTeks,
    bisaDikirim,
    bodyTabel,
    galatKolom,
    pesanGalat,
    samaNilai,
    teksNilai,
    ubahanInduk,
} from "../../static/src/spt_tahunan_isian/isian_nilai.js";

const ID = { decimalPoint: ",", thousandsSep: "." };
const EN = { decimalPoint: ".", thousandsSep: "," };
const angka = { kunci: "Amount", jenis: "angka", kerangka: "number", hitung: false, bacaSaja: false };
const teks = { kunci: "Name", jenis: "teks", kerangka: "string", hitung: false, bacaSaja: false };

test("angka mengikuti format bahasa pengguna", () => {
    assert.deepEqual(bacaTeks(angka, "1.234.567,89", ID), { nilai: 1234567.89 });
    assert.deepEqual(bacaTeks(angka, "1,234,567.89", EN), { nilai: 1234567.89 });
    assert.deepEqual(bacaTeks(angka, "-500", ID), { nilai: -500 });
    assert.deepEqual(bacaTeks(angka, " 2500 ", ID), { nilai: 2500 });
    assert.deepEqual(bacaTeks(angka, "0,005", ID), { nilai: 0.01 });
    assert.deepEqual(bacaTeks(angka, "", ID), { nilai: null });
    assert.ok(bacaTeks(angka, "12a", ID).galat);
    // titik sebagai desimal pada bahasa Indonesia bukan pemisah ribuan yang sah: tolak, jangan jadi 15005
    assert.ok(bacaTeks(angka, "1500.5", ID).galat);
    assert.ok(bacaTeks(angka, "1.23.456", ID).galat);
});

test("teksNilai angka: pemisah ribuan, paling banyak 2 desimal, kosong untuk null", () => {
    assert.equal(teksNilai(angka, 1234567.891, ID), "1.234.567,89");
    assert.equal(teksNilai(angka, 1000000, ID), "1.000.000");
    assert.equal(teksNilai(angka, -2500.5, EN), "-2,500.5");
    assert.equal(teksNilai(angka, "750000", ID), "750.000");
    assert.equal(teksNilai(angka, null, ID), "");
});

test("tanggal, bulan, tahun", () => {
    const tgl = { jenis: "tanggal", kerangka: "string" };
    assert.deepEqual(bacaTeks(tgl, "2025-02-28", ID), { nilai: "2025-02-28" });
    assert.ok(bacaTeks(tgl, "2025-02-30", ID).galat);
    assert.equal(teksNilai(tgl, "2025-02-28T00:00:00", ID), "2025-02-28");
    const bln = { jenis: "bulan", kerangka: "string" };
    assert.deepEqual(bacaTeks(bln, "03/2025", ID), { nilai: "03/2025" });
    assert.deepEqual(bacaTeks(bln, "2025-03", ID), { nilai: "03/2025" });
    assert.ok(bacaTeks(bln, "13/2025", ID).galat);
    assert.deepEqual(bacaTeks({ jenis: "tahun", kerangka: "number" }, "2025", ID), { nilai: 2025 });
    assert.deepEqual(bacaTeks({ jenis: "tahun", kerangka: "string" }, "2025", ID), { nilai: "2025" });
    assert.ok(bacaTeks({ jenis: "tahun", kerangka: "number" }, "25", ID).galat);
});

test("teks, ya/tidak, pilihan", () => {
    assert.deepEqual(bacaTeks(teks, "PT A", ID), { nilai: "PT A" });
    assert.ok(bacaTeks(teks, "x".repeat(2001), ID).galat);
    assert.deepEqual(bacaTeks({ jenis: "yaTidak", kerangka: "number" }, "ya", ID), { nilai: 1 });
    assert.deepEqual(bacaTeks({ jenis: "yaTidak", kerangka: "number" }, "tidak", ID), { nilai: 0 });
    assert.deepEqual(bacaTeks({ jenis: "yaTidak", kerangka: "number" }, true, ID), { nilai: 1 });
    assert.deepEqual(bacaTeks({ jenis: "yaTidak", kerangka: "number" }, "", ID), { nilai: null });
    assert.deepEqual(bacaTeks({ jenis: "yaTidak", kerangka: "boolean" }, "ya", ID), { nilai: true });
    // Kerangka tidak dikenal: ya/tidak dikirim apa adanya, bukan angka.
    assert.deepEqual(bacaTeks({ jenis: "yaTidak", kerangka: "unknown" }, "ya", ID), { nilai: true });
    assert.deepEqual(bacaTeks({ jenis: "yaTidak" }, "tidak", ID), { nilai: false });
    assert.equal(teksNilai({ jenis: "yaTidak", kerangka: "number" }, 1, ID), "ya");
    assert.equal(teksNilai({ jenis: "yaTidak", kerangka: "boolean" }, false, ID), "tidak");
    assert.deepEqual(bacaTeks({ jenis: "pilihan", kerangka: "string" }, "TX01", ID), { nilai: "TX01" });
});

test("samaNilai: kosong = kosong, angka kosong bukan 0, ya/tidak menurut makna", () => {
    assert.ok(samaNilai(teks, null, ""));
    assert.ok(samaNilai(angka, null, ""));
    // 0 di kolom kosong adalah perubahan (dulu dianggap sama, jadi 0 tidak bisa disimpan)
    assert.ok(!samaNilai(angka, null, 0));
    assert.ok(!samaNilai(angka, 0, null));
    assert.ok(samaNilai(angka, 0, "0"));
    assert.ok(samaNilai(angka, "1500", 1500));
    assert.ok(!samaNilai(angka, 1500, 1500.5));
    assert.ok(samaNilai({ jenis: "yaTidak" }, true, 1));
    assert.ok(samaNilai({ jenis: "yaTidak" }, "1", true));
    assert.ok(!samaNilai({ jenis: "yaTidak" }, 0, true));
});

test("bisaDikirim: hitung, baca-saja, kolom terkunci, dan nilai objek tidak dikirim", () => {
    assert.ok(bisaDikirim(angka, 5));
    assert.ok(!bisaDikirim({ ...angka, hitung: true }, 5));
    assert.ok(!bisaDikirim({ ...angka, bacaSaja: true }, 5));
    assert.ok(!bisaDikirim({ ...angka, bisaDiubah: false }, 5));
    assert.ok(!bisaDikirim(angka, { a: 1 }));
    assert.ok(!bisaDikirim(angka, [1, 2]));
});

test("ubahanInduk: hanya kunci yang berubah dan boleh dikirim", () => {
    const defs = {
        "MainForm.TaxRate": { jenis: "pilihan", kerangka: "string", hitung: false, bacaSaja: false },
        "MainForm.NetIncome": { jenis: "angka", kerangka: "number", hitung: true, bacaSaja: false },
        "MainForm.Note": teks,
    };
    const tersimpan = { "MainForm.TaxRate": "A", "MainForm.NetIncome": 1, "MainForm.Note": "x" };
    const lokal = { "MainForm.TaxRate": "B", "MainForm.NetIncome": 2, "MainForm.Note": "x", "Tidak.Dikenal": 1 };
    assert.deepEqual(ubahanInduk(defs, tersimpan, lokal), { "MainForm.TaxRate": "B" });
});

test("bodyTabel tabel biasa: baru (kolom terisi), diubah (kolom berubah), dihapus", () => {
    const tabel = { bagian: "L7FormData.List", tetap: false, bacaSaja: false, kolom: [
        { ...teks, bisaDiubah: true }, { ...angka, bisaDiubah: true },
        { kunci: "Date", jenis: "tanggal", kerangka: "string", bisaDiubah: true }] };
    const tersimpan = [{ id: "7", versi: 1, nilai: { Name: "PT A", Amount: 500000 } },
                       { id: "8", versi: 2, nilai: { Name: "PT C", Amount: 1 } }];
    const lokal = {
        baru: [{ kunci: "baru-1", nilai: { Name: "PT B", Amount: null, Date: "" } }, { kunci: "baru-2", nilai: { Name: "" } }],
        ubah: { 7: { Name: "PT A", Amount: 600000 }, 8: { Amount: 9 } },
        hapus: ["8"],
    };
    assert.deepEqual(bodyTabel(tabel, tersimpan, lokal), {
        baris: [{ nilai: { Name: "PT B" } }, { id: "7", versi: 1, nilai: { Amount: 600000 } }],
        hapus: [{ id: "8", versi: 2 }],
        kunci: ["baru-1", "7"],
    });
});

test("bodyTabel tabel tetap: baris baru dan hapus diabaikan, kolom terkunci tidak dikirim", () => {
    const tabel = { bagian: "L1aFormData.L1aTreeData", tetap: true, bacaSaja: false, kolom: [
        { kunci: "Data.AccountCode", jenis: "teks", kerangka: "string", bisaDiubah: false },
        { kunci: "Data.Amount", jenis: "angka", kerangka: "number", bisaDiubah: true }] };
    const tersimpan = [{ id: "1101", versi: 1, nilai: { "Data.AccountCode": "1101", "Data.Amount": 0 } }];
    const lokal = { baru: [{ kunci: "baru-1", nilai: { "Data.Amount": 5 } }], ubah: { 1101: { "Data.AccountCode": "X", "Data.Amount": 25 } },
                    hapus: ["1101"] };
    assert.deepEqual(bodyTabel(tabel, tersimpan, lokal), {
        baris: [{ id: "1101", versi: 1, nilai: { "Data.Amount": 25 } }], hapus: [], kunci: ["1101"],
    });
});

test("galatKolom memetakan jalur induk dan baris tabel", () => {
    const g = galatKolom([
        { path: "nilai.MainForm.TaxRate", message: "Tarif tidak dikenal" },
        { path: "baris.1.Amount", message: "Wajib diisi" },
        { path: ["baris", 0, "nilai", "Name"], message: "Terlalu panjang" },
        { label: "Lampiran VII", detail: "Belum lengkap" },
        { message: "Galat lain" },
    ]);
    assert.deepEqual(g.kolom, { "MainForm.TaxRate": "Tarif tidak dikenal", "1:Amount": "Wajib diisi", "0:Name": "Terlalu panjang" });
    assert.deepEqual(g.umum, ["Lampiran VII: Belum lengkap", "Galat lain"]);
    assert.deepEqual(galatKolom({ versiSpt: 5 }), { kolom: {}, umum: [] });
});

test("angka besar tidak berubah diam-diam; di luar batas aman ditolak", () => {
    assert.deepEqual(bacaTeks(angka, "390.367.328.425.509", ID), { nilai: 390367328425509 });
    assert.equal(teksNilai(angka, bacaTeks(angka, "390.367.328.425.509", ID).nilai, ID), "390.367.328.425.509");
    assert.deepEqual(bacaTeks(angka, "9.007.199.254.740.991", ID), { nilai: 9007199254740991 });
    assert.match(bacaTeks(angka, "9.007.199.254.740.992", ID).galat, /terlalu besar/);
    assert.match(bacaTeks(angka, "390.367.328.425.509,12", ID).galat, /tepat/);
    // pembulatan ke sen hanya bila lebih dari 2 desimal, dengan aritmetika teks
    assert.deepEqual(bacaTeks(angka, "1,005", ID), { nilai: 1.01 });
    assert.deepEqual(bacaTeks(angka, "1,004", ID), { nilai: 1 });
    assert.deepEqual(bacaTeks(angka, "99,995", ID), { nilai: 100 });
    assert.deepEqual(bacaTeks(angka, "-0,004", ID), { nilai: 0 });
    assert.deepEqual(bacaTeks(angka, "12,30", ID), { nilai: 12.3 });
    assert.match(bacaTeks(angka, 2 ** 60, ID).galat, /terlalu besar/);
    // nilai raksasa dari PajakMu tetap tampil (tidak membuat layar galat)
    assert.equal(teksNilai(angka, 1e21, ID), "1e+21");
    assert.equal(teksNilai(angka, -2.5e22, ID), "-2.5e+22");
});

test("angka gaya Indonesia: Rp, ,-, kurung negatif, dan tanda minus tempelan", () => {
    assert.deepEqual(bacaTeks(angka, "Rp 1.000.000", ID), { nilai: 1000000 });
    assert.deepEqual(bacaTeks(angka, "Rp1.000.000,-", ID), { nilai: 1000000 });
    assert.deepEqual(bacaTeks(angka, "1.000.000,-", ID), { nilai: 1000000 });
    assert.deepEqual(bacaTeks(angka, "IDR 2.500,50", ID), { nilai: 2500.5 });
    assert.deepEqual(bacaTeks(angka, "(1.500)", ID), { nilai: -1500 });
    assert.deepEqual(bacaTeks(angka, "(Rp 1.500,25)", ID), { nilai: -1500.25 });
    assert.deepEqual(bacaTeks(angka, "Rp -1.500", ID), { nilai: -1500 });
    assert.deepEqual(bacaTeks(angka, "\u22121.500", ID), { nilai: -1500 });
    assert.deepEqual(bacaTeks(angka, "\u20131.500", ID), { nilai: -1500 });
    assert.deepEqual(bacaTeks(angka, "\u00a01.500\u00a0", ID), { nilai: 1500 });
    assert.ok(bacaTeks(angka, "(1.500", ID).galat);
    // minus di dalam kurung: makna ganda, ditolak alih-alih dibalik diam-diam
    assert.ok(bacaTeks(angka, "(-1.500)", ID).galat);
    assert.ok(bacaTeks(angka, "(Rp -1.500)", ID).galat);
    assert.ok(bacaTeks(angka, "--1.500", ID).galat);
    assert.ok(bacaTeks(angka, "Rp", ID).galat);
});

test("pesanGalat: pesan UserError Odoo, Error biasa, dan teks", () => {
    assert.equal(pesanGalat({ data: { message: "Isian SPT ini tidak bisa diubah" }, message: "RPC_ERROR" }),
                 "Isian SPT ini tidak bisa diubah");
    assert.equal(pesanGalat(new Error("Koneksi putus")), "Koneksi putus");
    assert.equal(pesanGalat("galat"), "galat");
});
