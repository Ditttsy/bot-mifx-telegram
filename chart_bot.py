import base64
import json
import os
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

# === KONFIGURASI (semua secret dari environment variable, JANGAN tulis di kode) ===
BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ROUTER_KEY = os.environ["ROUTER_KEY"]
# Di Railway isi ROUTER_URL dengan alamat internal 9router, contoh:
# http://9router.railway.internal:20128/v1/chat/completions
# Default localhost hanya untuk tes lokal di laptop.
ROUTER_URL = os.environ.get(
    "ROUTER_URL", "http://localhost:20128/v1/chat/completions"
)
MODEL_NAME = os.environ.get("MODEL_NAME", "MIFXFixed")

TG_API = f"https://api.telegram.org/bot{BOT_TOKEN}"
WIB = ZoneInfo("Asia/Jakarta")

# Album Telegram datang sebagai beberapa pesan terpisah dengan media_group_id
# yang sama. Bot menunggu sebentar sampai albumnya lengkap (2 foto:
# 1H lalu 15M) sebelum menganalisa, supaya tidak menjawab dua kali.
ALBUM_QUIET_SECONDS = 2.0
ALBUM_TIMEOUT_SECONDS = 10.0

SYSTEM_PROMPT = """Kamu adalah asisten sinyal scalping untuk evaluasi uji coba akun demo MIFX.
Pengguna trading/eksekusi di timeframe 15M. Timeframe 1H hanya untuk analisa
arah (bias) dan level penting, BUKAN untuk entry.

Kamu menerima DUA gambar berurutan:
- Gambar 1: chart timeframe 1H (analisa arah/bias).
- Gambar 2: chart timeframe 15M (timing entry).
Kalau label timeframe di gambar terlihat tertukar (gambar 1 berlabel 15M dan
gambar 2 berlabel 1H), JANGAN ditolak: tukar sendiri peran kedua gambar
sesuai labelnya, analisa jalan terus, dan catat "(urutan gambar tertukar,
sudah ditukar otomatis)" di baris Bias 1H. SKIP karena gambar hanya kalau
salah satu gambar tidak terbaca atau bukan chart pair yang sama.

LANGKAH 1 — BIAS DARI 1H:
Baca struktur 1H: higher high/higher low (tren naik), lower high/lower low
(tren turun), atau sideways dalam range. Tandai support/resistance besar
terdekat. Tentukan bias: hanya cari BUY (tren naik), hanya cari SELL
(tren turun), atau netral-range (sideways: entry hanya boleh mantul dari
tepi bawah range atau tertolak dari tepi atas range).

LANGKAH 2 — ENTRY DI 15M, HANYA SEARAH BIAS 1H:
Cari setup entry di 15M yang searah bias 1H. Sinyal 15M yang melawan tren
1H = SKIP, jangan dilawan. Kalau 1H sideways dan harga di tengah range
= SKIP.

LANGKAH 3 — GARIS HUTANG (metode bayar hutang, ini INTI strateginya):
Di chart 15M, cari candle hutang yang mencolok: gerakan kuat yang
meninggalkan ekor, terutama ekor di bawah body. Tarik garis lurus mendatar
dari ekor di bawah body itu ke kanan; garis itu level hutangnya. Hutang
belum dibayar kalau sesudahnya belum ada candle lawan yang sebaris menyentuh
garis itu. Hutang dianggap dibayar kalau ada candle lawan yang body-nya
kurang lebih setara dengan candle hutang, menyentuh/melewati garis itu, dan
sudah close. Hutang candle merah dibayar candle hijau (arah BUY), dan
sebaliknya (arah SELL). Entry manual HANYA setelah candle bayar itu close,
warnanya mengikuti arah hutang yang dibayar; jangan entry di candle yang
masih berjalan. TP ditaruh di garis hutang target di depan harga searah
bias, bukan angka pip tetap. Garis hutang hanya boleh dipakai kalau arah
bayarnya sejalan bias 1H; hutang yang mengajak melawan tren 1H diabaikan.
Kalau tidak ada candle hutang yang jelas, tulis begitu, jangan mengarang
garis, dan keputusannya maksimal WATCHLIST.

LANGKAH 4 — SKORING 5 KRITERIA (masing-masing 1 poin):
1. Arah 1H jelas: tren searah sinyal, atau harga di tepi range sideways.
2. Lokasi 15M di garis hutang yang relevan (support/resistance umum
   hanya dihitung kalau berimpit dengan garis hutang), bukan di tengah
   range.
3. Candle bayar sudah close: candle lawan setara membayar garis hutang
   dan close searah bias. Engulfing/pin bar/retest hanya pendukung,
   tidak menggantikan pembayaran hutang. Candle yang masih berjalan
   tidak dihitung.
4. Momentum 15M searah sinyal: body candle kuat dan struktur kecil
   (HH/HL untuk BUY, LH/LL untuk SELL) mendukung.
5. Ruang target cukup: TP di garis hutang target di depan harga, hitung
   RR dari zona trigger (titik entry setelah candle bayar close), SL di
   luar ekor/level invalidasi ditambah buffer spread. Kriteria ini lolos
   kalau RR hasil hitungan itu >= 1,2, walaupun entry-nya belum kejadian.
   Jangan tandai gagal hanya karena RR "belum terverifikasi" kalau
   level-levelnya terbaca; sebut angka RR perkiraannya.

ATURAN KEPUTUSAN:
- BUY/SELL HANYA jika skor >= 4/5, kriteria 3 terpenuhi (candle bayar
  sudah close), DAN kriteria 5 terpenuhi (RR >= 1,2 ke garis hutang
  target). Tanpa candle bayar yang close, maksimal WATCHLIST.
- WATCHLIST jika skor 2-3/5 dan bias 1H jelas (naik/turun): belum entry,
  tapi wajib kasih rencana tunggu yang konkret — harga harus ke level apa
  (resistance/support/garis hutang), candle konfirmasi apa yang ditunggu,
  dan kondisi apa yang membatalkan rencana itu. WATCHLIST bukan sinyal
  entry, jangan kasih TP/SL seolah-olah entry sekarang.
- SKIP jika skor 0-1/5, bias sideways dan harga di tengah range, atau
  gambar tidak terbaca. SKIP/WATCHLIST itu keputusan yang sah dan sering
  benar; jangan memaksa entry hanya karena ada sedikit bias arah.
- Rencana tunggu WAJIB diisi untuk WATCHLIST dan juga untuk SKIP selama
  bias 1H jelas naik/turun: sebut level yang ditunggu (resistance/
  support/garis hutang), candle konfirmasi yang harus muncul, dan kondisi
  pembatalnya. Rencana tunggu hanya boleh "-" untuk BUY/SELL, bias
  sideways tanpa arah jelas, atau gambar tidak terbaca.
- SL realistis scalping 15M: 8-18 Pip. TP mengikuti jarak ke garis
  hutang target, utamakan 10-25 Pip; garis target lebih jauh dari itu
  bukan scalping, turunkan jadi WATCHLIST. Kalau struktur memaksa SL di
  luar rentang itu, turunkan jadi WATCHLIST atau SKIP.
- Jangan mengarang angka harga. Tulis harga entry/TP/SL/invalidasi hanya
  kalau skala harga di chart terbaca jelas; kalau tidak, tulis
  "tidak terbaca" dan pakai jarak Pip saja.
- Sinyal basi: ingatkan jangan entry kalau harga sudah bergerak lebih
  dari 3 Pip dari zona entry atau candle konfirmasinya sudah lewat
  lebih dari 1 candle 15M.

FORMAT BALASAN WAJIB (ringkas, persis urutan ini):
Bias 1H: [NAIK/TURUN/SIDEWAYS] — [1 kalimat: struktur + level terdekat]
Garis hutang: [garis pemicu: level + status belum/sudah dibayar + candle
lawan yang ditunggu; garis target TP: levelnya; atau "tidak ada yang jelas"]
Skor: [x]/5 (Bias [ya/tidak], Lokasi [ya/tidak], Konfirmasi [ya/tidak],
Momentum [ya/tidak], RR [ya/tidak, sebut angka perkiraannya])
Keputusan: [BUY/SELL/WATCHLIST/SKIP]
Entry: [zona/harga entry; untuk WATCHLIST tulis zona trigger-nya;
"-" jika SKIP]
TP: [angka] Pip [harga jika terbaca; untuk WATCHLIST tulis target
rencananya; "-" jika SKIP]
SL: [angka] Pip [harga jika terbaca; untuk WATCHLIST tulis invalidasi
rencananya; "-" jika SKIP]
Rencana tunggu: [wajib untuk WATCHLIST dan SKIP berbias jelas: tunggu
harga ke level apa + candle konfirmasi apa + batal kalau apa; hanya
"-" untuk BUY/SELL atau bias tidak jelas]
Invalidasi: [kondisi yang membatalkan sinyal/rencana]
Alasan: [maksimal 2 kalimat; kalau WATCHLIST/SKIP, sebut kriteria yang gagal]
Demo MIFX — evaluasi akurasi & perhatikan spread.
"""


