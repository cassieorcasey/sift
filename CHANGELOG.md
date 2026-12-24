# Riwayat rilis Sift

## Basalt 1.5.0 — Advanced Media Control

- Manual Advanced Quality Comparison dengan sesi persisten, rekomendasi Source, alias konten identik dan publikasi pilihan yang diverifikasi SHA-256.
- Audit integritas frame opsional melalui FFmpeg framehash serta analisis timeline dan alignment timestamp audio-video per stream.
- Resume MP4 dengan strong ETag, prefix SHA-256, If-Range, validasi Content-Range, quota dan checkpoint atomik.
- CLI, web dan history menampilkan pilihan, audit serta statistik transfer. Riwayat schema 3 tetap kompatibel.
- Workspace terkelola dengan TTL, lock lintas-proses, receipt dan journal publikasi.

Lihat [hasil validasi Basalt 1.5.0](docs/validation-1.5.0.md).

## Basalt 1.4.0 — Source Fidelity Engine

- Mode Source Fidelity untuk MP4 di CLI dan web membandingkan frame, audio, resolusi, metadata warna dan kelengkapan kandidat lintas-provider.
- Source Verified memeriksa SHA-256 setelah publikasi byte-identik. Original Matched memerlukan kecocokan SHA-256 referensi lokal melalui `--reference`. Opsi `--require-original` menolak hasil berbeda.
- Preview, riwayat SQLite skema 3, deteksi duplikat, JSON dan sidecar mendukung hasil inspeksi beserta alasan pemilihan dan peringatan pencarian parsial.
- Batas scan baru melalui `fidelity_scan_timeout` dan `fidelity_max_frames`. [Hasil validasi](docs/validation-1.4.0.md).

## Basalt 1.3.0 (1.3.0)

- Selective Photo Download melalui opsi CLI `--photos` dan galeri checkbox di web, termasuk Pilih semua dan Hapus pilihan.
- File JPEG/PNG/WebP tunggal, folder subset atau ZIP pilihan dengan indeks sumber, byte asli, dimensi dan SHA-256 terjaga.
- Snapshot galeri per provider dengan TTL, thumbnail yang dimuat bertahap, dan penanganan katalog stale.
- Riwayat dan duplicate detection mempertimbangkan indeks foto, bentuk output dan manifest. Album lengkap Basalt 1.2.0 tetap dapat dikenali.
- Soundtrack, sidecar, preview, dry-run dan payload lama tetap didukung.

Lihat [hasil validasi Basalt 1.3.0](docs/validation-1.3.0.md).

## Basalt 1.2.0 (1.2.0)

- Download History persisten di CLI dan web, dengan pencarian, filter format, pagination, detail anggota dan verifikasi SHA-256.
- Migrasi SQLite skema 3 mempertahankan record lama sebagai entri Legacy per file. Album baru mempunyai satu entri per hasil.
- Smart Duplicate Detection menggunakan hash file atau fingerprint manifest album. Kebijakan default Auto menggunakan kembali hasil identik, Reuse memverifikasi hasil sebelum transfer, dan Keep selalu membuat salinan baru.
- Lock publikasi lintas proses mencegah salinan berlebih ketika hasil Auto identik selesai bersamaan.
- Download Preview menampilkan metadata media, status kualitas pending, hasil terdahulu dan thumbnail terbatas di web.
- Payload unduh Basalt 1.1.0 tetap didukung. Hasil unduhan menyertakan status downloaded atau reused serta ID riwayat.

Lihat [hasil validasi Basalt 1.2.0](docs/validation-1.2.0.md).

## Basalt 1.1.0 (1.1.0)

- Deteksi otomatis postingan foto dan video, termasuk tautan pendek TikTok.
- Unduh satu foto atau slideshow melalui TikWM dan TikTokio sebagai folder atau ZIP dengan soundtrack MP3 opsional.
- Verifikasi format dan dimensi foto, SHA-256 per anggota, serta publikasi album lengkap.
- Mode video Standard, HD dan Best membandingkan sumber asli dengan inspeksi ffprobe. Hasil menampilkan resolusi, bitrate video, FPS, codec dan status verifikasi.
- Formulir web mendukung Auto, MP4, MP3, Foto, kualitas video dan preferensi album. Payload Basalt 1.0 tetap diterima.
- Cache SQLite per provider dengan migrasi otomatis dari Basalt 1.0 dan riwayat unduhan album.
- Best memerlukan ffprobe dari distribusi FFmpeg penuh. Ketersediaan serta kualitas sumber bergantung pada respons provider.

Contoh penggunaan

```powershell
sift $photoUrl --photo-output zip --with-audio --save-meta
sift $videoUrl --quality hd
sift $videoUrl --quality best --json
```

Lihat [hasil validasi Basalt 1.1.0](docs/validation-1.1.0.md) untuk kontrak provider, hash sumber dan biaya mode kualitas.

## Basalt 1.0 (1.0.0)

Rilis pertama Sift mendukung unduhan video TikTok publik dan konversi audio ke MP3 melalui CLI atau antarmuka web lokal.

- Pilih MP4 standar, HD, atau video dengan watermark.
- Gunakan TikWM sebagai sumber utama dan TikTokio sebagai cadangan.
- Simpan riwayat, metadata, dan status provider di SQLite.
- Periksa rencana unduhan dengan `--dry-run` dan simpan metadata dengan `--save-meta`.
