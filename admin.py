"""Admin paneli: kullanıcı, kategori, coin, istatistik, başlangıç ayarı, duyuru."""
import math
import threading
import time

from telebot.apihelper import ApiTelegramException

import config
import database as db
import keyboards as kb
import premium_emoji as pe
from loader import bot
from sources import SRC_TYPES
from utils import (
    normalize_chat,
    clear_state,
    esc,
    fmt_time,
    fmt_tx,
    get_state,
    is_admin,
    is_owner,
    log,
    run_serialized,
    safe_answer,
    safe_edit,
    send_media,
    send_start_screen,
    set_state,
)

CUR = config.CURRENCY_NAME
ADMIN_HOME_TEXT = "🛡 <b>Admin Paneli</b>\n\nYönetmek istediğin bölümü seç 👇"
MEDIA_LABELS = {"photo": "📷 Fotoğraf", "video_long": "🎥 Uzun Video", "video_short": "📱 Kısa Video", "video": "🎬 Video", "album_long": "🎥 Uzun Albüm", "album_short": "📱 Kısa Albüm", "album": "🗂 Albüm", "animation": "🎞 GIF", "document": "📄 Dosya", "link": "🔗 Link", "": "❌ Yok"}

ROUTES = {}


def route(name):
    def deco(fn):
        ROUTES[name] = fn
        return fn

    return deco


def _edit(call, text, markup=None):
    safe_edit(call.message, text, markup)


def _send(chat_id, text, markup=None):
    return bot.send_message(chat_id, text, reply_markup=markup)


def _extract_media(m):
    if m.content_type == "photo":
        return "photo", m.photo[-1].file_id
    if m.content_type == "video":
        return "video", m.video.file_id
    if m.content_type == "animation":
        return "animation", m.animation.file_id
    if m.content_type == "document":
        return "document", m.document.file_id
    return None, None


def _fmt_dur(sec):
    sec = int(sec or 0)
    return f"{sec // 60}:{sec % 60:02d}"


def _pe_ok_hint():
    return "\n<i>💡 Premium emoji gönderirsen en başta ikon olarak korunur.</i>"


# ----------------------------------------------------------------------------
# Giriş noktaları
# ----------------------------------------------------------------------------
@bot.message_handler(commands=["admin"])
def cmd_admin(message):
    uid = message.from_user.id
    if message.chat.type != "private" or not is_admin(uid):
        return
    clear_state(uid)
    _send(message.chat.id, ADMIN_HOME_TEXT, kb.admin_home())


# Veri değiştiren / geri alınamaz işlemler: hızlı tıklamada ASLA atlanmaz (yalnızca gezinme atlanabilir)
NEVER_SKIP = {
    "admdelok", "uban", "uunban", "catdelok", "mdelok", "smediarm", "jbdok", "sendmode", "srcdel",
    "petoggle", "peauto", "bcsend", "scandumpoff", "albsave", "sset", "col", "cols", "pset", "scan", "peclearok", "jbd",
}


@bot.callback_query_handler(func=lambda c: bool(c.data) and c.data.startswith("adm:"))
def admin_router(call):
    uid = call.from_user.id
    if not is_admin(uid):
        safe_answer(call.id, "⛔ Bu alan sadece yöneticilere açıktır.", True)
        return
    parts = call.data.split(":")
    fn = ROUTES.get(parts[1]) if len(parts) > 1 else None
    if not fn:
        safe_answer(call.id)
        return

    def run():
        try:
            fn(call, parts[2:])
        except Exception:
            log.exception("Admin callback hatası: %s", call.data)
            safe_answer(call.id, "⚠️ Hata oluştu, logları kontrol et.", True)
            return
        safe_answer(call.id)

    # Aynı adminin tıklamaları sırayla işlenir; hızlı basışta eski gezinme tıklamaları atlanır.
    if not run_serialized(uid, run, skippable=parts[1] not in NEVER_SKIP):
        safe_answer(call.id)  # atlandı: yükleniyor göstergesini kapat


@route("home")
def r_home(call, a):
    clear_state(call.from_user.id)
    _edit(call, ADMIN_HOME_TEXT, kb.admin_home())


@route("cancel")
def r_cancel(call, a):
    r_home(call, a)


# ----------------------------------------------------------------------------
# İstatistikler
# ----------------------------------------------------------------------------
@route("stats")
def r_stats(call, a):
    s = db.get_stats()
    text = (
        "📊 <b>İstatistikler</b>\n\n"
        f"👥 Toplam kullanıcı: <b>{s['users']}</b>\n"
        f"🟢 Aktif kullanıcı ({config.ACTIVE_DAYS} gün): <b>{s['active']}</b>\n"
        f"🚫 Banlı kullanıcı: <b>{s['banned']}</b>\n"
        f"🎁 Toplam referans: <b>{s['referrals']}</b>\n"
        f"🪙 Dağıtılan {CUR}: <b>{s['distributed']}</b>\n"
        f"💸 Harcanan {CUR}: <b>{s['spent']}</b>\n"
        f"📂 Kategori sayısı: <b>{s['categories']}</b>\n"
        f"🎞 Toplam medya: <b>{s['media']}</b>"
    )
    _edit(call, text, kb.back_to("adm:home"))


# ----------------------------------------------------------------------------
# Admin yönetimi (yalnızca ana adminler ekleyip silebilir)
# ----------------------------------------------------------------------------
def admins_text(viewer):
    mains = "\n".join(f"• <code>{i}</code> 👑 ana admin" for i in sorted(config.ADMIN_IDS))
    extra = db.list_extra_admins()
    ex = "\n".join(
        f"• <code>{a['user_id']}</code> {('@' + esc(a['username'])) if a['username'] else esc(a['first_name'] or '')}"
        for a in extra
    ) or "Henüz eklenmiş admin yok."
    tail = "Silmek için bir admine dokun 👇" if is_owner(viewer) and extra else ""
    note = "" if is_owner(viewer) else "\n<i>Admin ekleme/silme yalnızca ana adminlere açıktır.</i>"
    return f"👮 <b>Adminler</b>\n\n{mains}\n\n<b>Eklenen adminler</b>\n{ex}\n\n{tail}{note}"


@route("admins")
def r_admins(call, a):
    clear_state(call.from_user.id)
    uid = call.from_user.id
    _edit(call, admins_text(uid), kb.admin_admins(db.list_extra_admins(), is_owner(uid)))


@route("admadd")
def r_admadd(call, a):
    if not is_owner(call.from_user.id):
        safe_answer(call.id, "⛔ Yalnızca ana adminler admin ekleyebilir.", True)
        return
    set_state(call.from_user.id, "adm_add")
    _edit(
        call,
        "➕ <b>Admin Ekle</b>\n\nYeni adminin <b>ID</b>'sini, <b>@kullanıcıadı</b>'nı gönder "
        "ya da ondan bir mesajı bana <b>ilet</b>.\n"
        "<i>@kullanıcıadı ile eklemek için kişi botu en az bir kez başlatmış olmalı; ID ile her zaman eklenir.</i>",
        kb.cancel("adm:admins"),
    )


@route("admdel")
def r_admdel(call, a):
    if not is_owner(call.from_user.id):
        safe_answer(call.id, "⛔ Yalnızca ana adminler admin silebilir.", True)
        return
    _edit(
        call,
        f"🗑 <code>{int(a[0])}</code> adminlikten çıkarılsın mı?",
        kb.confirm(f"adm:admdelok:{int(a[0])}", "adm:admins"),
    )


@route("admdelok")
def r_admdelok(call, a):
    if not is_owner(call.from_user.id):
        safe_answer(call.id, "⛔ Yalnızca ana adminler admin silebilir.", True)
        return
    uid = int(a[0])
    db.remove_extra_admin(uid)
    clear_state(uid)
    safe_answer(call.id, "🗑 Admin kaldırıldı.")
    r_admins(call, [])


def in_adm_add(m, st):
    me = m.from_user.id
    cancel = kb.cancel("adm:admins")
    if not is_owner(me):
        clear_state(me)
        return
    target = None
    fo = getattr(m, "forward_origin", None)
    if fo is not None and getattr(fo, "sender_user", None) is not None:
        target = fo.sender_user.id
    elif getattr(m, "forward_from", None) is not None:
        target = m.forward_from.id
    elif m.content_type == "text":
        u = db.find_user(m.text)
        if u:
            target = u["user_id"]
        else:
            q = (m.text or "").strip()
            if q.lstrip("-").isdigit() and 0 < int(q) <= db.MAX_SQL_INT:
                target = int(q)
    if target is None:
        _send(m.chat.id, "⚠️ Kullanıcı bulunamadı. Geçerli bir ID gönder, @kullanıcıadı yaz (botu başlatmış olmalı) ya da mesaj ilet.", cancel)
        return
    if is_owner(target):
        _send(m.chat.id, "ℹ️ Bu kişi zaten ana admin.", cancel)
        return
    if not db.add_extra_admin(target, me):
        _send(m.chat.id, "ℹ️ Bu kişi zaten admin.", cancel)
        return
    clear_state(me)
    try:
        bot.send_message(target, "🛡 <b>Sen artık bu botun yöneticisisin.</b>\n\nPanele girmek için /admin yaz.")
        note = "\n📨 Kişiye bildirim gönderildi."
    except Exception:
        note = "\n⚠️ Kişiye bildirim gönderilemedi (botu başlatmamış olabilir); botu başlatınca /admin yazabilir."
    _send(m.chat.id, f"✅ <code>{target}</code> admin olarak eklendi.{note}", kb.admin_admins(db.list_extra_admins(), True))


