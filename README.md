# Sift · Basalt 1.0

Simpan satu video TikTok publik sebagai MP4 atau MP3. Sift berjalan di komputer sendiri melalui terminal atau formulir lokal. Nama perintah `sift` dan `tkdl` setara.

## Mulai di Windows

Gunakan Python 3.11 atau lebih baru. Dari folder repo, jalankan di PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install ".[audio]"
.\.venv\Scripts\sift --web
```

Buka [127.0.0.1:8765](http://127.0.0.1:8765), tempel tautan, lalu pilih format. File tersimpan di `~/Downloads/tkdl`. Daftar hasil berlaku selama halaman terbuka. Server hanya menerima koneksi lokal dan memproses maksimal dua unduhan bersamaan. Tekan Ctrl+C untuk berhenti.

Jika memakai pipx, jalankan `pipx install ".[audio]"`. Untuk instalasi minimal, gunakan `pipx install .` dan pasang FFmpeg secara terpisah bila membutuhkan MP3. Pada Linux dan macOS gunakan `.venv/bin/` sebagai pengganti `.venv\Scripts\`.

## Terminal

Contoh berikut memakai virtual environment yang sudah terpasang.

```powershell
$url = 'https://www.tiktok.com/@nama/video/1234567890123456789' # ganti dengan URL asli
.\.venv\Scripts\sift $url --dry-run --json
.\.venv\Scripts\sift $url --hd --save-meta
.\.venv\Scripts\sift $url -f mp3 --title -o .\audio
.\.venv\Scripts\tkdl $url --provider tiktokio --no-cache
```

URL tanpa skema, tautan pendek vm.tiktok.com, vt.tiktok.com dan www.tiktok.com/t/ juga diterima. Sift menghapus parameter pelacakan.

| Opsi | Fungsi |
| --- | --- |
| `-f`, `--format mp4\|mp3` | MP4 secara default. MP3 memakai audio langsung jika ada, atau mengekstrak trek video. FFmpeg mengodekan MP3 pada 192 kbps. |
| `--hd`, `--wm` | Utamakan HD jika tersedia. Watermark mendapat prioritas jika keduanya dipilih. Secara default Sift memilih varian tanpa watermark dari provider. |
| `-o`, `--output DIR` | Ganti folder tujuan. |
| `--name id\|title`, `--title` | Nama standar `author-id.ext`. Judul dibersihkan dan dibatasi 60 karakter. Nama kosong atau terlarang kembali ke standar. Tabrakan menambah `-1`, `-2`, dst. |
| `--provider auto\|tikwm\|tiktokio` | Otomatis mencoba TikWM lalu TikTokio jika layanan gagal. Pilihan eksplisit mengabaikan breaker. |
| `--no-cache` | Lewati baca dan tulis metadata. Riwayat dan status provider tetap aktif. |
| `--save-meta` | Simpan JSON di samping media. Berkas dapat memuat URL CDN sementara. |
| `--dry-run` | Resolusi dan pratinjau tanpa menyimpan file. Bisa mengakses jaringan. |
| `--json`, `-q` / `--quiet` | Satu objek JSON di stdout termasuk saat gagal. Progres di stderr. Mode senyap menonaktifkan progres dan ringkasan teks. |
| `--web` | Jalankan formulir lokal. Format dipilih di formulir. |

## Konfigurasi

Prioritas dari tertinggi ke terendah adalah opsi CLI, variabel lingkungan, `~/.config/tkdl/config.toml`, lalu default. Lihat [.env.example](.env.example) untuk nama variabel. Sift membaca lingkungan proses dan tidak memuat berkas .env secara otomatis.

```toml
output_dir = "~/Downloads/tkdl"
name_pattern = "id"
max_bytes = 500000000
timeout_read = 60
cache_ttl_hours = 6
providers_enabled = ["tikwm", "tiktokio"]
ffmpeg_path = "ffmpeg"
```

Gunakan `TKDL_FFMPEG_PATH` untuk menentukan biner secara eksplisit. Dengan opsi instalasi `audio`, Sift dapat menggunakan FFmpeg dari imageio-ffmpeg bila perintah sistem tidak ditemukan.

## Perilaku dan diagnosis

- SQLite di `~/.cache/tkdl/sift.sqlite3` menyimpan metadata, waktu akses provider, status kegagalan dan riwayat file termasuk SHA-256. Cache menghindari pengambilan metadata berulang selama enam jam. Mengunduh lagi tetap mengambil berkas dari CDN. HTTP 403/404 menghapus metadata basi dan memicu satu percobaan baru.
- Batas antarpermintaan TikWM satu detik dan TikTokio dua detik. Percobaan ulang untuk timeout permintaan, HTTP 429 dan 5xx memakai jeda satu dan tiga detik serta menghormati Retry-After. Tiga kegagalan berturut-turut menangguhkan provider selama lima menit sebelum satu uji pemulihan. Pratinjau memakai salinan basis data di memori.
- File sementara `.part` diperiksa sebelum dipublikasikan, termasuk batas ukuran dan kecocokan Content-Length jika tersedia. TikTokio tidak selalu menyediakan durasi sehingga JSON dapat memuat `null`. Nama kreator TikTokio berasal dari URL.
- Kode keluar 0 berarti sukses, 2 input atau konfigurasi salah, 3 resolusi/provider/CDN gagal, 4 masalah transfer atau penyimpanan, dan 5 kesalahan FFmpeg. Coba `--dry-run --no-cache --provider tikwm` atau `--provider tiktokio` untuk memeriksa satu sumber.

## Pengembangan

```powershell
.\.venv\Scripts\python -m pip install -e ".[test,audio]"
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python -m pytest -m live
.\.venv\Scripts\ruff check tkdl tests
```

Tes default memakai fixture dan loopback. Tes live mengakses kedua layanan untuk memeriksa kontrak metadata. Fixture sukses TikTokio berasal dari HTML aktual dengan CSS, skrip dan URL sementara dihapus atau disamarkan.

## Penggunaan

Sift tidak berafiliasi dengan TikTok atau ByteDance. Kedua layanan tidak resmi dapat berubah sewaktu-waktu. URL video dikirim ke provider yang dipakai. Gunakan untuk konten pribadi yang Anda miliki atau diizinkan untuk diunduh. Hormati hak cipta kreator dan jangan gunakan secara komersial tanpa izin. Profil massal, hashtag, slideshow, Stories, dan video privat tidak didukung.
