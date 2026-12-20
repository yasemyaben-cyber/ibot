"""Grup yönetimi: /ban /unban /mute /unmute /id /lock /welcome.

* Komutları grup yöneticileri (ve botun ADMIN_IDS / panel adminleri) kullanabilir.
* Bot grupta YÖNETİCİ olmalı (üyeleri kısıtla + mesajları sil yetkileri).
* @kullaniciadi / isimle arama, botun grupta GÖRDÜĞÜ üyeler üzerinden çalışır. Bot kullanıcıyı hiç görmediyse
  yanıtladığın mesaja komut yaz ya da sayısal ID kullan. (BotFather > /setprivacy > Disable yaparsan bot
  grupta yazan herkesi görür, aramalar çok daha isabetli olur.)
"""
import re
import threading
import time
from types import SimpleNamespace

from telebot import types
from telebot.apihelper import ApiTelegramException

import database as db
import premium_emoji as pe
from loader import bot
from utils import esc, fmt_time, get_bot_username, is_admin, log

GROUP_TYPES = ("group", "supergroup")
ANON_ADMIN_BOT_ID = 1087968824  # "Anonim yönetici" olarak yazan adminlerin görünen kimliği
REPLY_TTL = 30  # bot cevapları bu kadar sn sonra silinir (grup kirlenmesin)

# /lock açıkken silinen servis mesajları (… katıldı, … ayrıldı, grup adı/fotoğrafı değişti, sesli sohbet vb.)
LOCK_TYPES = [
    "new_chat_members", "left_chat_member", "new_chat_title", "new_chat_photo", "delete_chat_photo",
    "message_auto_delete_timer_changed", "video_chat_scheduled", "video_chat_started", "video_chat_ended",
    "video_chat_participants_invited", "voice_chat_scheduled", "voice_chat_started", "voice_chat_ended",
    "voice_chat_participants_invited", "group_chat_created", "supergroup_chat_created",
]

ADMIN_COMMANDS = [
    ("ban", "Kullanıcıyı gruptan banla"),
    ("unban", "Banı kaldır"),
    ("mute", "Kullanıcıyı sustur (örn: /mute 1h)"),
    ("unmute", "Susturmayı kaldır"),
    ("id", "Kullanıcı bilgisini özelden gönder"),
    ("lock", "Katıldı/ayrıldı yazılarını sil (/lock off kapatır)"),
    ("welcome", "Hoş geldin mesajı ayarla (/welcome off kapatır)"),
]


# ----------------------------------------------------------------------------
# Yardımcılar
# ----------------------------------------------------------------------------
def mention(user_id, name):
    return f'<a href="tg://user?id={user_id}">{esc(name or user_id)}</a>'


def full_name(first, last=""):
    return " ".join(x for x in (first, last) if x) or "Kullanıcı"


def _is_group(m):
    return m.chat.type in GROUP_TYPES


_me_id = None


def _bot_id():
    global _me_id
    if _me_id is None:
        _me_id = bot.get_me().id
    return _me_id


def _for_me(m):
    """/komut@BaşkaBot yazıldıysa bu bota ait değildir."""
    first = (m.text or "").split(None, 1)[0] if m.text else ""
    if "@" in first:
        return first.split("@", 1)[1].lower() == (get_bot_username() or "").lower()
    return True


def _args(m):
    parts = (m.text or "").split(None, 1)
    return parts[1].strip() if len(parts) > 1 else ""


def _reply(m, text, ttl=REPLY_TTL):
    """Cevap gönderir; ttl sn sonra silinmek üzere kaydeder (grup kirlenmesin)."""
    try:
        sent = bot.send_message(
            m.chat.id, text, reply_to_message_id=m.message_id, allow_sending_without_reply=True,
            disable_web_page_preview=True,
        )
    except Exception:
        log.exception("Grup cevabı gönderilemedi")
        return None
    if ttl:
        try:
            db.schedule_delete(m.chat.id, sent.message_id, ttl)
        except Exception:
            pass
    return sent


def _delete(chat_id, message_id):
    try:
        bot.delete_message(chat_id, message_id)
        return True
    except Exception:
        return False


