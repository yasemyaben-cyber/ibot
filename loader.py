"""Tek bir TeleBot nesnesi; tüm modüller buradan import eder.

PremiumBot: premium emoji içeren (<tg-emoji>) metinleri ve premium ikonlu butonları güvenle gönderir.
'Otomatik çeviri' açıksa normal emojileri de admin'in tanıttığı premium emojilere çevirir
(bkz. premium_emoji.py). Telegram premium emojiyi reddederse mesaj otomatik olarak normal
emojiyle yeniden gönderilir.
"""
import telebot
from telebot.apihelper import ApiTelegramException

import config
import premium_emoji as pe

_SKIP_ERRORS = ("not modified", "not found", "blocked", "deactivated", "forbidden", "wrong file", "chat_id")


def _wrap(name, text_pos=None, text_key="text"):
    base = getattr(telebot.TeleBot, name)

    def method(self, *args, **kw):
        args, kw = list(args), dict(kw)
        original = (list(args), dict(kw))
        used_pe = False

        # metin / başlık dönüşümü
        if text_pos is not None and len(args) > text_pos and isinstance(args[text_pos], str):
            new = pe.apply(args[text_pos])
            used_pe |= "<tg-emoji" in new
            args[text_pos] = new
        elif kw.get(text_key):
            new = pe.apply(kw[text_key])
            used_pe |= "<tg-emoji" in new
            kw[text_key] = new

        has_icons = bool(kw.get("reply_markup")) and pe.markup_has_icons(kw["reply_markup"])
        if not (used_pe or has_icons):
            return base(self, *args, **kw)
        try:
            return base(self, *args, **kw)
        except ApiTelegramException as e:
            msg = str(e).lower()
            if getattr(e, "error_code", 0) != 400 or any(s in msg for s in _SKIP_ERRORS):
                raise
            # Yedek yol: premium emoji / buton ikonu olmadan tekrar dene
            args2, kw2 = original
            if text_pos is not None and len(args2) > text_pos and isinstance(args2[text_pos], str):
                args2[text_pos] = pe.strip_tags(args2[text_pos])
            elif kw2.get(text_key):
                kw2[text_key] = pe.strip_tags(kw2[text_key])
            if kw2.get("reply_markup") and pe.markup_has_icons(kw2["reply_markup"]):
                kw2["reply_markup"] = pe.strip_icons(kw2["reply_markup"])
            result = base(self, *args2, **kw2)
            if has_icons:
                pe.mark_icons_broken()
            return result

    method.__name__ = name
    return method


class PremiumBot(telebot.TeleBot):
    send_message = _wrap("send_message", text_pos=1)
    edit_message_text = _wrap("edit_message_text", text_pos=0)
    send_photo = _wrap("send_photo", text_key="caption")
    send_video = _wrap("send_video", text_key="caption")
    send_animation = _wrap("send_animation", text_key="caption")
    send_document = _wrap("send_document", text_key="caption")
    edit_message_caption = _wrap("edit_message_caption", text_key="caption")


bot = PremiumBot(config.BOT_TOKEN, parse_mode="HTML", threaded=True, num_threads=16)
