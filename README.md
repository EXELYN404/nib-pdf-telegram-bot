# nib-pdf-telegram-bot

Bot Telegram **publik** yang mengubah dokumen **PDF NIB (Nomor Induk Berusaha) OSS**
menjadi gambar **JPEG 300 DPI** lengkap dengan **caption data terstruktur** dalam
satu pesan — 100% tombol inline, tanpa perintah slash, tanpa AI, tanpa API
eksternal apa pun. Dirancang untuk berjalan langsung di **Android Termux**
(RAM kecil, koneksi seluler yang naik-turun).

```
Nama Perusahaan | PT CONTOH JAYA
Alamat Kantor | Jl. Contoh Raya No. 12, Jakarta Pusat 10310
Nomor Telepon | 021-1234567
Email | admin@contoh.co.id
NOMOR INDUK BERUSAHA (NIB) 1234567890123
```

## Fitur

- **Hanya halaman 1** yang dirender menjadi JPEG 300 DPI, memakai `pdf2image` +
  `poppler` (ringan di Termux) dengan fallback otomatis ke `PyMuPDF` (`fitz`).
- **Ekstraksi teks sadar tata letak**: baris disusun dari koordinat kata
  (PyMuPDF), lalu `pypdf` mode layout, lalu `pdfplumber`. Label dan nilainya
  tidak tercampur walau PDF-nya multi-kolom, lalu diurai oleh parser regex
  khusus layout NIB OSS — tanpa AI.
- **Caption lima field**: Nama Perusahaan, Alamat Kantor, Nomor Telepon, Email,
  dan NIB 13 digit. Field yang tidak ditemukan ditulis `-`.
- **Anti-spam publik**: `asyncio.Semaphore(2)` untuk antrean global, batas job
  per user, dan rate-limit 20 file/menit per user (cukup untuk album). Request yang menunggu
  **ditahan**, bukan digagalkan.
- **Deteksi PDF duplikat**: isi PDF di-hash SHA-256 per pengguna. Kalau PDF yang
  sama dikirim lagi dalam satu jam, bot tidak langsung mengonversi, tapi
  menampilkan peringatan + tombol **Lanjut Konversi** / **Batal**. Ingatan ini
  disimpan di RAM (hilang saat bot restart) dan berlaku per pengguna.
- **Cek keaslian otomatis, all-in-one**: setiap PDF yang masuk diperiksa dulu
  (format NIB 13 digit, konsistensi NIB di seluruh dokumen, penanda dokumen OSS,
  kelengkapan field, provinsi + kode pos, kewajaran telepon/email, placeholder,
  dan riwayat NIB dengan nama berbeda), baru dirender. Bot mengenali jenis
  dokumen (halaman NIB, Sertifikat Standar, Izin, PB-UMKU, SIUP) lalu hanya
  menuntut penanda yang relevan. Skor 0–100 + verdict. Semua deterministik:
  tanpa AI, tanpa model, tanpa API. Aturan lolos:
  - ✅ **Terlihat resmi** (NIB ≥ 80, dokumen OSS lain ≥ 75) → dikonversi, caption
    diberi baris `✅ Keaslian: resmi (skor …/100)`.
  - ⚠️ **Perlu dicek manual** (50–79) → ditahan, tidak dirender, tetapi ada
    tombol **📄 Tetap Konversi ke JPEG** bila pengguna yakin.
  - ❌ **Tidak seperti dokumen OSS** (ada temuan gagal) → tidak dikonversi.
  - ❔ **PDF scan tanpa lapisan teks** → tetap dikonversi dengan catatan
    `⚠️ Keaslian: tidak bisa diverifikasi otomatis`.
- **Ringkasan batch**: bila beberapa PDF dikirim sebagai album (`media_group_id`),
  bot menutup dengan satu pesan berisi jumlah dikonversi, ditahan, dan ditolak
  beserta nama file + skornya. Ringkasan menunggu sampai semua file di album itu
  selesai diproses.
