"""Kullanıcı tarafı: kategoriler ve rastgele içerik satın alma.

Mantık:
  * Her kategoride içerik TÜRÜ başına (uzun video, kısa video, video, fotoğraf, GIF, dosya, link) tek fiyat vardır.
  * Kullanıcı bir türe basınca o kategoriden, DAHA ÖNCE almadığı rastgele bir içerik gelir.
  * Aynı içerik aynı kişiye ikinci kez verilmez. Hepsini aldıysa ücret alınmaz.
"""
from telebot import types
from telebot.apihelper import ApiTelegramException

import config
import autodelete
import database as db
import keyboards as kb
from loader import bot
from utils import (
    access_gate,
    esc,
    gate_note,
    log,
    safe_answer,
    safe_edit,
    send_media,
    send_start_screen,
    user_guard,
    user_lock,
)

CUR = config.CURRENCY_NAME


def category_screen(user_id, cat_id, note=""):
    """(metin, klavye) döner; kategori yoksa None."""
    cat = db.get_category(cat_id)
    if not cat:
        return None
    counts = db.type_counts(cat_id)
    unseen = db.unseen_counts(user_id, cat_id)
    prices = db.get_prices(cat_id)
    rows = [(t, counts[t], unseen.get(t, 0), prices[t]) for t in db.FILE_TYPES if counts.get(t)]
    balance = db.get_user(user_id)["balance"]
    if not rows:
        text = f"{kb.cat_head(cat)} <b>{esc(cat['name'])}</b>\n\nBu kategoride henüz içerik yok."
        return note + text, kb.nav("menu:cats")
    text = (
        f"{kb.cat_head(cat)} <b>{esc(cat['name'])}</b>\n"
        f"🪙 Bakiyen: <b>{balance} {CUR}</b>\n\n"
        "Almak istediğin türü seç, sana <b>rastgele</b> bir içerik gelsin 🎲\n"
        "<i>Aynı içerik sana ikinci kez gönderilmez.</i>"
    )
    return note + text, kb.category_markup(cat_id, rows)


def _send_manual_album(chat_id, media):
    """Elle yüklenen albüm: file_id'lerle albüm (media group) olarak gönderir.
    Telegram kuralı: dosyalar yalnızca dosyalarla, foto/video birlikte gruplanır; en fazla 10 öğe."""
    members = db.album_members(media)
    if not members:
        raise RuntimeError("Albüm boş")
    visual, docs = [], []
    for r in members:
        ft = r["file_type"]
        if ft == "photo":
            visual.append(types.InputMediaPhoto(r["file_id"]))
        elif ft.startswith("video"):
            visual.append(types.InputMediaVideo(r["file_id"]))
        else:
            docs.append(types.InputMediaDocument(r["file_id"]))
    sent = []
    for group in (visual, docs):
        for i in range(0, len(group), 10):
            chunk = group[i:i + 10]
            if len(chunk) == 1:  # albüm en az 2 öğe ister
                one = chunk[0]
                kind = {"photo": "photo", "video": "video"}.get(one.type, "document")
                fn = getattr(bot, f"send_{kind}")
                sent.append(fn(chat_id, one.media))
            else:
                sent.extend(bot.send_media_group(chat_id, chunk))
    return sent


def _send_album(chat_id, media):
    """Albümün tüm üyelerini (video/foto...) albüm olarak, sırasıyla gönderir."""
    if not media["source_chat"]:
        return _send_manual_album(chat_id, media)
    ids = db.album_member_msgs(media)
    if not ids:
        raise RuntimeError("Albüm boş")
    src = media["source_chat"]
    forward = db.get_setting("send_mode", "copy") == "forward"
    fn = getattr(bot, "forward_messages" if forward else "copy_messages", None)
    if fn:  # tek istekte, albüm düzeni korunur (en fazla 100 mesaj)
        return fn(chat_id, src, ids[:100])
    one = bot.forward_message if forward else bot.copy_message  # eski kütüphane: tek tek
    return [one(chat_id, src, i) for i in ids]


def send_item(chat_id, media):
    """İçeriği kullanıcıya gönderir: kaynak kanal/grup mesajı, link veya yüklenmiş medya.
    Video ise 3 dk sonra silinmek üzere uyarı gönderilir ve zamanlanır."""
    if media["file_type"] in db.ALBUM_TYPES:
        sent = _send_album(chat_id, media)
    elif media["source_chat"]:
        if db.get_setting("send_mode", "copy") == "forward":
            sent = bot.forward_message(chat_id, media["source_chat"], media["source_msg"])
        else:
            sent = bot.copy_message(chat_id, media["source_chat"], media["source_msg"])
    elif media["file_type"] == "link":
        sent = bot.send_message(chat_id, f"🔗 {esc(media['file_id'])}")
    else:
        sent = send_media(
            chat_id,
            media["file_type"],
            media["file_id"],
            caption=esc(media["title"]) if media["title"] else None,
        )
    if autodelete.should_delete(media):
        autodelete.after_video_sent(chat_id, media, sent)