# ----------------------------------------------------------------------------
# Kullanıcı & Coin yönetimi
# ----------------------------------------------------------------------------
@route("users")
def r_users(call, a):
    clear_state(call.from_user.id)
    _edit(call, "👥 <b>Kullanıcı Yönetimi</b>\n\nBir işlem seç 👇", kb.admin_users())


@route("coin")
def r_coin(call, a):
    clear_state(call.from_user.id)
    _edit(call, f"🪙 <b>{CUR} Yönetimi</b>\n\nBir işlem seç 👇", kb.admin_coin())


ASK_TITLES = {
    "find": "🔍 Kullanıcı Bilgisi",
    "ban": "🚫 Kullanıcıyı Banla",
    "unban": "✅ Banı Kaldır",
    "add": f"➕ {CUR} Ekle",
    "rem": f"➖ {CUR} Sil",
    "bal": "💰 Bakiye Görüntüle",
    "hist": "📜 İşlem Geçmişi",
}
COIN_ACTIONS = ("add", "rem", "bal", "hist")


@route("ask")
def r_ask(call, a):
    nxt = a[0]
    back = "adm:coin" if nxt in COIN_ACTIONS else "adm:users"
    set_state(call.from_user.id, "ask_user", next=nxt, back=back)
    _edit(
        call,
        f"{ASK_TITLES[nxt]}\n\nKullanıcının <b>ID</b>'sini veya <b>@kullanıcıadı</b>'nı gönder:",
        kb.cancel(back),
    )


def user_card_text(u):
    st = db.referral_stats(u["user_id"])
    uname = f"@{esc(u['username'])}" if u["username"] else "—"
    return (
        "👤 <b>Kullanıcı Bilgisi</b>\n\n"
        f"🆔 ID: <code>{u['user_id']}</code>\n"
        f"📛 Ad: {esc(u['first_name'])}\n"
        f"🔗 Kullanıcı adı: {uname}\n"
        f"🪙 Bakiye: <b>{u['balance']} {CUR}</b>\n"
        f"✅ Üyelik doğrulaması: {'Evet' if u['verified'] else 'Hayır'}\n"
        f"🎁 Davet eden: {u['referred_by'] or '—'}\n"
        f"👥 Geçerli davet: {st['count']}\n"
        f"📅 Kayıt: {fmt_time(u['joined_at'])}\n"
        f"🕒 Son aktif: {fmt_time(u['last_active'])}\n"
        f"🚦 Durum: {'🚫 Banlı' if u['is_banned'] else '🟢 Aktif'}"
    )


def build_history(uid, page):
    total = db.count_transactions(uid)
    pages = max(1, math.ceil(total / config.HISTORY_PAGE_SIZE))
    page = min(max(page, 0), pages - 1)
    rows = db.list_transactions(uid, config.HISTORY_PAGE_SIZE, page * config.HISTORY_PAGE_SIZE)
    u = db.get_user(uid)
    lines = "\n".join(fmt_tx(r) for r in rows) if rows else "Henüz işlem yok."
    text = (
        f"📜 <b>İşlem Geçmişi</b> — <code>{uid}</code>\n"
        f"💰 Bakiye: <b>{u['balance'] if u else 0} {CUR}</b>\n\n{lines}"
    )
    return text, kb.history_markup(uid, page, pages)


def _show_card(call, uid):
    u = db.get_user(uid)
    if not u:
        safe_answer(call.id, "❌ Kullanıcı bulunamadı.", True)
        return
    _edit(call, user_card_text(u), kb.user_card(u))


@route("ucard")
def r_ucard(call, a):
    clear_state(call.from_user.id)
    _show_card(call, int(a[0]))


@route("uban")
def r_uban(call, a):
    uid = int(a[0])
    if is_admin(uid):
        safe_answer(call.id, "⛔ Yöneticiler banlanamaz.", True)
        return
    db.set_ban(uid, True, call.from_user.id)
    _show_card(call, uid)


@route("uunban")
def r_uunban(call, a):
    uid = int(a[0])
    db.set_ban(uid, False, call.from_user.id)
    _show_card(call, uid)


def _ask_amount(chat_or_call, admin_id, uid, mode, is_call):
    set_state(admin_id, "ask_amount", uid=uid, mode=mode)
    verb = "eklenecek" if mode == "add" else "silinecek"
    icon = "➕" if mode == "add" else "➖"
    text = f"{icon} <b>{CUR}</b>\n\n<code>{uid}</code> için kaç {CUR} {verb}? Sadece sayı gönder:"
    markup = kb.cancel(f"adm:ucard:{uid}")
    if is_call:
        _edit(chat_or_call, text, markup)
    else:
        _send(chat_or_call, text, markup)


@route("uadd")
def r_uadd(call, a):
    _ask_amount(call, call.from_user.id, int(a[0]), "add", True)


@route("urem")
def r_urem(call, a):
    _ask_amount(call, call.from_user.id, int(a[0]), "rem", True)


@route("uhist")
def r_uhist(call, a):
    text, markup = build_history(int(a[0]), int(a[1]) if len(a) > 1 else 0)
    _edit(call, text, markup)


def apply_user_action(chat_id, admin_id, nxt, u):
    uid = u["user_id"]
    if nxt == "find":
        _send(chat_id, user_card_text(u), kb.user_card(u))
    elif nxt in ("ban", "unban"):
        if nxt == "ban" and is_admin(uid):
            _send(chat_id, "⛔ Yöneticiler banlanamaz.", kb.back_to("adm:users"))
            return
        db.set_ban(uid, nxt == "ban", admin_id)
        u = db.get_user(uid)
        note = "🚫 Kullanıcı banlandı." if nxt == "ban" else "✅ Kullanıcının banı kaldırıldı."
        _send(chat_id, f"{note}\n\n{user_card_text(u)}", kb.user_card(u))
    elif nxt in ("add", "rem"):
        _ask_amount(chat_id, admin_id, uid, nxt, False)
    elif nxt == "bal":
        _send(
            chat_id,
            f"💰 <b>{esc(u['first_name'])}</b> (<code>{uid}</code>)\nBakiye: <b>{u['balance']} {CUR}</b>",
            kb.back_to("adm:coin"),
        )
    elif nxt == "hist":
        text, markup = build_history(uid, 0)
        _send(chat_id, text, markup)


# ----------------------------------------------------------------------------
# Kategori yönetimi
# ----------------------------------------------------------------------------
@route("cats")
def r_cats(call, a):
    clear_state(call.from_user.id)
    cats = db.list_categories()
    text = "📂 <b>Kategori Yönetimi</b>\n\n" + (
        "Düzenlemek için bir kategori seç 👇" if cats else "Henüz kategori yok. Yeni bir tane oluştur 👇"
    )
    _edit(call, text, kb.admin_cats(cats))


def _cat_view_text(cat):
    counts = db.type_counts(cat["id"])
    prices = db.get_prices(cat["id"])
    lines = [
        f"{kb.TYPE_LABELS[t]}: <b>{counts[t]}</b> içerik • {kb.price_label(prices[t])}"
        for t in db.FILE_TYPES
        if counts.get(t)
    ]
    body = "\n".join(lines) if lines else "Henüz içerik yok."
    srcs = db.list_sources(cat["id"])
    if srcs:
        body += "\n\n📡 Kaynak: " + ", ".join(esc(x["title"] or x["chat_id"]) for x in srcs)
    return (
        f"{kb.cat_head(cat)} <b>{esc(cat['name'])}</b>\n\n{body}\n\n"
        f"🆔 Kategori ID: <code>{cat['id']}</code>"
    )


@route("cat")
def r_cat(call, a):
    clear_state(call.from_user.id)
    cat = db.get_category(int(a[0]))
    if not cat:
        safe_answer(call.id, "❌ Kategori bulunamadı.", True)
        return
    _edit(call, _cat_view_text(cat), kb.admin_cat_view(cat["id"]))


@route("catnew")
def r_catnew(call, a):
    set_state(call.from_user.id, "cat_new")
    _edit(call, "➕ <b>Yeni Kategori</b>\n\nKategori adını gönder (en fazla 40 karakter).\n"
        "✨ Başına <b>premium emoji</b> koyarsan kategori butonunda ve başlığında en başta aynen görünür.", kb.cancel("adm:cats"))


@route("catren")
def r_catren(call, a):
    cid = int(a[0])
    set_state(call.from_user.id, "cat_rename", cat=cid)
    _edit(call, "✏️ <b>Kategori Adı</b>\n\nYeni adı gönder. Premium emoji eklersen kategori emojisi o olur "
        "(eklemezsen mevcut emoji korunur):", kb.cancel(f"adm:cat:{cid}"))


@route("catdel")
def r_catdel(call, a):
    cat = db.get_category(int(a[0]))
    if not cat:
        safe_answer(call.id, "❌ Kategori bulunamadı.", True)
        return
    _edit(
        call,
        f"🗑 <b>{esc(cat['name'])}</b> kategorisi ve içindeki <b>{db.count_media(cat['id'])}</b> medya "
        "silinecek. Emin misin?",
        kb.confirm(f"adm:catdelok:{cat['id']}", f"adm:cat:{cat['id']}"),
    )