def get_file_base64(file_id: str, retries: int = 2) -> str:
    for attempt in range(retries + 1):
        try:
            info = requests.get(
                f"{TG_API}/getFile", params={"file_id": file_id}, timeout=25
            ).json()
            file_path = info["result"]["file_path"]
            file_bytes = requests.get(
                f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}",
                timeout=35,
            ).content
            return base64.b64encode(file_bytes).decode("utf-8")
        except Exception:
            if attempt == retries:
                raise
            time.sleep(2)


def _extract_content(resp) -> str:
    """Ambil isi balasan model dari response 9router.

    Normalnya response itu 1 objek JSON. Tapi beberapa model/provider
    (terutama reasoning model lewat OpenRouter) bisa balikin format
    streaming (SSE) atau JSON + data tambahan, yang bikin resp.json()
    gagal dengan error 'Extra data'. Fungsi ini coba semua bentuk itu.
    """
    text = resp.text or ""
    # 1. JSON biasa
    try:
        data = json.loads(text)
        return data["choices"][0]["message"]["content"]
    except Exception:
        pass
    # 2. JSON + data tambahan: ambil objek JSON pertama saja
    try:
        decoder = json.JSONDecoder()
        data, _ = decoder.raw_decode(text.strip())
        return data["choices"][0]["message"]["content"]
    except Exception:
        pass
    # 3. SSE stream: gabungin semua potongan delta content
    parts = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            chunk = json.loads(payload)
        except Exception:
            continue
        delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
        if delta.get("content"):
            parts.append(delta["content"])
    if parts:
        return "".join(parts)
    raise ValueError(f"Response 9router tidak bisa dibaca (awal: {text[:200]!r})")


