"""Kullanıcı akışı: /start, üyelik doğrulama, ana menü, bakiye, profil."""
import config
import database as db
import keyboards as kb
from loader import bot
from referral import parse_ref
from utils import (
    access_gate,
    clear_state,
    complete_verification,
    gate_note,
    esc,
    fmt_time,
    fmt_tx,
    is_admin,
    log,
    missing_channels,
    refresh_start_message,
    safe_answer,
    safe_edit,
    send_start_screen,
    user_guard,
)

BANNED_TEXT = "🚫 <b>Erişiminiz kısıtlanmıştır.</b>\n\nBu botu kullanamazsınız."


def menu_text(user):
    name = esc(user["first_name"] or "Kullanıcı")
    return (
        f"✨ <b>Hoş geldin, {name}!</b>\n\n"
        f"🪙 Bakiyen: <b>{user['balance']} {config.CURRENCY_NAME}</b>\n\n"
        "Aşağıdaki menüden istediğin bölümü seçebilirsin 👇"
    )


def welcome_prefix(amount):
    return f"🎁 <b>Hoş geldin bonusu: +{amount} {config.CURRENCY_NAME}</b>\n\n" if amount else ""


def send_main_menu(chat_id, user_id, welcome=None):
    user = db.get_user(user_id)
    bot.send_message(
        chat_id, welcome_prefix(welcome) + menu_text(user), reply_markup=kb.main_menu(is_admin(user_id))
    )


# ----------------------------------------------------------------------------
# /start
# ----------------------------------------------------------------------------
@bot.message_handler(commands=["start"])
def cmd_start(message):
    if message.chat.type != "private":
        return
    fu = message.from_user
    try:
        clear_state(fu.id)
        user, _ = db.upsert_user(fu.id, fu.username, fu.first_name, referrer=parse_ref(message.text))
        if user["is_banned"]:
            bot.send_message(message.chat.id, BANNED_TEXT)
            return
        # Hoş geldin coin'i artık ilk /start'ta (1 kez): kanala katılmadan ilk videolar alınabilsin.
        welcome = db.grant_welcome(fu.id)
        # Kanal zorunluluğu yalnızca ücretsiz video hakkı dolunca devreye girer (bkz. utils.access_gate)
        missing = access_gate(user, use_cache=False)
        if missing is not None:
            send_start_screen(message.chat.id, missing, gate_note(user))
            return
        send_main_menu(message.chat.id, fu.id, welcome)
    except Exception:
        log.exception("/start hatası")
        bot.send_message(message.chat.id, "⚠️ Bir hata oluştu, lütfen tekrar dene.")


# ----------------------------------------------------------------------------
# Üyelik kontrolü
# ----------------------------------------------------------------------------
@bot.callback_query_handler(func=lambda c: c.data == "check_membership")
def cb_check_membership(call):
    try:
        fu = call.from_user
        user, _ = db.upsert_user(fu.id, fu.username, fu.first_name)
        if user["is_banned"]:
            safe_answer(call.id, "🚫 Erişiminiz kısıtlanmıştır.", True)
            return

        missing = missing_channels(fu.id)  # önbelleksiz, gerçek zamanlı
        if missing:
            names = ", ".join(ch["title"] for ch in missing)
            safe_answer(call.id, f"❌ Henüz katılmadığın: {names}"[:190], True)
            refresh_start_message(call.message, missing, gate_note(user))
            return

        # hoş geldin coin'i ve davet ödülü: her biri yalnızca 1 kez
        welcome = complete_verification(fu.id)

        safe_answer(call.id, "✅ Üyelik doğrulandı!")
        user = db.get_user(fu.id)
        text = welcome_prefix(welcome) + menu_text(user)
        safe_edit(call.message, text, kb.main_menu(is_admin(fu.id)))
    except Exception:
        log.exception("Üyelik kontrolü hatası")
        safe_answer(call.id, "⚠️ Bir hata oluştu, lütfen tekrar dene.", True)


@bot.callback_query_handler(func=lambda c: c.data == "noop")
def cb_noop(call):
    safe_answer(call.id)


# ----------------------------------------------------------------------------
# Ana menü / bakiye / profil
# ----------------------------------------------------------------------------
@bot.callback_query_handler(func=lambda c: c.data == "menu:main")
@user_guard()
def cb_main(call, user):
    user = db.get_user(user["user_id"])
    safe_edit(call.message, menu_text(user), kb.main_menu(is_admin(user["user_id"])))


@bot.callback_query_handler(func=lambda c: c.data == "menu:balance")
@user_guard()
def cb_balance(call, user):
    user = db.get_user(user["user_id"])
    rows = db.list_transactions(user["user_id"], 8)
    history = "\n".join(fmt_tx(r) for r in rows) if rows else "Henüz işlem yok."
    text = (
        "🪙 <b>V Coin Bakiyem</b>\n\n"
        f"💰 Güncel bakiye: <b>{user['balance']} {config.CURRENCY_NAME}</b>\n\n"
        f"📜 <b>Son işlemler</b>\n{history}"
    )
    safe_edit(call.message, text, kb.nav())


@bot.callback_query_handler(func=lambda c: c.data == "menu:profile")
@user_guard()
def cb_profile(call, user):
    user = db.get_user(user["user_id"])
    stats = db.referral_stats(user["user_id"])
    uname = f"@{esc(user['username'])}" if user["username"] else "—"
    text = (
        "👤 <b>Profilim</b>\n\n"
        f"🆔 ID: <code>{user['user_id']}</code>\n"
        f"📛 Ad: {esc(user['first_name'])}\n"
        f"🔗 Kullanıcı adı: {uname}\n"
        f"🪙 Bakiye: <b>{user['balance']} {config.CURRENCY_NAME}</b>\n"
        f"👥 Geçerli davet: <b>{stats['count']}</b>\n"
        f"🎁 Referans kazancı: <b>{stats['coins']} {config.CURRENCY_NAME}</b>\n"
        f"📅 Katılım: {fmt_time(user['joined_at'])}"
    )
    safe_edit(call.message, text, kb.nav())
