"""Tüm Inline Keyboard tanımları."""
from telebot import types

import database as db
import premium_emoji as pe

TYPE_LABELS = {
    "video_long": "🎥 Uzun Video",
    "video_short": "📱 Kısa Video",
    "video": "🎬 Video",
    "album_long": "🎥 Uzun Albüm",
    "album_short": "📱 Kısa Albüm",
    "album": "🗂 Albüm",
    "photo": "🖼 Fotoğraf",
    "animation": "🎞 GIF",
    "document": "📄 Dosya",
    "link": "🔗 Link",
}


# Buton renkleri (Telegram `style` alanı): "" = varsayılan
COLOR_LABELS = {
    "": "⚪ Varsayılan",
    "primary": "🔵 Mavi",
    "success": "🟢 Yeşil",
    "danger": "🔴 Kırmızı",
}
# Toplu renk grupları (Admin > Ayarlar > Buton Renkleri). Zorunlu butonların rengi her butonun kendi ekranından seçilir.
COLOR_GROUPS = {
    "check": "✅ Kontrol Butonu",
    "menu": "🏠 Ana Menü Butonları",
    "cats": "📁 Kategori Butonları",
    "types": "🎬 İçerik Türü Butonları",
}


def get_color(group):
    c = db.get_setting(f"color_{group}", "")
    return c if c in COLOR_LABELS else ""


def _b(text, cb=None, url=None, color=None, icon=None, fallback=None):
    """Inline buton.
    icon     : premium emoji id (butonun başında ikon olarak görünür); verilmezse yazı başındaki
               eşleşen emoji (yalnızca 'otomatik çeviri' açıksa) ikon yapılır.
    fallback : ikon gösterilemezse kullanılacak tam yazı (normal emojili).
    color    : primary | success | danger | "" (varsayılan)
    """
    label = text
    if not icon:
        icon, label = pe.split_button(text)
    if icon and not pe.buttons_enabled():
        icon, label = None, (fallback or text)
    if url:
        btn = types.InlineKeyboardButton(label, url=url)
    else:
        btn = types.InlineKeyboardButton(label, callback_data=cb)
    if icon:
        btn.icon_custom_emoji_id = icon
    if color:
        btn.style = color
    btn._pe_text = fallback or text  # ikon reddedilirse orijinal yazıyı geri koymak için
    return btn


def _emoji_btn(title, emoji_id, emoji_char, cb=None, url=None, color=None, default_icon=""):
    """Adminin gönderdiği premium emojiyi (varsa) ikon olarak en başa koyan buton."""
    if emoji_id:
        fb = f"{emoji_char or default_icon} {title}".strip()
        return _b(title, cb, url, color=color, icon=emoji_id, fallback=fb)
    return _b(f"{default_icon} {title}".strip(), cb, url, color=color)


def cat_btn(cat, cb, color=None, default_icon="📁"):
    return _emoji_btn(cat["name"], cat["emoji_id"], cat["emoji_char"], cb, color=color, default_icon=default_icon)


def cat_head(cat, default_icon="📁"):
    """Mesaj başlığı için kategori emojisi (premium varsa <tg-emoji>, yoksa normal)."""
    return pe.tag(cat["emoji_id"], cat["emoji_char"] or default_icon) if cat["emoji_id"] else default_icon


def _m(rows):
    m = types.InlineKeyboardMarkup()
    for r in rows:
        m.row(*r)
    return m


def price_label(price):
    return "Ücretsiz" if price == 0 else f"{price} 🪙"


def page_nav(prefix, page, pages):
    """prefix: 'cat:5' -> callback 'cat:5:<sayfa>'"""
    if pages <= 1:
        return []
    row = []
    if page > 0:
        row.append(_b("◀️", f"{prefix}:{page - 1}"))
    row.append(_b(f"{page + 1}/{pages}", "noop"))
    if page < pages - 1:
        row.append(_b("▶️", f"{prefix}:{page + 1}"))
    return row


# ----------------------------------------------------------------------------
# Kullanıcı tarafı
# ----------------------------------------------------------------------------
def start_markup():
    rows = []
    for ch in db.get_channels():
        if ch["url"]:
            rows.append([_emoji_btn(ch["title"], ch["emoji_id"], ch["emoji_char"], url=ch["url"], color=ch["color"] or None)])
    rows.append(
        [
            _emoji_btn(
                db.get_setting("check_btn_text"),
                db.get_setting("check_btn_emoji_id"),
                db.get_setting("check_btn_emoji_char"),
                "check_membership",
                color=get_color("check") or None,
            )
        ]
    )
    return _m(rows)


