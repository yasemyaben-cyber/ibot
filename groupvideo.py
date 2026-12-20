"""Admin paneli > 📤 Gruba Video: seçilen gruba, seçilen kategoriden tekli ya da toplu video gönderir.

Akış:  Grup seç → Kategori seç → Video türü seç → Tekli / Toplu (adet)
* Aynı video aynı gruba ikinci kez gönderilmez (istersen geçmişi sıfırlarsın).
* Kullanıcı bakiyesi / hakkı etkilenmez, 3 dk otomatik silme uygulanmaz.
* Toplu gönderim arka planda çalışır, ilerleme gösterilir, istenirse durdurulur.
"""
import threading
import time

from telebot.apihelper import ApiTelegramException

import admin
import database as db
import keyboards as kb
from categories import _gone
from loader import bot
from utils import clear_state, esc, get_state, log, normalize_chat, send_media, set_state

_b, _m = kb._b, kb._m

TYPE_CODES = {"l": ("video_long",), "s": ("video_short",), "v": ("video",), "a": ("video_long", "video_short", "video")}
TYPE_NAMES = {"l": "🎥 Uzun Video", "s": "📱 Kısa Video", "v": "🎬 Video", "a": "🎞 Tüm Videolar"}
SEND_DELAY = 3.2  # Telegram: aynı gruba dakikada ~20 mesaj; güvenli aralık
COUNTS = (5, 10, 20, 50)

# Veri değiştiren işlemler hızlı tıklamada atlanmasın
admin.NEVER_SKIP.update({"gvgo", "gvreset", "gvstop"})

_stops = {}  # gönderim kimliği -> threading.Event
_running = {}  # chat_id -> True (aynı gruba aynı anda iki toplu gönderim başlamasın)
_run_lock = threading.Lock()


def _group_title(chat_id):
    g = db.get_group(chat_id)
    return (g["title"] if g and g["title"] else str(chat_id))


# ----------------------------------------------------------------------------
# Ekranlar
# ----------------------------------------------------------------------------
def _groups_screen():
    groups = [g for g in db.list_groups() if g["chat_type"] in ("group", "supergroup", "")]
    rows = [[_b(f"👥 {g['title'] or g['chat_id']}"[:60], f"adm:gvg:{g['chat_id']}")] for g in groups[:20]]
    rows.append([_b("➕ Grup Ekle (ID / @kullanıcıadı)", "adm:gvadd")])
    rows.append([_b("⬅️ Geri", "adm:home")])
    text = (
        "📤 <b>Gruba Video Gönder</b>\n\n"
        "Videoların gideceği grubu seç 👇\n"
        "<i>Listede yoksa botu gruba yönetici olarak ekle ve gruba bir mesaj yaz ya da «Grup Ekle»yi kullan.</i>"
        if groups
        else "📤 <b>Gruba Video Gönder</b>\n\nHenüz bota kayıtlı grup yok.\n"
        "Botu gruba <b>yönetici</b> olarak ekle ve grupta bir mesaj yaz, ya da aşağıdan grubu elle ekle."
    )
    return text, _m(rows)


@admin.route("gv")
def r_gv(call, a):
    clear_state(call.from_user.id)
    admin._edit(call, *_groups_screen())


@admin.route("gvadd")
def r_gvadd(call, a):
    set_state(call.from_user.id, "gv_chat")
    admin._edit(
        call,
        "➕ <b>Grup Ekle</b>\n\nGrubun <code>@kullaniciadi</code> ya da <code>-100...</code> ID'sini gönder.\n"
        "<i>Bot o grupta üye/yönetici olmalı. Gruptan bir mesajı bota iletmen de yeterli.</i>",
        kb.cancel("adm:gv"),
    )


