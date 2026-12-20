"""Ortak yardımcılar: üyelik kontrolü, güvenli mesaj düzenleme, state, kilitler."""
import functools
import html
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from telebot.apihelper import ApiTelegramException

import config
import database as db
import keyboards as kb
from loader import bot

log = logging.getLogger("vcoin")

TX_LABELS = {
    "admin_add": "Admin ekledi",
    "admin_remove": "Admin sildi",
    "purchase": "Medya satın alma",
    "welcome": "Hoş geldin bonusu",
    "referral": "Referans ödülü",
    "refund": "İade",
}


# ----------------------------------------------------------------------------
# Küçük yardımcılar
# ----------------------------------------------------------------------------
def esc(text):
    return html.escape("" if text is None else str(text))


def is_admin(user_id):
    return user_id in config.ADMIN_IDS or db.is_extra_admin(user_id)


def is_owner(user_id):
    """Ana yönetici (config.py / ADMIN_IDS): yönetici ekleyip silebilir."""
    return user_id in config.ADMIN_IDS


def fmt_time(ts):
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(ts)) if ts else "—"


def fmt_tx(row):
    amount = row["amount"]
    icon = "➕" if amount > 0 else "➖"
    sign = "+" if amount > 0 else ""
    label = TX_LABELS.get(row["type"], row["type"])
    desc = f" ({esc(row['description'])})" if row["description"] else ""
    return f"{icon} <b>{sign}{amount}</b> • {label}{desc} • <i>{fmt_time(row['created_at'])}</i>"


_bot_username = ""


def set_bot_username(name):
    global _bot_username
    _bot_username = name


def get_bot_username():
    global _bot_username
    if not _bot_username:
        _bot_username = bot.get_me().username
    return _bot_username


def safe_answer(call_id, text=None, alert=False):
    try:
        bot.answer_callback_query(call_id, text=text, show_alert=alert)
    except Exception:
        pass


# ----------------------------------------------------------------------------
# Admin giriş durumları (state) - bellek içi, yeniden başlatmada sıfırlanır
# ----------------------------------------------------------------------------
_states = {}
_states_lock = threading.Lock()


def set_state(user_id, action, **data):
    with _states_lock:
        _states[user_id] = {"action": action, "data": data}


def get_state(user_id):
    with _states_lock:
        return _states.get(user_id)


def clear_state(user_id):
    with _states_lock:
        _states.pop(user_id, None)


# ----------------------------------------------------------------------------
# Kullanıcı başına kilit (çift tıklama / çakışma önleme)
# ----------------------------------------------------------------------------
_user_locks = {}
_user_locks_guard = threading.Lock()


def user_lock(user_id):
    with _user_locks_guard:
        lock = _user_locks.get(user_id)
        if lock is None:
            lock = threading.Lock()
            _user_locks[user_id] = lock
        return lock


# ----------------------------------------------------------------------------
# Hızlı tıklama koruması: aynı kullanıcının işlemleri SIRAYLA yapılır
# ----------------------------------------------------------------------------
# Sorun: bot 16 iş parçacığıyla çalışır; kullanıcı arka arkaya birçok tuşa basınca aynı mesaj
# aynı anda birden fazla iş parçacığında düzenlenir/silinir (yarış). Sonuç: yanlış menü, silinen
# mesaj, Telegram flood limiti, tuşların cevap vermemesi ("/start" gerektirmesi).
# Çözüm: kullanıcı başına tek kilit + "en son basılan kazanır". Sırada bekleyen ESKİ gezinme
# tıklamaları atlanır (yalnızca menü değiştirenler); veri değiştiren işlemler asla atlanmaz.
_serial_locks = {}
_serial_tickets = {}
_serial_guard = threading.Lock()


