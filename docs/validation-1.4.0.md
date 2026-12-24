# Basalt 1.4.0 — Source Fidelity Engine

## Lingkungan dan hasil

Pengujian dilakukan di Windows menggunakan FFmpeg dan FFprobe 6.0. Sebelum implementasi, 125 tes Basalt 1.3.0 lulus dengan FFprobe tersedia. Pemeriksaan awal pada video sintetis membuktikan keluaran compact memuat best_effort_timestamp, duration, pkt_duration dan nb_samples.

| Pemeriksaan | Hasil |
| --- | --- |
| Python 3.11.16 | 153 tes offline lulus |
| Python 3.14.7 | 153 tes offline lulus |
| Ruff | Lulus |
| Kontrak live video | TikWM dan TikTokio lulus |
| Kontrak live foto | Dua tes dilewati karena TKDL_LIVE_PHOTO_URL tidak tersedia. Regresi galeri dan foto selektif lulus secara offline. |
| Edge headless | Preview, unduhan Source, detail kualitas melalui keyboard dan riwayat pada 375×900 dan 1280×900. Tidak ditemukan overflow horizontal atau kesalahan JavaScript. |
| Instalasi | pipx baru serta upgrade dari salinan tag v1.3.0 ke 1.4.0 dalam lingkungan terisolasi. Kedua perintah menampilkan opsi Source. SQLite lama tetap dapat dibuka dengan skema 3. Instalasi editable lokal menunjukkan versi 1.4.0. |

## Bukti dan batas inspeksi

- Fixture lokal H.264 dibuat dengan FFmpeg. Tes mencakup CFR, VFR, video tanpa audio, dua trek AAC stereo 48 kHz, file terpotong, batas frame dan timeout. Pemeriksaan HDR dan rotasi memakai metadata sintetis. Tidak ada klaim atas file master kreator atau validasi visual HDR pada layar fisik.
- Timestamp diuji pada 24, 25, 30, 50, 60, 30000/1001 dan 60000/1001 FPS. Perbandingan memakai pecahan. Fingerprint timeline v1 dimulai dengan baris ASCII `sift-timeline-v1`, dilanjutkan satu nilai detik relatif per baris dalam bentuk pembilang/penyebut tereduksi. Durasi frame terakhir yang diketahui ditambahkan sebagai `last=pembilang/penyebut`. Semua baris diakhiri LF. Fingerprint mengukur waktu presentasi saja.
- FFprobe membaca metadata maksimal 2 MiB dan memproses frame secara streaming. Histogram dibatasi 4096 interval berbeda. Batas bawaan 500.000 frame gabungan dan 180 detik per scan. Batas tersebut merupakan pagar pengaman dan belum diuji pada video sepanjang batas maksimum.
- Tes membandingkan byte output dengan fixture dan SHA-256 independen dengan bukti referensi. Inspeksi ulang output benchmark memberikan profil video identik termasuk jumlah frame dan timeline. Tes kerusakan sesudah publikasi menghasilkan E_INTEGRITY. Mode strict menolak kandidat berbeda. Auto melakukan evaluasi ulang, Reuse memverifikasi hasil lama, dan Keep memberi nama baru.
- Dua regresi sementara pada Reuse Standard dan Best diperbaiki dengan menunda pencarian FFprobe sampai setelah pemeriksaan reuse untuk kedua mode. Pengujian akhir mencakup jalur tersebut.
- Pengujian browser menggunakan server lokal dan provider sintetis. Dua tes live menguji metadata video. Pembandingan byte dengan referensi memakai media sintetis yang dikendalikan proyek.

## Benchmark lokal

Satu putaran per mode pada input yang sama. Dua provider simulasi masing-masing menawarkan dua URL berbeda. Empat transfer menghasilkan dua isi unik. Ukuran transfer adalah jumlah byte respons simulasi. Angka waktu dalam milidetik mencakup operasi disk dan proses lokal, tanpa latensi internet. Angka ini tidak memprediksi waktu unduh TikTok.

| Mode | Panggilan provider | Transfer | Byte diterima | Puncak staging media | Byte hasil | Transfer ms | Metadata ms | Scan ms | Total ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Standard | 1 | 1 | 48650 | 48650 | 48650 | 9,31 | 44,75 | — | 103,5 |
| HD | 2 | 4 | 220874 | 123574 | 61787 | 51,61 | 170,92 | — | 251,8 |
| Best | 2 | 4 | 220874 | 123574 | 61787 | 46,68 | 202,96 | — | 278,8 |
| Source | 2 | 4 | 220874 | 123574 | 61787 | 40,25 | 100,24 | 114,20 | 284,7 |

Kedua media beresolusi 320×180, H.264 dengan audio AAC. Standard memilih CFR 30/1 FPS, 32 frame. HD, Best dan Source memilih CFR 60000/1001 FPS, 60 frame. HD tidak menemukan varian 720p. Karakteristik hasil diperiksa terpisah. Source hanya memindai dua isi unik dan menghasilkan Source Verified. Tidak ada referensi pada benchmark.

## Reproduksi

Gunakan FFmpeg dan FFprobe di PATH untuk menjalankan seluruh fixture media. Siapkan URL foto publik berizin melalui `TKDL_LIVE_PHOTO_URL` untuk kontrak album.

```powershell
python -m pip install -e ".[audio,test]"
python -m ruff check .
python -m pytest
python -m pytest -m live
sift --help
tkdl --help
sift --web
```
