# implementation.md — Perencanaan Tools TikTok Downloader (pribadi)

> Dokumen perencanaan. Belum ada kode. Tujuannya mengunci keputusan sebelum menulis satu baris pun,
> supaya implementasi tidak melebar dan tidak mengulang kesalahan desain.

---

## 1. Ringkasan

CLI lokal untuk mengunduh video/audio TikTok untuk pemakaian pribadi.

Mesin utama: **TikWM** (`tikwm.com/api`, respons JSON).
Cadangan: **endpoint TikTokio** (`/api-tik/html`, respons HTML).

Alasan urutan ini: TikWM memberi JSON terstruktur dengan field stabil, sehingga parsing tidak rapuh.
TikTokio dipakai hanya sebagai cadangan karena ia mengembalikan HTML jadi dan tidak mengirim header
CORS — cocok sebagai penyelamat, buruk sebagai fondasi.

### Non-goals (sengaja tidak dikerjakan)

- Tidak di-hosting publik, tidak ada iklan, tidak ada akun pengguna.
- Tidak ada proxy pool / cookie pool. Skala pribadi, IP tunggal cukup.
- Tidak ada unduhan massal per profil atau per hashtag (fase lanjutan kalau perlu).
- Tidak ada unduhan slideshow foto atau Stories.
- Tidak ada watermark remover berbasis video editing. Watermark hanya dihindari dengan memilih
  varian tanpa watermark.

---

## 2. Keputusan arsitektur

| # | Keputusan | Alasan | Alternatif yang ditolak |
|---|---|---|---|
| D1 | Python 3.11+ | Ekosistem HTTP/parsing/CLI matang, cepat ditulis, mudah dites | Node (setara; dipilih Python karena `requests`/`bs4` lebih ringkas untuk skrip lokal) |
| D2 | CLI dulu, UI belakangan | Nilai inti ada di pengambilan file, bukan antarmuka | Web UI di awal (menambah CORS, port, dan kerumitan tanpa manfaat) |
| D3 | SQLite untuk cache & riwayat | Bawaan Python, tanpa server, transaksional | JSON file (rawan korup saat crash), Redis (overkill) |
| D4 | Adapter provider berinterface sama | Mengganti/menambah sumber tanpa menyentuh pemanggil | Hardcode satu sumber |
| D5 | Normalisasi ke satu skema internal | Pemanggil tidak tahu asal data; parser sumber terisolasi | Meneruskan JSON mentah TikWM ke hilir |
| D6 | Tanpa dependensi berbayar | Tool pribadi | Proxy residensial, API komersial |

### Yang perlu dikonfirmasi sebelum M1

- [ ] Target OS utama (Linux/macOS/Windows) → menentukan cara pakai `ffmpeg` dan path.
- [ ] Apakah nama file pakai judul asli atau `{author}-{id}` (judul bisa berisi emoji/slash).
- [ ] Batas konkurensi (default usulan: 2 worker, 1 req/detik ke TikWM).

---

## 3. Struktur direktori

```
tkdl/
├── implementation.md          # dokumen ini
├── pyproject.toml
├── README.md
├── tkdl/
│   ├── __init__.py
│   ├── cli.py                 # argparse, orkestrasi, exit code
│   ├── config.py              # baca env + file config
│   ├── models.py              # MediaMeta, Variant, ProviderError
│   ├── resolver.py            # short link -> canonical, ekstraksi video_id
│   ├── cache.py               # SQLite: videos, downloads
│   ├── breaker.py             # circuit breaker per provider
│   ├── naming.py              # slug judul, pola nama file
│   ├── ffmpeg.py              # ekstraksi MP3
│   ├── output.py              # progress bar, format --json
│   └── providers/
│       ├── __init__.py        # registry + urutan fallback
│       ├── base.py            # ABC Provider
│       ├── tikwm.py
│       └── tiktokio.py
├── tests/
│   ├── fixtures/
│   │   ├── tikwm_success.json
│   │   ├── tiktokio_success.html
│   │   ├── tikwm_private.json
│   │   └── tiktokio_error.html
│   ├── test_resolver.py
│   ├── test_tikwm.py
│   ├── test_tiktokio.py
│   ├── test_breaker.py
│   └── test_naming.py
└── .env.example
```

---

## 4. Kontrak provider

