/** @odoo-module **/
// Konversi nilai isian SPT Tahunan antara teks di layar dan nilai PajakMu. JS murni (tanpa import), diuji dengan
// node --test coretax_integration/tests/js/*.test.mjs

export const TEKS_MAX = 2000;

const kosong = (v) => v === null || v === undefined || (typeof v === "string" && v.trim() === "");
const objek = (v) => v !== null && typeof v === "object";
const YA = new Set(["1", "true", "ya", "y"]);
const TIDAK = new Set(["0", "false", "tidak", "t", "n"]);

function bulat2(x) {
    return Math.round(x * 100) / 100;
}

function grupRibuan(digits, sep) {
    return digits.replace(/\B(?=(\d{3})+(?!\d))/g, sep);
}

function formatAngka(x, fmt) {
    const s = Math.abs(x).toFixed(2);
    const [int, frac] = s.split(".");
    const desimal = frac.replace(/0+$/, "");
    const tanda = x < 0 && Number(s) !== 0 ? "-" : "";
    return tanda + grupRibuan(int, fmt.thousandsSep || "") + (desimal ? (fmt.decimalPoint || ".") + desimal : "");
}

// Angka menurut format bahasa pengguna. Pemisah ribuan hanya sah per 3 digit, supaya "1500.5" pada bahasa
// Indonesia ditolak alih-alih dibaca 15005.
function bacaAngka(teks, fmt) {
    let s = String(teks).replace(/[\s  ]/g, "");
    let tanda = 1;
    if (s.startsWith("-")) {
        tanda = -1;
        s = s.slice(1);
    }
    const dec = fmt.decimalPoint || ".";
    const sep = fmt.thousandsSep || "";
    const bagian = s.split(dec);
    if (bagian.length > 2) {
        return null;
    }
    const [int, frac = ""] = bagian;
    if (bagian.length === 2 && !/^\d+$/.test(frac)) {
        return null;
    }
    let digits = int;
    if (sep && int.includes(sep)) {
        const grup = int.split(sep);
        if (!/^\d{1,3}$/.test(grup[0]) || grup.slice(1).some((g) => !/^\d{3}$/.test(g))) {
            return null;
        }
        digits = grup.join("");
    }
    if (!/^\d+$/.test(digits)) {
        return null;
    }
    return tanda * bulat2(Number(digits + (frac ? "." + frac : "")));
}

function tanggalSah(y, m, d) {
    const t = new Date(Date.UTC(y, m - 1, d));
    return t.getUTCFullYear() === y && t.getUTCMonth() === m - 1 && t.getUTCDate() === d;
}

function maknaYaTidak(v) {
    if (kosong(v)) {
        return null;
    }
    const s = String(v).trim().toLowerCase();
    if (YA.has(s)) {
        return true;
    }
    if (TIDAK.has(s)) {
        return false;
    }
    return undefined;
}

/** Teks untuk ditampilkan di kolom isian. */
export function teksNilai(def, nilai, fmt) {
    if (kosong(nilai) || objek(nilai)) {
        return "";
    }
    switch (def.jenis) {
        case "angka": {
            const x = Number(nilai);
            return Number.isFinite(x) ? formatAngka(x, fmt) : String(nilai);
        }
        case "tanggal":
            return String(nilai).slice(0, 10);
        case "yaTidak": {
            const ya = maknaYaTidak(nilai);
            return ya === true ? "ya" : ya === false ? "tidak" : String(nilai);
        }
        default:
            return String(nilai);
    }
}

/** Teks dari layar menjadi nilai PajakMu: `{nilai}` atau `{galat}`. Kosong menjadi null. */
export function bacaTeks(def, teks, fmt) {
    if (kosong(teks)) {
        return { nilai: null };
    }
    const s = typeof teks === "string" ? teks.trim() : teks;
    switch (def.jenis) {
        case "angka": {
            const x = typeof s === "number" ? bulat2(s) : bacaAngka(s, fmt);
            return x === null || !Number.isFinite(x) ? { galat: "Bukan angka yang sah." } : { nilai: x };
        }
        case "tanggal": {
            const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(s));
            return m && tanggalSah(+m[1], +m[2], +m[3]) ? { nilai: m[0] } : { galat: "Tanggal harus TTTT-BB-HH dan ada di kalender." };
        }
        case "bulan": {
            const m = /^(\d{2})\/(\d{4})$/.exec(String(s)) || /^(\d{4})-(\d{2})$/.exec(String(s));
            if (!m) {
                return { galat: "Bulan harus BB/TTTT." };
            }
            const [bulan, tahun] = m[0].includes("/") ? [m[1], m[2]] : [m[2], m[1]];
            return +bulan >= 1 && +bulan <= 12 ? { nilai: `${bulan}/${tahun}` } : { galat: "Bulan harus 01 sampai 12." };
        }
        case "tahun":
            if (!/^\d{4}$/.test(String(s))) {
                return { galat: "Tahun harus 4 digit." };
            }
            return { nilai: def.kerangka === "number" ? Number(s) : String(s) };
        case "yaTidak": {
            const ya = maknaYaTidak(s);
            if (ya === undefined) {
                return { galat: "Pilih ya atau tidak." };
            }
            return { nilai: def.kerangka === "number" ? (ya ? 1 : 0) : ya };
        }
        case "pilihan":
            return { nilai: def.kerangka === "number" && /^-?\d+$/.test(String(s)) ? Number(s) : String(s) };
        default: {
            const t = String(s);
            return t.length > TEKS_MAX ? { galat: `Paling panjang ${TEKS_MAX} huruf.` } : { nilai: t };
        }
    }
}

