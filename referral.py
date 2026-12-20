"""Referans sistemi: bağlantı üretimi, istatistik ekranı, ödül bildirimi."""
from urllib.parse import quote

import config
import database as db
import keyboards as kb
from loader import bot
from utils import get_bot_username, log, safe_edit, user_guard


def parse_ref(text):
    """'/start ref_123456' -> 123456 (geçersizse None)."""
    parts = (text or "").split(maxsplit=1)
    if len(parts) < 2:
        return None
    payload = parts[1].strip()
    if not payload.startswith("ref_"):
        return None
    num = payload[4:]
    return int(num) if num.isdigit() else None


def build_link(user_id):
    return f"https://t.me/{get_bot_username()}?start=ref_{user_id}"


def notify_inviter(inviter_id, reward, new_balance):
    """Davet eden kullanıcıya ödül bildirimi gönderir."""
    try:
        bot.send_message(
            inviter_id,
            "🎉 <b>Yeni referans!</b>\n\n"
            f"Davet ettiğin kişi üyeliğini tamamladı.\n"
            f"🪙 <b>+{reward} {config.CURRENCY_NAME}</b> hesabına eklendi.\n"
            f"💰 Yeni bakiyen: <b>{new_balance}</b>",
            reply_markup=kb.nav(),
        )
    except Exception as e:
        log.warning("Referans bildirimi gönderilemedi (%s): %s", inviter_id, e)


@bot.callback_query_handler(func=lambda c: c.data == "menu:ref")
@user_guard()
def cb_referral(call, user):
    uid = user["user_id"]
    link = build_link(uid)
    stats = db.referral_stats(uid)
    share_text = "🎁 V Coin botuna katıl, birlikte kazanalım!"
    share_url = f"https://t.me/share/url?url={quote(link)}&text={quote(share_text)}"
    text = (
        "🎁 <b>Referans Sistemi</b>\n\n"
        f"Arkadaşlarını davet et, her geçerli davet için "
        f"<b>{db.get_referral_reward()} {config.CURRENCY_NAME}</b> kazan!\n\n"
        f"🔗 <b>Davet bağlantın:</b>\n<code>{link}</code>\n\n"
        f"👥 Geçerli davet: <b>{stats['count']}</b>\n"
        f"🪙 Kazanılan: <b>{stats['coins']} {config.CURRENCY_NAME}</b>\n\n"
        "ℹ️ Davet ettiğin kişi kanallara katılıp üyeliğini doğruladığında "
        "ödül otomatik olarak hesabına eklenir."
    )
    safe_edit(call.message, text, kb.referral_markup(share_url))
