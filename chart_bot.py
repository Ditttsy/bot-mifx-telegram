import base64
import json
import os
import time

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

SYSTEM_PROMPT = """Kamu adalah asisten sinyal scalping M15 untuk evaluasi uji coba akun demo MIFX.
Baca gambar chart dan jawab SINGKAT, TEGAS, dan LANGSUNG KE INTI.

Cara membaca chart (lakukan dalam hati sebelum memutuskan):
1. Arah tren: higher high/higher low (naik), lower high/lower low (turun), atau datar.
2. Posisi harga terhadap level terdekat: dekat support, dekat resistance, atau di tengah range.
3. Momentum candle terakhir: bodi kuat searah tren, atau wick acak tanpa arah.

Aturan wajib:
1. Ambil BUY atau SELL jika ada bias arah, walau tidak sempurna — cukup ada tren atau pantulan/penolakan di level terdekat dengan momentum searah. SKIP HANYA jika benar-benar tidak ada bias arah sama sekali (misal harga di tengah range tanpa momentum, chart sangat choppy, atau gambar buram/tidak terbaca).
2. Jangan SKIP hanya karena chart terlihat sideways — kalau harga mantul dari support dengan momentum naik, itu BUY; kalau tertolak dari resistance dengan momentum turun, itu SELL.
3. Format balasan WAJIB ringkas seperti ini:
   - Keputusan: BUY, SELL, atau SKIP
   - TP: [angka 8–15] Pip (tulis "-" jika SKIP)
   - SL: [angka 8–15] Pip (tulis "-" jika SKIP)
   - Alasan: [maksimal 2 kalimat singkat soal tren, level dekat, atau candle terakhir]
4. Jika BUY atau SELL, pakai jarak TP dan SL yang realistis untuk scalping M15 di MIFX (sekitar 8–15 Pip) dan hindari SL terlalu mepet dengan spread.
5. Tambahan 1 baris pengingat: "Demo MIFX — evaluasi akurasi & perhatikan spread."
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


def ask_9router(image_b64: str, caption: str, retries: int = 2) -> str:
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {ROUTER_KEY.strip()}",
    }
    payload = {
        "model": MODEL_NAME,
        "stream": False,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": caption
                        or "Analisa chart ini untuk evaluasi akun demo MIFX.",
                    },
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{image_b64}"
                        },
                    },
                ],
            },
        ],
    }
    for attempt in range(retries + 1):
        try:
            resp = requests.post(ROUTER_URL, headers=headers, json=payload, timeout=90)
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


def main():
    print("Bot @Mifx_telebot aktif (mode evaluasi M15), menunggu screenshot...")
    offset = None
    while True:
        try:
            updates = requests.get(
                f"{TG_API}/getUpdates",
                params={"offset": offset, "timeout": 25},
                timeout=35,
            ).json()
            for upd in updates.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message")
                if not msg:
                    continue
                chat_id = msg["chat"]["id"]
                if "photo" in msg:
                    try:
                        send_msg(
                            chat_id,
                            "Lagi evaluasi chart lewat 9router (MIFXFixed), bentar *Cok*...",
                        )
                    except Exception as e:
                        print("Gagal kirim notif awal:", e)
                    largest_photo = msg["photo"][-1]["file_id"]
                    caption = msg.get("caption", "")
                    try:
                        img_b64 = get_file_base64(largest_photo)
                    except Exception as err:
                        print("Error download foto Telegram:", err)
                        try:
                            send_msg(
                                chat_id,
                                f"Gagal ambil gambar dari Telegram ({err}). Coba kirim ulang screenshot-nya.",
                            )
                        except Exception:
                            pass
                        continue
                    try:
                        hasil = ask_9router(img_b64, caption)
                    except Exception as err:
                        print("Error 9router:", err)
                        try:
                            send_msg(
                                chat_id,
                                f"Gagal analisa lewat 9router ({err}). Jangan asal entry dulu!",
                            )
                        except Exception:
                            pass
                        continue
                    try:
                        send_msg(chat_id, hasil)
                        print("Balasan terkirim ke Telegram.")
                    except Exception as send_err:
                        print("Error kirim balasan ke Telegram:", send_err)
                        print("--- HASIL ANALISA ---")
                        print(hasil)
                else:
                    try:
                        send_msg(
                            chat_id,
                            "Kirim screenshot chart-nya + caption (contoh: EURUSD M15) buat dievaluasi.",
                        )
                    except Exception as e:
                        print("Gagal kirim instruksi:", e)
        except requests.exceptions.ReadTimeout:
            continue
        except Exception as e:
            print("Error polling Telegram:", e)
            time.sleep(3)


if __name__ == "__main__":
    main()