@route("catdelok")
def r_catdelok(call, a):
    db.delete_category(int(a[0]))
    safe_answer(call.id, "🗑 Kategori silindi.")
    r_cats(call, [])


@route("madd")
def r_madd(call, a):
    cid = int(a[0])
    set_state(call.from_user.id, "media_wait", cat=cid)
    _edit(
        call,
        "➕ <b>Medya / Link Ekle</b>\n\n"
        "• Fotoğraf, video, GIF veya dosya gönder\n"
        "• Ya da <b>link</b> yapıştır (Instagram vb.). Her satıra bir link yazarak "
        "birden çok linki tek mesajda ekleyebilirsin.\n\n"
        "Arka arkaya istediğin kadar gönderebilirsin. Bitince <b>✅ Bitti</b>'ye bas.\n"
        "💎 Fiyatı kategori ekranındaki <b>Fiyatları Ayarla</b>'dan türe göre belirlersin.",
        kb.done(f"adm:cat:{cid}"),
    )


# ----------------------------------------------------------------------------
# Elle albüm kurma: admin medyaları seçer, "Kaydet" der, bot tek albüm yapar
# ----------------------------------------------------------------------------
ALBUM_MAX = 10


def _album_build_text(items):
    kinds = {}
    for it in items:
        kinds[it["ftype"]] = kinds.get(it["ftype"], 0) + 1
    lst = ", ".join(f"{MEDIA_LABELS[t]} ×{c}" for t, c in kinds.items()) or "—"
    return (
        "🗂 <b>Albüm Oluştur</b>\n\n"
        "Albüme koyacağın <b>foto / video / dosya</b>'ları sırayla gönder (2-%d adet). "
        "Kanaldan iletebilir ya da bir albümü tek seferde gönderebilirsin.\n"
        "<i>Dosyalar yalnızca dosyalarla, foto ve video birlikte albüm olur.</i>\n\n"
        "📦 Eklenen: <b>%d</b> • %s\n\n"
        "Bitince <b>✅ Albümü Kaydet</b>'e bas." % (ALBUM_MAX, len(items), lst)
    )


@route("albnew")
def r_albnew(call, a):
    cid = int(a[0])
    set_state(call.from_user.id, "album_build", cat=cid, items=[])
    _edit(call, _album_build_text([]), kb.album_build(cid, 0))


@route("albundo")
def r_albundo(call, a):
    st = get_state(call.from_user.id)
    if not st or st["action"] != "album_build":
        safe_answer(call.id, "⚠️ Aktif albüm yok.", True)
        return
    if st["data"]["items"]:
        st["data"]["items"].pop()
    cid = st["data"]["cat"]
    _edit(call, _album_build_text(st["data"]["items"]), kb.album_build(cid, len(st["data"]["items"])))


@route("albsave")
def r_albsave(call, a):
    st = get_state(call.from_user.id)
    if not st or st["action"] != "album_build":
        safe_answer(call.id, "⚠️ Aktif albüm yok.", True)
        return
    cid, items = st["data"]["cat"], st["data"]["items"]
    if len(items) < 2:
        safe_answer(call.id, "⚠️ Albüm için en az 2 medya ekle.", True)
        return
    aid = db.create_manual_album(cid, items)
    if not aid:
        safe_answer(call.id, "⚠️ Albüm oluşturulamadı.", True)
        return
    clear_state(call.from_user.id)
    album = db.get_media(aid)
    cat = db.get_category(cid)
    _edit(
        call,
        f"✅ <b>Albüm oluşturuldu</b> • {MEDIA_LABELS[album['file_type']]} • {len(items)} öğe\n\n" + _cat_view_text(cat),
        kb.admin_cat_view(cid),
    )


def in_album_build(m, st):
    d = st["data"]
    cid = d["cat"]
    markup = lambda: kb.album_build(cid, len(d["items"]))  # noqa: E731
    ftype, fid = _extract_media(m)
    if ftype not in ("photo", "video", "document"):
        _send(m.chat.id, "⚠️ Albüme yalnızca fotoğraf, video veya dosya eklenebilir.", markup())
        return
    if len(d["items"]) >= ALBUM_MAX:
        _send(m.chat.id, f"⚠️ Albüm en fazla {ALBUM_MAX} öğe olabilir. <b>Albümü Kaydet</b>'e bas.", markup())
        return
    dur = None
    if ftype == "video":
        dur = getattr(m.video, "duration", None)
        ftype = db.classify_video(dur)
    d["items"].append({"ftype": ftype, "file_id": fid, "duration": dur, "title": (m.caption or "").strip()[:60]})
    # 10 öğelik albüm tek seferde gelirse 10 mesaj atmamak için: sessizlik (1 sn) olunca TEK durum mesajı
    old = d.get("timer")
    if old is not None:
        old.cancel()
    chat = m.chat.id
    t = threading.Timer(1.0, lambda: _send(chat, _album_build_text(d["items"]), markup()))
    t.daemon = True
    d["timer"] = t
    t.start()


def _prices_text(cat):
    counts = db.type_counts(cat["id"])
    prices = db.get_prices(cat["id"])
    lines = "\n".join(
        f"{kb.TYPE_LABELS[t]}: <b>{kb.price_label(prices[t])}</b> ({counts.get(t, 0)} içerik)"
        for t in db.FILE_TYPES
    )
    return (
        f"💎 <b>{esc(cat['name'])}</b> — Fiyatlar\n\n{lines}\n\n"
        "Kullanıcı o türden rastgele içerik aldığında bu fiyat düşer.\n"
        "Değiştirmek istediğin türe dokun 👇"
    )


@route("prices")
def r_prices(call, a):
    clear_state(call.from_user.id)
    cat = db.get_category(int(a[0]))
    if not cat:
        safe_answer(call.id, "❌ Kategori bulunamadı.", True)
        return
    _edit(call, _prices_text(cat), kb.admin_prices(cat["id"], db.get_prices(cat["id"]), db.type_counts(cat["id"])))


@route("pset")
def r_pset(call, a):
    cid, ftype = int(a[0]), a[1]
    if ftype not in db.FILE_TYPES:
        return
    cat = db.get_category(cid)
    if not cat:
        safe_answer(call.id, "❌ Kategori bulunamadı.", True)
        return
    set_state(call.from_user.id, "price_wait", cat=cid, ftype=ftype)
    _edit(
        call,
        f"💎 <b>{esc(cat['name'])}</b> • {kb.TYPE_LABELS[ftype]}\n\n"
        f"Yeni fiyatı gönder ({CUR}, ücretsiz için 0):",
        kb.cancel(f"adm:prices:{cid}"),
    )


@route("mlist")
def r_mlist(call, a):
    cid, page = int(a[0]), int(a[1]) if len(a) > 1 else 0
    cat = db.get_category(cid)
    if not cat:
        safe_answer(call.id, "❌ Kategori bulunamadı.", True)
        return
    total = db.count_media(cid)
    pages = max(1, math.ceil(total / config.PAGE_SIZE))
    page = min(max(page, 0), pages - 1)
    items = db.list_media(cid, config.PAGE_SIZE, page * config.PAGE_SIZE)
    if items:
        lines = "\n".join(
            f"#{m['id']} • {MEDIA_LABELS.get(m['file_type'], '')} • {esc(m['title']) or '—'}"
            for m in items
        )
        text = f"🎞 <b>{esc(cat['name'])}</b> — {total} medya\n\n{lines}\n\nSilmek için butona dokun 👇"
    else:
        text = f"🎞 <b>{esc(cat['name'])}</b>\n\nBu kategoride medya yok."
    _edit(call, text, kb.admin_media_list(cid, items, page, pages))


@route("mdel")
def r_mdel(call, a):
    m = db.get_media(int(a[0]))
    if not m:
        safe_answer(call.id, "❌ Medya bulunamadı.", True)
        return
    _edit(
        call,
        f"🗑 <b>#{m['id']} {esc(m['title'])}</b> silinsin mi?",
        kb.confirm(f"adm:mdelok:{m['id']}", f"adm:mlist:{m['category_id']}:0"),
    )


@route("mdelok")
def r_mdelok(call, a):
    m = db.get_media(int(a[0]))
    if m:
        db.delete_media(m["id"])
        safe_answer(call.id, "🗑 Medya silindi.")
        r_mlist(call, [str(m["category_id"]), "0"])


# ----------------------------------------------------------------------------
# Başlangıç ayarları
# ----------------------------------------------------------------------------
def _btn_title(b):
    """Zorunlu buton yazısı (premium emoji varsa normal karşılığıyla)."""
    return f"{b['emoji_char']} {b['title']}".strip() if b["emoji_char"] else b["title"]


def start_panel_text():
    mtype = db.get_setting("start_media_type")
    text = db.get_setting("start_text")
    preview = text if len(text) < 160 else text[:157] + "..."
    lines = [
        "🎬 <b>Başlangıç Ayarları</b>\n",
        f"🖼 Medya: <b>{MEDIA_LABELS.get(mtype, '❌ Yok')}</b>",
        f"📝 Mesaj: <i>{esc(preview)}</i>\n",
    ]
    chans = db.get_channels()
    lines.append(f"🔘 <b>Zorunlu giriş butonları:</b> {len(chans)}")
    for b in chans:
        lines.append(f"   • {esc(_btn_title(b))} — {kb.COLOR_LABELS[b['color']]}")
    ck = db.get_setting("check_btn_emoji_char")
    ck_text = f"{ck} {db.get_setting('check_btn_text')}".strip() if ck else db.get_setting("check_btn_text")
    lines.append(f"\n✅ Kontrol butonu: {esc(ck_text)} — {kb.COLOR_LABELS[kb.get_color('check')]}")
    return "\n".join(lines)