def in_gv_chat(m, st):
    uid = m.from_user.id
    ref = None
    fwd = getattr(m, "forward_from_chat", None)
    if fwd is not None:
        ref = fwd.id
    elif getattr(m, "forward_origin", None) is not None and getattr(m.forward_origin, "chat", None) is not None:
        ref = m.forward_origin.chat.id
    elif m.content_type == "text":
        ref = normalize_chat(m.text)
    if ref is None:
        admin._send(m.chat.id, "⚠️ Grup ID'si, @kullanıcıadı gönder ya da gruptan bir mesaj ilet.", kb.cancel("adm:gv"))
        return
    try:
        chat = bot.get_chat(ref)
        if chat.type not in ("group", "supergroup"):
            admin._send(m.chat.id, "⚠️ Bu bir grup değil. Grup (süper grup) ID'si gönder.", kb.cancel("adm:gv"))
            return
        me = bot.get_chat_member(chat.id, bot.get_me().id)
        if me.status in ("left", "kicked"):
            raise ValueError("bot grupta değil")
    except Exception:
        admin._send(m.chat.id, "⚠️ Gruba ulaşamadım. Botun grupta olduğundan emin ol ve tekrar dene.", kb.cancel("adm:gv"))
        return
    db.touch_group(chat.id, chat.title or "", chat.username or "", chat.type)
    clear_state(uid)
    admin._send(m.chat.id, f"✅ <b>{esc(chat.title)}</b> eklendi.", None)
    _show_cats(m.chat.id, chat.id)


admin.INPUTS["gv_chat"] = in_gv_chat


def _show_cats(chat_id_admin, gid, call=None):
    cats = db.list_categories()
    rows = []
    for c in cats:
        n = sum(db.video_pool_counts(gid, c["id"]).values())
        rows.append([_b(f"{c['name']} ({n})"[:60], f"adm:gvc:{gid}:{c['id']}")])
    rows.append([_b("⬅️ Geri", "adm:gv")])
    text = f"📤 <b>{esc(_group_title(gid))}</b>\n\nHangi <b>kategoriden</b> video gönderilsin?\n<i>Parantez: bu gruba henüz atılmamış video sayısı</i>"
    if not cats:
        text = "📂 Henüz kategori yok. Önce kategori ve video ekle."
    if call:
        admin._edit(call, text, _m(rows))
    else:
        admin._send(chat_id_admin, text, _m(rows))


@admin.route("gvg")
def r_gvg(call, a):
    _show_cats(call.message.chat.id, int(a[0]), call)


@admin.route("gvc")
def r_gvc(call, a):
    gid, cid = int(a[0]), int(a[1])
    cat = db.get_category(cid)
    if not cat:
        return admin._edit(call, "❌ Kategori bulunamadı.", kb.back_to(f"adm:gvg:{gid}"))
    counts = db.video_pool_counts(gid, cid)
    rows = []
    for code, label in (("l", "🎥 Uzun Video"), ("s", "📱 Kısa Video"), ("v", "🎬 Video")):
        n = sum(counts.get(t, 0) for t in TYPE_CODES[code])
        if n:
            rows.append([_b(f"{label} ({n})", f"adm:gvt:{gid}:{cid}:{code}")])
    total = sum(counts.values())
    if total:
        rows.append([_b(f"🎞 Tüm Videolar ({total})", f"adm:gvt:{gid}:{cid}:a")])
    rows.append([_b("♻️ Gönderim Geçmişini Sıfırla", f"adm:gvreset:{gid}:{cid}")])
    rows.append([_b("⬅️ Geri", f"adm:gvg:{gid}")])
    text = f"📤 <b>{esc(_group_title(gid))}</b> › <b>{esc(cat['name'])}</b>\n\n"
    text += "Hangi tür video gönderilsin?" if total else "✅ Bu kategorideki tüm videolar bu gruba zaten gönderilmiş (ya da kategoride video yok)."
    admin._edit(call, text, _m(rows))


@admin.route("gvreset")
def r_gvreset(call, a):
    gid, cid = int(a[0]), int(a[1])
    n = db.reset_group_sent(gid, cid)
    admin._edit(call, f"♻️ {n} kayıt sıfırlandı. Bu kategorideki videolar bu gruba yeniden gönderilebilir.", kb.back_to(f"adm:gvc:{gid}:{cid}"))