def run_serialized(user_id, fn, skippable=True):
    """fn'i kullanıcı başına sırayla çalıştırır. Eski ve atlanabilir bir tıklama, arkasından yenisi
    geldiyse çalıştırılmaz (False döner). Bekleme sırasında iş parçacığı havuzunu kilitlemez."""
    with _serial_guard:
        ticket = _serial_tickets.get(user_id, 0) + 1
        _serial_tickets[user_id] = ticket
        lock = _serial_locks.get(user_id)
        if lock is None:
            lock = _serial_locks[user_id] = threading.Lock()
    while not lock.acquire(timeout=0.1):
        if skippable and _serial_tickets.get(user_id) != ticket:
            return False  # arkasından daha yeni bir tıklama geldi: bunu atla
    try:
        if skippable and _serial_tickets.get(user_id) != ticket:
            return False
        fn()
        return True
    finally:
        lock.release()


def retry_after_of(exc, default=2, cap=8):
    """429 hatasındaki bekleme süresi (sn)."""
    try:
        params = (getattr(exc, "result_json", None) or {}).get("parameters", {})
        return min(max(int(params.get("retry_after", default)), 1), cap)
    except Exception:
        return default


# ----------------------------------------------------------------------------
# Kanal üyeliği (Telegram API üzerinden gerçek zamanlı)
# ----------------------------------------------------------------------------
_member_cache = {}


def normalize_chat(chat):
    chat = (chat or "").strip()
    if not chat:
        return None
    if chat.lstrip("-").isdigit():
        return int(chat)
    if "t.me/" in chat:
        chat = chat.split("t.me/", 1)[1].split("/")[0].split("?")[0]
    if not chat.startswith("@"):
        chat = "@" + chat
    return chat


def missing_channels(user_id, use_cache=False):
    """Kullanıcının üye OLMADIĞI kanalların listesini döner (boş liste = hepsine üye)."""
    now = time.time()
    if use_cache:
        cached = _member_cache.get(user_id)
        if cached and now - cached[0] < max(config.MEMBERSHIP_CACHE_TTL, 60):
            return cached[1]
    prev_missing = None
    cached_prev = _member_cache.get(user_id)
    if cached_prev:
        prev_missing = {c["id"] for c in cached_prev[1]}

    def check(ch):
        chat = normalize_chat(ch["chat"])
        if chat is None:
            return True
        for attempt in range(2):
            try:
                m = bot.get_chat_member(chat, user_id)
                return m.status in ("creator", "administrator", "member") or (
                    m.status == "restricted" and getattr(m, "is_member", False)
                )
            except ApiTelegramException as e:
                if getattr(e, "error_code", 0) == 429 and attempt == 0:
                    time.sleep(retry_after_of(e, 1, 3))  # flood: kısa bekleyip bir kez daha dene
                    continue
                log.error(
                    "Üyelik kontrolü başarısız (%s): %s — Bot kanalda yönetici mi? Kanal ID/kullanıcı adı doğru mu?",
                    ch["chat"],
                    e,
                )
                break
            except Exception as e:  # ağ kesintisi / zaman aşımı
                if attempt == 0:
                    continue
                log.error("Üyelik kontrolü ağ hatası (%s): %s", ch["chat"], e)
                # Geçici hata: kullanıcı daha önce bu kanalda üye görünüyorsa üyeliğini düşürme
                return prev_missing is not None and ch["id"] not in prev_missing
        return False

    channels = list(db.get_channels())
    # Kanallar paralel kontrol edilir: buton sayısı arttıkça tıklama gecikmesi artmaz
    if len(channels) > 1:
        with ThreadPoolExecutor(max_workers=min(len(channels), 10)) as ex:
            results = list(ex.map(check, channels))
    else:
        results = [check(ch) for ch in channels]
    missing = [ch for ch, ok in zip(channels, results) if not ok]
    _member_cache[user_id] = (now, missing)
    return missing


# ----------------------------------------------------------------------------
# Mesaj gönderme / düzenleme
# ----------------------------------------------------------------------------
_EDIT_FALLBACK_ERRORS = (
    "message to edit not found",
    "message can't be edited",
    "there is no text in the message",
    "message_id_invalid",
)


