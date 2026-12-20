"""Kaynak kanal/grup: bot yönetici olduğu kanala/gruba atılan yeni medyaları otomatik havuza ekler.

Telegram botları geçmiş mesajları okuyamaz; bu yüzden:
  * Bağlandıktan SONRA atılan video/foto/GIF/dosyalar otomatik kaydedilir (bu modül).
  * Eski içerikler için Admin panelindeki "Eski İçerikleri Tara" kullanılır (admin.py).
"""
import database as db
from loader import bot
from utils import log

SRC_TYPES = ("video", "photo", "animation", "document")


def record(m):
    src = db.get_source(m.chat.id)
    if not src or m.content_type not in SRC_TYPES:
        return
    ftype, dur = m.content_type, None
    if ftype == "video":  # süreye göre uzun / kısa / diğer
        dur = getattr(m.video, "duration", None)
        ftype = db.classify_video(dur)
    gid = getattr(m, "media_group_id", None)  # yalnızca kayıt için; albüm otomatik KURULMAZ (albümler elle eklenir)
    added = db.add_source_media(src["category_id"], ftype, m.chat.id, m.message_id, dur, gid, getattr(m, "date", None))
    if added:
        log.info("Kaynak medya eklendi: kategori=%s chat=%s msg=%s", src["category_id"], m.chat.id, m.message_id)


@bot.channel_post_handler(content_types=list(SRC_TYPES))
def on_channel_post(m):
    try:
        record(m)
    except Exception:
        log.exception("Kanal gönderisi kaydedilemedi")


@bot.message_handler(
    content_types=list(SRC_TYPES),
    func=lambda m: m.chat.type in ("group", "supergroup") and db.get_source(m.chat.id) is not None,
)
def on_group_media(m):
    log.info("Grup medyası alındı: chat=%s msg=%s tür=%s albüm=%s", m.chat.id, m.message_id, m.content_type, getattr(m, "media_group_id", None))
    try:
        record(m)
    except Exception:
        log.exception("Grup medyası kaydedilemedi")