def _rights_text(e):
    msg = str(e).lower()
    if "not enough rights" in msg or "can't remove chat owner" in msg or "chat_admin_required" in msg:
        return "⚠️ Yetkim yok. Beni yönetici yap ve <b>Üyeleri kısıtla</b> / <b>Mesajları sil</b> yetkilerini ver."
    if "user is an administrator" in msg or "can't restrict" in msg or "can't ban" in msg:
        return "⚠️ Yöneticiler üzerinde işlem yapamam."
    if "participant_id_invalid" in msg or "user not found" in msg:
        return "⚠️ Kullanıcı bulunamadı."
    return f"⚠️ İşlem başarısız: {esc(getattr(e, 'description', str(e)))}"


_admin_cache = {}  # (chat, user) -> (zaman, üye nesnesi)
_cache_lock = threading.Lock()


def _member(chat_id, user_id, fresh=False):
    key = (chat_id, user_id)
    now = time.time()
    if not fresh:
        with _cache_lock:
            hit = _admin_cache.get(key)
        if hit and now - hit[0] < 30:
            return hit[1]
    try:
        mem = bot.get_chat_member(chat_id, user_id)
    except Exception:
        mem = None
    with _cache_lock:
        if len(_admin_cache) > 2000:
            _admin_cache.clear()
        _admin_cache[key] = (now, mem)
    return mem


def _sender_is_anonymous_admin(m):
    sc = getattr(m, "sender_chat", None)
    return bool(sc and sc.id == m.chat.id)


def can_use(m, need=None):
    """Komutu kullanma yetkisi: panel/ana adminleri, grubun kurucusu ve yöneticileri.
    need: yöneticide aranacak ek yetki (örn. 'can_restrict_members'); kurucu hepsine sahiptir."""
    uid = m.from_user.id if m.from_user else 0
    if uid and is_admin(uid):
        return True
    if _sender_is_anonymous_admin(m):
        return True  # anonim yönetici yalnızca yöneticidir
    if not uid or uid == ANON_ADMIN_BOT_ID:
        return False
    mem = _member(m.chat.id, uid)
    if mem is None:
        return False
    if mem.status == "creator":
        return True
    if mem.status != "administrator":
        return False
    return True if not need else bool(getattr(mem, need, False))


def _deny(m):
    _reply(m, "⛔ Bu komutu sadece grup yöneticileri kullanabilir.", ttl=10)


def _target_is_protected(chat_id, user_id):
    if is_admin(user_id):
        return True
    mem = _member(chat_id, user_id, fresh=True)
    return bool(mem and mem.status in ("creator", "administrator"))


# ----------------------------------------------------------------------------
# Hedef kullanıcıyı bulma
# ----------------------------------------------------------------------------
class Target:
    def __init__(self, user_id, name="", username="", user=None):
        self.id, self.name, self.username, self.user = user_id, name or str(user_id), username or "", user

    @property
    def mention(self):
        return mention(self.id, self.name)


def _from_user(u):
    return Target(u.id, full_name(u.first_name, getattr(u, "last_name", "")), getattr(u, "username", "") or "", u)


