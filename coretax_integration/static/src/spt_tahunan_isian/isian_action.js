/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { localization } from "@web/core/l10n/localization";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { useSetupAction } from "@web/webclient/actions/action_hook";

import { IsianDokumen } from "./isian_dokumen";
import { IsianInduk } from "./isian_induk";
import { BarisDialog, IsianLampiran, bodyUntuk, isianLampiran, tabelBerubah, tabelLampiran } from "./isian_lampiran";
import { galatKolom, pesanGalat, ubahanInduk } from "./isian_nilai";

// Layar Isi SPT Tahunan: isian induk, lampiran, dan dokumen pendukung langsung di PajakMu. Isian tidak disimpan di
// Odoo; definisi form dan isian dibaca dari PajakMu lewat coretax.spt.tahunan.isian_buka.
const MODEL = "coretax.spt.tahunan";
export const PESAN_VERSI_BERUBAH = "Isian diubah di tempat lain. Muat ulang untuk melihat isian terbaru.";
// kolom: galat isian induk per kunci; tabel: galat sel per bagian, kunci "<baris>:<kolom>"
const galatKosong = () => ({ kode: "", pesan: "", kolom: {}, umum: [], tabel: {} });

/** Isian non-tabel per kunci (induk dan lampiran), dan kunci yang tampil di tab Induk. */
export function indeksFormulir(formulir) {
    const defs = {};
    const defsInduk = {};
    for (const bagian of formulir.induk.bagian) {
        for (const butir of bagian.butir) {
            for (const def of butir.isian) {
                defs[def.kunci] = defsInduk[def.kunci] = def;
            }
        }
    }
    for (const def of formulir.induk.lainnya) {
        defs[def.kunci] = defsInduk[def.kunci] = def;
    }
    const tabel = {};
    for (const lampiran of formulir.lampiran) {
        for (const def of lampiran.isian) {
            defs[def.kunci] = defs[def.kunci] || def;
        }
        for (const t of lampiran.tabel) {
            tabel[t.bagian] = t;
        }
    }
    return { defs, defsInduk, tabel };
}

// Odoo 16: ConfirmationDialog belum punya prop dismiss, dan menutup lewat X atau Escape menjalankan cancel (di sini
// "Buang perubahan"). Dialog tanya hanya ditutup, jadi onClose menjawab "batal" dan perubahan tetap di layar.
class TanyaDialog extends ConfirmationDialog {
    setup() {
        super.setup();
        this.env.dialogData.close = () => this.props.close();
    }
}

