# Basalt 1.5.0 — Advanced Media Control

## Lingkungan

Windows, Python 3.11.16 dan 3.14.7, FFmpeg/FFprobe 6.0, Microsoft Edge headless. Fixture MP4 memakai video sintetis, termasuk adegan diam dan bergerak, serta trek silence AAC untuk pengujian timing. Server Range menggunakan objek media deterministik di loopback. Tes live mengakses metadata postingan melalui provider; transfer media dan benchmark memakai fixture proyek.

| Pemeriksaan | Hasil |
| --- | --- |
| Python 3.11.16 | 180 tes offline lulus |
| Python 3.14.7 | 180 tes offline lulus |
| Ruff | Lulus |
| Kontrak live TikWM, TikTokio | 4 tes lulus (video dan album foto) |
| Edge, 375×900 dan 1280×900 | Comparison, pilihan keyboard, publikasi dan riwayat berjalan tanpa overflow horizontal atau kesalahan JavaScript. |
| pipx | Instalasi baru 1.5.0 dan upgrade terisolasi dari tag 1.4.0 ke 1.5.0. Kedua alias CLI menampilkan opsi baru. |

## Bukti pengujian

- Suite awal Basalt 1.4.0 memuat 153 tes. Regresi akhir mencakup galeri foto, kualitas, Source Fidelity, duplicate detection, SQLite schema 3, keamanan target media dan web lokal. Empat tes live diperiksa terpisah.
- Comparison menggabungkan URL identik, menyimpan isi unik, mencatat rekomendasi Source dan mengizinkan pilihan berbeda. Uji pemilihan membandingkan SHA-256 output terhadap fixture dan memastikan jumlah request CDN tetap sama. Strict original hanya membuka kandidat dengan SHA-256 identik. Kriteria quota, cancel, TTL, perubahan hash kandidat dan marker workspace yang tidak valid diuji.
- Dua proses CLI independen memilih ID session dan kandidat yang sama dengan kebijakan Keep. Kedua proses mengembalikan receipt yang sama, dengan hanya satu MP4 diterbitkan. Uji pemutusan setelah pencatatan history memulihkan receipt. Pemutusan sebelum history tercatat melaporkan lokasi file dan menolak publikasi salinan berikutnya.
- Timeline CFR 29,97/59,94, VFR, gap, timestamp hilang/duplikat dan beberapa audio diuji melalui gabungan fixture baseline dan agregat baru. Audit FFmpeg framehash pada adegan diam menghasilkan potential freeze, alignment AAC silence berhasil, dan batas jumlah frame menghasilkan status limited. Pengujian offset rasional 250 ms menghasilkan large_offset. Hash frame dan fingerprint timeline diperiksa tanpa menyimpan salinan video.
- Resume diuji dengan strong ETag dan Content-Range benar, respons 200, 206 malformed, 416, perubahan validator/target, encoding non-identity, weak/missing ETag, checkpoint yang diteruskan pada invokasi transfer berikutnya dan tail yang belum committed. Server HTTP loopback memutus koneksi pada 200.000 byte, kemudian memverifikasi header Range dan If-Range serta kesamaan penuh data.
- API comparison/select/cancel memvalidasi Origin, tipe parameter, kandidat tidak dikenal dan konflik sesi consumed. Session tidak masuk history sebelum publikasi. History merekam audit, pilihan dan transfer; hasil lama tanpa bukti audit tetap not_run.

## Benchmark terukur

Satu putaran lokal per mode pada dua fixture H.264 320×180 berdurasi dua detik, masing-masing 30 dan 60000/1001 FPS. Provider simulasi mengembalikan dua URL yang sama untuk kedua sumber. Waktu mencakup operasi disk dan proses lokal; tanpa latensi CDN.

| Mode | Request media | Byte jaringan | Byte hasil | Total (ms) |
| --- | ---: | ---: | ---: | ---: |
| Standard | 1 | 61661 | 61661 | 94,76 |
| Source | 2 | 145841 | 84180 | 215,12 |
| Source + audit | 2 | 145841 | 84180 | 298,81 |
| Comparison + audit | 2 | 145841 | 61661 | 380,06 |

Comparison mempertahankan 145841 byte kandidat unik. Pemilihan kandidat berbeda dari rekomendasi berlangsung 45,07 ms, tanpa request media tambahan, dengan hash akhir identik. Pemindaian satu fixture 60 frame berlangsung 80,04 ms; audit framehash 65,70 ms dengan status complete. Ukuran puncak seluruh proses dan penggunaan RAM belum diinstrumentasi; batas staging dan streaming diperiksa melalui implementasi dan tes quota/limit.

Benchmark resume menggunakan objek 6000008 byte dengan prefix committed 4194304 byte.

| Skenario | Request | Byte jaringan | Byte dari checkpoint | Waktu (ms) | SHA-256 |
| --- | ---: | ---: | ---: | ---: | --- |
| Full | 1 | 6000008 | 0 | 50,25 | identik |
| Resume 206 | 2 | 6000008 | 4194304 | 78,07 | identik |
| Restart 200 | 2 | 10194312 | 0 | 110,89 | identik |

Pada resume 206, request setelah reconnect menerima 1805704 byte. Frame dan AV audit tidak melakukan koreksi timestamp ataupun transcode pada file output.

## Batas validasi

- CDN langsung hanya diuji pada kontrak metadata; dukungan Range/ETag per CDN dapat berubah. Integritas transfer dan pilihan media diuji melalui sumber video sintetis dan server terkendali.
- Audit timing menunjukkan alignment stream. Sinkronisasi perseptual terhadap gerak bibir atau master kreator memerlukan bukti lain.
- Kombinasi timeout aktual pada batas 500000 frame dan 180 detik, seluruh variasi edit-list, serta seluruh kombinasi race filesystem belum diuji secara exhaustif. Tes kuota, lock dan batas frame memakai ukuran fixture yang kecil.

## Reproduksi

```powershell
python -m pip install -e ".[audio,test]"
python -m ruff check .
python -m pytest
python -m pytest -m live
sift --help
tkdl --help
sift --web
```

Pastikan FFmpeg dan FFprobe tersedia pada PATH. Tetapkan TKDL_LIVE_PHOTO_URL untuk kontrak metadata album dari postingan yang diizinkan. Fixture dan pengujian utama tersedia pada tests/test_basalt15.py.