def resolve_target(m, text, prefer_reply=True):
    """Hedef: yanıtlanan mesajın sahibi ya da komuttan sonra yazılan ID / @kullanıcıadı.
    prefer_reply=False: yazılmış bir hedef varsa yanıt yok sayılır (/id için).
    (Target, None) | (None, hata metni)"""
    q = (text or "").strip()
    rep = getattr(m, "reply_to_message", None)
    if (
        (prefer_reply or not q)
        and rep and rep.from_user and rep.from_user.id != ANON_ADMIN_BOT_ID
        and not getattr(rep, "forum_topic_created", None)
    ):
        return _from_user(rep.from_user), None
    if not q:
        return None, "⚠️ Kullanıcıyı belirt: bir mesajına <b>yanıt ver</b> ya da <code>@kullanıcıadı</code> / ID yaz."
    token = q.split()[0]
    # sayısal ID
    if token.lstrip("-").isdigit():
        uid = int(token)
        row = db.find_members(str(uid), m.chat.id, 1) or db.find_members(str(uid), None, 1)
        if row:
            r = row[0]
            return Target(uid, full_name(r["first_name"], r["last_name"]), r["username"]), None
        return Target(uid), None
    # @kullanıcıadı: önce görülen üyeler, sonra botun kullanıcıları
    uname = token.lstrip("@")
    rows = db.find_members("@" + uname, m.chat.id, 1) or db.find_members("@" + uname, None, 1)
    if rows and (rows[0]["username"] or "").lower() == uname.lower():
        r = rows[0]
        return Target(r["user_id"], full_name(r["first_name"], r["last_name"]), r["username"]), None
    u = db.find_user(uname)
    if u:
        return Target(u["user_id"], u["first_name"] or u["username"], u["username"]), None
    try:  # bazı kullanıcı adları Telegram'dan çözülebilir
        chat = bot.get_chat("@" + uname)
        if getattr(chat, "type", "") == "private":
            return Target(chat.id, full_name(chat.first_name, getattr(chat, "last_name", "")), chat.username or ""), None
    except Exception:
        pass
    return None, (
        f"⚠️ <b>@{esc(uname)}</b> bulunamadı. Bot bu kullanıcıyı henüz görmedi: "
        "mesajına <b>yanıt vererek</b> komutu yaz ya da sayısal ID kullan."
    )


# ----------------------------------------------------------------------------
# Üye / grup takibi (@kullanıcıadı ve isimle aramanın dayanağı)
# ----------------------------------------------------------------------------
_seen = {}  # (chat, user) -> (son yazma zamanı, imza)


def _remember(chat, u):
    if u is None or getattr(u, "is_bot", False) or u.id == ANON_ADMIN_BOT_ID:
        return
    sig = (u.username or "", u.first_name or "", getattr(u, "last_name", "") or "")
    key = (chat.id, u.id)
    prev = _seen.get(key)
    now = time.time()
    if prev and prev[1] == sig and now - prev[0] < 600:
        return
    if len(_seen) > 20000:
        _seen.clear()
    _seen[key] = (now, sig)
    db.touch_member(chat.id, u.id, *sig)


def _remember_group(chat):
    key = ("g", chat.id)
    prev = _seen.get(key)
    now = time.time()
    sig = (getattr(chat, "title", "") or "", getattr(chat, "username", "") or "")
    if prev and prev[1] == sig and now - prev[0] < 600:
        return
    _seen[key] = (now, sig)
    db.touch_group(chat.id, sig[0], sig[1], chat.type)


def _listener(messages):
    """Gelen TÜM mesajları (handler'ları etkilemeden) izler: grup ve üyeleri kaydeder."""
    for m in messages:
        try:
            if m.chat.type not in GROUP_TYPES:
                continue
            _remember_group(m.chat)
            _remember(m.chat, m.from_user)
            rep = getattr(m, "reply_to_message", None)
            if rep:
                _remember(m.chat, rep.from_user)
            for u in getattr(m, "new_chat_members", None) or []:
                _remember(m.chat, u)
            _remember(m.chat, getattr(m, "left_chat_member", None))
        except Exception:
            log.exception("Üye takibi hatası")


bot.set_update_listener(_listener)


@bot.my_chat_member_handler()
def on_my_status(upd):
    """Bot gruba eklendi / çıkarıldı."""
    try:
        chat = upd.chat
        if chat.type not in GROUP_TYPES:
            return
        status = upd.new_chat_member.status
        active = status in ("member", "administrator", "creator", "restricted")
        db.touch_group(chat.id, chat.title or "", chat.username or "", chat.type, active=active)
        log.info("Grup durumu: %s (%s) -> %s", chat.title, chat.id, status)
    except Exception:
        log.exception("my_chat_member hatası")


# ----------------------------------------------------------------------------
# /ban /unban
# ----------------------------------------------------------------------------
@bot.message_handler(commands=["ban"], func=lambda m: _is_group(m) and _for_me(m))
def cmd_ban(m):
    if not can_use(m, "can_restrict_members"):
        return _deny(m)
    t, err = resolve_target(m, _args(m))
    if err:
        return _reply(m, err)
    if t.id == _bot_id():
        return _reply(m, "😅 Kendimi banlayamam.")
    if _target_is_protected(m.chat.id, t.id):
        return _reply(m, "⚠️ Yöneticileri banlayamam.")
    try:
        bot.ban_chat_member(m.chat.id, t.id)
    except ApiTelegramException as e:
        return _reply(m, _rights_text(e))
    _reply(m, f"🚫 {t.mention} gruptan <b>banlandı</b>.")