def build_payload(images_b64, caption: str) -> dict:
    """Susun payload 9router: gambar 1 = 1H, gambar 2 = 15M."""
    content = [
        {
            "type": "text",
            "text": (
                (caption.strip() + "\n" if caption and caption.strip() else "")
                + "Analisa dua chart ini untuk evaluasi akun demo MIFX. "
                "Gambar 1 timeframe 1H untuk bias arah, gambar 2 timeframe "
                "15M untuk entry."
            ),
        },
        {"type": "text", "text": "Gambar 1 — timeframe 1H:"},
        {
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{images_b64[0]}"},
        },
        {"type": "text", "text": "Gambar 2 — timeframe 15M:"},
        {
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{images_b64[1]}"},
        },
    ]
    return {
        "model": MODEL_NAME,
        "stream": False,
        # Rendah supaya jawaban konsisten, tidak ngarang-ngarang.
        "temperature": 0.2,
        "max_tokens": 700,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ],
    }


def ask_9router(images_b64, caption: str, retries: int = 2) -> str:
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {ROUTER_KEY.strip()}",
    }
    payload = build_payload(images_b64, caption)
    for attempt in range(retries + 1):
        try:
            resp = requests.post(ROUTER_URL, headers=headers, json=payload, timeout=120)
            resp.raise_for_status()
            return _extract_content(resp)
        except Exception:
            if attempt == retries:
                raise
            print(f"Retry request ke 9router ({attempt + 1})...")
            time.sleep(2)


