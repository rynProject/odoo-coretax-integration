/** @odoo-module **/
import { Component, onWillStart, proxy, useProps } from "@odoo/owl";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { useService } from "@web/core/utils/hooks";

import { pesanGalat } from "./isian_nilai";

const MODEL = "coretax.spt.tahunan";
const MAKS_BYTE = 10 * 1024 * 1024;

function bacaBase64(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(file);
    });
}

// Tab Dokumen pendukung: slot dari definisi form PajakMu. Unggah dan hapus langsung ke PajakMu (tanpa tombol Simpan);
// daftar berkas dibaca ulang setelahnya.
export class IsianDokumen extends Component {
    static template = "coretax_integration.IsianDokumen";
    props = useProps();

    setup() {
        this.orm = useService("orm");
        this.dialog = useService("dialog");
        this.state = proxy({ memuat: true, galatMuat: "", berkas: {}, galat: {}, sibuk: "" });
        onWillStart(() => {
            this.muat();
        });
    }

    async muat() {
        this.state.memuat = true;
        this.state.galatMuat = "";
        try {
            const hasil = await this.orm.call(MODEL, "isian_dokumen", [[this.props.sptId]]);
            this.state.berkas = hasil.berkas || {};
        } catch (error) {
            this.state.galatMuat = pesanGalat(error);
        } finally {
            this.state.memuat = false;
        }
    }

    /** Slot yang sedang diproses; layar induk ikut tahu supaya meninggalkan layar diminta konfirmasi. */
    sibuk(jns) {
        this.state.sibuk = jns;
        if (this.props.onSibuk) {
            this.props.onSibuk(jns);
        }
    }

    berkas(jns) {
        return this.state.berkas[jns] || [];
    }

    accept(slot) {
        return slot.ekstensi.map((ext) => `.${ext}`).join(",");
    }

    terima(jns, hasil) {
        if (hasil.galat) {
            this.state.galat[jns] = hasil.galat.message || hasil.galat.code;
        } else if (hasil.catatan) {
            // tersimpan, tetapi daftar berkas belum terbaca sesudahnya: coba baca lagi
            this.state.galat[jns] = hasil.catatan;
            this.muat();
        } else {
            this.state.berkas = hasil.berkas || {};
        }
    }

    async unggah(slot, ev) {
        const file = ev.target.files && ev.target.files[0];
        ev.target.value = "";
        if (!file) {
            return;
        }
        const jns = slot.jns;
        delete this.state.galat[jns];
        const ext = file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
        if (!slot.ekstensi.map((e) => e.toLowerCase()).includes(ext)) {
            this.state.galat[jns] = `${file.name} tidak bisa diunggah ke slot ini. Jenis berkas yang diterima: ${slot.ekstensi.join(", ")}.`;
            return;
        }
        if (!file.size) {
            this.state.galat[jns] = `${file.name} kosong.`;
            return;
        }
        if (file.size > MAKS_BYTE) {
            this.state.galat[jns] = `${file.name} lebih dari 10 MB. Perkecil berkasnya lalu unggah lagi.`;
            return;
        }
        this.sibuk(jns);
        try {
            const isi = await bacaBase64(file);
            this.terima(jns, await this.orm.call(MODEL, "isian_unggah_dokumen", [[this.props.sptId], jns, file.name, isi]));
        } catch (error) {
            this.state.galat[jns] = pesanGalat(error);
            // hasil tidak pasti (mis. habis waktu): daftar dibaca ulang supaya terlihat apakah berkasnya sampai
            await this.muat();
        } finally {
            this.sibuk("");
        }
    }

    hapus(slot) {
        this.dialog.add(ConfirmationDialog, {
            title: "Hapus dokumen pendukung",
            body: `Kosongkan ${slot.label}? Semua berkas di slot ini dihapus dari PajakMu.`,
            confirmLabel: "Hapus",
            confirmClass: "btn-danger",
            cancelLabel: "Batal",
            confirm: async () => {
                delete this.state.galat[slot.jns];
                this.sibuk(slot.jns);
                try {
                    this.terima(slot.jns, await this.orm.call(MODEL, "isian_hapus_dokumen", [[this.props.sptId], slot.jns]));
                } catch (error) {
                    this.state.galat[slot.jns] = pesanGalat(error);
                    await this.muat();
                } finally {
                    this.sibuk("");
                }
            },
            cancel: () => {},
        });
    }
}
