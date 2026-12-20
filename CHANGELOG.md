# Riwayat rilis Sift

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