@route("start")
def r_start(call, a):
    clear_state(call.from_user.id)
    _edit(call, start_panel_text(), kb.admin_start())


@route("smedia")
def r_smedia(call, a):
    set_state(call.from_user.id, "start_media")
    _edit(call, "🖼 <b>Başlangıç Medyası</b>\n\nFotoğraf, video veya GIF gönder:", kb.cancel("adm:start"))


@route("smediarm")
def r_smediarm(call, a):
    db.set_setting("start_media_type", "")
    db.set_setting("start_media_id", "")
    safe_answer(call.id, "🗑 Medya kaldırıldı.")
    r_start(call, a)


@route("stext")
def r_stext(call, a):
    set_state(call.from_user.id, "start_text")
    _edit(
        call,
        "📝 <b>Başlangıç Mesajı</b>\n\nYeni mesajı gönder. Kalın/italik gibi biçimlendirmeler korunur.\n"
        "(Medya varsa en fazla 1024 karakter)",
        kb.cancel("adm:start"),
    )


# ---- Zorunlu giriş butonları ----
def jb_list_text():
    chans = db.get_channels()
    if chans:
        body = "\n".join(
            f"• <b>{esc(_btn_title(b))}</b> — {kb.COLOR_LABELS[b['color']]}\n"
            f"   🔗 {esc(b['url'])}\n   🆔 Kontrol: <code>{esc(b['chat'] or 'yok (yalnızca link)')}</code>"
            for b in chans
        )
    else:
        body = "Henüz zorunlu buton yok. Kullanıcılar kanal/grup katılımı olmadan devam eder."
    return (
        "🔘 <b>Zorunlu Giriş Butonları</b>\n\n"
        f"{body}\n\n"
        f"Kullanıcı bu butonların <b>hepsine</b> katılmadan botu kullanamaz (en fazla {db.MAX_JOIN_BUTTONS} buton).\n"
        "Yeni eklediğin buton, daha önce doğrulanmış kullanıcılar için de hemen zorunlu olur.\n"
        "Düzenlemek / renk vermek / silmek için bir butona dokun 👇"
    )


@route("jb")
def r_jb(call, a):
    clear_state(call.from_user.id)
    _edit(call, jb_list_text(), kb.admin_join_list(db.get_channels()))


def jb_view_text(b):
    return (
        f"🔘 <b>{esc(_btn_title(b))}</b>\n\n"
        f"🎨 Renk: <b>{kb.COLOR_LABELS[b['color']]}</b>\n"
        f"🔗 Bağlantı: {esc(b['url'])}\n"
        f"🆔 Kontrol: <code>{esc(b['chat'] or 'yok (yalnızca link)')}</code>"
    )


@route("jbv")
def r_jbv(call, a):
    clear_state(call.from_user.id)
    b = db.get_join_button(int(a[0]))
    if not b:
        safe_answer(call.id, "❌ Buton bulunamadı.", True)
        return
    _edit(call, jb_view_text(b), kb.admin_join_view(b["id"]))


@route("jbnew")
def r_jbnew(call, a):
    if db.count_join_buttons() >= db.MAX_JOIN_BUTTONS:
        safe_answer(call.id, f"⚠️ En fazla {db.MAX_JOIN_BUTTONS} buton eklenebilir.", True)
        return
    set_state(call.from_user.id, "jb_edit", id=0, step="title")
    _edit(
        call,
        "➕ <b>Yeni Zorunlu Buton</b>\n\n(1/3) Buton yazısını gönder.\n"
        "✨ Başına premium emoji koyarsan butonda en başta ikon olarak görünür." ,
        kb.cancel("adm:jb"),
    )


@route("jbe")
def r_jbe(call, a):
    bid = int(a[0])
    if not db.get_join_button(bid):
        safe_answer(call.id, "❌ Buton bulunamadı.", True)
        return
    set_state(call.from_user.id, "jb_edit", id=bid, step="title")
    _edit(
        call,
        "✏️ <b>Butonu Düzenle</b>\n\n(1/3) Yeni buton yazısını gönder.\n"
        "✨ Premium emoji koyarsan butonda en başta ikon olarak görünür.",
        kb.cancel(f"adm:jbv:{bid}"),
    )


@route("jbd")
def r_jbd(call, a):
    b = db.get_join_button(int(a[0]))
    if not b:
        safe_answer(call.id, "❌ Buton bulunamadı.", True)
        return
    _edit(
        call,
        f"🗑 <b>{esc(_btn_title(b))}</b> butonu silinsin mi?\nKullanıcılar artık bu kanala/gruba katılmak zorunda kalmaz.",
        kb.confirm(f"adm:jbdok:{b['id']}", f"adm:jbv:{b['id']}"),
    )


@route("jbdok")
def r_jbdok(call, a):
    db.delete_join_button(int(a[0]))
    safe_answer(call.id, "🗑 Buton silindi.")
    r_jb(call, [])


@route("scheck")
def r_scheck(call, a):
    set_state(call.from_user.id, "check_text")
    _edit(
        call,
        "✏️ <b>Kontrol Butonu</b>\n\nYeni buton yazısını gönder.\n"
        "✨ Başına premium emoji koyarsan butonda en başta ikon olarak görünür.",
        kb.cancel("adm:start"),
    )


# ---- Buton renkleri ----
def _color_target(group):
    """group -> (başlık, mevcut renk, geri callback, kaydet fonksiyonu) ya da None."""
    if group.startswith("jb") and group[2:].isdigit():
        b = db.get_join_button(int(group[2:]))
        if not b:
            return None
        return (
            f"🎨 <b>{esc(_btn_title(b))}</b> — Buton Rengi",
            b["color"],
            f"adm:jbv:{b['id']}",
            lambda c: db.set_join_color(b["id"], c),
        )
    if group in kb.COLOR_GROUPS:
        back = "adm:start" if group == "check" else "adm:colors"
        return (
            f"🎨 <b>{kb.COLOR_GROUPS[group]}</b> — Buton Rengi",
            kb.get_color(group),
            back,
            lambda c: db.set_setting(f"color_{group}", c),
        )
    return None


@route("colors")
def r_colors(call, a):
    clear_state(call.from_user.id)
    _edit(
        call,
        "🎨 <b>Buton Renkleri</b>\n\nBir buton grubunun rengini seç 👇\n"
        "<i>Renkler Telegram'ın güncel sürümünde görünür; eski uygulamalarda butonlar gri kalır.</i>",
        kb.admin_colors(),
    )


@route("col")
def r_col(call, a):
    t = _color_target(a[0])
    if not t:
        safe_answer(call.id, "❌ Bulunamadı.", True)
        return
    title, cur, back, _ = t
    _edit(call, f"{title}\n\nBir renk seç 👇", kb.admin_color_picker(a[0], cur, back))


@route("cols")
def r_cols(call, a):
    group, color = a[0], ("" if a[1] == "none" else a[1])
    t = _color_target(group)
    if not t or color not in kb.COLOR_LABELS:
        safe_answer(call.id, "❌ Geçersiz seçim.", True)
        return
    t[3](color)
    safe_answer(call.id, f"✅ {kb.COLOR_LABELS[color]}")
    r_col(call, [group])


@route("spreview")
def r_spreview(call, a):
    send_start_screen(call.message.chat.id)
    _send(call.message.chat.id, "👆 Başlangıç ekranı önizlemesi", kb.back_to("adm:start"))


# ----------------------------------------------------------------------------
# Genel ayarlar (hoş geldin coin'i, davet ödülü)
# ----------------------------------------------------------------------------
SETTING_KEYS = {
    "welcome": ("start_balance", "🎁 Hoş Geldin Coin'i"),
    "ref": ("referral_reward", "👥 Davet Başına Coin"),
    "freevid": (
        "free_videos",
        "🎬 Ücretsiz Video Hakkı\n<i>Kullanıcı bu kadar video aldıktan sonra kanal/gruplara katılmak zorunda kalır "
        "(hangi kategori olduğu fark etmez). 0 = baştan zorunlu. Örn: 2</i>",
    ),
    "vshort": ("video_short_max", "📱 Kısa Video Sınırı (saniye)\n<i>Bu süre ve altındaki videolar «Kısa Video» olur. Örn: 60</i>"),
    "vlong": ("video_long_min", "🎥 Uzun Video Sınırı (saniye)\n<i>Bu süre ve üstündeki videolar «Uzun Video» olur. Örn: 180</i>"),
}


def settings_text():
    short_max, long_min = db.get_video_limits()
    return (
        "⚙️ <b>Ayarlar</b>\n\n"
        f"📱 Kısa video: <b>{short_max} sn ve altı</b>\n"
        f"🎥 Uzun video: <b>{long_min} sn ve üstü</b>\n"
        "   <i>(Aradaki süreler ve eski videolar «🎬 Video» altında kalır. 0 = o tür kapalı)</i>\n"
        f"🎁 Hoş geldin coin'i: <b>{db.get_start_balance()} {CUR}</b>\n"
        "   <i>(Yeni kullanıcıya ilk /start'ta 1 kez verilir)</i>\n"
        f"🎬 Ücretsiz video hakkı: <b>{db.get_free_videos()}</b>\n"
        "   <i>(Bu kadar video aldıktan sonra kanal/gruplara katılmak zorunlu. 0 = baştan zorunlu)</i>\n"
        f"👥 Davet başına: <b>{db.get_referral_reward()} {CUR}</b>\n"
        "   <i>(Davet edilen kişi kanallara katılıp üyeliğini doğrulayınca davet edene verilir)</i>\n"
        f"📨 Kanal/grup içeriği gönderimi: <b>{'İlet' if db.get_setting('send_mode', 'copy') == 'forward' else 'Kopya'}</b>\n"
        "   <i>(Kopya: kaynağın adı görünmez • İlet: \"şu kanaldan iletildi\" yazar)</i>"
    )