@bot.message_handler(commands=["unban"], func=lambda m: _is_group(m) and _for_me(m))
def cmd_unban(m):
    if not can_use(m, "can_restrict_members"):
        return _deny(m)
    t, err = resolve_target(m, _args(m))
    if err:
        return _reply(m, err)
    try:
        bot.unban_chat_member(m.chat.id, t.id, only_if_banned=True)
    except ApiTelegramException as e:
        return _reply(m, _rights_text(e))
    _reply(m, f"✅ {t.mention} kullanıcısının banı <b>kaldırıldı</b>.")


# ----------------------------------------------------------------------------
# /mute /unmute
# ----------------------------------------------------------------------------
_DUR_RE = re.compile(r"^(\d{1,6})\s*(dk|dak|m|min|sa|h|g|d)?$", re.I)
_UNITS = {"dk": 60, "dak": 60, "m": 60, "min": 60, "sa": 3600, "h": 3600, "g": 86400, "d": 86400, None: 60, "": 60}


def parse_duration(token):
    """'30m' / '2h' / '1d' / '45' (dakika) → saniye. Geçersizse None."""
    mt = _DUR_RE.match((token or "").strip())
    if not mt:
        return None
    n, unit = int(mt.group(1)), (mt.group(2) or "").lower()
    sec = n * _UNITS.get(unit, 60)
    return sec if 60 <= sec <= 366 * 86400 else None


def fmt_duration(sec):
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    mi = r // 60
    parts = [f"{d} gün" if d else "", f"{h} saat" if h else "", f"{mi} dk" if mi else ""]
    return " ".join(p for p in parts if p)


def _split_target_and_duration(m):
    """/mute [hedef] [süre]  — yanıt verildiyse yalnızca süre yazılır."""
    args = _args(m).split()
    rep = getattr(m, "reply_to_message", None)
    if rep and rep.from_user:
        return "", (args[0] if args else "")
    return (args[0] if args else ""), (args[1] if len(args) > 1 else "")


MUTED = types.ChatPermissions(
    can_send_messages=False, can_send_audios=False, can_send_documents=False, can_send_photos=False,
    can_send_videos=False, can_send_video_notes=False, can_send_voice_notes=False, can_send_polls=False,
    can_send_other_messages=False, can_add_web_page_previews=False, can_invite_users=False,
    can_change_info=False, can_pin_messages=False,
)


@bot.message_handler(commands=["mute"], func=lambda m: _is_group(m) and _for_me(m))
def cmd_mute(m):
    if not can_use(m, "can_restrict_members"):
        return _deny(m)
    target_txt, dur_txt = _split_target_and_duration(m)
    t, err = resolve_target(m, target_txt)
    if err:
        return _reply(m, err)
    sec = None
    if dur_txt:
        sec = parse_duration(dur_txt)
        if sec is None:
            return _reply(m, "⚠️ Süre geçersiz. Örnek: <code>/mute 30m</code>, <code>/mute 2h</code>, <code>/mute 1d</code> (en az 1 dk)")
    if t.id == _bot_id():
        return _reply(m, "😅 Kendimi susturamam.")
    if _target_is_protected(m.chat.id, t.id):
        return _reply(m, "⚠️ Yöneticileri susturamam.")
    try:
        bot.restrict_chat_member(m.chat.id, t.id, permissions=MUTED, until_date=int(time.time()) + sec if sec else None)
    except ApiTelegramException as e:
        return _reply(m, _rights_text(e))
    _reply(m, f"🔇 {t.mention} <b>susturuldu</b>" + (f" ({fmt_duration(sec)})." if sec else " (süresiz)."))


