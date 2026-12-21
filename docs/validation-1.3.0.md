# Validasi Basalt 1.3.0

Pengujian dilakukan pada 21 Desember 2026 di Windows menggunakan Python 3.11.16 dan 3.14.7, Pillow 13.0.0 serta FFmpeg/ffprobe 9.1 sementara. Sampel TikTok diberikan dan diizinkan pemilik proyek. URL sumber, URL CDN dan berkas media hasil pengujian tidak disertakan dalam repositori.

## Regresi dan pengujian offline

- Baseline 1.2.0 lulus 89 tes offline; satu tes video sintetis dilewati saat ffprobe belum tersedia. FFmpeg/ffprobe disiapkan untuk suite final.
- Basalt 1.3.0 lulus 125 tes offline pada Python 3.11.16 dan 3.14.7 dengan ffprobe tersedia, serta empat tes kontrak live. Pemeriksaan Ruff lulus.
- Fixture terdiri dari tujuh foto berbeda dengan JPEG, PNG dan WebP, dimensi dan SHA-256 unik. Pengujian mencakup parser nomor/rentang, penolakan seleksi invalid dan batas foto, transfer subset, nama anggota dengan indeks sumber, file tunggal, sidecar, folder, ZIP, CRC, soundtrack, dan pembersihan hasil gagal.
- Snapshot galeri diuji untuk TTL, kapasitas, token tidak dikenal, binding URL/provider, satu batch thumbnail aktif per snapshot, restart registry dan penggunaan snapshot yang telah diambil sebelum kedaluwarsa.
- Transfer pilihan dibatasi pada satu provider. Refresh dengan daftar URL identik dapat dicoba kembali. Perubahan URL atau urutan menghasilkan E_GALLERY_STALE; gagal transfer tidak beralih ke provider lain setelah metadata pilihan ditetapkan.
- History dan duplicate detection diuji untuk indeks berbeda dengan jumlah atau byte identik, format berbeda, soundtrack, provider berbeda, Reuse tanpa transfer, Keep, hash file dan fingerprint album. Inferensi album Basalt 1.2.0 membutuhkan manifest lengkap dan terurut.
- Preview dan dry-run memuat pilihan serta estimasi ekstensi file tanpa transfer hasil. Thumbnail diuji dengan batas batch, piksel, byte, respons rusak, placeholder, penolakan redirect lokal dan respons stale.

## Kontrak provider dan sampel langsung

TikWM dan TikTokio memulihkan tujuh foto beserta soundtrack dari satu sampel, dan sepuluh foto beserta soundtrack dari tautan tambahan. Operasi berikut dilakukan melalui galeri web dengan snapshot TikWM, dan CLI menguji tautan tambahan.

| Operasi | Indeks | Transfer gambar | Byte media diterima | Byte output | Waktu | Hasil |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| Folder Auto | 1, 3, 5 | 3 | 1.225.357 | 1.225.357 | 6,60 dtk | Downloaded |
| Folder Auto ulang | 1, 3, 5 | 3 | 1.225.357 | 1.225.357 (lama) | 0,45 dtk | Reused |
| Folder Reuse | 1, 3, 5 | 0 | 0 | 1.225.357 (lama) | — | Previous verified |
| ZIP | 1, 3, 5 | 3 | 1.225.357 | 1.225.649 | 0,47 dtk | Downloaded |
| File gambar | 3 | 1 | 406.968 | 406.968 | 0,19 dtk | Downloaded |
| Folder dengan soundtrack | 3 | 1 | 648.592 (termasuk audio) | 769.382 | 2,83 dtk | Downloaded |

Seluruh foto hasil cocok dengan SHA-256 byte sumber yang diterima. ZIP berisi tepat tiga foto menurut indeks sumber dan lolos pemeriksaan CRC. Pemilihan satu foto menghasilkan JPEG langsung. Pemilihan audio memindahkan bentuk output ke folder dan menyertakan MP3 utuh. History menampilkan pilihan dan verifikasi SHA-256 berhasil.

Tautan tambahan dilaporkan sebagai postingan sepuluh foto oleh kedua provider. CLI `--photos 2` menghasilkan JPEG 1178×2096, 227.238 byte, dengan hash yang cocok. Preview dan dry-run berjalan tanpa transfer penuh. Postingan dengan tepat satu foto diuji secara offline karena sampel live yang diberikan berisi lebih dari satu foto. Format PNG dan WebP tunggal juga diuji melalui fixture.

## Pengujian browser dan performa

Edge headless pada viewport 375×900 dan 1280×900 memverifikasi katalog, checkbox native melalui keyboard, Pilih semua, Hapus pilihan, penghitung, perubahan output, file/folder/ZIP, pengembalian pilihan dari history, pembatalan request, respons thumbnail lama dan gallery stale. Tidak ada overflow horizontal atau error JavaScript pada kedua viewport. Pengujian deterministik menggunakan media sintetis agar respons dapat diulang.

Galeri live tujuh foto pada viewport 375 piksel tersedia dalam 3,72 detik. Saat katalog sudah dapat dipilih, satu request thumbnail mulai dan belum ada thumbnail yang selesai. Hanya tiga thumbnail diminta dalam dua batch (indeks 1, 2 serta indeks 7), dengan total 2.071.577 byte sumber dibaca. Setiap batch berada dalam batas empat indeks. Transfer hasil tetap terpisah dari thumbnail dan hanya mencakup indeks yang dipilih. Reuse terverifikasi melakukan nol transfer media hasil.

Pengukuran waktu berasal dari satu rangkaian live, dengan kondisi jaringan dan cache sumber yang dapat berubah. Thumbnail tidak menjadi berkas unduhan atau entri history permanen.

## Upgrade dan kompatibilitas

Skema SQLite tetap 3. Informasi pilihan baru disimpan pada JSON opsi dan snapshot hasil. Album Basalt 1.2.0 yang lengkap dapat diinterpretasikan sebagai seluruh postingan, sedangkan informasi lama yang kurang lengkap tidak dipakai untuk reuse subset.

Pipx terisolasi memasang Basalt 1.2.0 dari tag rilis dan membuat dua riwayat album sintetis lengkap, folder dan ZIP. Setelah upgrade ke 1.3.0, kedua entri lama dikenali dengan indeks [1, 2, 3]. Reuse album lengkap menggunakan nol transfer. File PNG indeks 2 dan folder subset indeks 1 serta 3 berhasil dibuat sebagai entri baru, dengan verifikasi hash file berhasil. Instalasi pipx baru dan upgrade menyediakan kedua perintah CLI dan aset HTML galeri.

Instalasi editable proyek diperbarui ke 1.3.0. `sift --help`, `tkdl --help`, riwayat JSON dan `sift --web` pada port 8765 berhasil dijalankan.

## Batas dan perilaku

CLI tanpa `--photos` dan payload lama tetap menyimpan seluruh postingan secara default sebagai folder. Pemilihan eksplisit satu foto tanpa soundtrack menghasilkan file; beberapa foto menghasilkan folder, dengan ZIP sebagai pilihan eksplisit. Reuse menggunakan hasil lama yang telah diverifikasi, Auto membandingkan byte sumber saat ini. Galeri kedaluwarsa memerlukan preview baru. Layanan provider tidak resmi dapat berubah, dan thumbnail yang tidak tersedia tidak menghalangi pemilihan foto.