@route("settings")
def r_settings(call, a):
    clear_state(call.from_user.id)
    _edit(call, settings_text(), kb.admin_settings(db.get_setting("send_mode", "copy")))


@route("sendmode")
def r_sendmode(call, a):
    db.set_setting("send_mode", "forward" if db.get_setting("send_mode", "copy") == "copy" else "copy")
    r_settings(call, a)


@route("sset")
def r_sset(call, a):
    key = a[0]
    if key not in SETTING_KEYS:
        return
    set_state(call.from_user.id, "set_num", key=key)
    _edit(call, f"{SETTING_KEYS[key][1]}\n\nYeni değeri gönder (sadece sayı, 0 = kapalı):", kb.cancel("adm:settings"))


# ----------------------------------------------------------------------------
# Kaynak kanal / grup (rastgele havuz)
# ----------------------------------------------------------------------------
_bot_id = None
_scan_running = threading.Event()


def _my_id():
    global _bot_id
    if _bot_id is None:
        _bot_id = bot.get_me().id
    return _bot_id


def _sources_text(cat):
    srcs = db.list_sources(cat["id"])
    lines = "\n".join(f"• {esc(x['title'] or '—')} <code>{x['chat_id']}</code>" for x in srcs) or "Henüz kaynak yok."
    return (
        f"📡 <b>{esc(cat['name'])}</b> — Kaynak Kanal / Grup\n\n{lines}\n\n"
        "Botu kanala/gruba <b>yönetici</b> olarak ekle ve buradan bağla.\n"
        "• Bağlandıktan sonra atılan video/foto/GIF/dosyalar <b>otomatik</b> havuza girer.\n"
        "• Eskiler için <b>🔎 Tara</b>'ya bas.\n"
        "Kullanıcı o türe basınca havuzdan rastgele biri gider; aynı içerik kişiye 1 kez."
    )


@route("src")
def r_src(call, a):
    clear_state(call.from_user.id)
    cat = db.get_category(int(a[0]))
    if not cat:
        safe_answer(call.id, "❌ Kategori bulunamadı.", True)
        return
    _edit(call, _sources_text(cat), kb.admin_sources(cat["id"], db.list_sources(cat["id"])))


@route("srcadd")
def r_srcadd(call, a):
    cid = int(a[0])
    set_state(call.from_user.id, "src_add", cat=cid)
    _edit(
        call,
        "➕ <b>Kaynak Ekle</b>\n\nŞunlardan birini yap:\n"
        "• Kanaldan/gruptan bir mesajı bana <b>ilet</b>\n"
        "• veya <b>@kullaniciadi</b> / <code>-100...</code> ID gönder\n\n"
        "⚠️ Bot o kanalda/grupta <b>yönetici</b> olmalı.",
        kb.cancel(f"adm:src:{cid}"),
    )


@route("srcdel")
def r_srcdel(call, a):
    db.remove_source(int(a[1]))
    safe_answer(call.id, "🗑 Kaynak kaldırıldı (havuzdaki içerikler kalır).")
    r_src(call, [a[0]])


def in_src_add(m, st):
    cid = st["data"]["cat"]
    cancel = kb.cancel(f"adm:src:{cid}")
    target = None
    fo = getattr(m, "forward_origin", None)
    if fo is not None and getattr(fo, "chat", None) is not None:
        target = fo.chat.id
    elif getattr(m, "forward_from_chat", None) is not None:
        target = m.forward_from_chat.id
    elif m.content_type == "text":
        target = normalize_chat(m.text)
    if target is None:
        _send(m.chat.id, "⚠️ Kanal/gruptan bir mesaj ilet veya @kullanıcıadı / -100... ID gönder.", cancel)
        return
    try:
        ch = bot.get_chat(target)
        me = bot.get_chat_member(ch.id, _my_id())
    except Exception as e:
        _send(m.chat.id, f"❌ Sohbete ulaşılamadı. Bot orada yönetici mi?\n<code>{esc(e)}</code>"[:900], cancel)
        return
    is_admin_here = me.status in ("administrator", "creator")
    if ch.type == "channel" and not is_admin_here:
        _send(m.chat.id, "❌ Bot kanalda <b>yönetici</b> değil. Yönetici yapıp tekrar dene.", cancel)
        return
    if ch.type in ("group", "supergroup") and me.status not in ("administrator", "creator", "member"):
        _send(m.chat.id, "❌ Bot bu grupta değil. Gruba ekleyip tekrar dene.", cancel)
        return
    if ch.type == "private":
        _send(m.chat.id, "⚠️ Bu bir kanal/grup değil.", cancel)
        return
    if not db.add_source(cid, ch.id, ch.title or str(ch.id)):
        _send(m.chat.id, "⚠️ Bu kanal/grup zaten başka bir kategoriye bağlı.", cancel)
        return
    clear_state(m.from_user.id)
    warn = ""
    if ch.type in ("group", "supergroup") and not is_admin_here:
        warn = "\n\n⚠️ Bot grupta yönetici değil; mesajları görmesi için yönetici yap (veya BotFather'dan gizlilik modunu kapat)."
    cat = db.get_category(cid)
    _send(
        m.chat.id,
        f"✅ <b>{esc(ch.title)}</b> bağlandı.{warn}\n\n" + _sources_text(cat),
        kb.admin_sources(cid, db.list_sources(cid)),
    )


def _run_scan(chat_id, progress_mid, cid, src, last, dump=None):
    """1..last arası mesajları sırayla iletip (admin sohbetine, sonra silerek) türünü okur ve havuza ekler."""
    found = seen = albums = 0
    dump = dump or chat_id  # mesajlar tarama kanalına iletilip silinir; yoksa admin sohbetine
    try:
        for mid in range(1, last + 1):
            if db.source_media_exists(cid, src, mid):
                seen += 1
                continue
            for _ in range(3):
                try:
                    fm = bot.forward_message(dump, src, mid, disable_notification=True)
                except ApiTelegramException as e:
                    if getattr(e, "error_code", 0) == 429:
                        params = (getattr(e, "result_json", None) or {}).get("parameters", {})
                        time.sleep(int(params.get("retry_after", 5)) + 1)
                        continue
                    break  # mesaj yok / silinmiş / iletilemiyor
                except Exception:
                    break
                try:
                    bot.delete_message(dump, fm.message_id)
                except Exception:
                    pass
                ftype, dur = fm.content_type, None
                if ftype == "video":  # süreye göre uzun / kısa / diğer
                    dur = getattr(fm.video, "duration", None)
                    ftype = db.classify_video(dur)
                gid = getattr(fm, "media_group_id", None)
                fo = getattr(fm, "forward_origin", None)  # orijinal gönderi saati (iletilen mesajın kendi saati değil)
                odate = getattr(fo, "date", None) or getattr(fm, "forward_date", None)
                if fm.content_type in SRC_TYPES:
                    if db.add_source_media(cid, ftype, src, mid, dur, gid, odate):
                        found += 1
                break
            time.sleep(0.35)
            if mid % 50 == 0:
                try:
                    bot.edit_message_text(
                        f"🔎 Taranıyor... {mid}/{last}\n✅ Bulunan yeni içerik: {found}", chat_id, progress_mid
                    )
                except Exception:
                    pass
        final = (
            "🔎 <b>Tarama Tamamlandı</b>\n\n"
            f"✅ Havuza eklenen yeni içerik: <b>{found}</b>\n"
            f"♻️ Zaten kayıtlı: <b>{seen}</b>\n\n"
            "<i>0 bulunduysa: kanal içerik korumalı (iletmeye kapalı) olabilir veya ID aralığı yanlıştır.</i>"
        )
        try:
            bot.edit_message_text(final, chat_id, progress_mid, reply_markup=kb.back_to(f"adm:src:{cid}"))
        except Exception:
            _send(chat_id, final, kb.back_to(f"adm:src:{cid}"))
    except Exception:
        log.exception("Tarama hatası")
        _send(chat_id, f"⚠️ Tarama sırasında hata oluştu. Bulunan: {found}")
    finally:
        _scan_running.clear()


def _scan_dump():
    v = db.get_setting("scan_chat", "")
    return int(v) if v.lstrip("-").isdigit() else None