export class CoretaxSptTahunanIsian extends Component {
    static template = "coretax_integration.SptTahunanIsian";
    static components = { IsianDokumen, IsianInduk, IsianLampiran };
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.dialog = useService("dialog");
        const action = this.props.action || {};
        this.sptId = (action.params && action.params.spt_id) || (action.context && action.context.active_id) || false;
        this.fmt = { decimalPoint: localization.decimalPoint, thousandsSep: localization.thousandsSep };
        this.indeks = { defs: {}, defsInduk: {}, tabel: {} };
        this.urutBaru = 0;
        this.state = useState({
            memuat: true,
            galatMuat: "",
            menyimpan: false,
            spt: null,
            formulir: null,
            isian: null,
            tab: "induk",
            lokalInduk: {},
            lokalTabel: {},
            // teks yang belum terbaca per kolom (mis. "12a"): simpan ditahan sampai diperbaiki
            galatLokal: {},
            galat: galatKosong(),
            catatan: null,
            lampiran: null,
            // naik setiap perubahan lokal dibuang, supaya kolom isian dibuat ulang (teks yang belum terbaca ikut hilang)
            putaran: 0,
        });
        // rujukan tetap supaya kolom isian tidak dirender ulang hanya karena fungsi baru
        this.onUbahInduk = (kunci, nilai) => this.ubahInduk(kunci, nilai);
        this.onGalatLokal = (alamat, pesan) => this.tandaiGalatLokal(alamat, pesan);
        this.onPilihLampiran = (kode) => this.pilihLampiran(kode);
        this.onUbahSel = (alamat, nilai) => this.ubahSel(alamat, nilai);
        this.onTambahBaris = (bagian) => this.tambahBaris(bagian);
        this.onHapusBaris = (bagian, baris) => this.hapusBaris(bagian, baris);
        this.onBukaBaris = (bagian, baris) => this.bukaBaris(bagian, baris);
        this.onSimpanTabel = (bagian) => this.simpanTabel(bagian);
        useSetupAction({
            beforeLeave: (params) => this.bolehPergi(params),
            beforeUnload: (ev) => this.cegahTutup(ev),
        });
        // Tidak ditunggu: layar tampil dengan keadaan memuat, lalu terisi atau menampilkan galat.
        onWillStart(() => {
            this.muat();
        });
    }

    get tabs() {
        return [
            { kode: "induk", label: "Induk" },
            { kode: "lampiran", label: "Lampiran" },
            { kode: "dokumen", label: "Dokumen pendukung" },
        ];
    }

    get bacaSaja() {
        const isian = this.state.isian;
        return !isian || !isian.bolehEdit || isian.versiSpt === null || Boolean(this.state.spt && this.state.spt.baca_saja);
    }

    get alasanBacaSaja() {
        const isian = this.state.isian || {};
        if (this.state.spt && this.state.spt.baca_saja) {
            return this.state.spt.baca_saja;
        }
        if (isian.versiSpt === null) {
            return "isian belum tersedia di PajakMu";
        }
        return isian.alasanBacaSaja || "SPT ini sedang tidak bisa diubah";
    }

    get ubahanIndukTab() {
        return this.state.isian ? ubahanInduk(this.indeks.defsInduk, this.state.isian.induk, this.state.lokalInduk) : {};
    }

    get lampiranTerpilih() {
        const daftar = (this.state.formulir && this.state.formulir.lampiran) || [];
        return daftar.find((l) => l.kode === this.state.lampiran) || daftar[0] || null;
    }

    defsLampiran(lampiran) {
        return Object.fromEntries(isianLampiran(lampiran, this.state.isian.sektor).map((d) => [d.kunci, d]));
    }

    get ubahanLampiranIsian() {
        const lampiran = this.lampiranTerpilih;
        if (!lampiran || !this.state.isian) {
            return {};
        }
        return ubahanInduk(this.defsLampiran(lampiran), this.state.isian.induk, this.state.lokalInduk);
    }

    get tabelBerubahLampiran() {
        const lampiran = this.lampiranTerpilih;
        if (!lampiran || !this.state.isian) {
            return [];
        }
        return tabelLampiran(lampiran, this.state.isian.sektor).filter((t) =>
            tabelBerubah(t, this.state.isian, this.state.lokalTabel));
    }

    get adaGalatLokal() {
        return Object.keys(this.state.galatLokal).length > 0;
    }

    /** Tab yang terbuka punya perubahan yang belum disimpan (termasuk teks yang belum terbaca). */
    get adaUbahanTab() {
        if (this.adaGalatLokal) {
            return true;
        }
        if (this.state.tab === "induk") {
            return Object.keys(this.ubahanIndukTab).length > 0;
        }
        if (this.state.tab === "lampiran") {
            return Object.keys(this.ubahanLampiranIsian).length > 0 || this.tabelBerubahLampiran.length > 0;
        }
        return false;
    }

    /** Isian tidak bisa diubah: baca-saja, atau sedang menyimpan (ubahan di tengah simpan akan terhapus hasilnya). */
    get terkunci() {
        return this.bacaSaja || this.state.menyimpan;
    }

    get bisaSimpan() {
        return this.adaUbahanTab && !this.state.menyimpan && !this.state.memuat && !this.bacaSaja;
    }

    lampiranLabel(kode) {
        const lampiran = ((this.state.formulir && this.state.formulir.lampiran) || []).find((l) => l.kode === kode);
        return lampiran ? `Lampiran ${lampiran.no}` : kode || "lampiran";
    }

    get catatanTeks() {
        const catatan = this.state.catatan;
        if (!catatan) {
            return [];
        }
        const teks = [];
        const diabaikan = (catatan.kunciDiabaikan || []).map((k) => (this.indeks.defs[k.kunci] || {}).label || k.kunci);
        if (diabaikan.length) {
            teks.push(`Dihitung PajakMu, tidak disimpan: ${diabaikan.join(", ")}.`);
        }
        for (const p of catatan.peringatan || []) {
            if (p.kode === "GERBANG_TUTUP") {
                teks.push(`Isian ${this.lampiranLabel(p.lampiran)} tersimpan, tetapi tidak dikirim ke DJP sampai ` +
                          "pertanyaan pemicunya dijawab Ya.");
            } else {
                teks.push(`Peringatan PajakMu: ${p.kode}${p.lampiran ? ` (${this.lampiranLabel(p.lampiran)})` : ""}.`);
            }
        }
        return teks;
    }

    // ── muat ──────────────────────────────────────────────────────────
    async muat() {
        if (!this.sptId) {
            this.state.galatMuat = "Buka layar ini lewat tombol Isi SPT di form SPT Tahunan.";
            this.state.memuat = false;
            return;
        }
        this.state.memuat = true;
        this.state.galatMuat = "";
        try {
            const hasil = await this.orm.call(MODEL, "isian_buka", [[this.sptId]]);
            this.indeks = indeksFormulir(hasil.formulir);
            this.state.formulir = hasil.formulir;
            this.terima(hasil);
            this.buang();
        } catch (error) {
            this.state.galatMuat = pesanGalat(error);
        } finally {
            this.state.memuat = false;
        }
    }

    async muatUlang() {
        if (this.adaUbahanTab) {
            const jawab = await this.tanya("Perubahan yang belum disimpan akan dibuang. Muat ulang isian dari PajakMu?",
                                           "Muat ulang", "Batal");
            if (jawab !== "ya") {
                return;
            }
        }
        await this.muat();
    }

    terima(hasil) {
        this.state.isian = hasil.isian;
        this.state.spt = hasil.spt;
    }

    /** Buang semua perubahan lokal dan galat. */
    buang() {
        this.state.lokalInduk = {};
        this.state.lokalTabel = {};
        this.state.galatLokal = {};
        this.state.galat = galatKosong();
        this.state.catatan = null;
        this.state.putaran++;
    }

    // ── ubah ──────────────────────────────────────────────────────────
    ubahInduk(kunci, nilai) {
        this.state.lokalInduk[kunci] = nilai;
        if (kunci in this.state.galat.kolom) {
            delete this.state.galat.kolom[kunci];
        }
    }

    tandaiGalatLokal(alamat, pesan) {
        const kunci = typeof alamat === "string" ? alamat : JSON.stringify(alamat);
        if (pesan) {
            this.state.galatLokal[kunci] = pesan;
        } else if (kunci in this.state.galatLokal) {
            delete this.state.galatLokal[kunci];
        }
    }

    /** Galat simpan dari PajakMu. `tabel` = {bagian, kunci} bila galat dari simpan tabel: `baris.<n>` menunjuk baris ke-n
     * body, yaitu baris lokal `kunci[n]`. */
    tampilGalat(galat, tabel = null) {
        const peta = galatKolom(galat.details);
        const hasil = {
            ...galatKosong(),
            kode: galat.code || "",
            pesan: galat.code === "VERSI_BERUBAH" ? PESAN_VERSI_BERUBAH : galat.message || "",
            umum: peta.umum,
        };
        if (tabel) {
            const sel = {};
            for (const [kunci, pesan] of Object.entries(peta.kolom)) {
                const m = /^(\d+):(.+)$/.exec(kunci);
                if (m && tabel.kunci[Number(m[1])] !== undefined) {
                    sel[`${tabel.kunci[Number(m[1])]}:${m[2]}`] = pesan;
                } else {
                    hasil.umum.push(`${kunci}: ${pesan}`);
                }
            }
            hasil.tabel[tabel.bagian] = sel;
        } else {
            hasil.kolom = peta.kolom;
        }
        this.state.galat = hasil;
    }

    // ── tabel lampiran ────────────────────────────────────────────────
    lokalTabel(bagian) {
        if (!this.state.lokalTabel[bagian]) {
            this.state.lokalTabel[bagian] = { baru: [], ubah: {}, hapus: [] };
        }
        return this.state.lokalTabel[bagian];
    }

    ubahSel({ bagian, baris, kolom }, nilai) {
        const lokal = this.lokalTabel(bagian);
        const baru = lokal.baru.find((row) => row.kunci === baris);
        if (baru) {
            baru.nilai[kolom] = nilai;
        } else {
            if (!lokal.ubah[baris]) {
                lokal.ubah[baris] = {};
            }
            lokal.ubah[baris][kolom] = nilai;
        }
        const galatTabel = this.state.galat.tabel[bagian];
        if (galatTabel && `${baris}:${kolom}` in galatTabel) {
            delete galatTabel[`${baris}:${kolom}`];
        }
    }

    tambahBaris(bagian) {
        this.lokalTabel(bagian).baru.push({ kunci: `baru-${++this.urutBaru}`, nilai: {} });
    }

    /** Baris baru dibuang; baris tersimpan ditandai dihapus (atau batal dihapus). */
    hapusBaris(bagian, baris) {
        const lokal = this.lokalTabel(bagian);
        const i = lokal.baru.findIndex((row) => row.kunci === baris);
        if (i >= 0) {
            lokal.baru.splice(i, 1);
            for (const kunci of Object.keys(this.state.galatLokal)) {
                if (kunci.includes(`"baris":"${baris}"`) && kunci.includes(`"bagian":${JSON.stringify(bagian)}`)) {
                    delete this.state.galatLokal[kunci];
                }
            }
            return;
        }
        const j = lokal.hapus.indexOf(baris);
        if (j >= 0) {
            lokal.hapus.splice(j, 1);
        } else {
            lokal.hapus.push(baris);
        }
    }

    bukaBaris(bagian, baris) {
        const tabel = this.indeks.tabel[bagian];
        const lokal = this.lokalTabel(bagian);
        const baru = lokal.baru.find((row) => row.kunci === baris);
        const data = (this.state.isian.tabel || {})[bagian] || {};
        const tersimpanRow = baru ? null : (data.baris || []).find((row) => String(row.id) === baris);
        const tersimpan = (tersimpanRow && tersimpanRow.nilai) || {};
        const nilaiAwal = baru ? { ...baru.nilai } : { ...tersimpan, ...(lokal.ubah[baris] || {}) };
        this.dialog.add(BarisDialog, {
            judul: `${tabel.judul}: ${baru ? "baris baru" : "baris"}`,
            tabel,
            nilaiAwal,
            tersimpan,
            disabled: this.bacaSaja || tabel.bacaSaja || lokal.hapus.includes(baris),
            fmt: this.fmt,
            onTerapkan: (ubah) => {
                for (const [kolom, nilai] of Object.entries(ubah)) {
                    this.ubahSel({ bagian, baris, kolom }, nilai);
                }
            },
        });
    }

    async pilihLampiran(kode) {
        if (kode === this.state.lampiran || this.state.menyimpan) {
            return;
        }
        if ((await this.selesaikanUbahan()) === "lanjut") {
            this.state.lampiran = kode;
            this.state.galat = galatKosong();
            this.state.catatan = null;
        }
    }

    // ── simpan ────────────────────────────────────────────────────────
    /** Simpan perubahan tab yang terbuka. true bila tersimpan (atau tidak ada yang perlu disimpan). */
    async simpan() {
        return this.jalankanSimpan(() => {
            if (this.state.tab === "induk") {
                return this.simpanInduk(this.ubahanIndukTab, Object.keys(this.indeks.defsInduk));
            }
            if (this.state.tab === "lampiran") {
                return this.simpanLampiran();
            }
            return true;
        });
    }

    /** Tombol Simpan tabel: hanya tabel itu. */
    async simpanTabel(bagian) {
        return this.jalankanSimpan(() => this.simpanTabelInti(bagian));
    }

    async jalankanSimpan(fn) {
        if (this.state.menyimpan || this.bacaSaja) {
            return false;
        }
        if (this.adaGalatLokal) {
            this.state.galat = { ...galatKosong(), pesan: "Perbaiki isian yang ditandai merah dulu." };
            return false;
        }
        this.state.menyimpan = true;
        this.state.galat = galatKosong();
        this.state.catatan = null;
        try {
            return await fn();
        } catch (error) {
            this.state.galat = { ...galatKosong(), pesan: pesanGalat(error) };
            return false;
        } finally {
            this.state.menyimpan = false;
        }
    }

    /** Simpan kunci induk/isian lampiran yang berubah; `lingkup` = kunci yang dibersihkan dari perubahan lokal. */
    async simpanInduk(nilai, lingkup) {
        if (Object.keys(nilai).length) {
            const hasil = await this.orm.call(MODEL, "isian_simpan_induk", [[this.sptId], this.state.isian.versiSpt, nilai]);
            if (hasil.galat) {
                this.tampilGalat(hasil.galat);
                return false;
            }
            this.terima(hasil);
            this.state.catatan = hasil.catatan;
        }
        for (const kunci of lingkup) {
            if (kunci in this.state.lokalInduk) {
                delete this.state.lokalInduk[kunci];
            }
        }
        return true;
    }

    /** Lampiran terpilih: isian non-tabelnya (lewat simpan induk), lalu tiap tabel yang berubah, berurutan. */
    async simpanLampiran() {
        const lampiran = this.lampiranTerpilih;
        if (!(await this.simpanInduk(this.ubahanLampiranIsian, Object.keys(this.defsLampiran(lampiran))))) {
            return false;
        }
        for (const tabel of this.tabelBerubahLampiran) {
            if (!(await this.simpanTabelInti(tabel.bagian))) {
                return false;
            }
        }
        return true;
    }

    async simpanTabelInti(bagian) {
        const body = bodyUntuk(this.indeks.tabel[bagian], this.state.isian, this.state.lokalTabel);
        if (body.baris.length || body.hapus.length) {
            const hasil = await this.orm.call(MODEL, "isian_simpan_tabel",
                                              [[this.sptId], this.state.isian.versiSpt, bagian, body.baris, body.hapus]);
            if (hasil.galat) {
                this.tampilGalat(hasil.galat, { bagian, kunci: body.kunci });
                return false;
            }
            this.terima(hasil);
            this.state.catatan = hasil.catatan;
        }
        delete this.state.lokalTabel[bagian];
        return true;
    }

    // ── navigasi ──────────────────────────────────────────────────────
    tanya(body, confirmLabel, cancelLabel) {
        return new Promise((resolve) => {
            this.dialog.add(TanyaDialog, {
                title: "Isi SPT",
                body,
                confirmLabel,
                cancelLabel,
                confirm: () => resolve("ya"),
                cancel: () => resolve("tidak"),
            }, { onClose: () => resolve("batal") });
        });
    }

    /** Perubahan tab yang terbuka: "lanjut" (tersimpan/dibuang/tidak ada) atau "tetap". */
    async selesaikanUbahan() {
        if (!this.adaUbahanTab) {
            return "lanjut";
        }
        const jawab = await this.tanya("Ada perubahan yang belum disimpan.", "Simpan", "Buang perubahan");
        if (jawab === "ya") {
            return (await this.simpan()) ? "lanjut" : "tetap";
        }
        if (jawab === "tidak") {
            this.buang();
            return "lanjut";
        }
        return "tetap";
    }

    async pindahTab(tab) {
        if (tab === this.state.tab || this.state.menyimpan) {
            return;
        }
        if ((await this.selesaikanUbahan()) === "lanjut") {
            this.state.tab = tab;
            this.state.galat = galatKosong();
            this.state.catatan = null;
        }
    }

    /** Tab browser ditutup atau dimuat ulang saat ada perubahan: browser meminta konfirmasi. */
    cegahTutup(ev) {
        if (this.adaUbahanTab) {
            ev.preventDefault();
            ev.returnValue = "";
        }
    }

    async bolehPergi({ forceLeave } = {}) {
        if (forceLeave) {
            return true;
        }
        return (await this.selesaikanUbahan()) === "lanjut";
    }

    async kembali() {
        try {
            await this.action.restore();
        } catch (_error) {
            await this.action.doAction({
                type: "ir.actions.act_window",
                res_model: MODEL,
                res_id: this.sptId,
                views: [[false, "form"]],
                target: "current",
            });
        }
    }
}

registry.category("actions").add("coretax_spt_tahunan_isian", CoretaxSptTahunanIsian);