def _default_permissions(chat_id):
    """Grubun varsayılan üye izinleri (susturmayı kaldırınca bunlara dönülür)."""
    try:
        perms = bot.get_chat(chat_id).permissions
        if perms:
            return perms
    except Exception:
        pass
    return types.ChatPermissions(
        can_send_messages=True, can_send_audios=True, can_send_documents=True, can_send_photos=True,
        can_send_videos=True, can_send_video_notes=True, can_send_voice_notes=True, can_send_polls=True,
        can_send_other_messages=True, can_add_web_page_previews=True, can_invite_users=True,
    )


@bot.message_handler(commands=["unmute"], func=lambda m: _is_group(m) and _for_me(m))
def cmd_unmute(m):
    if not can_use(m, "can_restrict_members"):
        return _deny(m)
    t, err = resolve_target(m, _args(m))
    if err:
        return _reply(m, err)
    try:
        bot.restrict_chat_member(m.chat.id, t.id, permissions=_default_permissions(m.chat.id))
    except ApiTelegramException as e:
        return _reply(m, _rights_text(e))
    _reply(m, f"🔊 {t.mention} kullanıcısının susturması <b>kaldırıldı</b>.")


# ----------------------------------------------------------------------------
# /id  (bilgi yöneticiye ÖZELDEN gider, grup mesajı silinir)
# ----------------------------------------------------------------------------
_STATUS = {
    "creator": "👑 Kurucu", "administrator": "🛡 Yönetici", "member": "✅ Üye", "restricted": "🔇 Kısıtlı",
    "left": "🚪 Gruptan ayrılmış", "kicked": "🚫 Banlı",
}


def _id_card(chat, t):
    """(metin) — bilinen her şeyi toplar."""
    u = t.user
    mem = _member(chat.id, t.id, fresh=True) if chat.type in GROUP_TYPES else None
    if mem is not None and u is None:
        u = mem.user
    first = getattr(u, "first_name", None) or t.name
    last = getattr(u, "last_name", None) or ""
    uname = getattr(u, "username", None) or t.username
    lines = [
        "🔎 <b>Kullanıcı Bilgisi</b>",
        "",
        f"🆔 ID: <code>{t.id}</code>",
        f"👤 Ad: <b>{esc(full_name(first, last))}</b>",
        f"🔗 Kullanıcı adı: {'@' + esc(uname) if uname else '—'}",
        f"📎 Profil: {mention(t.id, 'Profili aç')}",
    ]
    if u is not None:
        if getattr(u, "is_bot", False):
            lines.append("🤖 Hesap türü: <b>Bot</b>")
        if getattr(u, "is_premium", None):
            lines.append("💎 Telegram Premium: <b>Evet</b>")
        if getattr(u, "language_code", None):
            lines.append(f"🌐 Dil: <code>{esc(u.language_code)}</code>")
    try:  # bio / ek bilgi (yalnızca botla etkileşimi olan kullanıcılar için döner)
        full = bot.get_chat(t.id)
        bio = getattr(full, "bio", None)
        if bio:
            lines.append(f"📝 Bio: {esc(bio)}")
    except Exception:
        pass
    if mem is not None:
        status = _STATUS.get(mem.status, esc(mem.status))
        lines += ["", f"📍 <b>{esc(chat.title or 'Grup')}</b> durumu: {status}"]
        until = getattr(mem, "until_date", None)
        if mem.status in ("restricted", "kicked") and until:
            lines.append(f"⏱ Bitiş: {fmt_time(until)}")
        if mem.status == "administrator" and getattr(mem, "custom_title", None):
            lines.append(f"🏷 Ünvan: {esc(mem.custom_title)}")
    groups = db.member_groups(t.id)
    if groups:
        lines += ["", "👥 <b>Botun gördüğü gruplar:</b>"] + [f"• {esc(g['title'] or g['chat_id'])}" for g in groups]
    bu = db.get_user(t.id)
    if bu:
        lines += [
            "",
            "🤖 <b>Bot kaydı</b>",
            f"🪙 Bakiye: <b>{bu['balance']}</b>",
            f"📅 Katılım: {fmt_time(bu['joined_at'])}",
            f"🕒 Son aktif: {fmt_time(bu['last_active'])}",
            f"🚫 Bot banı: <b>{'Evet' if bu['is_banned'] else 'Hayır'}</b>",
        ]
    return "\n".join(lines)


