# Validasi Basalt 1.1.0

Pengujian Windows dilakukan pada 20 Desember 2026 menggunakan Python 3.11.16 dan 3.14.7, Pillow 13.0.0, dan FFmpeg/ffprobe 9.1. Tautan pengujian foto dan video disediakan oleh pemilik proyek. URL sumber, judul pribadi, token CDN dan media hasil pengujian tidak disertakan dalam repositori.

## Kontrak dan regresi

- Baseline 1.0 memiliki 30 tes offline dan dua tes kontrak provider video. Pengujian ulang Basalt 1.1.0 mencakup 62 tes offline pada kedua versi Python dan empat tes kontrak live. Semuanya lulus, termasuk Ruff.
- Respons TikWM untuk album menggunakan daftar URL di `data.images` dan URL soundtrack di `data.music`. Respons TikTokio menyediakan tautan berlabel `Download Image N` dalam `.video-info .images-grid .image-item` dan tombol MP3 dalam `.download-links`. Fixture JSON dan HTML telah disamarkan.
- JPEG, PNG, WebP, satu foto, batas piksel dan ukuran, kegagalan sebagian, retry, migrasi SQLite, konflik nama dan riwayat diuji secara offline.
- Ranking video diuji dengan fixture probe, MP4 sintetis pada 180×320 dan 720×1280, label HD di bawah ambang, ffprobe yang hilang, kegagalan kandidat dan pemilihan provider eksplisit.
- Uji target HTTPS CDN menolak IP lokal dan pengalihan ke loopback, mempertahankan alamat IP hasil validasi selama koneksi TLS, serta mendeteksi transfer tanpa kemajuan yang memadai.
- Edge pada viewport 375 dan 1280 piksel memproses opsi kondisional, album ZIP dengan audio, pratinjau Best, pesan gagal dan hasil sesi tanpa overflow horizontal atau kesalahan JavaScript.
- Entry point `sift --web` diuji di port default 8765. Auto dengan preferensi kualitas Best dan ZIP berhasil merencanakan album foto melalui dry-run.
- Instalasi pipx terisolasi dari Basalt 1.0 ke 1.1.0 dan instalasi baru berhasil. Kedua entry point, Pillow, dan aset web tersedia.

## Foto dan soundtrack

Empat postingan foto yang diizinkan diperiksa melalui kedua provider. TikWM digunakan untuk folder dan TikTokio untuk ZIP. Tiga sampel pertama juga diuji dengan soundtrack di ZIP.

| Sampel | Foto per provider | Folder TikWM | ZIP TikTokio | Hash foto asli |
| --- | ---: | --- | --- | --- |
| F1 | 2 | Lulus | Lulus, dengan MP3 | Cocok |
| F2 | 2 | Lulus | Lulus, dengan MP3 | Cocok |
| F3 | 7 | Lulus | Lulus, dengan MP3 | Cocok |
| F4 | 2 | Lulus | Lulus | Cocok |

Semua foto live berformat JPEG. CRC seluruh anggota ZIP dan SHA-256 foto hasil cocok dengan data yang diterima dari masing-masing CDN. Mode MP3 saja untuk F1 berhasil melalui TikWM. Pada F4, kedua provider melaporkan dua foto beresolusi 720×960 dan 1440×1920. Kasus postingan satu foto diverifikasi melalui pengujian offline karena seluruh sampel live melaporkan lebih dari satu foto.

## Video dan biaya pemilihan kualitas

Lima postingan video publik diperiksa, masing-masing melalui Standard, HD dan Best. Nomor sampel di bawah mengikuti urutan video dari pemilik proyek. Semua file video akhir memiliki hash yang sama dengan kandidat sumber terpilih. Resolusi diambil melalui ffprobe.

