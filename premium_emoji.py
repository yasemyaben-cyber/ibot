"""Premium (özel) emoji + buton rengi/ikonu desteği.

Nasıl çalışır?
  1) YÖNETİCİNİN GÖNDERDİĞİ premium emoji korunur: kategori adı, zorunlu buton yazısı ve kontrol
     butonu yazısı eklenirken mesajdaki premium emoji kaydedilir; butonda İKON olarak (en başta),
     mesaj başlıklarında ise <tg-emoji> olarak en başta gösterilir. Normal emoji değiştirilmez.
  2) (İsteğe bağlı, varsayılan KAPALI) Admin Paneli > ✨ Premium Emoji > "Otomatik Çeviri" açılırsa,
     bota tanıtılan eşleşmelere göre TÜM metinlerdeki normal emojiler premiuma çevrilir.
  3) Admin'in kendi yazdığı mesajlar (başlangıç mesajı, duyuru) premium emojileri zaten korur.

Telegram kuralı: bot mesajlarında premium emoji ancak BOT SAHİBİ Telegram Premium'a sahipse
(veya bot Fragment'ten ek kullanıcı adı aldıysa) görünür. Aksi halde normal emoji görünür;
bot hata vermez, otomatik olarak normal emojiye döner.

Buton rengi: Telegram Bot API'nin `style` alanı (primary=mavi, success=yeşil, danger=kırmızı).
Kütüphane bu alanı henüz tanımasa bile aşağıdaki yama ile butonlara eklenir.
"""
import copy
import inspect
import json
import logging
import re

try:
    from telebot import types

    def _patch_button_fields():
        """InlineKeyboardButton.to_dict'e `style` ve `icon_custom_emoji_id` alanlarını ekler
        (kütüphane sürümünden bağımsız). Alanlar nesne özelliği olarak verilir."""
        orig = types.InlineKeyboardButton.to_dict
        if getattr(orig, "_pe_patched", False):
            return

        def to_dict(self):
            d = orig(self)
            style = getattr(self, "style", None)
            if style and "style" not in d:
                d["style"] = style
            icon = getattr(self, "icon_custom_emoji_id", None)
            if icon and "icon_custom_emoji_id" not in d:
                d["icon_custom_emoji_id"] = icon
            return d

        to_dict._pe_patched = True
        types.InlineKeyboardButton.to_dict = to_dict

    _patch_button_fields()
    BUTTON_ICON_SUPPORTED = True
except Exception:  # telebot yoksa (testler)
    types = None
    BUTTON_ICON_SUPPORTED = False

import database as db

log = logging.getLogger("vcoin")

_map = {}
_regex = None
_icons_broken = False  # Telegram buton ikonunu reddederse oturum boyunca kapatılır
_auto = False          # normal emojileri otomatik premiuma çevir (Admin > Premium Emoji'den açılır)

_TAG_RE = re.compile(r"(<[^>]*>)")
_EMOJI_TAG_RE = re.compile(r"<tg-emoji[^>]*>(.*?)</tg-emoji>", re.S)


# ----------------------------------------------------------------------------
# Eşleşme tablosu
# ----------------------------------------------------------------------------
def reload():
    global _map, _regex, _auto
    _auto = db.get_setting("emoji_autoconvert", "0") == "1"
    try:
        raw = db.get_setting("emoji_map", "{}")
        data = json.loads(raw) if raw else {}
        _map = {str(k): str(v) for k, v in data.items() if k and str(v).isdigit()}
    except Exception:
        _map = {}
    keys = sorted(_map, key=len, reverse=True)
    _regex = re.compile("|".join(re.escape(k) for k in keys)) if keys else None


def get_map():
    return dict(_map)


def autoconvert_enabled():
    return _auto


def set_autoconvert(on):
    db.set_setting("emoji_autoconvert", "1" if on else "0")
    reload()


def save_map(new_map):
    db.set_setting("emoji_map", json.dumps(new_map, ensure_ascii=False))
    reload()


def buttons_enabled():
    return BUTTON_ICON_SUPPORTED and not _icons_broken and db.get_setting("emoji_buttons", "1") == "1"