def _candidates_text(rows):
    out = ["🔎 <b>Birden fazla eşleşme var</b>, ID ile tekrar dene:", ""]
    for r in rows:
        name = full_name(r["first_name"], r["last_name"])
        un = f" (@{esc(r['username'])})" if r["username"] else ""
        out.append(f"• {esc(name)}{un} — <code>{r['user_id']}</code>")
    return "\n".join(out)


def _lookup_for_id(m, text):
    """/id için hedef: yanıt, ID, @kullanıcıadı veya ad. (Target|None, bilgi metni|None)"""
    q = (text or "").strip()
    rep = getattr(m, "reply_to_message", None)
    if not q and rep and rep.from_user:
        return _from_user(rep.from_user), None
    if not q:
        return None, "ℹ️ Kullanım: <code>/id @kullanıcıadı</code>, <code>/id 123456</code>, <code>/id Ad</code> ya da bir mesaja yanıt vererek <code>/id</code>"
    first = q.split()[0]
    if first.lstrip("-").isdigit() or first.startswith("@"):
        return resolve_target(m, q, prefer_reply=False)
    # düz isim: görülen üyeler + bot kullanıcıları
    scope = m.chat.id if _is_group(m) else None
    rows = list(db.find_members(q, scope, 10)) or list(db.find_members(q, None, 10))
    seen = {r["user_id"] for r in rows}
    for u in db.search_bot_users(q, 10):
        if u["user_id"] not in seen:
            rows.append({"user_id": u["user_id"], "username": u["username"] or "", "first_name": u["first_name"] or "", "last_name": ""})
    if not rows:
        return None, f"⚠️ <b>{esc(q)}</b> adıyla kayıtlı kullanıcı bulunamadı."
    if len(rows) > 1:
        return None, _candidates_text(rows[:10])
    r = rows[0]
    return Target(r["user_id"], full_name(r["first_name"], r["last_name"]), r["username"]), None


@bot.message_handler(commands=["id"], func=lambda m: m.chat.type in GROUP_TYPES + ("private",) and _for_me(m))
def cmd_id(m):
    group = _is_group(m)
    admin_id = m.from_user.id if m.from_user else None
    if group:
        allowed = can_use(m)
        _delete(m.chat.id, m.message_id)  # komut mesajı her durumda silinir
        if not allowed:
            return
        if not admin_id or _sender_is_anonymous_admin(m) or admin_id == ANON_ADMIN_BOT_ID:
            sent = bot.send_message(m.chat.id, "ℹ️ Anonim yönetici olarak /id kullanamazsın (özelden gönderemem). Anonimliği kapat.")
            db.schedule_delete(m.chat.id, sent.message_id, 12)
            return
    elif not is_admin(admin_id or 0):
        return
    t, info = _lookup_for_id(m, _args(m))
    text = info if t is None else _id_card(m.chat, t)
    try:
        bot.send_message(admin_id, text, disable_web_page_preview=True)
    except ApiTelegramException as e:
        if group:
            sent = bot.send_message(
                m.chat.id,
                f"⚠️ {mention(admin_id, m.from_user.first_name)}, sana özelden yazamıyorum. "
                f"Önce @{esc(get_bot_username())} botuna özelden <b>/start</b> yaz, sonra komutu tekrar kullan.",
            )
            db.schedule_delete(m.chat.id, sent.message_id, 15)
        else:
            raise


# ----------------------------------------------------------------------------
# /lock  — katıldı / ayrıldı gibi servis mesajlarını siler
# ----------------------------------------------------------------------------
def _ensure_group(chat):
    if not db.get_group(chat.id):
        db.touch_group(chat.id, chat.title or "", chat.username or "", chat.type)


