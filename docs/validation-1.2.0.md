# Validasi Basalt 1.2.0

Pengujian dilakukan pada 21 Desember 2026 di Windows AMD64 (AMD Ryzen 7 7435HS, RAM 11,7 GiB) dengan Python 3.11.16 dan 3.14.7, Pillow 13.0.0 serta FFmpeg/ffprobe 9.1. Sampel media menggunakan tautan foto dan video yang telah diizinkan pemilik proyek. URL sampel, media dan data CDN tidak disertakan dalam repositori.

## Regresi dan migrasi

- Baseline Basalt 1.1.0 lulus 61 tes offline saat ffprobe belum ada di PATH; satu tes MP4 sintetis dilewati. FFmpeg/ffprobe kemudian disediakan sementara untuk pengujian final.
- Suite Basalt 1.2.0 mencakup **90 tes offline** dan **empat tes kontrak live**. Suite offline dijalankan di Python 3.11.16 dan 3.14.7 dengan ffprobe tersedia. Pemeriksaan Ruff lulus.
- Migrasi otomatis skema 0 dan 2, migrasi dry-run, rollback saat interupsi, serta rollback pencatatan tabel lama dan tabel baru diuji. Dua proses bersamaan juga diuji pada database kosong dan database skema 2.
- Riwayat menyatukan MP4, MP3, folder foto dan ZIP dengan anggota, opsi dan hash. Pencarian Unicode tanpa perbedaan kapital, wildcard literal, filter, pagination, parameter invalid, detail, kehilangan file dan perubahan byte berukuran sama diuji.
- Uji verifikasi menolak folder incomplete dan junction Windows yang mengarah ke folder lain. Pembuatan symlink file langsung dibatasi Windows pada mesin uji; pengujian junction nyata dan pemeriksaan tipe/atribut reparse memastikan jalur tersebut ditolak.
- Dua proses yang menyelesaikan konten identik pada root sama menghasilkan satu file, satu entri history, dan dua hasil sukses dengan status downloaded serta reused. Timeout lock menghasilkan E_IO tanpa mencoba transfer melalui provider lain.
- Verifikasi duplicate mencakup hash file, fingerprint album, metadata hilang, perubahan soundtrack, perubahan foto, perbedaan format/kualitas/watermark/provider/root/nama, no-cache dan ZIP dengan timestamp arsip berbeda.
- Preview diuji tanpa transfer penuh, dengan batas ukuran thumbnail dan piksel, format JPEG/PNG/WebP, HTML rusak, fallback album, kegagalan thumbnail serta penolakan URL CDN lokal. Payload web lama, Origin asing, parameter invalid, detail tidak ditemukan dan pembatasan dua operasi berat lulus.

## Upgrade paket dan uji langsung

Instalasi pipx terisolasi dimulai dari tag `v1.1.0`. Unduhan berikut dibuat sebelum upgrade.

| Hasil | Ukuran | Record lama |
| --- | ---: | ---: |
| MP4 Standard | 1.452.848 byte | 1 |
| MP3 | 584.977 byte | 1 |
| Folder album berisi dua foto | 1.100.442 byte | 2 |
| ZIP album dengan soundtrack | 2.542.114 byte | 1 |

Paket kemudian diperbarui menjadi `1.2.0`. Kelima record lama tampil sebagai Legacy, dengan ID postingan, path, byte, SHA-256 dan timestamp yang sama. Database berpindah ke `user_version = 3`. Instalasi baru 1.2.0 melalui pipx juga berhasil. Kedua perintah CLI dan aset HTML tersedia pada instalasi upgrade dan instalasi baru.

Instalasi editable proyek diperbarui ke 1.2.0. Perintah `sift --help`, `tkdl --help`, `sift --history --json` dan `sift --web` pada port 8765 berhasil dijalankan.

### Duplicate dan preview