def _scan_screen(cid, src):
    dump = _scan_dump()
    where = (
        f"✅ Tarama kanalı: <code>{dump}</code>\nMesajlar <b>orada</b> okunup silinir, sohbetine hiçbir şey düşmez."
        if dump
        else "⚠️ Tarama kanalı ayarlı değil: mesajlar <b>senin sohbetine</b> iletilip silinir (menüleri yavaşlatır). "
        "Aşağıdan boş, özel bir kanal ayarlaman önerilir."
    )
    return (
        "🔎 <b>Eski İçerikleri Tara</b>\n\n"
        "Kanal/gruptaki <b>en son mesajın ID'sini</b> gönder. (Son mesajın linkindeki son sayı: "
        "<code>t.me/kanal/<b>350</b></code> → 350). Link de yapıştırabilirsin.\n\n"
        "Bot 1'den o sayıya kadar tüm mesajlara bakar (yaklaşık saniyede 3 mesaj) ve video/foto/GIF/dosyaları havuza ekler. "
        "Telegram botlara kanal geçmişini okutmadığı için her mesaj tarama kanalına iletilip türüne bakılır ve hemen silinir.\n\n"
        + where
    ), kb.scan_menu(cid, src, bool(dump))


@route("scan")
def r_scan(call, a):
    cid, src = int(a[0]), int(a[1])
    if _scan_running.is_set():
        safe_answer(call.id, "⏳ Devam eden bir tarama var.", True)
        return
    set_state(call.from_user.id, "scan_last", cat=cid, src=src)
    _edit(call, *_scan_screen(cid, src))


@route("scandump")
def r_scandump(call, a):
    cid, src = int(a[0]), int(a[1])
    set_state(call.from_user.id, "scan_dump", cat=cid, src=src)
    _edit(
        call,
        "🗂 <b>Tarama Kanalı</b>\n\n"
        "1) Telegram'da <b>yeni, boş, özel bir kanal</b> aç (içine hiçbir şey atma).\n"
        "2) Botu o kanala <b>yönetici</b> yap (mesaj gönderme ve silme yetkisi açık).\n"
        "3) O kanaldan bir mesajı bana <b>ilet</b> veya <code>-100...</code> ID'sini gönder.",
        kb.cancel(f"adm:scan:{cid}:{src}"),
    )


@route("scandumpoff")
def r_scandumpoff(call, a):
    db.set_setting("scan_chat", "")
    r_scan(call, a)


def in_scan_dump(m, st):
    d = st["data"]
    cancel = kb.cancel(f"adm:scan:{d['cat']}:{d['src']}")
    target = None
    fo = getattr(m, "forward_origin", None)
    if fo is not None and getattr(fo, "chat", None) is not None:
        target = fo.chat.id
    elif getattr(m, "forward_from_chat", None) is not None:
        target = m.forward_from_chat.id
    elif m.content_type == "text":
        target = normalize_chat(m.text)
    if target is None:
        _send(m.chat.id, "⚠️ Tarama kanalından bir mesaj ilet veya -100... ID gönder.", cancel)
        return
    try:
        ch = bot.get_chat(target)
        me = bot.get_chat_member(ch.id, _my_id())
    except Exception as e:
        _send(m.chat.id, f"❌ Kanala ulaşılamadı. Bot orada yönetici mi?\n<code>{esc(e)}</code>"[:900], cancel)
        return
    if ch.type == "private" or me.status not in ("administrator", "creator"):
        _send(m.chat.id, "❌ Bot bu kanal/grupta <b>yönetici</b> olmalı.", cancel)
        return
    if db.get_source(ch.id):
        _send(m.chat.id, "⚠️ Bu sohbet bir kaynak olarak bağlı; tarama için boş ayrı bir kanal kullan.", cancel)
        return
    # Gerçek deneme: gönder + sil (yetki eksikse şimdi anlaşılır)
    try:
        t = bot.send_message(ch.id, "🔎 Tarama kanalı testi", disable_notification=True)
        bot.delete_message(ch.id, t.message_id)
    except Exception as e:
        _send(m.chat.id, f"❌ Bot kanalda mesaj gönderip silemiyor. Yetkileri kontrol et.\n<code>{esc(e)}</code>"[:900], cancel)
        return
    db.set_setting("scan_chat", str(ch.id))
    set_state(m.from_user.id, "scan_last", cat=d["cat"], src=d["src"])
    _send(m.chat.id, f"✅ Tarama kanalı ayarlandı: <b>{esc(ch.title)}</b>\n\n" + _scan_screen(d["cat"], d["src"])[0], _scan_screen(d["cat"], d["src"])[1])


def in_scan_last(m, st):
    d = st["data"]
    cancel = kb.cancel(f"adm:src:{d['cat']}")
    txt = (m.text or "").strip() if m.content_type == "text" else ""
    if "/" in txt:
        txt = txt.rstrip("/").split("/")[-1].split("?")[0]
    if not txt.isdigit() or not (1 <= int(txt) <= 20000):
        _send(m.chat.id, "⚠️ 1-20000 arası bir mesaj ID'si (veya mesaj linki) gönder.", cancel)
        return
    if _scan_running.is_set():
        _send(m.chat.id, "⏳ Devam eden bir tarama var.", cancel)
        return
    clear_state(m.from_user.id)
    last = int(txt)
    _scan_running.set()
    prog = _send(m.chat.id, f"🔎 Tarama başladı... 0/{last}")
    threading.Thread(
        target=_run_scan, args=(m.chat.id, prog.message_id, d["cat"], d["src"], last, _scan_dump()), daemon=True
    ).start()


# ----------------------------------------------------------------------------
# Premium emoji
# ----------------------------------------------------------------------------
def _pe_kb():
    return kb.admin_pe(db.get_setting("emoji_buttons", "1") == "1", pe.BUTTON_ICON_SUPPORTED, pe.autoconvert_enabled())


def pe_panel_text():
    mp = pe.get_map()
    sample = " ".join(mp) if mp else "—"
    return (
        "✨ <b>Premium Emoji</b>\n\n"
        "<b>Senin gönderdiğin premium emojiler korunur:</b> kategori eklerken/adını değiştirirken, "
        "zorunlu buton ve kontrol butonu yazısında premium emoji göndermen yeterli — en başta "
        "(butonda ikon, mesaj başlığında emoji olarak) aynen görünür. Normal emojiler <b>değiştirilmez</b>.\n\n"
        f"🔁 Otomatik çeviri: <b>{'AÇIK' if pe.autoconvert_enabled() else 'KAPALI'}</b>\n"
        "<i>Açarsan botun tüm yazılarındaki normal emojiler (aşağıda kayıtlı olanlar) premium sürümüyle değişir. "
        "Kapalıyken kayıtlı emojiler kullanılmaz.</i>\n"
        f"📋 Kayıtlı eşleşme: <b>{len(mp)}</b>  {sample}\n"
        f"🔘 Buton ikonları: <b>{'AÇIK' if db.get_setting('emoji_buttons', '1') == '1' else 'KAPALI'}</b>\n\n"
        "ℹ️ Premium emoji, bot sahibi Telegram Premium'a sahipse görünür; aksi halde normal emoji görünür. "
        "Başlangıç mesajı ve duyurulara yazdığın premium emoji zaten korunur."
    )


@route("pe")
def r_pe(call, a):
    clear_state(call.from_user.id)
    _edit(call, pe_panel_text(), _pe_kb())


@route("peadd")
def r_peadd(call, a):
    set_state(call.from_user.id, "pe_add")
    _edit(
        call,
        "✨ <b>Premium Emoji Ekle</b>\n\nOtomatik çeviri için eşleşecek premium emojileri içeren bir mesaj gönder "
        "(birden fazla emoji olabilir). Normal emojiler yok sayılır.\n"
        "<i>Not: Kategori/buton eklerken gönderdiğin premium emojiler için bu adıma gerek yok.</i>",
        kb.cancel("adm:pe"),
    )


@route("pelist")
def r_pelist(call, a):
    mp = pe.get_map()
    if not mp:
        safe_answer(call.id, "Kayıtlı premium emoji yok.", True)
        return
    lines = "\n".join(f"{k}  →  <code>{v}</code>" for k, v in mp.items())
    _edit(call, f"📋 <b>Kayıtlı Premium Emojiler</b>\n\n{lines}", kb.back_to("adm:pe"))


@route("peclear")
def r_peclear(call, a):
    _edit(call, "🗑 Kayıtlı tüm premium emoji eşleşmeleri silinsin mi?", kb.confirm("adm:peclearok", "adm:pe"))


@route("peclearok")
def r_peclearok(call, a):
    pe.save_map({})
    safe_answer(call.id, "🗑 Silindi.")
    r_pe(call, a)


@route("petoggle")
def r_petoggle(call, a):
    db.set_setting("emoji_buttons", "0" if db.get_setting("emoji_buttons", "1") == "1" else "1")
    r_pe(call, a)


@route("peauto")
def r_peauto(call, a):
    pe.set_autoconvert(not pe.autoconvert_enabled())
    r_pe(call, a)


# ----------------------------------------------------------------------------
# Duyuru
# ----------------------------------------------------------------------------
_bc_running = threading.Event()


@route("bc")
def r_bc(call, a):
    if _bc_running.is_set():
        safe_answer(call.id, "⏳ Devam eden bir duyuru var, bitmesini bekle.", True)
        return
    set_state(call.from_user.id, "bc_wait")
    _edit(
        call,
        "📢 <b>Toplu Duyuru</b>\n\nDuyuru içeriğini gönder:\n"
        "• Metin\n• Fotoğraf + açıklama\n• Video + açıklama\n• GIF + açıklama",
        kb.cancel("adm:home"),
    )


def _deliver(item, chat_id):
    if item["ctype"] == "text":
        return bot.send_message(chat_id, item["text"])
    return send_media(chat_id, item["ctype"], item["file_id"], item["text"] or None)