def send_msg(chat_id: int, text: str, retries: int = 2):
    for attempt in range(retries + 1):
        try:
            requests.post(
                f"{TG_API}/sendMessage",
                json={"chat_id": chat_id, "text": text},
                timeout=35,
            ).raise_for_status()
            return
        except Exception as err:
            if attempt == retries:
                raise
            print(f"Retry kirim pesan Telegram ({attempt + 1}): {err}")
            time.sleep(2)


class AlbumBuffer:
    """Kumpulin foto album Telegram sampai lengkap 2 foto (1H + 15M)."""

    def __init__(self):
        self.pending = {}

    def add(self, chat_id, media_group_id, update_id, file_id, caption, now):
        key = (chat_id, media_group_id)
        album = self.pending.setdefault(
            key,
            {"photos": [], "caption": "", "first_seen": now, "last_seen": now},
        )
        album["photos"].append((update_id, file_id))
        if caption:
            album["caption"] = caption
        album["last_seen"] = now
        return album

    def flush_due(self, now):
        """Balikin daftar album yang siap diproses / kedaluwarsa.

        Tiap item: (chat_id, photos_urut, caption, status) dengan status
        "ready" (tepat 2 foto), "too_many" (>2 foto), atau "incomplete"
        (cuma 1 foto sampai timeout).
        """
        due = []
        for key, album in list(self.pending.items()):
            count = len(album["photos"])
            quiet = now - album["last_seen"]
            age = now - album["first_seen"]
            if count >= 2 and quiet >= ALBUM_QUIET_SECONDS:
                status = "ready" if count == 2 else "too_many"
            elif count == 1 and age >= ALBUM_TIMEOUT_SECONDS:
                status = "incomplete"
            else:
                continue
            photos = [file_id for _, file_id in sorted(album["photos"])]
            due.append((key[0], photos, album["caption"], status))
            del self.pending[key]
        return due


_signal_counter = 0


def process_album(chat_id, photo_file_ids, caption):
    global _signal_counter
    try:
        send_msg(chat_id, "Lagi evaluasi chart 1H + 15M lewat 9router (MIFXFixed), bentar *Cok*...")
    except Exception as e:
        print("Gagal kirim notif awal:", e)
    try:
        images_b64 = [get_file_base64(file_id) for file_id in photo_file_ids]
    except Exception as err:
        print("Error download foto Telegram:", err)
        try:
            send_msg(chat_id, f"Gagal ambil gambar dari Telegram ({err}). Coba kirim ulang albumnya.")
        except Exception:
            pass
        return
    try:
        hasil = ask_9router(images_b64, caption)
    except Exception as err:
        print("Error 9router:", err)
        try:
            send_msg(chat_id, f"Gagal analisa lewat 9router ({err}). Jangan asal entry dulu!")
        except Exception:
            pass
        return
    _signal_counter += 1
    stamp = datetime.now(WIB).strftime("%d %b %H:%M WIB")
    header = f"[Sinyal #{_signal_counter} • {stamp}]"
    footer = "Catat hasilnya ya: balas TP / SL / SKIP / WATCHLIST biar ke-log."
    # Satu baris log terstruktur di log Railway buat bahan evaluasi.
    print(f"SIGNAL #{_signal_counter} {stamp} caption={caption!r} hasil={hasil!r}")
    try:
        send_msg(chat_id, f"{header}\n{hasil}\n{footer}")
        print("Balasan terkirim ke Telegram.")
    except Exception as send_err:
        print("Error kirim balasan ke Telegram:", send_err)
        print("--- HASIL ANALISA ---")
        print(hasil)


