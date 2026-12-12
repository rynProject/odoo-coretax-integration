/** @odoo-module **/
import { Component, proxy, useProps } from "@odoo/owl";

import { bacaTeks, bisaDikirim, samaNilai, teksNilai } from "./isian_nilai";

// Satu isian SPT Tahunan. Teks yang belum terbaca (mis. "12a") tetap di kolom dan ditandai merah; nilainya baru dikirim
// ke induk layar lewat onUbah(alamat, nilai) setelah terbaca. `alamat` dikembalikan apa adanya (kunci induk, atau
// {baris, kolom} untuk tabel).
export class IsianField extends Component {
    static template = "coretax_integration.IsianField";
    // Owl 3: skema props lewat useProps (static props ditolak).
    props = useProps();

    setup() {
        this.lokal = proxy({ teks: null, galat: "" });
    }

    get def() {
        return this.props.def;
    }

    get objek() {
        const v = this.props.tersimpan;
        return v !== null && typeof v === "object";
    }

    get terkunci() {
        return Boolean(this.props.disabled) || !bisaDikirim(this.def, this.props.tersimpan);
    }

    get berubah() {
        return !this.objek && !samaNilai(this.def, this.props.tersimpan, this.props.nilai);
    }

    get galat() {
        return this.lokal.galat || this.props.galat || "";
    }

    get kelas() {
        return [
            "o_isi_field",
            this.berubah ? "o_isi_berubah" : "",
            this.galat ? "o_isi_galat" : "",
            this.terkunci ? "o_isi_terkunci" : "",
            this.def.jenis === "angka" ? "o_isi_angka" : "",
        ].join(" ");
    }

    get teks() {
        if (this.lokal.teks !== null) {
            return this.lokal.teks;
        }
        const t = teksNilai(this.def, this.props.nilai, this.props.fmt);
        // <input type="month"> memakai TTTT-BB
        if (this.def.jenis === "bulan" && /^\d{2}\/\d{4}$/.test(t)) {
            return `${t.slice(3)}-${t.slice(0, 2)}`;
        }
        return t;
    }

    get opsi() {
        return this.props.pilihan || [];
    }

    dipilih(kode) {
        return this.teks === `${kode}`;
    }

    get tipeInput() {
        return { tanggal: "date", bulan: "month" }[this.def.jenis] || "text";
    }

    get inputMode() {
        // Kolom angka bisa negatif (mis. koreksi fiskal): papan angka desimal iOS tidak punya tanda minus, jadi teks.
        return { tahun: "numeric" }[this.def.jenis] || "text";
    }

    get panjangMaks() {
        return { tahun: 4, teks: 2000 }[this.def.jenis] || null;
    }

    get kontrol() {
        if (this.objek) {
            return "objek";
        }
        if (this.def.jenis === "pilihan" && !this.opsi.length) {
            return "teks";
        }
        return this.def.jenis;
    }

    ubah(ev) {
        const r = bacaTeks(this.def, ev.target.value, this.props.fmt);
        if (r.galat) {
            this.lokal.teks = ev.target.value;
            this.lokal.galat = r.galat;
        } else {
            this.lokal.teks = null;
            this.lokal.galat = "";
            this.props.onUbah(this.props.alamat, r.nilai);
        }
        if (this.props.onGalat) {
            this.props.onGalat(this.props.alamat, this.lokal.galat);
        }
    }
}