def safe_edit(message, text, markup=None):
    """Metin mesajıysa düzenler; medya mesajıysa silip yenisini gönderir.

    Düzenleme geçici nedenle (flood 429, ağ) başarısız olursa YENİ MESAJ GÖNDERİLMEZ
    (eskiden her hatada mesaj silinip yenisi atılıyor, bu da flood'u büyütüp menüleri bozuyordu)."""
    chat_id, mid = message.chat.id, message.message_id
    if message.content_type == "text":
        for attempt in range(2):
            try:
                bot.edit_message_text(text, chat_id, mid, reply_markup=markup)
                return
            except ApiTelegramException as e:
                err = str(e).lower()
                if "message is not modified" in err:
                    return
                if getattr(e, "error_code", 0) == 429:
                    if attempt == 0:
                        time.sleep(retry_after_of(e))
                        continue
                    log.warning("Mesaj düzenlenemedi (flood limiti): %s", e)
                    return
                if getattr(e, "error_code", 0) == 400 and (
                    any(k in err for k in _EDIT_FALLBACK_ERRORS) or "can't parse" in err
                ):
                    log.warning("Mesaj düzenlenemedi, yenisi gönderilecek: %s", e)
                    break
                log.warning("Mesaj düzenlenemedi: %s", e)
                return
            except Exception as e:  # ağ hatası / zaman aşımı
                if attempt == 0:
                    continue
                log.warning("Mesaj düzenlenemedi (ağ): %s", e)
                return
    try:
        bot.delete_message(chat_id, mid)
    except Exception:
        pass
    bot.send_message(chat_id, text, reply_markup=markup)


def send_media(chat_id, ftype, file_id, caption=None, markup=None):
    if ftype and ftype.startswith("video"):  # video_long / video_short de Telegram'da "video"
        ftype = "video"
    if ftype == "photo":
        return bot.send_photo(chat_id, file_id, caption=caption, reply_markup=markup)
    if ftype == "video":
        return bot.send_video(chat_id, file_id, caption=caption, reply_markup=markup)
    if ftype == "animation":
        return bot.send_animation(chat_id, file_id, caption=caption, reply_markup=markup)
    return bot.send_document(chat_id, file_id, caption=caption, reply_markup=markup)


def gate_note(user):
    """Ücretsiz video hakkı dolduğu için çıkan katılım ekranının başına eklenen not
    (daha önce doğrulanıp kanaldan ayrılan kullanıcıya gösterilmez)."""
    if user is None or user["verified"]:
        return ""
    n = db.get_free_videos()
    if n <= 0:
        return "🔒 <b>Devam etmek için kanal/gruplara katılman gerekiyor.</b>\n\n"
    return f"🎬 <b>{n} ücretsiz video hakkını kullandın!</b>\nDevam etmek için aşağıdaki kanal/gruplara katıl 👇\n\n"


def build_start_text(missing=None, note=""):
    text = note + (db.get_setting("start_text") or "")
    if missing:
        names = "\n".join(f"❌ {esc(ch['title'])}" for ch in missing)
        text += f"\n\n⚠️ <b>Eksik üyelikler:</b>\n{names}"
    return text


def send_start_screen(chat_id, missing=None, note=""):
    text = build_start_text(missing, note)
    markup = kb.start_markup()
    mtype = db.get_setting("start_media_type")
    mid = db.get_setting("start_media_id")
    if mtype and mid:
        try:
            if len(text) <= 1024:
                send_media(chat_id, mtype, mid, text, markup)
            else:
                send_media(chat_id, mtype, mid)
                bot.send_message(chat_id, text, reply_markup=markup)
            return
        except Exception:
            log.exception("Başlangıç medyası gönderilemedi, metne düşülüyor")
    bot.send_message(chat_id, text, reply_markup=markup)