@admin.route("gvt")
def r_gvt(call, a):
    gid, cid, code = int(a[0]), int(a[1]), a[2]
    if code not in TYPE_CODES:
        return
    n = sum(db.video_pool_counts(gid, cid).get(t, 0) for t in TYPE_CODES[code])
    cat = db.get_category(cid)
    rows = [
        [_b("1️⃣ Tekli (1 video)", f"adm:gvgo:{gid}:{cid}:{code}:1")],
        [_b("📦 Toplu Gönder", f"adm:gvn:{gid}:{cid}:{code}")],
        [_b("⬅️ Geri", f"adm:gvc:{gid}:{cid}")],
    ]
    admin._edit(
        call,
        f"📤 <b>{esc(_group_title(gid))}</b> › <b>{esc(cat['name'] if cat else '')}</b> › {TYPE_NAMES[code]}\n\n"
        f"Gönderilebilir video: <b>{n}</b>\nGönderim şeklini seç 👇",
        _m(rows),
    )


@admin.route("gvn")
def r_gvn(call, a):
    gid, cid, code = int(a[0]), int(a[1]), a[2]
    base = f"adm:gvgo:{gid}:{cid}:{code}"
    rows = [[_b(f"{n} video", f"{base}:{n}") for n in COUNTS[:2]], [_b(f"{n} video", f"{base}:{n}") for n in COUNTS[2:]]]
    rows.append([_b("♾ Hepsi", f"{base}:0"), _b("✍️ Sayı Yaz", f"adm:gvnum:{gid}:{cid}:{code}")])
    rows.append([_b("⬅️ Geri", f"adm:gvt:{gid}:{cid}:{code}")])
    admin._edit(call, "📦 <b>Toplu gönderim</b>\n\nKaç video gönderilsin?", _m(rows))


@admin.route("gvnum")
def r_gvnum(call, a):
    set_state(call.from_user.id, "gv_count", gid=int(a[0]), cid=int(a[1]), code=a[2])
    admin._edit(call, "✍️ Kaç video gönderilsin? Bir sayı yaz (1-500).", kb.cancel(f"adm:gvn:{a[0]}:{a[1]}:{a[2]}"))


def in_gv_count(m, st):
    txt = (m.text or "").strip()
    d = st["data"]
    if not txt.isdigit() or not 1 <= int(txt) <= 500:
        admin._send(m.chat.id, "⚠️ 1 ile 500 arasında bir sayı yaz.", kb.cancel(f"adm:gvn:{d['gid']}:{d['cid']}:{d['code']}"))
        return
    clear_state(m.from_user.id)
    _start(m.chat.id, m.from_user.id, d["gid"], d["cid"], d["code"], int(txt))


admin.INPUTS["gv_count"] = in_gv_count


# ----------------------------------------------------------------------------
# Gönderim
# ----------------------------------------------------------------------------
def _send_raw(chat_id, media):
    """Videoyu gruba yollar: kaynak kanal/grup mesajı (kopya ya da ilet) veya yüklenmiş dosya."""
    if media["source_chat"]:
        if db.get_setting("send_mode", "copy") == "forward":
            return bot.forward_message(chat_id, media["source_chat"], media["source_msg"])
        return bot.copy_message(chat_id, media["source_chat"], media["source_msg"])
    return send_media(chat_id, media["file_type"], media["file_id"], caption=esc(media["title"]) if media["title"] else None)


def _retry_after(e):
    try:
        return int(e.result_json.get("parameters", {}).get("retry_after", 5))
    except Exception:
        return 5


def _send_one(gid, media):
    """('ok'|'gone'|'fail', hata). Flood'ta bekleyip 3 kez dener."""
    for _ in range(3):
        try:
            _send_raw(gid, media)
            return "ok", ""
        except ApiTelegramException as e:
            if getattr(e, "error_code", 0) == 429:
                time.sleep(min(_retry_after(e) + 1, 60))
                continue
            if media["source_chat"] and _gone(e):
                return "gone", ""
            return "fail", str(getattr(e, "description", e))
        except Exception as e:
            return "fail", str(e)
    return "fail", "Çok fazla istek (flood), sonra tekrar dene"


