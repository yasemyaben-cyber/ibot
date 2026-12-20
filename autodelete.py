"""Gönderilen videoları belirli süre sonra siler ve kullanıcıyı uyarır.

Silinecek mesajlar veritabanında tutulur; bot yeniden başlasa da süresi dolanlar silinir.

Önemli: önce VİDEONUN (medyanın) silinmesi zamanlanır, uyarı mesajı en son eklenir.
Silme başarısız olursa kayıt hemen atılmaz; geçici hatalarda (flood, ağ) tekrar denenir.
"""
import threading
import time

from telebot.apihelper import ApiTelegramException

import database as db
from loader import bot
from utils import log

DELETE_AFTER = 180  # saniye (3 dakika)
MAX_TRIES = 6       # geçici hatada en fazla bu kadar deneme (her deneme 10 sn arayla)

WARN_SHORT = "⏳ <b>Bu video 3 dakika sonra silinecektir.</b>"
WARN_LONG = (
    "⏳ <b>Bu video 3 dakika sonra silinecektir.</b>\n\n"
    "📌 Video 3 dakikadan uzun olduğu için silinmeden önce <b>Kayıtlı Mesajlar</b>'a at: "
    "videoya basılı tut → <b>İlet</b> → <b>Kayıtlı Mesajlar</b>."
)

# Telegram'ın "bu mesaj artık silinemez / yok" dediği kalıcı hatalar: tekrar denemenin anlamı yok
_FINAL_ERRORS = (
    "message to delete not found",
    "message can't be deleted",
    "message_id_invalid",
    "chat not found",
    "bot was blocked",
    "user is deactivated",
    "bot was kicked",
    "forbidden",
)

_tries = {}  # kayıt id -> deneme sayısı (bellekte; yeniden başlatmada sıfırlanır, sorun değil)


def is_video(media):
    return str(media["file_type"]).startswith("video")


def should_delete(media):
    """Videolar ve içinde video olan albümler 3 dk sonra silinir."""
    if is_video(media):
        return True
    return media["file_type"] in db.ALBUM_TYPES and db.album_has_video(media)


def is_long(media):
    """3 dakikadan uzun mu? Albümler ve süresi bilinmeyen (eski) videolar güvenli tarafta: uzun sayılır."""
    if media["file_type"] in db.ALBUM_TYPES:
        return True
    dur = media["duration"] if "duration" in media.keys() else None
    if dur is None:
        return True
    return int(dur) > DELETE_AFTER


def _mids(res):
    """Gönderim sonucundaki mesaj id'leri.
    Message, MessageID, sözlük, düz sayı ya da bunların listesi olabilir (copy/forward/send farklı tür döner)."""
    out = []

    def add(x):
        if x is None:
            return
        if isinstance(x, (list, tuple, set)):
            for i in x:
                add(i)
            return
        if isinstance(x, bool):
            return
        if isinstance(x, int):
            out.append(x)
            return
        if isinstance(x, dict):
            v = x.get("message_id")
        else:
            v = getattr(x, "message_id", None)
            if v is None:
                v = getattr(x, "id", None)
        if isinstance(v, int) and not isinstance(v, bool):
            out.append(v)

    add(res)
    return out


def schedule(chat_id, message_ids, delay=DELETE_AFTER):
    """Mesajları `delay` sn sonra silmek üzere kaydeder."""
    for m in message_ids:
        try:
            db.schedule_delete(chat_id, m, delay)
        except Exception:
            log.exception("Silme zamanlanamadı")


def after_video_sent(chat_id, media, sent):
    """Video/albüm gönderildikten sonra: önce videoyu silmek üzere kaydet, sonra uyarıyı yolla ve onu da kaydet.
    Hata olsa bile asla istisna fırlatmaz (içerik zaten gönderildi, ücret iade edilmemeli)."""
    media_ids = []
    try:
        media_ids = _mids(sent)
    except Exception:
        log.exception("Video mesaj id'leri okunamadı")
    if not media_ids:
        log.warning("Silinecek video mesaj id'si alınamadı (gönderim sonucu: %r)", sent)
    schedule(chat_id, media_ids)  # VİDEO ÖNCE: uyarı gönderimi takılsa bile video silinir
    try:
        warn = bot.send_message(
            chat_id,
            WARN_LONG if is_long(media) else WARN_SHORT,
            reply_to_message_id=media_ids[0] if media_ids else None,
            allow_sending_without_reply=True,
        )
        schedule(chat_id, _mids(warn))
    except Exception:
        log.exception("Video silme uyarısı gönderilemedi")
    else:
        log.info("Otomatik silme zamanlandı: chat=%s mesajlar=%s", chat_id, media_ids)


def _try_delete(row):
    """True: kayıt işlendi (silindi ya da kalıcı olarak silinemez), False: sonra tekrar dene."""
    try:
        bot.delete_message(row["chat_id"], row["message_id"])
        return True
    except ApiTelegramException as e:
        err = str(e).lower()
        code = getattr(e, "error_code", 0)
        if any(k in err for k in _FINAL_ERRORS) or code in (401, 403):
            log.info("Mesaj silinemedi (kalıcı): chat=%s msg=%s | %s", row["chat_id"], row["message_id"], e)
            return True
        if code == 429:
            try:
                wait = int(e.result_json.get("parameters", {}).get("retry_after", 3))
            except Exception:
                wait = 3
            time.sleep(min(wait, 30))
        log.warning("Mesaj silinemedi (tekrar denenecek): chat=%s msg=%s | %s", row["chat_id"], row["message_id"], e)
        return False
    except Exception as e:  # ağ hatası vb.
        log.warning("Mesaj silinemedi (ağ, tekrar denenecek): chat=%s msg=%s | %s", row["chat_id"], row["message_id"], e)
        return False


def _worker():
    while True:
        try:
            for row in db.due_deletes():
                rid = row["id"]
                if _try_delete(row):
                    _tries.pop(rid, None)
                    db.done_delete(rid)
                    continue
                _tries[rid] = _tries.get(rid, 0) + 1
                if _tries[rid] >= MAX_TRIES:
                    log.error("Mesaj %s kez denendi, vazgeçildi: chat=%s msg=%s", MAX_TRIES, row["chat_id"], row["message_id"])
                    _tries.pop(rid, None)
                    db.done_delete(rid)
                else:
                    db.postpone_delete(rid, 10)
        except Exception:
            log.exception("Otomatik silme hatası")
        time.sleep(3)


def start():
    threading.Thread(target=_worker, daemon=True, name="autodelete").start()
