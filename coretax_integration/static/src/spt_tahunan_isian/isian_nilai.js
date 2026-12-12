/** @odoo-module **/
// Konversi nilai isian SPT Tahunan antara teks di layar dan nilai PajakMu. JS murni (tanpa import), diuji dengan
// node --test coretax_integration/tests/js/*.test.mjs

export const TEKS_MAX = 2000;
export const PESAN_VERSI_BERUBAH = "Isian diubah di tempat lain. Muat data terbaru: perubahan yang belum disimpan tetap " +
    "ada, kecuali di baris tabel yang juga diubah di tempat lain.";
const ANGKA_MAKS = Number.MAX_SAFE_INTEGER;
const GALAT_BESAR = "Angka terlalu besar: paling banyak 9.007.199.254.740.991.";
const GALAT_TEPAT = "Angka terlalu panjang untuk disimpan tepat sampai sen. Kurangi angka di belakang koma.";
// Tanda minus tempelan dari Word/PDF/Excel: minus matematika, en/em dash, tanda hubung, minus lebar penuh.
const MINUS = /[\u2212\u2010\u2011\u2012\u2013\u2014\uFE63\uFF0D]/g;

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
    if (Math.abs(x) >= 1e21) {
        return String(x); // toFixed menulis notasi eksponen: tampilkan apa adanya alih-alih galat
    }
    const s = Math.abs(x).toFixed(2);
    const [int, frac] = s.split(".");
    const desimal = frac.replace(/0+$/, "");
    const tanda = x < 0 && Number(s) !== 0 ? "-" : "";
    return tanda + grupRibuan(int, fmt.thousandsSep || "") + (desimal ? (fmt.decimalPoint || ".") + desimal : "");
}

/** Bulatkan teks desimal ke 2 angka di belakang koma dengan aritmetika teks (setengah ke atas), supaya angka besar
 * tidak berubah oleh pembulatan biner. Hasil [bulat, pecahan] tanpa nol di belakang. */
function bulatkanTeks(digits, frac) {
    let int = digits.replace(/^0+(?=\d)/, "");
    let pecahan = frac;
    if (pecahan.length > 2) {
        let n = BigInt(int + pecahan.slice(0, 2));
        if (pecahan[2] >= "5") {
            n += 1n;
        }
        const t = n.toString().padStart(3, "0");
        int = t.slice(0, -2);
        pecahan = t.slice(-2);
    }
    return [int, pecahan.replace(/0+$/, "")];
}

/** Angka menurut format bahasa pengguna: `{nilai}`, `{galat}`, atau null bila bukan angka. Pemisah ribuan hanya sah per
 * 3 digit, supaya "1500.5" pada bahasa Indonesia ditolak alih-alih dibaca 15005. Bentuk tulisan Rupiah diterima:
 * "Rp 1.000.000", "1.000.000,-", negatif dalam kurung "(1.500)", dan tanda minus tempelan. */