/** Dua nilai bermakna sama: kosong = kosong, angka kosong = 0, ya/tidak menurut makna. */
export function samaNilai(def, a, b) {
    if (def.jenis === "angka") {
        const x = kosong(a) ? 0 : Number(a);
        const y = kosong(b) ? 0 : Number(b);
        return Number.isFinite(x) && Number.isFinite(y) ? Math.abs(x - y) < 0.005 : String(a) === String(b);
    }
    if (def.jenis === "yaTidak") {
        return maknaYaTidak(a) === maknaYaTidak(b);
    }
    if (kosong(a) || kosong(b)) {
        return kosong(a) && kosong(b);
    }
    return String(a) === String(b);
}

/** Nilai ini boleh dikirim ke PajakMu: bukan hasil hitung, bukan baca-saja, kolom bisa diubah, dan nilai tersimpan
 * bukan objek/larik (isian rinci yang hanya bisa diubah di PajakMu). */
export function bisaDikirim(def, nilaiTersimpan) {
    return Boolean(def) && !def.hitung && !def.bacaSaja && def.bisaDiubah !== false && !objek(nilaiTersimpan);
}

/** Kunci induk yang berubah dan boleh dikirim: `{kunci: nilai}`. */
export function ubahanInduk(defs, tersimpan, lokal) {
    const hasil = {};
    for (const [kunci, nilai] of Object.entries(lokal || {})) {
        const def = defs[kunci];
        if (bisaDikirim(def, tersimpan[kunci]) && !samaNilai(def, tersimpan[kunci], nilai)) {
            hasil[kunci] = nilai;
        }
    }
    return hasil;
}

/** Body simpan satu tabel. `lokal = {baru: [{kunci, nilai}], ubah: {id: {kolom: nilai}}, hapus: [id]}`.
 * `kunci[i]` = baris lokal untuk `baris[i]`, supaya galat `baris.<i>.<kolom>` bisa ditandai di barisnya. */
export function bodyTabel(tabel, barisTersimpan, lokal) {
    const hasil = { baris: [], hapus: [], kunci: [] };
    if (tabel.bacaSaja) {
        return hasil;
    }
    const kolom = Object.fromEntries(tabel.kolom.map((k) => [k.kunci, k]));
    const dihapus = new Set(tabel.tetap ? [] : (lokal.hapus || []).map(String));
    if (!tabel.tetap) {
        for (const row of lokal.baru || []) {
            const nilai = {};
            for (const [k, v] of Object.entries(row.nilai || {})) {
                if (bisaDikirim(kolom[k], null) && !kosong(v)) {
                    nilai[k] = v;
                }
            }
            if (Object.keys(nilai).length) {
                hasil.baris.push({ nilai });
                hasil.kunci.push(row.kunci);
            }
        }
    }
    const ubah = lokal.ubah || {};
    for (const row of barisTersimpan) {
        const id = String(row.id);
        if (dihapus.has(id)) {
            hasil.hapus.push({ id, versi: row.versi });
            continue;
        }
        const nilai = {};
        for (const [k, v] of Object.entries(ubah[id] || {})) {
            const lama = (row.nilai || {})[k];
            if (bisaDikirim(kolom[k], lama) && !samaNilai(kolom[k], lama, v)) {
                nilai[k] = v;
            }
        }
        if (Object.keys(nilai).length) {
            hasil.baris.push({ id, versi: row.versi, nilai });
            hasil.kunci.push(id);
        }
    }
    return hasil;
}

/** Galat validasi PajakMu per kolom: `nilai.<kunci>` -> `kolom[kunci]`, `baris.<n>.<kunci>` -> `kolom["n:kunci"]`;
 * selebihnya pesan umum. */
export function galatKolom(details) {
    const hasil = { kolom: {}, umum: [] };
    if (!Array.isArray(details)) {
        return hasil;
    }
    for (const d of details) {
        if (!objek(d)) {
            continue;
        }
        const jalur = Array.isArray(d.path) ? d.path.map(String) : typeof d.path === "string" ? d.path.split(".") : [];
        const pesan = d.message || d.detail || "";
        if (jalur[0] === "nilai" && jalur.length > 1) {
            hasil.kolom[jalur.slice(1).join(".")] = pesan;
        } else if (jalur[0] === "baris" && /^\d+$/.test(jalur[1] || "") && jalur.length > 2) {
            const sisa = jalur[2] === "nilai" ? jalur.slice(3) : jalur.slice(2);
            hasil.kolom[`${jalur[1]}:${sisa.join(".")}`] = pesan;
        } else if (d.label) {
            hasil.umum.push(d.detail ? `${d.label}: ${d.detail}` : d.label);
        } else if (pesan) {
            hasil.umum.push(pesan);
        }
    }
    return hasil;
}

/** Pesan galat RPC Odoo (UserError) atau galat lain untuk ditampilkan di layar. */
export function pesanGalat(error) {
    return (error && error.data && error.data.message) || (error && error.message) || String(error);
}