- **Mode cek manual tetap ada**: tombol **🔎 Cek Keaslian NIB** memeriksa PDF
  (termasuk foto) **tanpa** mengonversi. Laporan PDF punya tombol
  **📄 Konversi PDF Ini ke JPEG**; laporan foto punya **📄 Kirim PDF Asli (Cek
  Data)**.
- **Foto juga diterima, caption-nya sama**: kirim foto NIB (atau gambar sebagai
  Dokumen). Bot membaca teksnya dengan **OCR lokal Tesseract** (tanpa jaringan,
  tanpa layanan AI) lalu menyusun caption dengan fungsi yang sama seperti jalur
  PDF — hasilnya identik. Bila Tesseract tidak terpasang, bot meminta PDF.
- **UI 100% tombol**: menu utama, panduan, status server real-time (antrean, RAM,
  uptime, mesin render), serta tombol **Salin Teks Data**, **Unduh JPEG Asli (HD)**,
  dan **Menu Utama** di setiap hasil.
- **Tanpa menu slash**: `set_my_commands([])` dipanggil saat startup, jadi chat
  bersih tanpa daftar perintah.
- **Hemat RAM**: satu PDF diproses pada satu waktu per user, gambar/dokumen
  ditutup eksplisit, `gc.collect()` setelah setiap file, dan file sementara
  dihapus otomatis setelah 15 menit.
- **Tahan putus-nyambung**: long polling aiogram + `start.sh` yang menjalankan
  ulang bot otomatis (loop `while true` + `sleep 5`).

## Struktur proyek

```
nib-pdf-telegram-bot/
├── bot.py                  # handler aiogram v3, antrean, rate-limit, cleanup
├── config.py               # token, DPI, batas caption, TTL file sementara
├── keyboards/
│   └── inline.py           # semua layout InlineKeyboardMarkup
├── parser/
│   └── nib_parser.py       # parser regex + penyusun caption
├── services/
│   ├── authenticity.py     # aturan cek keaslian dokumen NIB (tanpa AI)
│   ├── duplicates.py       # hash SHA-256 + pelacak PDF duplikat
│   └── pdf_converter.py    # PDF -> JPEG 300 DPI + ekstraksi teks
├── tests/                  # 108 uji: parser, pipeline PDF, alur bot (fake API)
├── start.sh                # wake-lock, bersihkan temp, auto-restart
├── requirements.txt
├── .env.example
└── README.md
```

## Instalasi di Termux

```bash
pkg update && pkg upgrade -y
pkg install python poppler libjpeg-turbo git -y
# opsional, agar status RAM lebih akurat (psutil tidak bisa dikompilasi di Android)
pkg install python-psutil

git clone https://github.com/EXELYN404/nib-pdf-telegram-bot.git
cd nib-pdf-telegram-bot

pip install -r requirements.txt

chmod +x start.sh
./start.sh
```

Catatan Termux:

- `poppler` menyediakan `pdftoppm` yang dipakai `pdf2image`. Tanpa poppler, bot
  memakai `PyMuPDF` jika terpasang (`pip install PyMuPDF`).
- `psutil` **tidak** dipasang di Android (gagal build: `platform android is not
  supported`). Bot tetap jalan: status RAM dibaca langsung dari `/proc`. Kalau
  ingin angka persen yang lebih akurat, `pkg install python-psutil`.
- Bila `Pillow` gagal dikompilasi, pakai paket siap-pakai:
  `pkg install python-pillow`, atau tambah `pkg install libjpeg-turbo libpng`.
- `termux-wake-lock` sudah tersedia dari paket dasar Termux. Kalau tidak ada,
  `start.sh` hanya menampilkan peringatan dan bot tetap jalan.

## Mengatur token