function bacaAngka(teks, fmt) {
    let s = String(teks).replace(/[\s\u00a0\u202f]/g, "").replace(MINUS, "-");
    let tanda = 1;
    const kurung = /^\((.*)\)$/.exec(s);
    if (kurung) {
        tanda = -1;
        s = kurung[1];
    }
    if (s.startsWith("-")) {
        if (kurung) {
            return null; // "(-1.500)": negatif dua kali, maknanya tidak jelas
        }
        tanda = -1;
        s = s.slice(1);
    }
    s = s.replace(/^(rp|idr)\.?/i, "");
    if (s.startsWith("-")) {
        if (kurung || tanda === -1) {
            return null;
        }
        tanda = -1;
        s = s.slice(1);
    }
    s = s.replace(/[.,]-$/, "");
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
    const [bulat, pecahan] = bulatkanTeks(digits, frac);
    const teksKanonik = bulat + (pecahan ? "." + pecahan : "");
    const x = Number(teksKanonik);
    if (BigInt(bulat) > BigInt(ANGKA_MAKS)) {
        return { galat: GALAT_BESAR };
    }
    if (x.toFixed(pecahan.length) !== teksKanonik) {
        return { galat: GALAT_TEPAT };
    }
    return { nilai: x === 0 ? 0 : tanda * x };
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
            if (typeof s === "number") {
                if (!Number.isFinite(s)) {
                    return { galat: "Bukan angka yang sah." };
                }
                return Math.abs(s) > ANGKA_MAKS ? { galat: GALAT_BESAR } : { nilai: bulat2(s) };
            }
            return bacaAngka(s, fmt) || { galat: "Bukan angka yang sah." };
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

/** Dua nilai bermakna sama: kosong = kosong (kosong bukan 0: 0 di kolom kosong adalah perubahan), ya/tidak menurut
 * makna. */
export function samaNilai(def, a, b) {
    if (def.jenis === "angka") {
        if (kosong(a) || kosong(b)) {
            return kosong(a) && kosong(b);
        }
        const x = Number(a);
        const y = Number(b);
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

// ── formulir, galat, kolom wajib, konflik versi (dipakai layar Isi SPT; murni supaya bisa diuji node) ──

/** Isian non-tabel per kunci (induk dan lampiran), kunci yang tampil di tab Induk, tabel per bagian, dan lokasi tiap
 * kunci ("tab Induk" atau "Lampiran <no>") untuk pesan galat di luar tampilan. */
export function indeksFormulir(formulir) {
    const defs = {};
    const defsInduk = {};
    const lokasi = {};
    const induk = (def) => {
        defs[def.kunci] = defsInduk[def.kunci] = def;
        lokasi[def.kunci] = "tab Induk";
    };
    for (const bagian of formulir.induk.bagian) {
        for (const butir of bagian.butir) {
            butir.isian.forEach(induk);
        }
    }
    formulir.induk.lainnya.forEach(induk);
    const tabel = {};
    for (const lampiran of formulir.lampiran) {
        for (const def of lampiran.isian) {
            defs[def.kunci] = defs[def.kunci] || def;
            lokasi[def.kunci] = lokasi[def.kunci] || `Lampiran ${lampiran.no}`;
        }
        for (const t of lampiran.tabel) {
            tabel[t.bagian] = t;
        }
    }
    return { defs, defsInduk, tabel, lokasi };
}

/** Galat simpan PajakMu untuk layar. Simpan isian: `konteks = {indeks, tampil}` (kunci yang tampil di panel terbuka);
 * kunci lain masuk pesan umum dengan label dan lokasinya. Simpan tabel: `konteks = {indeks, tabel: {bagian, kunci},
 * nomor, grid}`; `baris.<n>` menunjuk baris lokal `kunci[n]`, dan sel di luar kolom grid masuk pesan umum dengan nomor
 * barisnya supaya tidak tersembunyi. */
export function susunGalat(galat, konteks) {
    const peta = galatKolom(galat.details);
    const hasil = {
        kode: galat.code || "",
        pesan: galat.code === "VERSI_BERUBAH" ? PESAN_VERSI_BERUBAH : galat.message || "",
        kolom: {},
        umum: peta.umum,
        tabel: {},
    };
    const { indeks } = konteks;
    if (konteks.tabel) {
        const { bagian, kunci } = konteks.tabel;
        const def = indeks.tabel[bagian] || { judul: bagian, kolom: [] };
        const label = Object.fromEntries(def.kolom.map((k) => [k.kunci, k.label]));
        const grid = new Set(konteks.grid || []);
        const sel = {};
        for (const [alamat, pesan] of Object.entries(peta.kolom)) {
            const m = /^(\d+):(.+)$/.exec(alamat);
            const baris = m ? kunci[Number(m[1])] : undefined;
            if (baris === undefined) {
                hasil.umum.push(`${alamat}: ${pesan}`);
                continue;
            }
            sel[`${baris}:${m[2]}`] = pesan;
            if (!grid.has(m[2])) {
                const nomor = (konteks.nomor || {})[baris];
                hasil.umum.push(`${def.judul} baris ${nomor || "baru"}, ${label[m[2]] || m[2]}: ${pesan}`);
            }
        }
        hasil.tabel[bagian] = sel;
        return hasil;
    }
    const tampil = new Set(konteks.tampil || []);
    for (const [kunci, pesan] of Object.entries(peta.kolom)) {
        hasil.kolom[kunci] = pesan;
        const def = indeks.defs[kunci];
        if (!def) {
            hasil.umum.push(`${kunci}: ${pesan}`);
        } else if (!tampil.has(kunci)) {
            hasil.umum.push(`${def.label} (${indeks.lokasi[kunci] || "tab lain"}): ${pesan}`);
        }
    }
    return hasil;
}

const bisaDiisi = (kolom) => bisaDikirim(kolom, null);

/** Kolom wajib yang kosong di baris yang akan dikirim: baris baru yang terisi, dan baris tersimpan yang diubah
 * (bukan yang dihapus). Kolom hitung/terkunci dilewati. Hasil `[{baris, kolom}]`. */
export function kolomWajibKosong(tabel, barisTersimpan, lokal) {
    const wajib = tabel.kolom.filter((k) => k.wajib && bisaDiisi(k));
    const hasil = [];
    if (!wajib.length || tabel.bacaSaja) {
        return hasil;
    }
    if (!tabel.tetap) {
        for (const row of lokal.baru || []) {
            const nilai = row.nilai || {};
            if (Object.entries(nilai).some(([k, v]) => !kosong(v) && tabel.kolom.some((c) => c.kunci === k))) {
                wajib.filter((k) => kosong(nilai[k.kunci])).forEach((k) => hasil.push({ baris: row.kunci, kolom: k.kunci }));
            }
        }
    }
    // hanya baris tersimpan yang benar-benar dikirim (isiannya berubah); baris DJP yang tidak berubah tidak diperiksa
    const dikirim = new Set(bodyTabel(tabel, barisTersimpan, lokal).kunci.map(String));
    for (const row of barisTersimpan) {
        const id = String(row.id);
        const ubah = (lokal.ubah || {})[id];
        if (!ubah || !dikirim.has(id)) {
            continue;
        }
        const nilai = { ...(row.nilai || {}), ...ubah };
        wajib.filter((k) => kosong(nilai[k.kunci])).forEach((k) => hasil.push({ baris: id, kolom: k.kunci }));
    }
    return hasil;
}

/** Perubahan lokal tanpa baris baru yang belum diisi apa pun. */
export function tanpaBarisKosong(tabel, lokal) {
    const kolom = new Set(tabel.kolom.map((k) => k.kunci));
    return {
        ...lokal,
        baru: (lokal.baru || []).filter((row) =>
            Object.entries(row.nilai || {}).some(([k, v]) => kolom.has(k) && !kosong(v))),
    };
}

const samaPersis = (a, b) => JSON.stringify(a === undefined ? null : a) === JSON.stringify(b === undefined ? null : b);

/** Isian terbaru dari PajakMu sesudah VERSI_BERUBAH, tanpa membuang perubahan lokal. Perubahan di baris tabel yang
 * versinya berubah (atau sudah dihapus) di tempat lain dibuang (`dibuang`); kunci induk yang diubah lokal dan juga
 * berubah di PajakMu ditandai (`bentrok`: nilai PajakMu sekarang). Isian induk yang nilainya sama dengan nilai tersimpan
 * lama (mis. diketik ulang) bukan perubahan dan dibuang dari `lokalInduk` (`defs`: definisi per kunci). Baris baru lokal
 * yang isinya sama dengan baris yang baru muncul di PajakMu (simpan sebelumnya habis waktu tetapi tersimpan) tidak
 * ditambahkan lagi (`sudahAda`; `tabelDefs`: definisi tabel per bagian). */
export function rekonsiliasi(lama, baru, lokalInduk, lokalTabel, defs = {}, tabelDefs = {}) {
    const bentrok = {};
    const induk = {};
    for (const [kunci, nilai] of Object.entries(lokalInduk || {})) {
        const def = defs[kunci];
        const tersimpan = (lama.induk || {})[kunci];
        if (def ? samaNilai(def, tersimpan, nilai) : samaPersis(tersimpan, nilai)) {
            continue; // sama dengan nilai tersimpan lama: bukan perubahan, jangan menimpa isian terbaru
        }
        induk[kunci] = nilai;
        if (!samaPersis(tersimpan, (baru.induk || {})[kunci])) {
            bentrok[kunci] = (baru.induk || {})[kunci] ?? null;
        }
    }
    const dibuang = [];
    const sudahAda = [];
    const hasilTabel = {};
    for (const [bagian, lokal] of Object.entries(lokalTabel || {})) {
        const versi = (isian) => Object.fromEntries((((isian.tabel || {})[bagian] || {}).baris || []).map(
            (row) => [String(row.id), row.versi]));
        const versiLama = versi(lama);
        const versiBaru = versi(baru);
        const tetap = (id) => id in versiBaru && versiBaru[id] === versiLama[id];
        const ubah = {};
        for (const [id, nilai] of Object.entries(lokal.ubah || {})) {
            if (tetap(id)) {
                ubah[id] = nilai;
            } else {
                dibuang.push({ bagian, baris: id });
            }
        }
        const hapus = [];
        for (const id of (lokal.hapus || []).map(String)) {
            if (tetap(id)) {
                hapus.push(id);
            } else if (!dibuang.some((d) => d.bagian === bagian && d.baris === id)) {
                dibuang.push({ bagian, baris: id });
            }
        }
        const tabel = tabelDefs[bagian];
        // baris PajakMu yang belum ada saat isian lama dibaca; masing-masing hanya cocok untuk satu baris lokal
        const muncul = tabel ? (((baru.tabel || {})[bagian] || {}).baris || []).filter((row) => !(String(row.id) in versiLama)) : [];
        const kolom = tabel ? Object.fromEntries(tabel.kolom.map((k) => [k.kunci, k])) : {};
        const barisBaru = [];
        for (const row of lokal.baru || []) {
            const isi = Object.entries(row.nilai || {}).filter(([k, v]) => kolom[k] && bisaDikirim(kolom[k], null) && !kosong(v));
            const sama = isi.length && muncul.findIndex(
                (server) => isi.every(([k, v]) => samaNilai(kolom[k], (server.nilai || {})[k], v)));
            if (isi.length && sama >= 0) {
                muncul.splice(sama, 1);
                sudahAda.push({ bagian, kunci: row.kunci });
            } else {
                barisBaru.push(row);
            }
        }
        hasilTabel[bagian] = { baru: barisBaru, ubah, hapus };
    }
    return { lokalInduk: induk, lokalTabel: hasilTabel, dibuang, bentrok, sudahAda };
}