@bot.message_handler(commands=["lock"], func=lambda m: _is_group(m) and _for_me(m))
def cmd_lock(m):
    if not can_use(m):
        return _deny(m)
    _ensure_group(m.chat)
    arg = _args(m).lower()
    if arg in ("off", "kapat", "kapa", "0", "kapali", "kapalı"):
        db.set_group_lock(m.chat.id, False)
        return _reply(m, "🔓 <b>Lock kapatıldı.</b> Katıldı/ayrıldı yazıları artık silinmeyecek.")
    if arg and arg not in ("on", "aç", "ac", "1"):
        return _reply(m, "ℹ️ Kullanım: <code>/lock</code> (aç) · <code>/lock off</code> (kapat)")
    db.set_group_lock(m.chat.id, True)
    _reply(m, "🔒 <b>Lock açıldı.</b> Katıldı / ayrıldı / onaylandı gibi servis yazıları silinecek.\n"
              "<i>Silebilmem için bende <b>Mesajları sil</b> yetkisi olmalı.</i>")


def _lock_on(chat_id):
    g = db.get_group(chat_id)
    return bool(g and g["lock_on"])


# ----------------------------------------------------------------------------
# /welcome  — hoş geldin mesajı (premium emoji destekli)
# ----------------------------------------------------------------------------
def _entity_tags(e):
    t = e.type
    simple = {"bold": "b", "italic": "i", "underline": "u", "strikethrough": "s", "code": "code", "spoiler": "tg-spoiler"}
    if t in simple:
        return f"<{simple[t]}>", f"</{simple[t]}>"
    if t == "pre":
        lang = getattr(e, "language", None)
        return (f'<pre><code class="language-{esc(lang)}">', "</code></pre>") if lang else ("<pre>", "</pre>")
    if t == "blockquote":
        return "<blockquote>", "</blockquote>"
    if t == "expandable_blockquote":
        return "<blockquote expandable>", "</blockquote>"
    if t == "text_link" and getattr(e, "url", None):
        return f'<a href="{esc(e.url)}">', "</a>"
    if t == "text_mention" and getattr(e, "user", None):
        return f'<a href="tg://user?id={e.user.id}">', "</a>"
    if t == "custom_emoji" and getattr(e, "custom_emoji_id", None):
        return f'<tg-emoji emoji-id="{e.custom_emoji_id}">', "</tg-emoji>"
    return None, None


def entities_to_html(text, entities):
    """Telegram biçim öğelerini (kalın, italik, premium emoji…) HTML'e çevirir. Ofsetler UTF-16'dır."""
    text = text or ""
    raw = text.encode("utf-16-le")
    n = len(raw) // 2
    opens, closes = {}, {}
    for e in entities or []:
        o, c = _entity_tags(e)
        if not o:
            continue
        s, t = e.offset, min(e.offset + e.length, n)
        if s >= t:
            continue
        opens.setdefault(s, []).append((t, o))
        closes.setdefault(t, []).append((s, c))
    points = sorted({0, n, *opens, *closes})
    out = []
    for i, p in enumerate(points):
        for _, c in sorted(closes.get(p, []), key=lambda x: -x[0]):
            out.append(c)
        for _, o in sorted(opens.get(p, []), key=lambda x: -x[0]):
            out.append(o)
        if i + 1 < len(points):
            out.append(esc(raw[p * 2:points[i + 1] * 2].decode("utf-16-le", "replace")))
    return "".join(out)


def _welcome_source(m):
    """(html, hata): /welcome <metin> ya da bir mesaja yanıt olarak /welcome."""
    rep = getattr(m, "reply_to_message", None)
    if rep and (rep.text or rep.caption):
        txt = rep.text or rep.caption
        ents = rep.entities if rep.text else getattr(rep, "caption_entities", None)
        return entities_to_html(txt, ents).strip(), None
    text = m.text or ""
    mt = re.match(r"^/\w+(?:@\w+)?\s+", text)
    if not mt:
        return "", None
    cut = mt.end()  # komut + boşluk; hepsi tek UTF-16 birimli karakterler
    ents = []
    for e in m.entities or []:
        if e.offset >= cut:
            ents.append(SimpleNamespace(
                type=e.type, offset=e.offset - cut, length=e.length, url=getattr(e, "url", None),
                user=getattr(e, "user", None), language=getattr(e, "language", None),
                custom_emoji_id=getattr(e, "custom_emoji_id", None),
            ))
    return entities_to_html(text[cut:], ents).strip(), None