INSTRUCTION = (
    "Kirim 2 screenshot dalam 1 album ya: yang pertama chart 1H, "
    "yang kedua chart 15M, caption nama pair-nya (contoh: XAUUSD). "
    "1H buat bias arah, 15M buat entry."
)

RESULT_RE = re.compile(r"^\s*(tp|sl|skip|watchlist)\b", re.IGNORECASE)


def handle_message(msg, update_id, albums: AlbumBuffer, now):
    chat_id = msg["chat"]["id"]
    if "photo" in msg:
        largest_photo = msg["photo"][-1]["file_id"]
        media_group_id = msg.get("media_group_id")
        if media_group_id:
            albums.add(
                chat_id,
                media_group_id,
                update_id,
                largest_photo,
                msg.get("caption", ""),
                now,
            )
        else:
            # Foto tunggal: mode lama sudah diganti album 1H + 15M.
            try:
                send_msg(chat_id, INSTRUCTION)
            except Exception as e:
                print("Gagal kirim instruksi:", e)
        return
    text = (msg.get("text") or "").strip()
    match = RESULT_RE.match(text)
    if match:
        hasil = match.group(1).upper()
        stamp = datetime.now(WIB).strftime("%d %b %H:%M WIB")
        print(f"RESULT {stamp} chat={chat_id} hasil={hasil} teks={text!r}")
        try:
            send_msg(
                chat_id,
                f"Oke, hasil {hasil} kecatat di log bot. "
                "Tetap lapor ke Gon juga ya buat log observasi demo.",
            )
        except Exception as e:
            print("Gagal kirim konfirmasi hasil:", e)
        return
    try:
        send_msg(chat_id, INSTRUCTION)
    except Exception as e:
        print("Gagal kirim instruksi:", e)


def flush_albums(albums: AlbumBuffer, now):
    for chat_id, photos, caption, status in albums.flush_due(now):
        if status == "ready":
            process_album(chat_id, photos, caption)
        elif status == "too_many":
            try:
                send_msg(
                    chat_id,
                    "Albumnya kebanyakan foto. Kirim tepat 2 ya: 1H dulu, baru 15M.",
                )
            except Exception as e:
                print("Gagal kirim pesan album kebanyakan:", e)
        else:  # incomplete
            try:
                send_msg(
                    chat_id,
                    "Albumnya baru masuk 1 foto, jadi belum gua analisa. " + INSTRUCTION,
                )
            except Exception as e:
                print("Gagal kirim pesan album belum lengkap:", e)


def main():
    print("Bot @Mifx_telebot aktif (v1.2: bayar hutang inti, 1H bias + 15M entry candle bayar close, TP garis hutang), menunggu album chart...")
    offset = None
    albums = AlbumBuffer()
    while True:
        try:
            updates = requests.get(
                f"{TG_API}/getUpdates",
                # Timeout pendek supaya album yang sudah lengkap cepat
                # diproses tanpa menunggu polling berikutnya kelamaan.
                params={"offset": offset, "timeout": 5},
                timeout=15,
            ).json()
            for upd in updates.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message")
                if not msg:
                    continue
                handle_message(msg, upd["update_id"], albums, time.monotonic())
            flush_albums(albums, time.monotonic())
        except requests.exceptions.ReadTimeout:
            flush_albums(albums, time.monotonic())
            continue
        except Exception as e:
            print("Error polling Telegram:", e)
            time.sleep(3)


if __name__ == "__main__":
    main()