Semua provider mengimplementasikan ABC yang sama. Perbedaan format sumber tidak boleh bocor ke pemanggil.

```python
# tkdl/providers/base.py
from abc import ABC, abstractmethod

class Provider(ABC):
    name: str
    priority: int

    @abstractmethod
    def fetch(self, canonical_url: str) -> "MediaMeta": ...

    @abstractmethod
    def healthy(self) -> bool: ...
```

Skema internal — satu-satunya bentuk yang dikenal hilir:

```python
@dataclass(frozen=True)
class Variant:
    kind: Literal["mp4_nowm", "mp4_wm", "mp4_hd"]
    url: str
    ext: str = "mp4"

@dataclass(frozen=True)
class MediaMeta:
    id: str
    title: str
    author: str
    duration_s: int
    cover_url: str | None
    variants: list[Variant]
    audio_url: str | None
    provider: str

    def pick(self, *, hd: bool, watermark: bool) -> Variant | None:
        """Pilih varian sesuai preferensi; None kalau tidak tersedia."""
```

### Pemetaan TikWM

| Field internal | Sumber (`data.`) |
|---|---|
| `id` | `id` |
| `title` | `title` |
| `author` | `author.unique_id` |
| `duration_s` | `duration` |
| `cover_url` | `cover` |
| `variants[mp4_nowm]` | `play` |
| `variants[mp4_hd]` | `hdplay` (kalau ada dan berbeda) |
| `variants[mp4_wm]` | `wmplay` |
| `audio_url` | `music` |

Sukses ditandai `code == 0`. `code != 0` → `ProviderError` dengan pesan dari `msg`.

### Pemetaan TikTokio

Respons berupa HTML. Kontraknya bukan field, tapi **selektor**. Karena itu:

1. Sekali di awal M3, ambil satu respons nyata dan simpan sebagai `tests/fixtures/tiktokio_success.html`.
2. Tulis parser terhadap fixture itu, bukan terhadap markup yang diingat.
3. Tandai setiap selektor dengan komentar `# rapuh:` supaya jelas mana yang akan patah duluan.
4. Parser wajib gagal keras (`ProviderError`) kalau elemen kunci tidak ditemukan — jangan menebak.

Field yang dicari: anchor unduhan MP4 tanpa watermark, anchor MP4 dengan watermark, anchor MP3,
judul, nama author, URL thumbnail. Normalisasi URL relatif terhadap `https://tiktokio.com`.

---

## 5. Alur eksekusi

```mermaid
sequenceDiagram
    participant U as User
    participant C as CLI
    participant R as Resolver
    participant K as Cache
    participant B as Breaker
    participant T as TikWM
    participant O as TikTokio
    participant D as Downloader

    U->>C: tkdl <url>
    C->>R: normalisasi
    alt URL tidak valid
        R-->>C: E_INPUT
        C-->>U: exit 2
    end
    R-->>C: canonical + video_id
    C->>K: lookup video_id
    alt cache hit (< 6 jam)
        K-->>C: MediaMeta
    else cache miss
        C->>B: boleh coba TikWM?
        alt tertutup
            B-->>C: skip
        else tertutup/tidak
            C->>T: fetch()
            alt sukses
                T-->>C: MediaMeta
                C->>K: simpan
                C->>B: catat sukses
            else gagal
                C->>B: catat gagal
                C->>O: fetch()  (cadangan)
                O-->>C: MediaMeta
            end
        end
    end
    C->>C: pilih varian (nowm / hd / mp3)
    C->>D: unduh ke file sementara
    D-->>C: selesai + verifikasi ukuran
    alt minta MP3
        C->>C: ffmpeg -> .mp3
    end
    C->>C: rename atomik ke nama final
    C-->>U: path + ringkasan
```

Aturan wajib:

- Unduhan selalu ke `.part` dulu, rename setelah verifikasi ukuran cocok dengan `Content-Length`.
- `--json` menulis satu objek per baris ke stdout; progres ke stderr.
- Exit code: `0` sukses, `2` input salah, `3` semua provider gagal, `4` gagal I/O, `5` ffmpeg.

---

## 6. Fallback & circuit breaker

Cadangan tidak boleh dipanggil membabi buta — kalau TikWM sedang down, tiap eksekusi akan menunggu
timeout penuh. Karena itu ada breaker per provider:

- Status `closed` (normal) → `open` setelah **3 kegagalan berurutan**.
- Saat `open`, provider dilewati total selama **5 menit**, lalu `half_open` (satu percobaan uji).
- Sukses pada `half_open` → `closed`. Gagal → `open` lagi.
- Status disimpan di memori proses; untuk CLI sekali-jalan, persist ke tabel `breaker` di SQLite
  supaya berguna antar eksekusi.
- `--provider tikwm|tiktokio|auto` memaksa pilihan dan mengabaikan breaker.
- Kalau semua provider `open`, keluar `E_PROVIDERS_DOWN` tanpa menembak jaringan.

Kegagalan yang **tidak** menghitung breaker: `E_PRIVATE`, `E_INPUT`, `E_NOT_FOUND` — itu salah
konten, bukan salah provider.

---

## 7. Cache

```sql
CREATE TABLE videos (
    video_id    TEXT PRIMARY KEY,
    provider    TEXT NOT NULL,
    meta_json   TEXT NOT NULL,
    fetched_at  INTEGER NOT NULL
);
CREATE TABLE downloads (
    video_id    TEXT NOT NULL,
    path        TEXT NOT NULL,
    sha256      TEXT,
    bytes       INTEGER,
    at          INTEGER NOT NULL
);
CREATE TABLE breaker (
    provider    TEXT PRIMARY KEY,
    fails       INTEGER NOT NULL DEFAULT 0,
    opened_at   INTEGER
);
```

- TTL metadata: 6 jam (URL CDN TikTok kedaluwarsa dalam hitungan jam).
- Kalau unduhan gagal karena `403`/`404` pada URL CDN, anggap cache basi → hapus entri → ulangi sekali
  lewat jalur provider normal.
- `--no-cache` melewati baca dan tulis cache.

---

## 8. Rate limit & retry

- Global: 1 request/detik ke TikWM (hormati batas mereka), 1 per 2 detik ke TikTokio.
- Retry: maksimal 2 kali, jeda `1s` lalu `3s`, hanya untuk `5xx`, timeout, dan `429`.
- Hormati `Retry-After` kalau ada.
- Timeout: `connect=10s`, `read=60s`.
- User-Agent desktop wajar per provider; jangan menyamar sebagai aplikasi TikTok kalau tidak perlu.
- Batas ukuran: tolak file > 500 MB (bisa diubah di config).

---

## 9. Penamaan & penyimpanan

- Pola default: `{author}-{video_id}.{ext}`. Opsi `--title` memakai slug judul.
- Slug: NFKD → buang non-ASCII → spasi jadi `_` → potong 60 karakter → buang karakter path.
- Folder default: `~/Downloads/tkdl/`, dioverride `-o` atau `TKDL_OUTPUT`.
- Tolak path traversal: nama final tidak boleh mengandung `/`, `\`, `..`.
- Tabrakan nama: tambah `-1`, `-2`, dst. Jangan menimpa.
- Simpan `.json` sidecar opsional (`--save-meta`) berisi metadata untuk arsip.

---

## 10. MP3

- Hanya aktif kalau `ffmpeg` ada di `PATH`; kalau tidak, `E_FFMPEG` dengan pesan yang menyebut cara pasang.
- Strategi: kalau provider memberi `audio_url` langsung (TikWM `music`), unduh itu. Kalau tidak,
  unduh MP4 lalu ekstrak.
- Perintah: `ffmpeg -hide_banner -loglevel error -i in.mp4 -vn -c:a libmp3lame -b:a 192k out.mp3`.
- Hapus MP4 perantara kalau hanya MP3 yang diminta.

---

## 11. Permukaan CLI

```
tkdl <url> [opsi]

-f, --format mp4|mp3        default mp4
    --hd                    pilih varian resolusi tertinggi
    --wm                    sertakan watermark (default: tanpa watermark)
-o, --output DIR            folder tujuan
    --name {id,title}       pola nama, default id
    --provider auto|tikwm|tiktokio
    --json                  keluaran JSON per baris
    --no-cache
    --save-meta
    --dry-run               tampilkan yang akan diunduh, tanpa menulis file