def main_menu(admin=False):
    c = get_color("menu") or None
    rows = [
        [_b("📂 Kategoriler", "menu:cats", color=c), _b("🪙 V Coin Bakiyem", "menu:balance", color=c)],
        [_b("🎁 Referans Sistemi", "menu:ref", color=c), _b("👤 Profilim", "menu:profile", color=c)],
    ]
    if admin:
        rows.append([_b("🛡 Admin Paneli", "adm:home", color=c)])
    return _m(rows)


def nav(back=None):
    row = []
    if back:
        row.append(_b("⬅️ Geri", back))
    row.append(_b("🏠 Ana Menü", "menu:main"))
    return _m([row])


def categories_markup(cats):
    c = get_color("cats") or None
    rows = [[cat_btn(cat, f"cat:{cat['id']}:0", color=c)] for cat in cats]
    rows.append([_b("🏠 Ana Menü", "menu:main")])
    return _m(rows)


def category_markup(cat_id, rows):
    """rows: [(tür, toplam, kalan, fiyat)] — her tür için bir 'rastgele al' butonu."""
    c = get_color("types") or None
    btns = []
    for ftype, total, unseen, price in rows:
        label = TYPE_LABELS.get(ftype, ftype)
        if unseen > 0:
            text = f"{label} • {price_label(price)} • {unseen} kaldı"
        else:
            text = f"✔️ {label} • hepsini aldın"
        btns.append([_b(text, f"rnd:{cat_id}:{ftype}", color=c)])
    btns.append([_b("⬅️ Kategoriler", "menu:cats"), _b("🏠 Ana Menü", "menu:main")])
    return _m(btns)


def insufficient_markup(cat_id):
    return _m(
        [
            [_b("🎁 Coin Kazan", "menu:ref")],
            [_b("⬅️ Geri", f"cat:{cat_id}"), _b("🏠 Ana Menü", "menu:main")],
        ]
    )


def referral_markup(share_url):
    return _m(
        [
            [_b("📤 Arkadaşlarına Gönder", url=share_url)],
            [_b("🏠 Ana Menü", "menu:main")],
        ]
    )


# ----------------------------------------------------------------------------
# Admin tarafı
# ----------------------------------------------------------------------------
def scan_menu(cid, src, has_dump):
    rows = [[_b("🗂 Tarama Kanalını Değiştir" if has_dump else "🗂 Tarama Kanalı Ayarla (önerilir)", f"adm:scandump:{cid}:{src}")]]
    if has_dump:
        rows.append([_b("🧹 Tarama Kanalını Kaldır", f"adm:scandumpoff:{cid}:{src}")])
    rows.append([_b("❌ İptal", f"adm:src:{cid}")])
    return _m(rows)


def cancel(back):
    return _m([[_b("❌ İptal", back)]])


def album_build(cat_id, n):
    rows = [[_b(f"✅ Albümü Kaydet ({n})", f"adm:albsave:{cat_id}")]]
    if n:
        rows.append([_b("↩️ Sonuncuyu Sil", f"adm:albundo:{cat_id}")])
    rows.append([_b("❌ İptal", f"adm:cat:{cat_id}")])
    return _m(rows)


def done(back):
    return _m([[_b("✅ Bitti", back)]])


def back_to(cb):
    return _m([[_b("⬅️ Geri", cb)]])


def confirm(yes_cb, no_cb):
    return _m([[_b("✅ Onayla", yes_cb), _b("❌ Vazgeç", no_cb)]])


def admin_home():
    return _m(
        [
            [_b("👥 Kullanıcılar", "adm:users"), _b("🪙 V Coin", "adm:coin")],
            [_b("📂 Kategoriler", "adm:cats"), _b("📊 İstatistikler", "adm:stats")],
            [_b("🎬 Başlangıç Ayarı", "adm:start"), _b("📢 Duyuru", "adm:bc")],
            [_b("⚙️ Ayarlar", "adm:settings"), _b("✨ Premium Emoji", "adm:pe")],
            [_b("📤 Gruba Video Gönder", "adm:gv")],
            [_b("👮 Adminler", "adm:admins")],
            [_b("🏠 Ana Menü", "menu:main")],
        ]
    )