def render_welcome(template, members, chat):
    """{ad} {isim} {kullanici} {id} {grup} yer tutucularını doldurur."""
    first_names = ", ".join(esc(u.first_name or "") for u in members)
    mentions = ", ".join(mention(u.id, u.first_name) for u in members)
    unames = ", ".join(("@" + esc(u.username)) if u.username else esc(u.first_name or "") for u in members)
    ids = ", ".join(str(u.id) for u in members)
    values = {
        "{ad}": first_names, "{isim}": mentions, "{kullanici}": unames, "{id}": ids, "{grup}": esc(chat.title or ""),
    }
    for k, v in values.items():
        template = template.replace(k, v)
    return template


WELCOME_HELP = (
    "👋 <b>Hoş geldin mesajı</b>\n\n"
    "Ayarla: <code>/welcome Merhaba {isim}, {grup} grubuna hoş geldin!</code>\n"
    "veya bir mesaja <b>yanıt vererek</b> <code>/welcome</code> yaz (biçim ve premium emojiler korunur).\n"
    "Kapat: <code>/welcome off</code>\n\n"
    "Yer tutucular: <code>{isim}</code> (tıklanabilir ad) · <code>{ad}</code> · <code>{kullanici}</code> · "
    "<code>{id}</code> · <code>{grup}</code>"
)


@bot.message_handler(commands=["welcome"], func=lambda m: _is_group(m) and _for_me(m))
def cmd_welcome(m):
    if not can_use(m):
        return _deny(m)
    _ensure_group(m.chat)
    arg = _args(m)
    rep = getattr(m, "reply_to_message", None)
    if arg.lower() in ("off", "kapat", "kapa", "0"):
        db.set_group_welcome(m.chat.id, False)
        return _reply(m, "🔕 <b>Hoş geldin mesajı kapatıldı.</b>")
    html_text, _ = _welcome_source(m)
    if not html_text:
        g = db.get_group(m.chat.id)
        state = "açık ✅" if g and g["welcome_on"] else "kapalı ❌"
        cur = f"\n\n<b>Durum:</b> {state}"
        if g and g["welcome_text"]:
            cur += f"\n<b>Mevcut mesaj:</b>\n{g['welcome_text']}"
        return _reply(m, WELCOME_HELP + cur, ttl=60)
    if len(html_text) > 3500:
        return _reply(m, "⚠️ Mesaj çok uzun (en fazla ~3500 karakter).")
    # Kaydetmeden önce önizle: geçersizse hiçbir şey bozulmaz
    try:
        preview = render_welcome(html_text, [m.from_user], m.chat)
        sent = bot.send_message(m.chat.id, "👁 <b>Önizleme:</b>\n\n" + preview, disable_web_page_preview=True)
        db.schedule_delete(m.chat.id, sent.message_id, 60)
    except Exception as e:
        log.warning("Hoş geldin mesajı önizlenemedi: %s", e)
        return _reply(m, "⚠️ Mesaj gönderilemedi, <b>kaydedilmedi</b>. Biçimi kontrol edip tekrar dene.")
    db.set_group_welcome(m.chat.id, True, html_text)
    _reply(m, "✅ <b>Hoş geldin mesajı kaydedildi ve açıldı.</b> Kapatmak için <code>/welcome off</code>")


# ----------------------------------------------------------------------------
# Servis mesajları: lock + welcome
# ----------------------------------------------------------------------------
@bot.message_handler(content_types=["new_chat_members"], func=_is_group)
def on_new_members(m):
    g = db.get_group(m.chat.id)
    if g and g["lock_on"]:
        _delete(m.chat.id, m.message_id)
    if not g or not g["welcome_on"] or not g["welcome_text"]:
        return
    me = _bot_id()
    people = [u for u in (m.new_chat_members or []) if not u.is_bot and u.id != me]
    if not people:
        return
    try:
        bot.send_message(m.chat.id, render_welcome(g["welcome_text"], people, m.chat), disable_web_page_preview=True)
    except Exception:
        log.exception("Hoş geldin mesajı gönderilemedi (grup %s)", m.chat.id)


@bot.message_handler(content_types=[t for t in LOCK_TYPES if t != "new_chat_members"], func=_is_group)
def on_service(m):
    if _lock_on(m.chat.id):
        _delete(m.chat.id, m.message_id)