-q, --quiet
```

`--dry-run` wajib ada sejak M1: cara termurah memeriksa parser tanpa membanjiri disk.

---

## 12. Konfigurasi

Urutan presedensi: flag CLI > env > `~/.config/tkdl/config.toml` > default.

Kunci: `output_dir`, `name_pattern`, `max_bytes`, `timeout_read`, `cache_ttl_hours`,
`providers_enabled`, `ffmpeg_path`.

Tidak ada rahasia (kedua sumber tanpa API key). `.env.example` hanya berisi contoh nilai.

---

## 13. Taksonomi error

| Kode | Arti | Exit |
|---|---|---|
| `E_INPUT` | URL bukan TikTok / tidak bisa diparse | 2 |
| `E_RESOLVE` | short link gagal di-follow | 3 |
| `E_PROVIDER` | provider balas error / markup berubah | 3 |
| `E_PRIVATE` | akun privat / video dihapus | 3 |
| `E_GEO` | diblokir region | 3 |
| `E_EXPIRED` | URL CDN kedaluwarsa | 3 (retry sekali) |
| `E_PROVIDERS_DOWN` | semua breaker terbuka | 3 |
| `E_IO` | disk penuh / izin ditolak | 4 |
| `E_FFMPEG` | ffmpeg hilang atau gagal | 5 |

Pesan ke pengguna selalu menyebut provider mana yang gagal dan langkah berikutnya.

---

## 14. Milestone

| M | Isi | Selesai bila |
|---|---|---|
| M0 | Skeleton paket, argparse, resolver, model | `tkdl --dry-run <url>` mencetak canonical + video_id, exit 0 |
| M1 | Provider TikWM + downloader + penamaan | 5 URL berbeda terunduh benar, nama file bersih |
| M2 | Cache SQLite | Eksekusi kedua pada URL sama tidak menembak jaringan |
| M3 | Provider TikTokio + fixture + parser | Fallback berhasil saat TikWM dipaksa gagal |
| M4 | Breaker + retry + taksonomi error | Simulasi 3 gagal membuka breaker; exit code sesuai tabel |
| M5 | MP3 via ffmpeg | `-f mp3` menghasilkan MP3 valid; tanpa ffmpeg keluar `E_FFMPEG` |
| M6 | (opsional) UI web lokal | Form + daftar hasil, jalan di `127.0.0.1` |
| M7 | README, packaging, `--save-meta` | `pipx install .` lalu `tkdl` tersedia |

M0–M5 adalah definisi "selesai" untuk versi pertama. M6 dan M7 setelah dipakai nyata beberapa hari.

---

## 15. Rencana uji

- **Unit, offline:** resolver (varian URL valid/invalid), naming (emoji, slash, judul panjang),
  breaker (transisi status), parser TikWM dan TikTokio terhadap fixture.
- **Kontrak, manual:** `pytest -m live` menembak kedua sumber sungguhan untuk mendeteksi perubahan
  markup lebih awal. Dijalankan sebelum rilis, bukan di CI.
- **Regresi CDN:** fixture `E_EXPIRED` memastikan cache basi memicu refetch, bukan crash.
- **Kasus tepi wajib:** URL dengan query `?is_from_webapp=1`, URL `vm.tiktok.com`, URL tanpa skema,
  video 0 detik, judul seluruhnya non-ASCII, file sudah ada di disk.

---

## 16. Risiko

| Risiko | Dampak | Mitigasi |
|---|---|---|
| TikWM kena rate limit | Unduhan gagal | Breaker + jeda 1 req/detik + cadangan |
| TikTokio ubah markup | Parser patah | Fixture + gagal keras + tes kontrak |
| URL CDN kedaluwarsa | 403 saat unduh | TTL cache 6 jam + refetch otomatis sekali |
| Video privat / region lock | Tidak bisa diunduh | Pesan jelas, tidak retry sia-sia |
| Endpoint tidak resmi berubah permanen | Tool mati | Adapter terisolasi; tambah provider baru tanpa ubah hilir |
| ffmpeg tidak terpasang | MP3 gagal | Deteksi di awal, pesan pasang |

---

## 17. Batasan hukum

Pemakaian pribadi. Kedua sumber adalah endpoint tidak resmi tanpa jaminan. Cantumkan di README:
bukan afiliasi TikTok/ByteDance, hormati hak cipta kreator, jangan pakai komersial tanpa izin.