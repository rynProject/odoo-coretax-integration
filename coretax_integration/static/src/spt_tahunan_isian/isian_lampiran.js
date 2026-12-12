/** @odoo-module **/
import { Component, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";

import { IsianField } from "./isian_field";
import { bisaDikirim, bodyTabel, samaNilai } from "./isian_nilai";

const LOKAL_KOSONG = { baru: [], ubah: {}, hapus: [] };
const LABEL_STATUS = { baru: "baru", diubah: "diubah", dihapus: "dihapus" };
const TANPA_PILIHAN = [];
const TANPA_GALAT = {};

/** Daftar opsi isian berpilihan dari definisi form (`formulir.pilihan[def.pilihan]`), atau larik kosong tetap. */
export function opsiPilihan(def, pilihan) {
    return (def && def.pilihan && pilihan && pilihan[def.pilihan]) || TANPA_PILIHAN;
}

/** Kolom ringkas (paling banyak 6) di grid tabel; tanpa kolom ringkas, 6 kolom pertama. */
export function kolomGrid(tabel) {
    const ringkas = tabel.kolom.filter((k) => k.ringkas);
    return (ringkas.length ? ringkas : tabel.kolom).slice(0, 6);
}

/** Isian/tabel Lampiran I per sektor: tampil hanya untuk sektor usaha yang tersimpan. */
export function sektorCocok(item, sektor) {
    return !item.sektor || item.sektor === sektor;
}

export function isianLampiran(lampiran, sektor) {
    return lampiran.isian.filter((def) => sektorCocok(def, sektor));
}

export function tabelLampiran(lampiran, sektor) {
    return lampiran.tabel.filter((tabel) => sektorCocok(tabel, sektor));
}

export function perluSektor(lampiran, sektor) {
    return !sektor && (lampiran.isian.some((d) => d.sektor) || lampiran.tabel.some((t) => t.sektor));
}

/** Body simpan satu tabel dari isian tersimpan dan perubahan lokalnya. */
export function bodyUntuk(tabel, isian, lokalTabel) {
    const data = (isian.tabel || {})[tabel.bagian] || {};
    return bodyTabel(tabel, data.baris || [], lokalTabel[tabel.bagian] || LOKAL_KOSONG);
}

export function tabelBerubah(tabel, isian, lokalTabel) {
    const body = bodyUntuk(tabel, isian, lokalTabel);
    return body.baris.length + body.hapus.length > 0;
}

// Semua kolom satu baris tabel. Mengubah salinan lokal; "Terapkan" mengirim kolom yang berubah ke layar (belum ke
// PajakMu: tetap lewat Simpan tabel).
export class BarisDialog extends Component {
    static template = "coretax_integration.IsianBarisDialog";
    static components = { Dialog, IsianField };
    static props = ["*"];

    setup() {
        this.nilai = useState({ ...this.props.nilaiAwal });
        this.galatLokal = useState({});
        this.onUbah = (kunci, nilai) => {
            this.nilai[kunci] = nilai;
        };
        this.onGalat = (kunci, pesan) => {
            if (pesan) {
                this.galatLokal[kunci] = pesan;
            } else {
                delete this.galatLokal[kunci];
            }
        };
    }

    get adaGalat() {
        return Object.keys(this.galatLokal).length > 0;
    }

    pilihan(def) {
        return opsiPilihan(def, this.props.pilihan);
    }

    galat(kunci) {
        return (this.props.galat || TANPA_GALAT)[kunci];
    }

    idKolom(kunci) {
        return "o_isi_dlg_" + kunci.replace(/[^A-Za-z0-9_-]/g, "_");
    }

    terapkan() {
        const ubah = {};
        for (const kolom of this.props.tabel.kolom) {
            const k = kolom.kunci;
            if (k in this.nilai && !samaNilai(kolom, this.props.nilaiAwal[k], this.nilai[k])) {
                ubah[k] = this.nilai[k];
            }
        }
        this.props.onTerapkan(ubah);
        this.props.close();
    }
}

export class TabelLampiran extends Component {
    static template = "coretax_integration.IsianTabel";
    static components = { IsianField };
    static props = ["*"];

    setup() {
        // Alamat sel dibuat sekali per sel: objek baru setiap render membuat semua kolom isian ikut dirender ulang.
        this.alamatSel = new Map();
    }

    get tabel() {
        return this.props.tabel;
    }

    get kolomPeta() {
        return Object.fromEntries(this.tabel.kolom.map((k) => [k.kunci, k]));
    }

    get kolomGrid() {
        return kolomGrid(this.tabel);
    }

    pilihan(def) {
        return opsiPilihan(def, this.props.pilihan);
    }

    get adaKolomLain() {
        return this.tabel.kolom.length > this.kolomGrid.length;
    }

    get bisaTambahHapus() {
        return !this.tabel.tetap && !this.tabel.bacaSaja;
    }

    get labelStatus() {
        return LABEL_STATUS;
    }

    berubahBaris(lama, ubah) {
        const peta = this.kolomPeta;
        return Object.entries(ubah).some(([k, v]) => peta[k] && bisaDikirim(peta[k], lama[k]) && !samaNilai(peta[k], lama[k], v));
    }

    /** Baris tersimpan (dengan perubahan lokal), lalu baris baru. */
    get baris() {
        const lokal = this.props.lokal || LOKAL_KOSONG;
        const hapus = new Set((lokal.hapus || []).map(String));
        const ubahSemua = lokal.ubah || {};
        const rows = ((this.props.data && this.props.data.baris) || []).map((row) => {
            const id = String(row.id);
            const tersimpan = row.nilai || {};
            const ubah = ubahSemua[id] || {};
            let status = "";
            if (hapus.has(id)) {
                status = "dihapus";
            } else if (this.berubahBaris(tersimpan, ubah)) {
                status = "diubah";
            }
            return { kunci: id, tersimpan, nilai: { ...tersimpan, ...ubah }, status };
        });
        for (const row of lokal.baru || []) {
            rows.push({ kunci: row.kunci, tersimpan: {}, nilai: row.nilai, status: "baru" });
        }
        return rows;
    }

    alamat(baris, kolom) {
        const kunci = `${baris}\u0001${kolom}`;
        let alamat = this.alamatSel.get(kunci);
        if (!alamat) {
            alamat = { bagian: this.tabel.bagian, baris, kolom };
            this.alamatSel.set(kunci, alamat);
        }
        return alamat;
    }

    /** Baris dengan galat dari PajakMu (termasuk di kolom yang hanya ada di Rinci) ditandai merah. */
    adaGalatBaris(baris) {
        return Object.keys(this.props.galat || TANPA_GALAT).some((alamat) => alamat.startsWith(`${baris}:`));
    }

    idKolom(baris, kolom) {
        return `o_isi_${this.tabel.bagian}_${baris}_${kolom}`.replace(/[^A-Za-z0-9_-]/g, "_");
    }

    galat(baris, kolom) {
        return (this.props.galat || {})[`${baris}:${kolom}`];
    }
}

// Tab Lampiran: daftar lampiran (dengan penanda dikirim ke DJP atau tidak) dan panel lampiran terpilih.
export class IsianLampiran extends Component {
    static template = "coretax_integration.IsianLampiran";
    static components = { IsianField, TabelLampiran };
    static props = ["*"];

    get lampiran() {
        const daftar = this.props.formulir.lampiran;
        return daftar.find((l) => l.kode === this.props.lampiran) || daftar[0];
    }

    get sektor() {
        return this.props.isian.sektor;
    }

    get isian() {
        return isianLampiran(this.lampiran, this.sektor);
    }

    get tabel() {
        return tabelLampiran(this.lampiran, this.sektor);
    }

    get perluSektor() {
        return perluSektor(this.lampiran, this.sektor);
    }

    dikirim(kode) {
        return Boolean((this.props.isian.lampiranDikirim || {})[kode]);
    }

    tabelDikirim(bagian) {
        const peta = this.props.isian.tabelDikirim || {};
        return bagian in peta ? Boolean(peta[bagian]) : null;
    }

    berubah(tabel) {
        return tabelBerubah(tabel, this.props.isian, this.props.lokalTabel);
    }

    /** Pertanyaan pemicu lampiran ini dan jawabannya yang tersimpan. */
    get pertanyaan() {
        const semua = Object.fromEntries((this.props.formulir.pertanyaan || []).map((p) => [p.kunci, p]));
        return (this.lampiran.pertanyaan || []).map((kunci) => {
            const nilai = this.props.isian.induk[kunci];
            const jawab = [1, true, "1"].includes(nilai) ? "Ya" : [0, false, "0"].includes(nilai) ? "Tidak" : "belum dijawab";
            return { kunci, teks: (semua[kunci] && semua[kunci].teks) || kunci, jawab };
        });
    }

    nilai(kunci) {
        const lokal = this.props.lokalInduk;
        return kunci in lokal ? lokal[kunci] : this.props.isian.induk[kunci];
    }

    pilihan(def) {
        return opsiPilihan(def, this.props.formulir.pilihan);
    }

    idKolom(kunci) {
        return "o_isi_" + kunci.replace(/[^A-Za-z0-9_-]/g, "_");
    }
}