def admin_admins(extra, owner):
    rows = []
    if owner:
        for a in extra:
            name = f"@{a['username']}" if a["username"] else (a["first_name"] or str(a["user_id"]))
            rows.append([_b(f"🗑 {name} ({a['user_id']})", f"adm:admdel:{a['user_id']}")])
        rows.append([_b("➕ Admin Ekle", "adm:admadd")])
    rows.append([_b("⬅️ Geri", "adm:home")])
    return _m(rows)


def admin_users():
    return _m(
        [
            [_b("🔍 Kullanıcı Bilgisi", "adm:ask:find")],
            [_b("🚫 Banla", "adm:ask:ban"), _b("✅ Ban Kaldır", "adm:ask:unban")],
            [_b("⬅️ Geri", "adm:home")],
        ]
    )


def admin_coin():
    return _m(
        [
            [_b("➕ Coin Ekle", "adm:ask:add"), _b("➖ Coin Sil", "adm:ask:rem")],
            [_b("💰 Bakiye Gör", "adm:ask:bal"), _b("📜 İşlem Geçmişi", "adm:ask:hist")],
            [_b("⬅️ Geri", "adm:home")],
        ]
    )


def user_card(u):
    uid = u["user_id"]
    ban_btn = (
        _b("✅ Ban Kaldır", f"adm:uunban:{uid}")
        if u["is_banned"]
        else _b("🚫 Banla", f"adm:uban:{uid}")
    )
    return _m(
        [
            [ban_btn],
            [_b("➕ Coin Ekle", f"adm:uadd:{uid}"), _b("➖ Coin Sil", f"adm:urem:{uid}")],
            [_b("📜 İşlem Geçmişi", f"adm:uhist:{uid}:0")],
            [_b("⬅️ Geri", "adm:users")],
        ]
    )


def history_markup(uid, page, pages):
    rows = []
    nav_row = page_nav(f"adm:uhist:{uid}", page, pages)
    if nav_row:
        rows.append(nav_row)
    rows.append([_b("👤 Kullanıcı Kartı", f"adm:ucard:{uid}"), _b("⬅️ Admin", "adm:home")])
    return _m(rows)


def admin_cats(cats):
    rows = [[cat_btn(c, f"adm:cat:{c['id']}")] for c in cats]
    rows.append([_b("➕ Yeni Kategori", "adm:catnew")])
    rows.append([_b("⬅️ Geri", "adm:home")])
    return _m(rows)


def admin_cat_view(cat_id):
    return _m(
        [
            [_b("📡 Kaynak Kanal / Grup", f"adm:src:{cat_id}")],
            [_b("➕ Medya / Link Ekle", f"adm:madd:{cat_id}")],
            [_b("🗂 Albüm Oluştur", f"adm:albnew:{cat_id}")],
            [_b("💎 Fiyatları Ayarla", f"adm:prices:{cat_id}")],
            [_b("🎞 Medyaları Listele", f"adm:mlist:{cat_id}:0")],
            [_b("✏️ Adı Değiştir", f"adm:catren:{cat_id}"), _b("🗑 Sil", f"adm:catdel:{cat_id}")],
            [_b("⬅️ Geri", "adm:cats")],
        ]
    )


def admin_media_list(cat_id, items, page, pages):
    rows = [
        [_b(f"🗑 #{m['id']} {(m['title'] or TYPE_LABELS.get(m['file_type'], ''))[:26]}", f"adm:mdel:{m['id']}")]
        for m in items
    ]
    nav_row = page_nav(f"adm:mlist:{cat_id}", page, pages)
    if nav_row:
        rows.append(nav_row)
    rows.append([_b("➕ Medya / Link Ekle", f"adm:madd:{cat_id}")])
    rows.append([_b("⬅️ Geri", f"adm:cat:{cat_id}")])
    return _m(rows)


def admin_prices(cat_id, prices, counts):
    rows = []
    for ftype, label in TYPE_LABELS.items():
        rows.append(
            [_b(f"{label} • {price_label(prices[ftype])} • {counts.get(ftype, 0)} içerik", f"adm:pset:{cat_id}:{ftype}")]
        )
    rows.append([_b("⬅️ Geri", f"adm:cat:{cat_id}")])
    return _m(rows)


