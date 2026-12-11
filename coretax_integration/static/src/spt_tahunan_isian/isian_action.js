/** @odoo-module **/
import { Component, onWillStart, proxy, useProps } from "@odoo/owl";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { localization } from "@web/core/l10n/localization";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { useSetupAction } from "@web/search/action_hook";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

import { IsianInduk } from "./isian_induk";
import { galatKolom, ubahanInduk } from "./isian_nilai";

// Layar Isi SPT Tahunan: isian induk, lampiran, dan dokumen pendukung langsung di PajakMu. Isian tidak disimpan di
// Odoo; definisi form dan isian dibaca dari PajakMu lewat coretax.spt.tahunan.isian_buka.
const MODEL = "coretax.spt.tahunan";
export const PESAN_VERSI_BERUBAH = "Isian diubah di tempat lain. Muat ulang untuk melihat isian terbaru.";
const galatKosong = () => ({ kode: "", pesan: "", kolom: {}, umum: [] });

export function pesanGalat(error) {
    return (error && error.data && error.data.message) || (error && error.message) || String(error);
}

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
    for (const lampiran of formulir.lampiran) {
        for (const def of lampiran.isian) {
            defs[def.kunci] = defs[def.kunci] || def;
        }
    }
    return { defs, defsInduk };
}

export class CoretaxSptTahunanIsian extends Component {
    static template = "coretax_integration.SptTahunanIsian";
    static components = { IsianInduk };
    // Owl 3 mengabaikan `static props` dan menolaknya; skema props lewat useProps.
    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.dialog = useService("dialog");
        const action = this.props.action || {};
        this.sptId = (action.params && action.params.spt_id) || (action.context && action.context.active_id) || false;
        this.fmt = { decimalPoint: localization.decimalPoint, thousandsSep: localization.thousandsSep };
        this.indeks = { defs: {}, defsInduk: {} };
        this.state = proxy({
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
        useSetupAction({ beforeLeave: (params) => this.bolehPergi(params) });
        // Tidak ditunggu: layar tampil dengan keadaan memuat, lalu terisi atau menampilkan galat.
        onWillStart(() => {
            this.muat();
        });
    }

    get tabs() {
        return [{ kode: "induk", label: "Induk" }];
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

    get adaGalatLokal() {
        return Object.keys(this.state.galatLokal).length > 0;
    }

    /** Tab yang terbuka punya perubahan yang belum disimpan (termasuk teks yang belum terbaca). */
    get adaUbahanTab() {
        return this.adaGalatLokal || Object.keys(this.ubahanIndukTab).length > 0;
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

    tampilGalat(galat) {
        const peta = galatKolom(galat.details);
        this.state.galat = {
            kode: galat.code || "",
            pesan: galat.code === "VERSI_BERUBAH" ? PESAN_VERSI_BERUBAH : galat.message || "",
            kolom: peta.kolom,
            umum: peta.umum,
        };
    }

    // ── simpan ────────────────────────────────────────────────────────
    /** Simpan perubahan tab yang terbuka. true bila tersimpan (atau tidak ada yang perlu disimpan). */
    async simpan() {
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
            return await this.simpanInduk(this.ubahanIndukTab, Object.keys(this.indeks.defsInduk));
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

    // ── navigasi ──────────────────────────────────────────────────────
    tanya(body, confirmLabel, cancelLabel) {
        return new Promise((resolve) => {
            this.dialog.add(ConfirmationDialog, {
                title: "Isi SPT",
                body,
                confirmLabel,
                cancelLabel,
                confirm: () => resolve("ya"),
                cancel: () => resolve("tidak"),
                dismiss: () => resolve("batal"),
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