def _run_broadcast(admin_id, chat_id, progress_mid, item):
    ok = fail = 0
    try:
        ids = db.broadcast_targets()
        total = len(ids)
        for i, uid in enumerate(ids, 1):
            for _ in range(3):
                try:
                    _deliver(item, uid)
                    ok += 1
                    break
                except ApiTelegramException as e:
                    if getattr(e, "error_code", 0) == 429:
                        params = (getattr(e, "result_json", None) or {}).get("parameters", {})
                        time.sleep(int(params.get("retry_after", 5)) + 1)
                        continue
                    fail += 1
                    break
                except Exception:
                    fail += 1
                    break
            else:
                fail += 1
            time.sleep(config.BROADCAST_DELAY)
            if i % 25 == 0:
                try:
                    bot.edit_message_text(
                        f"📤 Gönderiliyor... {i}/{total}\n✅ {ok}   ❌ {fail}", chat_id, progress_mid
                    )
                except Exception:
                    pass
        db.log_broadcast(admin_id, item["ctype"], item["text"], total, ok, fail)
        final = (
            "📢 <b>Duyuru Tamamlandı</b>\n\n"
            f"👥 Toplam: <b>{total}</b>\n✅ Başarılı: <b>{ok}</b>\n❌ Başarısız: <b>{fail}</b>"
        )
        try:
            bot.edit_message_text(final, chat_id, progress_mid, reply_markup=kb.back_to("adm:home"))
        except Exception:
            _send(chat_id, final, kb.back_to("adm:home"))
    except Exception:
        log.exception("Duyuru hatası")
        _send(chat_id, f"⚠️ Duyuru sırasında hata oluştu. Başarılı: {ok}, başarısız: {fail}")
    finally:
        _bc_running.clear()


@route("bcsend")
def r_bcsend(call, a):
    uid = call.from_user.id
    st = get_state(uid)
    if not st or st["action"] != "bc_confirm":
        safe_answer(call.id, "⚠️ Gönderilecek duyuru bulunamadı.", True)
        return
    if _bc_running.is_set():
        safe_answer(call.id, "⏳ Devam eden bir duyuru var.", True)
        return
    item = st["data"]["item"]
    clear_state(uid)
    _bc_running.set()
    _edit(call, "📤 Duyuru gönderimi başladı...")
    threading.Thread(
        target=_run_broadcast,
        args=(uid, call.message.chat.id, call.message.message_id, item),
        daemon=True,
    ).start()


# ----------------------------------------------------------------------------
# Metin / medya girişi (state tabanlı)
# ----------------------------------------------------------------------------
def in_ask_user(m, st):
    d = st["data"]
    if m.content_type != "text":
        _send(m.chat.id, "⚠️ Lütfen kullanıcı ID'si veya @kullanıcıadı gönder.", kb.cancel(d["back"]))
        return
    u = db.find_user(m.text)
    if not u:
        _send(m.chat.id, "❌ Kullanıcı bulunamadı. Tekrar dene veya iptal et.", kb.cancel(d["back"]))
        return
    clear_state(m.from_user.id)
    apply_user_action(m.chat.id, m.from_user.id, d["next"], u)


def in_ask_amount(m, st):
    d = st["data"]
    cancel = kb.cancel(f"adm:ucard:{d['uid']}")
    txt = (m.text or "").strip() if m.content_type == "text" else ""
    if not txt.isdigit() or int(txt) <= 0 or int(txt) > 1_000_000_000:
        _send(m.chat.id, "⚠️ 1 ile 1.000.000.000 arasında bir sayı gönder.", cancel)
        return
    amount = int(txt)
    admin_id = m.from_user.id
    if d["mode"] == "add":
        status, bal = db.change_balance(d["uid"], amount, "admin_add", "Admin işlemi", admin_id)
    else:
        status, bal = db.change_balance(d["uid"], -amount, "admin_remove", "Admin işlemi", admin_id)
    if status == "insufficient":
        _send(m.chat.id, f"⚠️ Yetersiz bakiye. Kullanıcının bakiyesi: <b>{bal} {CUR}</b>. Daha küçük bir sayı gönder.", cancel)
        return
    if status == "overflow":
        _send(m.chat.id, f"⚠️ Bakiye üst sınırı aşılır (en fazla {db.MAX_BALANCE}). Daha küçük bir sayı gönder.", cancel)
        return
    clear_state(admin_id)
    if status != "ok":
        _send(m.chat.id, "❌ Kullanıcı bulunamadı.", kb.back_to("adm:coin"))
        return
    sign = "+" if d["mode"] == "add" else "-"
    u = db.get_user(d["uid"])
    _send(
        m.chat.id,
        f"✅ İşlem tamamlandı: <b>{sign}{amount} {CUR}</b>\n\n{user_card_text(u)}",
        kb.user_card(u),
    )
    try:  # kullanıcıya bildirim
        if d["mode"] == "add":
            msg = f"🪙 Hesabına <b>{amount} {CUR}</b> eklendi.\n💰 Yeni bakiyen: <b>{bal}</b>"
        else:
            msg = f"🪙 Hesabından <b>{amount} {CUR}</b> düşüldü.\n💰 Yeni bakiyen: <b>{bal}</b>"
        bot.send_message(d["uid"], msg, reply_markup=kb.nav())
    except Exception:
        pass


def in_cat_new(m, st):
    name, eid, ech = pe.split_emoji(m)
    if not name or len(name) > 40:
        _send(m.chat.id, "⚠️ Ad (emoji hariç) 1-40 karakter olmalı. Tekrar gönder:", kb.cancel("adm:cats"))
        return
    cid = db.add_category(name, eid, ech)
    if not cid:
        _send(m.chat.id, "⚠️ Bu isimde bir kategori zaten var. Başka bir ad gönder:", kb.cancel("adm:cats"))
        return
    clear_state(m.from_user.id)
    cat = db.get_category(cid)
    _send(m.chat.id, "✅ Kategori oluşturuldu.\n\n" + _cat_view_text(cat), kb.admin_cat_view(cid))


def in_cat_rename(m, st):
    cid = st["data"]["cat"]
    name, eid, ech = pe.split_emoji(m)
    if not name or len(name) > 40:
        _send(m.chat.id, "⚠️ Ad (emoji hariç) 1-40 karakter olmalı. Tekrar gönder:", kb.cancel(f"adm:cat:{cid}"))
        return
    if not db.rename_category(cid, name, eid, ech):
        _send(m.chat.id, "⚠️ Bu isim kullanılıyor. Başka bir ad gönder:", kb.cancel(f"adm:cat:{cid}"))
        return
    clear_state(m.from_user.id)
    cat = db.get_category(cid)
    _send(m.chat.id, "✅ Ad güncellendi.\n\n" + _cat_view_text(cat), kb.admin_cat_view(cid))


def _link_title(url):
    host = url.split("://", 1)[-1].split("/", 1)[0].lower()
    return (host[4:] if host.startswith("www.") else host)[:60]


def in_media_wait(m, st):
    """Toplu ekleme modu: admin 'Bitti'ye basana kadar gönderilen her şey eklenir."""
    cid = st["data"]["cat"]
    done = kb.done(f"adm:cat:{cid}")

    if m.content_type == "text":
        lines = [ln.strip() for ln in (m.text or "").splitlines() if ln.strip()]
        urls = [ln for ln in lines if ln.lower().startswith(("http://", "https://"))]
        if not urls:
            _send(m.chat.id, "⚠️ Geçerli link bulunamadı. Linkler http:// veya https:// ile başlamalı.", done)
            return
        added = dup = 0
        for u in dict.fromkeys(urls):  # aynı mesajdaki tekrarları da ele
            if db.link_exists(cid, u):
                dup += 1
            else:
                db.add_media(cid, _link_title(u), u, "link")
                added += 1
        msg = f"✅ <b>{added}</b> link eklendi."
        if dup:
            msg += f"\n♻️ {dup} link zaten kayıtlıydı, atlandı."
        skipped = len(lines) - len(urls)
        if skipped:
            msg += f"\n⚠️ {skipped} satır link olmadığı için yok sayıldı."
        _send(m.chat.id, msg + f"\n📦 Kategorideki link sayısı: <b>{db.type_counts(cid).get('link', 0)}</b>", done)
        return

    ftype, fid = _extract_media(m)
    if not ftype:
        _send(m.chat.id, "⚠️ Fotoğraf, video, GIF, dosya veya link gönder.", done)
        return
    title = (m.caption or "").strip()[:60]
    dur_note, dur = "", None
    if ftype == "video":  # süreye göre uzun / kısa / diğer
        dur = getattr(m.video, "duration", None)
        ftype = db.classify_video(dur)
        dur_note = f" • ⏱ {_fmt_dur(dur)}"
    mid = db.add_media(cid, title, fid, ftype, duration=dur)
    _send(
        m.chat.id,
        f"✅ Eklendi (#{mid}) • {MEDIA_LABELS[ftype]}{dur_note}\n"
        f"📦 Kategorideki {MEDIA_LABELS[ftype]} sayısı: <b>{db.type_counts(cid).get(ftype, 0)}</b>",
        done,
    )


def in_price_wait(m, st):
    d = st["data"]
    cancel = kb.cancel(f"adm:prices:{d['cat']}")
    txt = (m.text or "").strip() if m.content_type == "text" else ""
    if not txt.isdigit() or int(txt) > 1_000_000:
        _send(m.chat.id, "⚠️ 0 veya pozitif bir sayı gönder:", cancel)
        return
    db.set_price(d["cat"], d["ftype"], int(txt))
    clear_state(m.from_user.id)
    cat = db.get_category(d["cat"])
    _send(
        m.chat.id,
        f"✅ Fiyat güncellendi.\n\n{_prices_text(cat)}",
        kb.admin_prices(cat["id"], db.get_prices(cat["id"]), db.type_counts(cat["id"])),
    )