def admin_sources(cat_id, sources):
    rows = []
    for src in sources:
        name = (src["title"] or str(src["chat_id"]))[:22]
        rows.append([_b(f"🔎 Tara: {name}", f"adm:scan:{cat_id}:{src['chat_id']}"), _b("🗑", f"adm:srcdel:{cat_id}:{src['chat_id']}")])
    rows.append([_b("➕ Kaynak Ekle", f"adm:srcadd:{cat_id}")])
    rows.append([_b("⬅️ Geri", f"adm:cat:{cat_id}")])
    return _m(rows)


def admin_settings(mode="copy"):
    return _m(
        [
            [_b("🎁 Hoş Geldin Coin'i", "adm:sset:welcome")],
            [_b("👥 Davet Başına Coin", "adm:sset:ref")],
            [_b("🎬 Ücretsiz Video Hakkı", "adm:sset:freevid")],
            [_b("📱 Kısa Video Sınırı", "adm:sset:vshort"), _b("🎥 Uzun Video Sınırı", "adm:sset:vlong")],
            [_b("🎨 Buton Renkleri", "adm:colors")],
            [_b(f"📨 Gönderim: {'İlet (kaynak görünür)' if mode == 'forward' else 'Kopya (kaynak gizli)'}", "adm:sendmode")],
            [_b("⬅️ Geri", "adm:home")],
        ]
    )


def admin_colors():
    rows = [
        [_b(f"{label}: {COLOR_LABELS[get_color(g)]}", f"adm:col:{g}")] for g, label in COLOR_GROUPS.items()
    ]
    rows.append([_b("🔘 Zorunlu Butonlar (her butonun kendi ekranından)", "adm:jb")])
    rows.append([_b("⬅️ Geri", "adm:settings")])
    return _m(rows)


def admin_color_picker(group, current, back):
    rows = [[_b(label + (" ✔" if key == current else ""), f"adm:cols:{group}:{key or 'none'}", color=key or None)] for key, label in COLOR_LABELS.items()]
    rows.append([_b("⬅️ Geri", back)])
    return _m(rows)


def admin_join_list(buttons):
    rows = [[_b(f"✏️ {(b['emoji_char'] + ' ') if b['emoji_char'] else ''}{b['title']}", f"adm:jbv:{b['id']}")] for b in buttons]
    if len(buttons) < db.MAX_JOIN_BUTTONS:
        rows.append([_b("➕ Yeni Zorunlu Buton Ekle", "adm:jbnew")])
    rows.append([_b("⬅️ Geri", "adm:start")])
    return _m(rows)


def admin_join_view(btn_id):
    return _m(
        [
            [_b("✏️ Düzenle", f"adm:jbe:{btn_id}"), _b("🎨 Renk", f"adm:col:jb{btn_id}")],
            [_b("🗑 Sil", f"adm:jbd:{btn_id}")],
            [_b("⬅️ Geri", "adm:jb")],
        ]
    )


def admin_pe(buttons_on, buttons_supported, auto_on=False):
    rows = [
        [_b("➕ Premium Emoji Ekle", "adm:peadd")],
        [_b("📋 Kayıtlı Emojiler", "adm:pelist"), _b("🗑 Tümünü Sil", "adm:peclear")],
        [_b(f"🔁 Otomatik Çeviri: {'AÇIK' if auto_on else 'KAPALI'}", "adm:peauto")],
    ]
    if buttons_supported:
        rows.append([_b(f"🔘 Buton İkonları: {'AÇIK' if buttons_on else 'KAPALI'}", "adm:petoggle")])
    rows.append([_b("⬅️ Geri", "adm:home")])
    return _m(rows)


def admin_start():
    return _m(
        [
            [_b("🖼 Medya Yükle", "adm:smedia"), _b("🗑 Medyayı Kaldır", "adm:smediarm")],
            [_b("📝 Mesajı Değiştir", "adm:stext")],
            [_b("🔘 Zorunlu Giriş Butonları", "adm:jb")],
            [_b("✏️ Kontrol Butonu Yazısı", "adm:scheck"), _b("🎨 Rengi", "adm:col:check")],
            [_b("👁 Önizleme", "adm:spreview")],
            [_b("⬅️ Geri", "adm:home")],
        ]
    )