# ----------------------------------------------------------------------------
# Metin dönüştürme
# ----------------------------------------------------------------------------
def apply(text):
    """HTML metindeki eşleşen normal emojileri <tg-emoji> etiketine çevirir.
    Zaten <tg-emoji> içinde olan veya etiket içindeki (attribute) kısımlara dokunmaz."""
    if not text or _regex is None or not _auto:
        return text
    out, depth = [], 0
    for part in _TAG_RE.split(text):
        if len(part) > 1 and part[0] == "<" and part[-1] == ">":
            low = part.lower()
            if low.startswith("<tg-emoji"):
                depth += 1
            elif low.startswith("</tg-emoji"):
                depth = max(0, depth - 1)
            out.append(part)
            continue
        if depth == 0:
            part = _regex.sub(lambda m: f'<tg-emoji emoji-id="{_map[m.group(0)]}">{m.group(0)}</tg-emoji>', part)
        out.append(part)
    return "".join(out)


def tag(emoji_id, char="📁"):
    """Premium emojiyi HTML metne gömer. Gösterilemezse `char` görünür."""
    if not emoji_id:
        return char
    return f'<tg-emoji emoji-id="{emoji_id}">{char or "📁"}</tg-emoji>'


def strip_tags(text):
    """<tg-emoji> etiketlerini kaldırıp normal emojiyi bırakır (yedek yol)."""
    return _EMOJI_TAG_RE.sub(r"\1", text) if text else text


def split_button(text):
    """Buton yazısı eşleşen bir emojiyle başlıyorsa (icon_id, kalan_yazı) döner."""
    if _regex is None or not _auto or not buttons_enabled():
        return None, text
    m = _regex.match(text or "")
    if m:
        rest = text[m.end():].lstrip()
        if rest:
            return _map[m.group(0)], rest
    return None, text


def markup_has_icons(markup):
    try:
        return any(
            getattr(b, "icon_custom_emoji_id", None) for row in markup.keyboard for b in row
        )
    except Exception:
        return False


def strip_icons(markup):
    """Butonlardan premium ikonu kaldırır, orijinal yazıyı geri koyar (yedek kopya döner)."""
    m = copy.deepcopy(markup)
    for row in m.keyboard:
        for b in row:
            if getattr(b, "icon_custom_emoji_id", None):
                b.icon_custom_emoji_id = None
                orig = getattr(b, "_pe_text", None)
                if orig:
                    b.text = orig
    return m


def mark_icons_broken():
    global _icons_broken
    if not _icons_broken:
        _icons_broken = True
        log.warning("Buton premium ikonları Telegram tarafından reddedildi, bu oturumda kapatıldı.")


# ----------------------------------------------------------------------------
# Admin'in gönderdiği mesajdan premium emoji çıkarma
# ----------------------------------------------------------------------------
def extract_custom_emojis(message):
    """Mesajdaki premium emojileri {normal_emoji: custom_emoji_id} olarak döner."""
    if message.content_type == "text":
        text, ents = message.text or "", message.entities or []
    else:
        text, ents = message.caption or "", getattr(message, "caption_entities", None) or []
    raw = text.encode("utf-16-le")  # Telegram offset/length değerleri UTF-16'dır
    found = {}
    for e in ents:
        if e.type == "custom_emoji" and getattr(e, "custom_emoji_id", None):
            ch = raw[e.offset * 2 : (e.offset + e.length) * 2].decode("utf-16-le")
            if ch.strip():
                found[ch] = str(e.custom_emoji_id)
    return found


def split_emoji(message):
    """Adminin gönderdiği metinden İLK premium emojiyi ayırır.

    (temiz_metin, emoji_id, emoji_char) döner; premium emoji yoksa (metin, "", "").
    Emoji metinden çıkarılır (ikon/başlık olarak en başa ayrıca konur).
    """
    if message.content_type != "text":
        return "", "", ""
    text = message.text or ""
    ents = [
        e for e in (message.entities or []) if e.type == "custom_emoji" and getattr(e, "custom_emoji_id", None)
    ]
    if not ents:
        return text.strip(), "", ""
    first = min(ents, key=lambda e: e.offset)
    raw = text.encode("utf-16-le")  # Telegram offset/length değerleri UTF-16'dır
    before = raw[: first.offset * 2].decode("utf-16-le")
    char = raw[first.offset * 2 : (first.offset + first.length) * 2].decode("utf-16-le").strip()
    after = raw[(first.offset + first.length) * 2 :].decode("utf-16-le")
    clean = re.sub(r"\s{2,}", " ", (before + after)).strip()
    return clean, str(first.custom_emoji_id), char