def in_set_num(m, st):
    key = st["data"]["key"]
    cancel = kb.cancel("adm:settings")
    txt = (m.text or "").strip() if m.content_type == "text" else ""
    if not txt.isdigit() or int(txt) > 1_000_000:
        _send(m.chat.id, "⚠️ 0 veya pozitif bir sayı gönder:", cancel)
        return
    db.set_setting(SETTING_KEYS[key][0], str(int(txt)))
    clear_state(m.from_user.id)
    _send(m.chat.id, "✅ Ayar güncellendi.\n\n" + settings_text(), kb.admin_settings(db.get_setting("send_mode", "copy")))


def in_pe_add(m, st):
    found = pe.extract_custom_emojis(m)
    if not found:
        _send(
            m.chat.id,
            "⚠️ Mesajda premium emoji bulamadım. Premium hesabınla premium bir emoji gönder.",
            kb.cancel("adm:pe"),
        )
        return
    mp = pe.get_map()
    mp.update(found)
    pe.save_map(mp)
    clear_state(m.from_user.id)
    _send(
        m.chat.id,
        f"✅ <b>{len(found)}</b> premium emoji kaydedildi: {' '.join(found)}\n\n" + pe_panel_text(),
        _pe_kb(),
    )


def in_start_media(m, st):
    ftype, fid = _extract_media(m)
    if ftype not in ("photo", "video", "animation"):
        _send(m.chat.id, "⚠️ Fotoğraf, video veya GIF gönder.", kb.cancel("adm:start"))
        return
    db.set_setting("start_media_type", ftype)
    db.set_setting("start_media_id", fid)
    clear_state(m.from_user.id)
    _send(m.chat.id, "✅ Başlangıç medyası güncellendi.\n\n" + start_panel_text(), kb.admin_start())


def in_start_text(m, st):
    if m.content_type != "text":
        _send(m.chat.id, "⚠️ Lütfen metin gönder.", kb.cancel("adm:start"))
        return
    limit = 1024 if db.get_setting("start_media_id") else 4000
    if len(m.html_text) > limit:
        _send(m.chat.id, f"⚠️ Mesaj çok uzun (en fazla {limit} karakter).", kb.cancel("adm:start"))
        return
    db.set_setting("start_text", m.html_text)
    clear_state(m.from_user.id)
    _send(m.chat.id, "✅ Başlangıç mesajı güncellendi.\n\n" + start_panel_text(), kb.admin_start())


def in_check_text(m, st):
    txt, eid, ech = pe.split_emoji(m)
    if not txt or len(txt) > 40:
        _send(m.chat.id, "⚠️ Yazı (emoji hariç) 1-40 karakter olmalı.", kb.cancel("adm:start"))
        return
    db.set_setting("check_btn_text", txt)
    if eid:  # premium emoji gönderildiyse ikon olarak kaydet; gönderilmediyse eski ikon kaldırılır
        db.set_setting("check_btn_emoji_id", eid)
        db.set_setting("check_btn_emoji_char", ech)
    else:
        db.set_setting("check_btn_emoji_id", "")
        db.set_setting("check_btn_emoji_char", "")
    clear_state(m.from_user.id)
    _send(m.chat.id, "✅ Kontrol butonu güncellendi.\n\n" + start_panel_text(), kb.admin_start())


def in_jb_edit(m, st):
    d = st["data"]
    bid, step = d["id"], d["step"]
    cancel = kb.cancel(f"adm:jbv:{bid}" if bid else "adm:jb")
    if m.content_type != "text" or not (m.text or "").strip():
        _send(m.chat.id, "⚠️ Lütfen metin gönder.", cancel)
        return
    uid = m.from_user.id
    if step == "title":
        title, eid, ech = pe.split_emoji(m)
        if not title or len(title) > 40:
            _send(m.chat.id, "⚠️ Yazı (emoji hariç) 1-40 karakter olmalı.", cancel)
            return
        set_state(uid, "jb_edit", id=bid, step="url", title=title, eid=eid, ech=ech)
        _send(m.chat.id, "🔘 (2/3) Bağlantıyı gönder (https://t.me/...):", cancel)
    elif step == "url":
        url = m.text.strip()
        if not url.startswith(("https://", "http://", "tg://")):
            _send(m.chat.id, "⚠️ Bağlantı https:// ile başlamalı.", cancel)
            return
        set_state(uid, "jb_edit", id=bid, step="chat", title=d["title"], eid=d["eid"], ech=d["ech"], url=url)
        _send(
            m.chat.id,
            "🔘 (3/3) Üyelik kontrolü için kanal/grup <b>@kullanıcıadı</b> veya sayısal <b>ID</b> (-100...) gönder.\n"
            "⚠️ Bot o kanalda yönetici olmalı.\n\n"
            "Üyelik kontrolü istemiyorsan (yalnızca link butonu) <code>-</code> gönder.",
            cancel,
        )
    else:
        raw = m.text.strip()
        if raw in ("-", "yok", "0"):
            chat = ""
        else:
            chat = raw
            if normalize_chat(raw) is None:
                _send(m.chat.id, "⚠️ Geçerli bir @kullanıcıadı veya -100... ID gönder (ya da <code>-</code>).", cancel)
                return
        if bid:
            if not db.update_join_button(bid, d["title"], d["url"], chat, d["eid"], d["ech"]):
                clear_state(uid)
                _send(m.chat.id, "❌ Buton bulunamadı.", kb.back_to("adm:jb"))
                return
            note = "✅ Buton güncellendi."
        else:
            bid = db.add_join_button(d["title"], d["url"], chat, d["eid"], d["ech"])
            if not bid:
                clear_state(uid)
                _send(m.chat.id, f"⚠️ En fazla {db.MAX_JOIN_BUTTONS} buton eklenebilir.", kb.back_to("adm:jb"))
                return
            note = "✅ Zorunlu buton eklendi. İstersen aşağıdan <b>🎨 Renk</b> seçebilirsin."
        clear_state(uid)
        _send(m.chat.id, f"{note}\n\n" + jb_view_text(db.get_join_button(bid)), kb.admin_join_view(bid))


def in_bc_wait(m, st):
    uid = m.from_user.id
    cancel = kb.cancel("adm:home")
    if m.content_type == "text":
        text = m.html_text
        if len(text) > 4096:
            _send(m.chat.id, "⚠️ Metin en fazla 4096 karakter olabilir.", cancel)
            return
        item = {"ctype": "text", "file_id": None, "text": text}
    elif m.content_type in ("photo", "video", "animation"):
        text = m.html_caption or ""
        if len(text) > 1024:
            _send(m.chat.id, "⚠️ Açıklama en fazla 1024 karakter olabilir.", cancel)
            return
        ftype, fid = _extract_media(m)
        item = {"ctype": ftype, "file_id": fid, "text": text}
    else:
        _send(m.chat.id, "⚠️ Metin, fotoğraf, video veya GIF gönder.", cancel)
        return
    set_state(uid, "bc_confirm", item=item)
    try:
        _deliver(item, m.chat.id)
    except Exception:
        log.exception("Duyuru önizlemesi gönderilemedi")
        clear_state(uid)
        _send(m.chat.id, "⚠️ İçerik gönderilemedi, tekrar dene.", kb.back_to("adm:home"))
        return
    total = len(db.broadcast_targets())
    _send(
        m.chat.id,
        f"📢 Önizleme yukarıda. <b>{total}</b> kullanıcıya gönderilsin mi?",
        kb.confirm("adm:bcsend", "adm:home"),
    )


INPUTS = {
    "adm_add": in_adm_add,
    "ask_user": in_ask_user,
    "ask_amount": in_ask_amount,
    "cat_new": in_cat_new,
    "cat_rename": in_cat_rename,
    "media_wait": in_media_wait,
    "album_build": in_album_build,
    "price_wait": in_price_wait,
    "src_add": in_src_add,
    "scan_last": in_scan_last,
    "scan_dump": in_scan_dump,
    "set_num": in_set_num,
    "pe_add": in_pe_add,
    "start_media": in_start_media,
    "start_text": in_start_text,
    "check_text": in_check_text,
    "jb_edit": in_jb_edit,
    "bc_wait": in_bc_wait,
}


@bot.message_handler(
    content_types=["text", "photo", "video", "animation", "document"],
    func=lambda m: m.chat.type == "private" and get_state(m.from_user.id) is not None,
)
def on_state_input(message):
    uid = message.from_user.id
    if not is_admin(uid):
        clear_state(uid)
        return

    def run():
        st = get_state(uid)
        handler = INPUTS.get(st["action"]) if st else None
        if not handler:
            return  # örn. bc_confirm: butona basılması beklenir
        try:
            handler(message, st)
        except Exception:
            log.exception("Admin giriş hatası: %s", st["action"])
            _send(message.chat.id, "⚠️ Bir hata oluştu, işlem iptal edildi.", kb.back_to("adm:home"))
            clear_state(uid)

    # Sıralı çalışır (albüm gibi art arda gelen mesajlar sırasını korur); hiçbiri atlanmaz.
    run_serialized(uid, run, skippable=False)