| Sampel | Mode | Provider hasil | Resolusi | FPS | Bitrate video (Mbps) | Codec | Status |
| --- | --- | --- | --- | ---: | ---: | --- | --- |
| V1 | Standard | TikWM | 1080×1440 | 60.07 | 8.14 | H.264 | verified |
| V1 | HD | TikWM | 1080×1440 | 60.07 | 8.14 | H.264 | verified |
| V1 | Best | TikWM | 1080×1440 | 60.07 | 8.14 | H.264 | verified |
| V2 | Standard | TikWM | 1080×1400 | 60 | 7.38 | HEVC | verified |
| V2 | HD | TikWM | 1080×1400 | 60 | 7.38 | HEVC | verified |
| V2 | Best | TikWM | 1080×1400 | 60 | 7.38 | HEVC | verified |
| V3 | Standard | TikWM | 1080×1440 | 60 | 16.42 | H.264 | verified |
| V3 | HD | TikWM | 1080×1440 | 60 | 16.42 | H.264 | verified |
| V3 | Best | TikWM | 1080×1440 | 60 | 16.42 | H.264 | partial |
| V4 | Standard | TikTokio | 576×640 | 30 | 0.78 | H.264 | verified |
| V4 | HD | TikWM | 1080×1200 | 30 | 0.81 | HEVC | verified |
| V4 | Best | TikTokio | 1080×1200 | 30 | 10.79 | H.264 | verified |
| V5 | Standard | TikWM | 1080×1400 | 60 | 7.98 | HEVC | verified |
| V5 | HD | TikWM | 1080×1400 | 60 | 7.98 | HEVC | verified |
| V5 | Best | TikWM | 1080×1400 | 60 | 7.98 | HEVC | verified |

| Sampel | Mode | Panggilan metadata | Kandidat | Transfer (MB) | Puncak staging media (MB) | Waktu (detik) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| V1 | Standard | 1 | 1 | 15.00 | 15.00 | 7.12 |
| V1 | HD | 0 | 2 | 29.99 | 29.99 | 9.11 |
| V1 | Best | 1 | 4 | 59.99 | 29.99 | 40.64 |
| V2 | Standard | 1 | 1 | 15.28 | 15.28 | 5.93 |
| V2 | HD | 0 | 2 | 30.56 | 30.56 | 13.75 |
| V2 | Best | 1 | 4 | 61.12 | 30.56 | 13.32 |
| V3 | Standard | 1 | 1 | 53.15 | 53.15 | 9.18 |
| V3 | HD | 0 | 2 | 106.29 | 106.29 | 11.65 |
| V3 | Best | 1 | 4 | 185.52 | 106.29 | 661.90 |
| V4 | Standard | 2 | 1 | 1.45 | 1.45 | 3.22 |
| V4 | HD | 1 | 2 | 3.01 | 3.01 | 10.58 |
| V4 | Best | 0 | 4 | 23.76 | 20.85 | 13.72 |
| V5 | Standard | 1 | 1 | 19.08 | 19.08 | 10.38 |
| V5 | HD | 0 | 2 | 38.16 | 38.16 | 16.20 |
| V5 | Best | 1 | 4 | 76.33 | 38.16 | 16.54 |

Pengukuran memakai cache yang sama untuk tiga mode per postingan. Panggilan metadata menghitung pemanggilan adapter, termasuk pemanggilan yang gagal, dan transfer menghitung byte yang diterima di staging termasuk kandidat yang gagal. Puncak staging diukur untuk file media sementara. Waktu bergantung pada kondisi jaringan saat pengujian. Nilai MB memakai 1 MB = 1.000.000 byte.

Pada V3, transfer salah satu kandidat sangat lambat dan akhirnya gagal. Best terbit dengan peringatan `BEST_PARTIAL` serta MP4 yang telah lolos probe dan cocok dengan hash sumber. Penanganan kemajuan transfer kemudian diperkuat dan diuji offline. Pengujian V4 dan V5 menggunakan implementasi yang diperbarui. Pada V4, Best memilih TikTokio karena bitrate video terukur lebih tinggi saat resolusi sama. Kedua hasil terakhir juga diperiksa ulang dengan pemanggilan ffprobe independen.

## Batas verifikasi

Kualitas aktual mengikuti file yang berhasil disediakan provider. Kedua layanan tidak resmi dapat berubah atau gagal sementara. HD dapat melaporkan `HD_UNAVAILABLE` atau `QUALITY_UNVERIFIED`, sedangkan Best memerlukan ffprobe dan memberikan status `partial` bila pencarian kandidat tidak lengkap. Dukungan satu foto serta JPEG/PNG/WebP teruji dengan fixture. Seluruh sampel foto langsung yang tersedia berupa album JPEG.