def _start(admin_chat, admin_id, gid, cid, code, limit):
    """limit: 0 = hepsi, 1 = tekli, N = toplu."""
    with _run_lock:
        if _running.get(gid):
            admin._send(admin_chat, "⏳ Bu gruba zaten bir gönderim sürüyor. Bitmesini bekle ya da ⛔ Durdur'a bas.", kb.back_to("adm:gv"))
            return
        _running[gid] = True
    try:
        items = db.pick_group_videos(gid, cid, TYPE_CODES[code], limit)
    except Exception:
        _running.pop(gid, None)
        raise
    if not items:
        _running.pop(gid, None)
        admin._send(admin_chat, "✅ Gönderilecek yeni video kalmadı.", kb.back_to(f"adm:gvc:{gid}:{cid}"))
        return
    token = f"{gid}:{int(time.time())}"
    stop = threading.Event()
    _stops[token] = stop
    markup = _m([[_b("⛔ Durdur", f"adm:gvstop:{gid}")]]) if len(items) > 1 else None
    prog = admin._send(admin_chat, f"📤 Gönderiliyor… 0/{len(items)}", markup)
    _stops[str(gid)] = stop
    threading.Thread(
        target=_worker, args=(admin_chat, prog.message_id, gid, cid, items, stop, token), daemon=True, name="groupvideo"
    ).start()


@admin.route("gvstop")
def r_gvstop(call, a):
    ev = _stops.get(a[0])
    if ev:
        ev.set()


@admin.route("gvgo")
def r_gvgo(call, a):
    gid, cid, code, limit = int(a[0]), int(a[1]), a[2], int(a[3])
    if code not in TYPE_CODES:
        return
    _start(call.message.chat.id, call.from_user.id, gid, cid, code, limit)


def _worker(admin_chat, prog_mid, gid, cid, items, stop, token):
    sent = gone = failed = 0
    last_err = ""
    total = len(items)

    def progress(final=False):
        head = "✅ <b>Gönderim tamamlandı</b>" if final and not stop.is_set() else ("⛔ <b>Gönderim durduruldu</b>" if final else "📤 <b>Gönderiliyor…</b>")
        text = f"{head}\n\n👥 {esc(_group_title(gid))}\n✅ Gönderilen: <b>{sent}</b> / {total}"
        if gone:
            text += f"\n🗑 Kaynağı silinmiş (havuzdan kaldırıldı): {gone}"
        if failed:
            text += f"\n⚠️ Başarısız: {failed}"
            if last_err:
                text += f"\n<i>Son hata: {esc(last_err[:150])}</i>"
        if failed and sent == 0:
            text += "\n\n<i>Botun grupta yönetici / yazma yetkisi olduğundan emin ol.</i>"
        try:
            bot.edit_message_text(
                text, admin_chat, prog_mid,
                reply_markup=None if final else _m([[_b("⛔ Durdur", f"adm:gvstop:{gid}")]]) if total > 1 else None,
            )
        except Exception:
            pass

    try:
        for i, media in enumerate(items, 1):
            if stop.is_set():
                break
            res, err = _send_one(gid, media)
            if res == "ok":
                sent += 1
                db.mark_group_sent(gid, media["id"])
            elif res == "gone":
                gone += 1
                db.delete_media(media["id"])
            else:
                failed += 1
                last_err = err
                if failed >= 3 and sent == 0:  # yetki/erişim sorunu: boşuna denemeyi bırak
                    break
            if total > 1 and (i % 3 == 0 or i == total):
                progress()
            if i < total:
                time.sleep(SEND_DELAY)
    except Exception:
        log.exception("Gruba toplu video gönderimi hatası")
    finally:
        progress(final=True)
        _stops.pop(token, None)
        _stops.pop(str(gid), None)
        _running.pop(gid, None)
        try:
            bot.send_message(admin_chat, "📤 Gruba Video menüsüne dönmek için:", reply_markup=kb.back_to(f"adm:gvc:{gid}:{cid}"))
        except Exception:
            pass