def _gone(e):
    """Kaynak mesaj silinmiş mi? (kopyalama/iletme 400 hatası)"""
    if not isinstance(e, ApiTelegramException) or getattr(e, "error_code", 0) != 400:
        return False
    msg = str(e).lower()
    return any(k in msg for k in ("message to copy not found", "message to forward not found", "message_id_invalid", "not found"))


@bot.callback_query_handler(func=lambda c: c.data == "menu:cats")
@user_guard()
def cb_categories(call, user):
    cats = db.list_categories()
    if not cats:
        safe_edit(call.message, "📂 <b>Kategoriler</b>\n\nHenüz kategori eklenmemiş.", kb.nav())
        return
    safe_edit(
        call.message,
        "📂 <b>Kategoriler</b>\n\nGöz atmak istediğin kategoriyi seç 👇",
        kb.categories_markup(cats),
    )


@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("cat:"))
@user_guard(early_answer=False)
def cb_category(call, user):
    cid = int(call.data.split(":")[1])  # eski "cat:<id>:<sayfa>" biçimi de çalışır
    screen = category_screen(user["user_id"], cid)
    if not screen:
        safe_answer(call.id, "❌ Kategori bulunamadı.", True)
        return
    safe_edit(call.message, *screen)


@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("rnd:"))
@user_guard(early_answer=False)
def cb_random(call, user):
    uid = user["user_id"]
    try:
        _, cid, ftype = call.data.split(":")
        cid = int(cid)
    except ValueError:
        safe_answer(call.id, "⚠️ Geçersiz işlem.", True)
        return
    if ftype not in db.FILE_TYPES:
        safe_answer(call.id, "⚠️ Geçersiz içerik türü.", True)
        return

    lock = user_lock(uid)
    if not lock.acquire(blocking=False):  # çift tıklama koruması
        safe_answer(call.id, "⏳ İşlem devam ediyor...")
        return
    try:
        chat_id = call.message.chat.id
        media = price = None
        # Kaynakta silinmiş bir mesaj çıkarsa: iade et, havuzdan sil, başka bir tane seç (en çok 3 deneme)
        for _attempt in range(3):
            status, balance, media, price = db.purchase_random(uid, cid, ftype)

            if status == "empty":
                safe_answer(call.id, "✅ Bu türdeki tüm içerikleri aldın. Yeni içerik eklenince tekrar gel!", True)
                return
            if status == "insufficient":
                need = price - balance
                safe_answer(call.id, f"⚠️ Yetersiz bakiye. {need} {CUR} daha gerekiyor.", True)
                text = (
                    "⚠️ <b>Yetersiz Bakiye</b>\n\n"
                    f"💎 Ücret: <b>{price} {CUR}</b>\n"
                    f"🪙 Bakiyen: <b>{balance} {CUR}</b>\n\n"
                    "Referans sistemiyle ücretsiz coin kazanabilirsin 🎁"
                )
                safe_edit(call.message, text, kb.insufficient_markup(cid))
                return
            if status != "ok":
                safe_answer(call.id, "⚠️ İşlem yapılamadı.", True)
                return

            # Ödeme alındı -> içeriği gönder. Başarısız olursa iade et (ve 'alınmadı' say).
            try:
                send_item(chat_id, media)
                break
            except Exception as e:
                if media["source_chat"] and _gone(e):
                    log.warning("Kaynak mesaj silinmiş (#%s), havuzdan kaldırılıyor", media["id"])
                else:
                    log.exception("İçerik gönderilemedi, iade ediliyor")
                db.refund_random(uid, media["id"], price)
                if media["source_chat"] and _gone(e):
                    db.delete_media(media["id"])  # kaynakta artık yok
                    media = None
                    continue
                safe_answer(call.id, "⚠️ İçerik gönderilemedi, ücret iade edildi.", True)
                return
        else:
            safe_answer(call.id, "⚠️ İçerik şu an gönderilemedi, ücret iade edildi. Tekrar dene.", True)
            return
        if media is None:
            return

        safe_answer(call.id, "✅ Gönderildi!")
        # Ücretsiz video hakkı bu videoyla dolduysa: menü yerine kanal/grup katılım ekranı
        fresh = db.get_user(uid)
        gate = access_gate(fresh) if fresh else None
        if gate is not None:
            try:
                bot.delete_message(chat_id, call.message.message_id)
            except Exception:
                pass
            send_start_screen(chat_id, gate, gate_note(fresh))
            return
        note = f"✅ <b>Gönderildi!</b> Ödenen: <b>{price} {CUR}</b>\n\n"
        screen = category_screen(uid, cid, note)
        if screen:
            try:  # menüyü içeriğin ALTINA taşı
                bot.delete_message(chat_id, call.message.message_id)
            except Exception:
                pass
            bot.send_message(chat_id, screen[0], reply_markup=screen[1])
    finally:
        lock.release()