def refresh_start_message(message, missing, note=""):
    """Üyelik kontrolü başarısız olunca mevcut mesajı eksik listesiyle günceller."""
    text = build_start_text(missing, note)
    markup = kb.start_markup()
    try:
        if message.content_type == "text":
            bot.edit_message_text(text, message.chat.id, message.message_id, reply_markup=markup)
        else:
            bot.edit_message_caption(
                caption=text, chat_id=message.chat.id, message_id=message.message_id, reply_markup=markup
            )
    except Exception:
        pass


# ----------------------------------------------------------------------------
# Kanal zorunluluğu: ilk N video serbest, sonrasında katılım şart
# ----------------------------------------------------------------------------
def complete_verification(user_id):
    """Üyeliği doğrulanmış işaretler; hoş geldin coin'ini (1 kez) ve davet ödülünü (1 kez) verir.
    Verilen hoş geldin coin'i miktarını döner (yoksa None)."""
    db.set_verified(user_id)
    welcome = db.grant_welcome(user_id)
    reward = db.reward_referral(user_id)
    if reward:
        from referral import notify_inviter  # döngüsel import olmasın diye burada

        notify_inviter(*reward)
    return welcome


def access_gate(user, use_cache=None):
    """Kullanıcı şu an kanallara katılmak ZORUNDA mı?

    None   -> serbest, devam edebilir
    liste  -> katılması gereken (eksik) kanallar; kullanıcıya katılım ekranı gösterilir

    Kurallar: yöneticiler muaf. Henüz doğrulanmamış kullanıcı, ücretsiz video hakkı (Admin > Ayarlar)
    dolana kadar serbesttir; hak dolunca (veya hak 0 ise baştan) tüm kanallara katılması gerekir.
    Doğrulanmış kullanıcı kanaldan çıkarsa ya da yeni zorunlu kanal eklenirse tekrar kapıya takılır.
    Hepsine zaten üyeyse sessizce doğrulanır."""
    uid = user["user_id"]
    if is_admin(uid):
        return None
    verified = bool(user["verified"])
    if not verified and db.videos_received(uid) < db.get_free_videos():
        return None
    if use_cache is None:
        use_cache = verified  # doğrulanmamışlar gerçek zamanlı kontrol edilir (yeni katılmış olabilir)
    missing = missing_channels(uid, use_cache=use_cache)
    if missing:
        return missing
    if not verified:
        complete_verification(uid)
    return None


# ----------------------------------------------------------------------------
# Kullanıcı callback koruması
# ----------------------------------------------------------------------------
def user_guard(check_member=True, early_answer=True):
    """Callback handler'ı: kullanıcıyı kaydeder, ban ve üyelik kontrolü yapar (bkz. access_gate:
    ücretsiz video hakkı dolana kadar üyelik istenmez). Sarmalanan fonksiyon (call, user_row) alır.
    Yöneticiler üyelikten muaftır."""

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(call):
            try:
                fu = call.from_user
                user, _ = db.upsert_user(fu.id, fu.username, fu.first_name)
                if user["is_banned"]:
                    safe_answer(call.id, "🚫 Erişiminiz kısıtlanmıştır.", True)
                    return
                if check_member:
                    missing = access_gate(user)
                    if missing is not None:
                        safe_answer(call.id, "⚠️ Devam etmek için kanal üyeliğini tamamlamalısın.", True)
                        send_start_screen(call.message.chat.id, missing, gate_note(user))
                        return
                if early_answer:
                    safe_answer(call.id)  # butondaki yükleniyor göstergesini hemen kapat (hızlı tıklamada takılma olmaz)
                fn(call, user)
                if not early_answer:
                    safe_answer(call.id)
            except Exception:
                log.exception("Callback hatası: %s", getattr(call, "data", ""))
                safe_answer(call.id, "⚠️ Bir hata oluştu, lütfen tekrar dene.", True)

        return wrapper

    return deco