| Operasi langsung | Hasil |
| --- | --- |
| Best, Auto pertama | MP4 1080×1200, 30 FPS, H.264, bitrate 10,79 Mbps, verified |
| Best, Auto kedua | Reused, ID riwayat dan SHA-256 sama; delapan transfer kandidat total untuk dua operasi |
| Best, Reuse | Previous verified, nol transfer media, probe atau FFmpeg baru |
| Best, Keep | Downloaded, nama dengan suffix baru |
| Folder foto tanpa audio | Dua foto, Auto kedua reused, Reuse awal berhasil |
| ZIP foto dengan MP3 | Dua foto dengan soundtrack, Auto kedua reused, Reuse awal berhasil |
| File MP4 dimodifikasi | Detail verifikasi changed; Reuse memilih record alternatif yang masih valid |
| CLI Preview Best dan foto | Pending, riwayat terkait tampil, tidak membuat entri unduhan |
| Preview thumbnail | Thumbnail tersedia tanpa transfer album penuh |

Verifikasi kontrak metadata live berhasil pada TikWM dan TikTokio, masing-masing untuk video dan foto. Uji album langsung 1.2.0 menggunakan TikWM; kedua provider album telah diuji pada Basalt 1.1.0 dan parser dipertahankan.

## Pengujian web

Edge headless diuji pada viewport 375×1000 dan 1280×1000 menggunakan metadata serta media sintetis yang deterministik.

- Preview lama yang responsnya datang terlambat tidak menimpa preview URL baru.
- Kontrol format dan preferensi kondisional, thumbnail, ZIP dengan soundtrack, reuse dan tombol Unduh ulang tampil dan berfungsi.
- Riwayat tersedia setelah reload halaman; pencarian, detail, tindakan verifikasi SHA-256 dan pengembalian opsi ke formulir berhasil.
- Kedua viewport bebas overflow horizontal dan error JavaScript.

## Pengukuran performa

Database sintetis berisi 10.000 entri MP4. Halaman default berisi 20 record terakhir dengan file fisik 1 MiB per record. Sepuluh pengukuran mencakup koneksi SQLite, query, pemeriksaan stat path/ukuran dan serialisasi JSON tanpa hash file.

| Pengukuran | Minimum | Median | Maksimum |
| --- | ---: | ---: | ---: |
| History 20 entri, tanpa filter | 14,47 ms | 15,12 ms | 17,30 ms |
| History 20 entri, pencarian dan filter MP4 | 25,03 ms | 26,21 ms | 28,97 ms |

Kedua pengukuran berada di bawah target 300 ms pada mesin uji. Reuse Best pada sampel live selesai dalam 0,17 detik dengan cache metadata hangat, tanpa transfer media penuh, probe atau konversi baru.

Preview live diukur tanpa cache metadata. Angka di bawah merupakan pemanggilan adapter metadata dan request thumbnail, di luar pengalihan tautan pendek.

| Sampel | Metadata | Thumbnail | Byte thumbnail mentah | Waktu | Output/history |
| --- | ---: | ---: | ---: | ---: | --- |
| Video Best CLI | 2 | 0 | 0 | 3,62 dtk | Tidak dibuat |
| Foto web | 1 | 1 | 65.630 | 3,85 dtk | Tidak dibuat |

Thumbnail foto tersedia dan berada di bawah batas baca 2 MiB. Kualitas preview tetap pending.

## Batas verifikasi

Reuse Best memakai snapshot kualitas lama. Auto tetap mencari kualitas sumber saat ini sebelum membandingkan hash. Hasil dapat berubah apabila provider menyediakan konten yang berbeda. Hash file direkam dan diverifikasi secara lokal; riwayat tidak menyimpan URL CDN bertanda tangan atau thumbnail permanen. Record Legacy memiliki metadata terbatas dan album lama tidak digabung berdasarkan tebakan nama. Ketersediaan layanan tidak resmi dan waktu transfer tetap dipengaruhi kondisi provider.
