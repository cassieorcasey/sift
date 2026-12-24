# Sift · Basalt 1.5.0 — Advanced Media Control

Simpan satu atau beberapa foto pilihan, slideshow, video MP4 atau audio MP3 dari satu postingan TikTok publik. Sift berjalan di komputer sendiri melalui terminal atau formulir lokal, dengan galeri foto, riwayat permanen, pratinjau dan deteksi hasil identik. Nama perintah `sift` dan `tkdl` setara.

## Mulai di Windows

Gunakan Python 3.11 atau lebih baru. Dari folder repo, jalankan di PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install ".[audio]"
.\.venv\Scripts\sift --web
```

Buka [127.0.0.1:8765](http://127.0.0.1:8765), tempel tautan, lalu pilih format. **Pratinjau** membuka metadata atau galeri foto. Untuk postingan foto, pilih satu atau beberapa foto sebelum mengunduh, lalu tentukan File, Folder atau ZIP. Tindakan Pilih semua dan Hapus pilihan tersedia di galeri. File tersimpan di `~/Downloads/tkdl`. Bagian **Riwayat** tetap tersedia setelah halaman dimuat ulang. Server hanya menerima koneksi lokal dan memproses maksimal dua operasi berat bersamaan. Tekan Ctrl+C untuk berhenti.

Jika memakai pipx, jalankan `pipx install ".[audio]"`. Pillow terpasang otomatis untuk verifikasi foto JPEG, PNG dan WebP. Mode Best dan Source memerlukan ffprobe dari distribusi FFmpeg penuh. Untuk instalasi minimal, gunakan `pipx install .` dan pasang FFmpeg secara terpisah bila membutuhkan MP3. Pada Linux dan macOS gunakan `.venv/bin/` sebagai pengganti `.venv\Scripts\`.

## Terminal

Contoh berikut memakai virtual environment yang sudah terpasang.

```powershell
$url = 'https://www.tiktok.com/@nama/video/1234567890123456789' # ganti dengan URL asli
$photoUrl = 'https://www.tiktok.com/@nama/photo/1234567890123456789' # ganti dengan URL asli
.\.venv\Scripts\sift $url --dry-run --json
.\.venv\Scripts\sift $url --preview --quality best --json
.\.venv\Scripts\sift $url --hd --save-meta
.\.venv\Scripts\sift $url --quality best --json
.\.venv\Scripts\sift $url -f mp3 --title -o .\audio
.\.venv\Scripts\sift $photoUrl
.\.venv\Scripts\sift $photoUrl --photos 3
.\.venv\Scripts\sift $photoUrl --photos 1,3,5-7
.\.venv\Scripts\sift $photoUrl --photos 2,4 --photo-output zip
.\.venv\Scripts\sift $photoUrl --photos 4 --with-audio --photo-output folder
.\.venv\Scripts\sift $photoUrl --photos all
.\.venv\Scripts\sift $photoUrl --photos 1,3 --dry-run --json
.\.venv\Scripts\sift $photoUrl -f photo --photo-output zip --with-audio --save-meta
.\.venv\Scripts\sift $photoUrl -f mp3
.\.venv\Scripts\tkdl $url --provider tiktokio --no-cache
.\.venv\Scripts\sift --history --search demo --history-format mp4
.\.venv\Scripts\sift --history --history-id 42 --verify --json
.\.venv\Scripts\sift $url --duplicate auto
.\.venv\Scripts\sift $url --duplicate reuse
.\.venv\Scripts\sift $url --duplicate keep
```

URL tanpa skema, tautan pendek vm.tiktok.com, vt.tiktok.com dan www.tiktok.com/t/ juga diterima. Sift menghapus parameter pelacakan.

| Opsi | Fungsi |
| --- | --- |
| `-f`, `--format auto\|mp4\|mp3\|photo` | Auto mengenali jenis postingan. MP3 memakai audio langsung atau mengekstrak trek video. FFmpeg mengodekan MP3 pada 192 kbps. |
| `--quality standard\|hd\|best\|source`, `--hd` | Standard default. HD mengutamakan video terverifikasi dengan sisi terpendek ≥ 720 piksel. Best membandingkan sumber yang dapat diakses dari provider aktif. `--hd` setara dengan `--quality hd`. |
| `--wm` | Filter varian dengan watermark. Default memilih varian tanpa watermark yang tersedia pada provider. |
| `--photos all\|1\|1,3,5-7` | Pilih nomor foto sesuai indeks sumber. Urutan dan duplikat indeks dinormalisasi. Tanpa opsi ini, CLI tetap mengunduh seluruh album. |
| `--photo-output file\|folder\|zip`, `--with-audio` | Simpan satu foto sebagai file asli, beberapa foto sebagai folder, atau arsip ZIP pilihan. Soundtrack memerlukan folder atau ZIP. |
| `-o`, `--output DIR` | Ganti folder tujuan. |
| `--name id\|title`, `--title` | Nama standar `author-id.ext`. Judul dibersihkan dan dibatasi 60 karakter. Nama kosong atau terlarang kembali ke standar. Tabrakan menambah `-1`, `-2`, dst. |
| `--provider auto\|tikwm\|tiktokio` | Otomatis mencoba TikWM lalu TikTokio jika layanan gagal. Pilihan eksplisit mengabaikan breaker. |
| `--no-cache` | Lewati baca dan tulis metadata. Riwayat dan status provider tetap aktif. |
| `--save-meta` | Simpan JSON pendamping atau `metadata.json` di dalam album, dengan kualitas dan hash yang tersedia. URL CDN sementara dikecualikan. |
| `--dry-run` | Resolusi, daftar kandidat kualitas dan pratinjau path tanpa transfer media atau penyimpanan output. |
| `--preview` | Tampilkan metadata, opsi media, kandidat kualitas dan riwayat relevan tanpa transfer penuh. Web dapat menampilkan thumbnail kecil. |
| `--duplicate auto\|reuse\|keep` | Auto (default) menyimpan satu hasil jika byte dan opsi identik. Reuse memeriksa hasil lama sebelum transfer. Keep selalu membuat file baru. |
| `--history` | Daftar riwayat lokal tanpa URL. Gunakan `--search`, `--history-format`, `--limit` dan `--offset` untuk filter atau pagination. |
| `--history --history-id ID [--verify]` | Detail anggota media dan snapshot kualitas. `--verify` menghitung ulang SHA-256. |
| `--json`, `-q` / `--quiet` | Satu objek JSON di stdout termasuk saat gagal. Progres di stderr. Mode senyap menonaktifkan progres dan ringkasan teks. |
| `--web` | Jalankan formulir lokal. Format dipilih di formulir. |

### Source Fidelity

Pilih **Source Fidelity** di web atau gunakan CLI untuk video MP4 dan Auto yang terdeteksi sebagai video. Standard tetap menjadi default.

```powershell
sift $url --quality source --dry-run --json
sift $url --quality source --save-meta --json
sift $url --quality source --provider tikwm
sift $url --quality source --reference "D:\Video\asli.mp4"
sift $url --quality source --reference "D:\Video\asli.mp4" --require-original
```

Source mengunduh kandidat yang sesuai filter watermark secara berurutan, memeriksa stream dan frame dengan FFprobe, lalu menyimpan MP4 terpilih tanpa konversi. Urutan prioritas mencakup kelengkapan scan, audio yang terbaca, jumlah piksel, sisi pendek, FPS terukur, warna dan profil audio. Bitrate hanya membedakan kandidat setara dalam kelompok encoding yang sama. Contohnya, 1080p30 mengungguli 720p60 dengan peringatan trade-off. Pada resolusi sama, FPS terukur lebih diutamakan daripada bitrate.

- **Source Verified** berarti SHA-256 file akhir sama dengan kandidat yang diterima. Semua trek audio, metadata dan timestamp milik kandidat dipertahankan. Ini belum membuktikan kesamaan dengan unggahan asli.
- **Original Matched** memerlukan hash identik dengan referensi MP4 lokal. Jika berbeda, Sift membandingkan durasi, timeline, FPS, dimensi, codec dan audio lalu melaporkan `original_mismatch`. Dengan `--require-original`, ketidakcocokan menghentikan publikasi dengan `E_ORIGINAL_UNAVAILABLE`.
- Referensi hanya melalui CLI. File tidak diunggah dan path tidak masuk riwayat. Gunakan file reguler dalam batas `max_bytes`. Referensi rusak atau berubah menghasilkan `E_REFERENCE`. Masalah hash publikasi menghasilkan `E_INTEGRITY` dan lokasi file untuk diperiksa.
- Lihat `fidelity.video.timing` untuk FPS rasional, cadence CFR/VFR, interval dan fingerprint. Status `partial` dapat muncul bersama Source Verified jika ada sumber gagal atau inspeksi terbatas. Preview dan dry-run hanya merencanakan pemeriksaan.
- Auto memeriksa ulang sumber sebelum memakai hasil identik. Reuse memvalidasi file dan memakai snapshot kompatibel dengan peringatan `SOURCE_REUSED`. Keep membuat file baru. Sidecar asli tetap menjadi catatan saat file pertama dibuat.
- Sediakan ruang sementara hingga dua kali batas ukuran per operasi. Source memerlukan FFprobe. Atur `TKDL_FIDELITY_SCAN_TIMEOUT` dalam detik dan `TKDL_FIDELITY_MAX_FRAMES` untuk total frame per kandidat. Lihat [laporan pengujian 1.4.0](docs/validation-1.4.0.md).

### Bandingkan kualitas aktual (Comparison)

```powershell
sift $url --compare --audit --json
sift --choose <comparison_id> --candidate <candidate_id> --json
sift --cancel-comparison <comparison_id>
sift $url --compare --reference "D:\Video\asli.mp4" --require-original
```

Gunakan **Bandingkan kualitas** pada web untuk memeriksa dan menyimpan sementara kandidat MP4 dari provider yang didukung. Pilih kandidat melalui radio button dan tekan **Unduh sumber terpilih**. Rekomendasi mengikuti ranking Source; pilihan manual dapat berbeda. Resolusi, FPS, codec, bitrate, ukuran, cadence, audio dan hash diukur dari file yang sudah diterima. URL dan hash identik digabungkan dengan alias provider.

Session memilih opsi penamaan, metadata dan duplikat sejak comparison. Gunakan root output yang sama jika memilih atau membatalkan lewat CLI; tambahkan `-o` bila diperlukan. Pilihan memverifikasi ulang SHA-256 dan mempublikasikan file kandidat yang sama. Retry dengan ID kandidat yang sama mengembalikan receipt selama TTL. Session yang belum dipilih tidak tercatat sebagai unduhan.

### Audit frame dan timing audio-video

Gunakan `--audit` atau centang **Periksa frame mendalam** untuk MP4. Mode Source dan Comparison sudah mengukur timeline serta alignment timestamp stream. Audit mendalam memakai FFmpeg dan FFprobe, membandingkan hash frame decode berurutan dan melaporkan potensi freeze mulai 500 ms dengan minimal tiga frame identik. Adegan statis dapat menghasilkan temuan yang wajar. Hasil memberi status complete atau limited dan memuat jumlah gap pada timeline, status cadence, serta statistik frame. Offset audio 100 ms atau lebih mendapat indikator offset, dan mulai 250 ms mendapat indikator large offset. Pemeriksaan timestamp tidak mengukur sinkronisasi bibir dengan bunyi. File media tetap byte-identik.

```powershell
sift $url --quality source --audit --save-meta --json
sift $url --quality best --audit --json
```

### Resume MP4

Resume aktif secara bawaan. Sift menyimpan checkpoint di `.sift-work` dalam root tujuan jika CDN memberi strong ETag, panjang representasi yang diketahui dan encoding identity. Transfer yang terputus dapat dilanjutkan melalui Range dengan If-Range, prefix SHA-256, validasi target akhir dan Content-Range. Respons yang tidak kompatibel memicu unduhan penuh. Gunakan ulang URL dan opsi yang sama atau tombol Coba lagi di web.

```powershell
sift $url --resume --json
sift $url --no-resume --json
```

Laporan `transfer` memuat byte jaringan, byte dari checkpoint, jumlah percobaan Range dan restart. Resume tidak dijamin oleh seluruh CDN. Quota dan TTL membatasi media sementara; file hasil permanen berada di luar workspace. Jangan mengubah file atau marker internal.

| Konfigurasi | Default |
| --- | ---: |
| comparison_ttl_seconds | 1800 |
| comparison_max_candidates | 8 |
| comparison_max_bytes | 2000000000 |
| comparison_root_quota_bytes | 4000000000 |
| resume_enabled | true |
| resume_ttl_seconds | 86400 |
| resume_max_attempts | 2 |
| resume_quota_bytes | 1000000000 |
| audit_timeout | 180 |
| audit_max_frames | 500000 |

Gunakan nama konfigurasi TOML di atas atau awalan environment `TKDL_` dalam huruf besar. Opsi CLI resume mengungguli konfigurasi. Lihat [laporan validasi Basalt 1.5.0](docs/validation-1.5.0.md).

### Kualitas video

Standard mengunduh satu sumber, dengan inspeksi FFprobe opsional. HD memeriksa kualitas file dan mencoba provider berikutnya jika kandidat awal belum mencapai HD. Best mengunduh dan membandingkan seluruh kandidat unik yang memenuhi filter, sehingga dapat memerlukan lebih banyak waktu, bandwidth dan ruang sementara.

Hasil melaporkan resolusi, FPS, bitrate stream, codec, ukuran sumber, provider dan status verifikasi. Pemeringkatan Best mengutamakan jumlah piksel, sisi terpendek, bitrate dan FPS secara berurutan. Sift mempertahankan byte MP4 terpilih. Jika sebagian kandidat Best gagal, hasil berstatus `partial` dengan peringatan `BEST_PARTIAL`. HD tanpa ffprobe mengikuti label provider dengan status `unverified`.

### Album foto

Foto disimpan menggunakan format JPEG, PNG atau WebP asli yang telah diverifikasi. Pilihan `--photos 1,3,5` mempertahankan nomor sumber pada nama anggota, seperti `001.jpg`, `003.webp`, dan `005.png`. Pemilihan eksplisit satu foto tanpa soundtrack menghasilkan file langsung, misalnya `demo-123456-003.jpg`. Pemilihan lebih dari satu foto menggunakan folder secara default. ZIP tersedia melalui opsi eksplisit. Perintah lama tanpa `--photos` tetap menghasilkan folder album lengkap.

Jika soundtrack diminta, seluruh foto pilihan dan audio harus berhasil disiapkan sebelum album dipublikasikan. Jika nama telah digunakan, Sift menambah akhiran angka. Folder dengan penanda `.sift-incomplete` dilaporkan sebagai hasil terputus. Galeri web memakai snapshot provider yang berlaku sepuluh menit. Perbarui pratinjau jika galeri kedaluwarsa atau daftar URL foto berubah.

### Riwayat, preview dan duplikat

Riwayat menyimpan satu entri per hasil, termasuk indeks foto terpilih, jumlah foto sumber, bentuk output, opsi unduhan, snapshot kualitas, ukuran dan hash. Cari judul, kreator, ID atau nama file. Status lokal pada daftar didasarkan pada tipe dan ukuran file. Gunakan verifikasi detail untuk memeriksa SHA-256 aktual. Record unduhan Basalt 1.0 dan 1.1 yang belum mempunyai metadata lengkap tampil sebagai Legacy per file. Album 1.2.0 dengan manifest lengkap dapat dikenali sebagai seluruh postingan.

Auto mengikuti mode kualitas saat ini, lalu menggunakan hasil lokal terverifikasi jika konten, format, opsi dan tujuan sesuai. Reuse menghemat transfer dengan memverifikasi hasil lama terlebih dahulu. Reuse Best menggunakan snapshot kualitas unduhan terdahulu. Keep menerbitkan file baru dengan suffix. Hasil yang dipakai kembali menyertakan `history_id`, `download_status: reused` dan path asal.

Preview menampilkan informasi provider dan perkiraan path. Kualitas Best berstatus pending hingga sumber diinspeksi melalui ffprobe. Thumbnail web maksimal 320×320 piksel dan tidak disimpan permanen. Preview dan dry-run tidak mencatat unduhan selesai.

## Konfigurasi

Prioritas dari tertinggi ke terendah adalah opsi CLI, variabel lingkungan, `~/.config/tkdl/config.toml`, lalu default. Lihat [.env.example](.env.example) untuk nama variabel. Sift membaca lingkungan proses dan tidak memuat berkas .env secara otomatis.

```toml
output_dir = "~/Downloads/tkdl"
name_pattern = "id"
max_bytes = 500000000
max_photos = 100
max_image_pixels = 50000000
timeout_read = 60
cache_ttl_hours = 6
providers_enabled = ["tikwm", "tiktokio"]
ffmpeg_path = "ffmpeg"
ffprobe_path = "ffprobe"
probe_timeout = 15
fidelity_scan_timeout = 180
fidelity_max_frames = 500000
```

Gunakan `TKDL_FFMPEG_PATH` dan `TKDL_FFPROBE_PATH` untuk menentukan biner secara eksplisit. Dengan opsi instalasi `audio`, Sift dapat menggunakan FFmpeg dari imageio-ffmpeg bila perintah sistem tidak ditemukan. Distribusi FFmpeg penuh menyediakan ffprobe, misalnya melalui `winget install Gyan.FFmpeg` di Windows.

## Perilaku dan diagnosis

- SQLite di `~/.cache/tkdl/sift.sqlite3` menyimpan metadata per postingan dan provider, waktu akses, status kegagalan serta riwayat hasil dan anggota file. Skema 3 memigrasikan database Basalt 1.0 dan 1.1 secara otomatis. Cache berlaku enam jam per provider. HTTP 403/404 pada CDN menyegarkan metadata sumber untuk satu percobaan ulang.
- Batas antarpermintaan TikWM satu detik dan TikTokio dua detik. Percobaan ulang untuk timeout permintaan, HTTP 429 dan 5xx memakai jeda satu dan tiga detik serta menghormati Retry-After. Tiga kegagalan berturut-turut menangguhkan provider selama lima menit sebelum satu uji pemulihan. Pratinjau memakai salinan basis data di memori.
- File sementara diperiksa sebelum dipublikasikan, termasuk batas ukuran dan kecocokan Content-Length jika tersedia. Batas `max_bytes` berlaku per file dan total media album. Foto dibatasi oleh jumlah dan dimensi maksimum. TikTokio tidak selalu menyediakan durasi sehingga JSON dapat memuat `null`.
- Kode keluar 0 berarti sukses, 2 input atau format tidak sesuai, 3 resolusi/provider/kualitas atau soundtrack tidak tersedia, 4 masalah transfer atau penyimpanan, dan 5 kesalahan FFmpeg/ffprobe. Coba `--dry-run --no-cache --provider tikwm` atau `--provider tiktokio` untuk memeriksa satu sumber.

## Pengembangan

```powershell
.\.venv\Scripts\python -m pip install -e ".[test,audio]"
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python -m pytest -m live
.\.venv\Scripts\ruff check tkdl tests
```

Tes default memakai fixture dan loopback. Tes live mengakses kedua layanan untuk memeriksa kontrak metadata. Atur `TKDL_LIVE_PHOTO_URL` ke tautan foto publik yang diizinkan untuk mengaktifkan tes kontrak album live. Fixture foto TikWM dan TikTokio berasal dari respons aktual yang telah disamarkan. Lihat [hasil validasi Basalt 1.3.0](docs/validation-1.3.0.md).

## Penggunaan

Sift tidak berafiliasi dengan TikTok atau ByteDance. Kedua layanan tidak resmi dapat berubah sewaktu-waktu. URL postingan dikirim ke provider yang dipakai. Gunakan untuk konten pribadi yang Anda miliki atau diizinkan untuk diunduh. Hormati hak cipta kreator dan jangan gunakan secara komersial tanpa izin. Profil massal, hashtag, Stories dan video privat berada di luar cakupan Sift.
