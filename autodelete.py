"""Gönderilen videoları belirli süre sonra siler ve kullanıcıyı uyarır.

Silinecek mesajlar veritabanında tutulur; bot yeniden başlasa da süresi dolanlar silinir.
"""
import threading
import time

import database as db
from loader import bot
from utils import log

DELETE_AFTER = 180  # saniye (3 dakika)

WARN_SHORT = "⏳ <b>Bu video 3 dakika sonra silinecektir.</b>"
WARN_LONG = (
    "⏳ <b>Bu video 3 dakika sonra silinecektir.</b>\n\n"
    "📌 Video 3 dakikadan uzun olduğu için silinmeden önce <b>Kayıtlı Mesajlar</b>'a at: "
    "videoya basılı tut → <b>İlet</b> → <b>Kayıtlı Mesajlar</b>."
)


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
    """Gönderim sonucundaki mesaj id'leri (tek mesaj ya da albüm listesi)."""
    items = res if isinstance(res, (list, tuple)) else [res]
    return [m for m in (getattr(x, "message_id", None) for x in items) if m]


def after_video_sent(chat_id, media, sent):
    """Video/albüm gönderildikten sonra: uyarıyı yolla, hepsini 3 dk sonra silmek üzere kaydet.
    Hata olsa bile asla istisna fırlatmaz (içerik zaten gönderildi, ücret iade edilmemeli)."""
    mids = []
    try:
        mids = _mids(sent)
        warn = bot.send_message(
            chat_id,
            WARN_LONG if is_long(media) else WARN_SHORT,
            reply_to_message_id=mids[0] if mids else None,
        )
        mids += _mids(warn)
    except Exception:
        log.exception("Video silme uyarısı gönderilemedi")
    for m in mids:
        try:
            db.schedule_delete(chat_id, m, DELETE_AFTER)
        except Exception:
            log.exception("Silme zamanlanamadı")


def _worker():
    while True:
        try:
            for row in db.due_deletes():
                try:
                    bot.delete_message(row["chat_id"], row["message_id"])
                except Exception:
                    pass  # zaten silinmiş / silinemiyor: kaydı yine de kaldır
                db.done_delete(row["id"])
        except Exception:
            log.exception("Otomatik silme hatası")
        time.sleep(5)


def start():
    threading.Thread(target=_worker, daemon=True, name="autodelete").start()