Token **tidak** disimpan di repo ini (repo publik, token akan dicuri dalam
hitungan menit). Isi token dari [@BotFather](https://t.me/BotFather) dengan
salah satu cara:

1. **Lewat `.env`** (disarankan, tidak ikut ter-commit):
   ```bash
   cp .env.example .env
   nano .env      # tulis: BOT_TOKEN="123456:ABC..."
   ```
2. **Variabel environment** sebelum menjalankan:
   ```bash
   BOT_TOKEN="123456:ABC..." ./start.sh
   ```
3. **Langsung di `config.py`** (hanya untuk percobaan lokal, jangan di-commit):
   ```python
   BOT_TOKEN = "123456:ABC..."
   ```

`start.sh` memuat `.env` otomatis, dan `config.py` juga membacanya lewat
`python-dotenv`, jadi cukup salah satu cara di atas.

> **Jangan pernah** meng-commit token asli. `.env` sudah masuk `.gitignore`.
> Kalau token bocor, buka @BotFather → `/revoke` → buat token baru.

## Menjalankan

```bash
./start.sh
```

Isi `start.sh`:

1. `termux-wake-lock` agar Android tidak mematikan proses saat layar mati.
2. Menghapus seluruh isi `temp/`.
3. Menjalankan `python bot.py` di dalam loop; kalau bot mati (jaringan putus,
   sinyal hilang), bot otomatis dinyalakan lagi setelah 5 detik.
4. `Ctrl+C` menghentikan loop dengan rapi.

Menjalankan tanpa auto-restart (misalnya untuk debug):

```bash
python bot.py
```

## Cara pakai (sisi pengguna)

1. Buka bot, tekan **Start** sekali saja.
2. Langsung kirim satu atau banyak file PDF NIB (batch) — tanpa perlu klik menu.
3. Bot menampilkan `⏳ Memproses dokumen NIB...`, **mengecek keaslian** tiap PDF,
   lalu menghapus status itu setelah hasil terkirim.
4. PDF yang lolos cek menghasilkan **foto JPEG 300 DPI** + caption lima field +
   tiga tombol:
   - **📋 Salin Teks Data** — pesan teks bersih siap disalin sekali ketuk.
   - **🖼️ Unduh JPEG Asli (HD)** — file JPEG 300 DPI dikirim sebagai *document*
     (tanpa kompresi Telegram).
   - **🏠 Menu Utama** — kembali ke dashboard.
5. **Hanya halaman 1** yang dikonversi. PDF multi-halaman tetap dibaca teksnya
   (hingga 3 halaman) agar data NIB tidak hilang, lalu bot memberi catatan
   `Hanya halaman 1 dari N yang dikonversi`.
6. **PDF duplikat** (isi sama, dikirim lagi dalam 1 jam) tidak langsung
   dikonversi. Bot mengirim peringatan + tombol **✅ Lanjut Konversi** dan
   **❌ Batal**; tombol berlaku 10 menit.
7. **PDF yang tidak lolos cek** tidak dirender. Bot membalas laporan skor +
   checklist beserta alasannya. Tombol di laporan penolakan: **📋 Salin
   Laporan**, **🌐 Cek Resmi di OSS**, **🏠 Menu Utama**. Untuk PDF dengan skor
   50–79 (ditahan) ada tambahan **📄 Tetap Konversi ke JPEG**.
8. **Cek keaslian NIB tanpa konversi**: tekan **🔎 Cek Keaslian NIB** →
   **📄 Kirim PDF untuk Dicek** → kirim satu PDF **atau foto** NIB. Bot membalas
   laporan skor + checklist, tanpa merender JPEG. Tombol di laporan PDF:
   **📋 Salin Laporan**, **📄 Konversi PDF Ini ke JPEG**, **🌐 Cek Resmi di
   OSS**, **🏠 Menu Utama**.
   Tombol di laporan foto: **📋 Salin Laporan**, **📄 Kirim PDF Asli (Cek Data)**,
   **🌐 Cek Resmi di OSS**, **🏠 Menu Utama**. Balasan foto berupa gambar yang
   sama dengan caption berisi laporan; kalau caption kepanjangan, baris info
   dibuang lebih dulu, dan bila `send_photo` ditolak laporan dikirim sebagai
   teks biasa.
   Foto di luar mode ini hanya dapat petunjuk, karena konversi butuh PDF.

File non-PDF langsung mendapat peringatan ramah + tombol **🏠 Menu Utama**.
File di atas 20 MB (batas unduh Bot API) juga ditolak dengan pesan jelas.

## Menu & tombol

| Menu | Tombol |
|---|---|
| Home | `📄 Mulai Convert PDF NIB`, `🔎 Cek Keaslian NIB`, `📖 Cara Penggunaan`, `📊 Status Server` |
| Panduan / Convert | `🔙 Kembali` |
| Status Server | `🔄 Refresh`, `🔙 Kembali` |
| Hasil konversi | `📋 Salin Teks Data`, `🖼️ Unduh JPEG Asli (HD)`, `🏠 Menu Utama` |
| Peringatan duplikat | `✅ Lanjut Konversi`, `❌ Batal` |
| PDF ditolak cek keaslian | `📋 Salin Laporan`, `🌐 Cek Resmi di OSS`, `🏠 Menu Utama` |
| PDF ditahan (skor 50–79) | `📋 Salin Laporan`, `📄 Tetap Konversi ke JPEG`, `🌐 Cek Resmi di OSS`, `🏠 Menu Utama` |
| Ringkasan batch | `🏠 Menu Utama` |
| Cek keaslian | `📄 Kirim PDF untuk Dicek`, `🔙 Kembali` |
| Laporan keaslian PDF | `📋 Salin Laporan`, `📄 Konversi PDF Ini ke JPEG`, `🌐 Cek Resmi di OSS`, `🏠 Menu Utama` |
| Laporan keaslian foto | `📋 Salin Laporan`, `📄 Kirim PDF Asli (Cek Data)`, `🌐 Cek Resmi di OSS`, `🏠 Menu Utama` |
| Pesan data | `🗑️ Tutup` |

Semua navigasi memakai `edit_text`, sehingga chat tidak dipenuhi pesan baru.
Pesan foto tidak bisa diedit menjadi teks, jadi bot menghapus foto lalu
mengirim dashboard baru.

## Cek keaslian NIB (tanpa AI)

Mode ini dipisah dari konversi: pengguna menekan **🔎 Cek Keaslian NIB**,
lalu **📄 Kirim PDF untuk Dicek**. Bot hanya menganalisis teks PDF (tanpa
merender JPEG), membalas laporan, dan menyimpan PDF 15 menit agar tombol
**📄 Konversi PDF Ini ke JPEG** tetap bisa dipakai.

| Pemeriksaan | Bobot | Contoh temuan |
|---|---|---|
| NIB 13 digit angka | 20 | `Field NIB tidak berisi 13 digit` |
| Konsistensi NIB di seluruh dokumen | 15 | `NIB tidak konsisten: 8120013201792, 8120013201799` |
| Penanda dokumen OSS | 20 | `Penanda OSS 3/4; hilang: Status Penanaman Modal` |
| Kelengkapan field utama | 15 | `Field kosong: Email` |
| Provinsi (38 provinsi) + kode pos 5 digit | 10 | `Provinsi tidak dikenali di alamat` |
| Kewajaran telepon & email | 10 | `Email tidak lazim: admin@` |
| Placeholder `CONTOH`/`DRAFT`/`SAMPLE`/`XXX` | 10 | `Dokumen memakai kata placeholder: "contoh"` |
| Riwayat NIB dengan nama berbeda (per pengguna, RAM) | penalti | `NIB ini pernah muncul dengan nama berbeda: "PT LAIN"` |

Penanda yang dituntut menyesuaikan jenis dokumen:

- **Halaman NIB** (ada kalimat “NIB ini berlaku di seluruh wilayah”): Nomor Induk
  Berusaha, lembaga penerbit (Pemerintah RI/OSS/BKPM), dasar hukum Cipta Kerja,
  KBLI, status penanaman modal, tanggal terbit, kalimat berlaku.
- **Izin/sertifikat OSS lain** (Sertifikat Standar, Izin, PB-UMKU, SIUP): Nomor
  Induk Berusaha, lembaga penerbit, KBLI, status penanaman modal. Field telepon
  dan email hanya dinilai bila memang dicantumkan, jadi dokumen izin tidak
  dihukum karena tidak memuat kontak.

Skor selalu dinormalisasi ke bobot yang berlaku, sehingga dokumen yang memang
tidak memuat suatu bagian tidak kehilangan poin.

Verdict: **✅ Terlihat resmi (dokumen NIB)** (≥ 80), **✅ Terlihat resmi (dokumen
OSS lain)** (≥ 75), **⚠️ Perlu dicek manual** (50–79), **❌ Tidak seperti dokumen
OSS** (ada temuan fatal atau skor < 50), dan **❔ Tidak bisa dinilai** untuk PDF
hasil scan tanpa lapisan teks.

### Foto: OCR lokal agar caption sama persis

Caption data disusun dari teks dokumen. Untuk foto, teks dibaca dengan
**Tesseract** lewat `pytesseract` — berjalan lokal, tanpa jaringan, tanpa
layanan AI. Hasil OCR masuk ke parser yang sama, lalu `build_caption()`
menyusun caption yang sama persis seperti dari PDF:

```
Nama Perusahaan | PT MERDEKA INTI PERSADA
Alamat Kantor | JL. SATRIA X NO. 24 LT. 2, Desa/Kelurahan Jelambar, ...
Nomor Telepon | 0213853112
Email | merdekaintip@yahoo.com
NOMOR INDUK BERUSAHA (NIB) 9120302530439
```

Pasang sekali saja:

```bash
# Termux
pkg install tesseract tesseract-data-ind
pip install pytesseract

# Debian/Ubuntu
sudo apt install tesseract-ocr tesseract-ocr-ind
pip install pytesseract
```

Tanpa Tesseract, bot tetap jalan: mode cek keaslian memakai pemeriksaan
metadata, dan mode konversi membalas petunjuk pemasangan (bukan caption kosong).

Bila OCR terpasang tetapi teks tidak terbaca (foto gelap/miring), bot membalas
"data NIB tidak terbaca" dan menyarankan PDF atau foto yang lebih jelas.
Di laporan foto ada tombol **🔎 Cek Keaslian Hasil OCR** yang menilai dokumen
dari teks hasil OCR tanpa mengirim ulang.

Pemeriksaan metadata (hanya dipakai bila OCR tidak tersedia):

| Pemeriksaan foto | Efek |
|---|---|
| Tag `Software`/`Comment` (EXIF atau teks PNG) menyebut penyunting | ❌ verdict penyuntingan |
| Rasio sisi mendekati A4 (0,62–0,80 atau 1,25–1,62) | ⚠️ kalau bukan A4 (kemungkinan tangkapan layar) |
| Sisi pendek ≥ 900 px | ⚠️ kalau di bawah 500 px |
| Latar dominan putih | info: mirip scan dokumen |
| Indikator kompresi (ELA blok datar) | info saja — indikator lemah, bukan bukti |

Foto yang dikirim sebagai **foto** Telegram kehilangan EXIF dan dikompres;
kirim sebagai **File/Dokumen** agar metadata tetap utuh. Untuk penilaian data
NIB (angka, field, penanda OSS), kirim PDF aslinya — tombol
**📄 Kirim PDF Asli (Cek Data)** langsung membuka mode itu.

### Kenapa tidak mengecek langsung ke OSS

Endpoint publik OSS (`api-prd.oss.go.id/v1/reg/public/nib`) menolak request
tanpa header `user_key` + token Cloudflare Turnstile:

```bash
curl -s -o /dev/null -w "%{http_code}" -X POST \
  -H "Content-Type: application/json" -d '{"nib":"8120013201792"}' \
  https://api-prd.oss.go.id/v1/reg/public/nib
# 403 — Authentication parameters missing
```

Bot **tidak** memalsukan token anti-bot tersebut. Karena itu laporan selalu
menyertakan tombol **🌐 Cek Resmi di OSS** yang membuka
`https://oss.go.id/id/pencarian-nib`; pengguna menempelkan NIB (tombol
**📋 Salin Laporan** sudah memuat NIB-nya) dan melihat hasil resmi di sana.
Artinya: bot menilai **keutuhan dokumen**, bukan status registrasi di OSS.

## Cara kerja parser (tanpa AI)

`parser/nib_parser.py` mencari **semua label** (`Nama Pelaku Usaha`,
`Nama Perusahaan`, `Alamat Kantor`, `Kode Pos`, `No. Telepon`/`Nomor Telepon`,
`Email`, `NOMOR INDUK BERUSAHA (NIB)`) lalu mengambil teks **di antara label
tersebut dan label berikutnya**. Pendekatan ini menangani:

- layout sejajar: `Nama Pelaku Usaha : PT CONTOH JAYA`
- layout bertumpuk: label di satu baris, nilai di baris berikutnya
- PDF yang menggabungkan beberapa kolom jadi satu baris panjang

Detail lain:

- Label bernomor seperti `1. Nama Pelaku Usaha` dan `2. Alamat Kantor` dikenali
  utuh, jadi nomornya tidak menempel ke nilai field sebelumnya.
- Label `Alamat Kantor/Korespondensi` dikenali sebagai satu label alamat.
- Label lain seperti `NPWP`, `Nomor Fax`, `Kode dan Nama KBLI`, `Status Penanaman
  Modal`, dan `Skala Usaha` menghentikan nilai field tanpa ikut diambil.
- Pemisah tab (umum pada PDF OSS) dirapikan menjadi spasi.
- `Kode Pos` dianggap bagian dari alamat, bukan field terpisah.
- Baris alamat digabung menjadi satu paragraf; koma hanya ditambahkan bila baris
  sebelumnya belum berakhir dengan tanda baca atau kata awalan alamat
  (`Desa/Kelurahan`, `Provinsi`, `Provinsi DKI`, `Jalan`, `Nomor`, `Blok`, dst.).
  Jadi `Kec.` + `Rungkut` menjadi `Kec. Rungkut`, dan `Desa/Kelurahan` +
  `Wonorejo` menjadi `Desa/Kelurahan Wonorejo` (bukan `Desa/Kelurahan, Wonorejo`).
- NIB dicari 13 digit; bila PDF menulis `1234 5678 9012 3`, spasi dihapus.
- Footer halaman seperti `Halaman 1 dari 3`, `Dokumen ini dicetak ...`, atau
  baris bernomor bagian lain diabaikan, jadi tidak ikut masuk ke nilai field.
- Jika caption melebihi 1.000 karakter, hanya **Alamat Kantor** yang dipotong
  dengan `...` sampai total aman (batas keras Telegram 1.024 karakter).

## Konfigurasi

Semua di `config.py`:

| Variabel | Default | Arti |
|---|---|---|
| `BOT_TOKEN` | token di file | Token BotFather |
| `MAX_CONCURRENT_JOBS` | `2` | Ukuran `asyncio.Semaphore` global |
| `PER_USER_JOBS` | `5` | Maksimal job menunggu per user |
| `PER_USER_FILES_PER_WINDOW` | `20` | Maksimal file per user per jendela |
| `RATE_WINDOW_SECONDS` | `60` | Panjang jendela rate-limit |
| `RENDER_DPI` | `300` | DPI render JPEG |
| `JPEG_QUALITY` | `100` | Kualitas JPEG |
| `PAGES_TO_RENDER` | `1` | Jumlah halaman yang dirender (hanya halaman pertama) |
| `TEXT_PAGES` | `3` | Halaman yang dibaca untuk mengekstrak data NIB |
| `DUPLICATE_WINDOW_SECONDS` | `3600` | Lama PDF yang sama dianggap duplikat |
| `DUPLICATE_CONFIRM_TTL` | `600` | Masa berlaku tombol Lanjut/Batal |
| `AUTO_VERIFY_BEFORE_CONVERT` | `True` | Cek keaslian otomatis sebelum render |
| `BATCH_SUMMARY_DELAY` | `2.0` | Jeda diam sebelum ringkasan album dikirim |
| `BATCH_TTL_SECONDS` | `900` | Umur rekap album yang tak sempat terkirim |
| `VERIFY_MODE_TTL` | `600` | Lama mode "kirim PDF untuk dicek" aktif |
| `VERIFY_JOB_TTL` | `900` | Masa simpan PDF hasil verifikasi |
| `OSS_CHECK_URL` | `https://oss.go.id/id/pencarian-nib` | Tautan cek resmi di OSS |
| `MAX_PDF_BYTES` | `20 MB` | Batas unduh Bot API |
| `CAPTION_SOFT_LIMIT` | `1000` | Ambang pemotongan alamat |
| `TEMP_TTL_SECONDS` | `900` | Umur file sementara (15 menit) |

## Status server

Tombol **📊 Status Server** menampilkan antrean aktif (`x/2`), jumlah yang
menunggu, RAM proses dan RAM sistem (psutil bila tersedia, kalau tidak dari
`/proc`), uptime, mesin render yang dipakai
(poppler/PyMuPDF), total konversi, jumlah pengguna, serta ukuran file sementara.

## Troubleshooting

| Gejala | Penyebab & solusi |
|---|---|
| `poppler` tidak ditemukan | `pkg install poppler`, atau `pip install PyMuPDF` untuk fallback |
| Bot diam saja | Token salah/kosong. Cek `config.py`/`.env`, pastikan tidak ada spasi |
| `Unauthorized` | Token sudah di-revoke BotFather; buat token baru |
| PDF hasilnya kosong | PDF hasil scan (gambar) tidak punya teks; caption akan berisi `-` |
| RAM penuh | Biarkan `MAX_CONCURRENT_JOBS=2` dan `PAGES_TO_RENDER=1`, cek `temp/` |
| Bot mati saat layar mati | Jalankan lewat `./start.sh`; izinkan Termux di pengaturan baterai |
| `File terlalu besar` | Bot API membatasi unduhan 20 MB; kompres PDF dulu |
| `psutil ... platform android is not supported` | Normal di Termux; `psutil` dilewati otomatis. Status RAM memakai `/proc`. Opsional: `pkg install python-psutil` |
| `Dependensi Python belum lengkap` | `pip install -r requirements.txt` di folder proyek |

## Pengujian

```bash
python -m unittest discover -s tests -t .
```

108 uji tanpa jaringan:

- `tests/test_nib_parser.py` — layout sejajar, bertumpuk, kolom gabungan,
  variasi label, NIB berspasi, field kosong, format caption, pemotongan aman.
- `tests/test_pdf_pipeline.py` — PDF asli dibuat dengan PyMuPDF, dirender,
  dicek ukuran 2480 px (A4 @ 300 DPI) dan DPI 300, lalu diurai; PDF 3 halaman
  terbukti hanya menghasilkan satu gambar, sementara teks tetap terbaca dari
  halaman berikutnya.
- `tests/test_bot_flow.py` — server Bot API **tiruan** lokal: `/start`, menu,
  status, kirim PDF, caption + 3 tombol, hapus status, salin teks, unduh HD,
  menu dari pesan foto, file non-PDF, token kedaluwarsa.
- `tests/test_bot_helpers.py` — keyboard, rate-limit, pembersihan `temp/`,
  serta fallback status RAM tanpa psutil (parsing `/proc`).

## Keamanan

- Repo ini **publik** dan **tidak menyimpan token**. Simpan token hanya di
  `.env` (sudah di-`.gitignore`) atau variabel environment.
- Jangan menempel token ke issue, screenshot, atau commit. Kalau bocor, buka
  BotFather → `/revoke` → buat token baru.
- Bot ini publik: siapa pun bisa memakai. Antrean dan rate-limit melindungi RAM,
  tetapi tetap pantau penggunaan bila dijalankan di HP pribadi.

## Lisensi

MIT — bebas dipakai dan dimodifikasi.
