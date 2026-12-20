"""V Coin Telegram Botu - giriş noktası.

Çalıştırma:  python main.py
"""
import logging
import os
import shutil
import sys
import time

import config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler("bot.log", encoding="utf-8")],
)
log = logging.getLogger("vcoin")


def seed_db():
    """İlk kurulum: seed.db (veya seed/vcoin_bot.db) varsa ve hedef veritabanı (DB_PATH) henüz yoksa ona kopyalar.
    Mevcut bir veritabanının üzerine ASLA yazmaz (Railway Volume'daki canlı veri güvende)."""
    base = os.path.dirname(os.path.abspath(__file__))
    if os.path.exists(config.DB_PATH):
        return
    for seed in (os.path.join(base, "seed.db"), os.path.join(base, "seed", "vcoin_bot.db")):
        if os.path.isfile(seed):
            os.makedirs(os.path.dirname(os.path.abspath(config.DB_PATH)), exist_ok=True)
            shutil.copyfile(seed, config.DB_PATH)
            log.info("Veritabanı seed dosyasından oluşturuldu: %s", config.DB_PATH)
            return


def main():
    if ":" not in config.BOT_TOKEN:
        print("❌ Bot tokeni ayarlanmamış. BOT_TOKEN ortam değişkenini ver (Railway > Variables).")
        sys.exit(1)
    if not config.ADMIN_IDS:
        print("❌ En az bir admin ID'si gerekli. ADMIN_IDS ortam değişkenini ver (virgülle ayır).")
        sys.exit(1)

    import database as db

    seed_db()
    db.init_db()

    import premium_emoji

    premium_emoji.reload()

    from loader import bot
    import utils

    # Handler kayıt sırası önemli: user (/start) önce, admin (state girişi) sonra.
    import user  # noqa: F401
    import referral  # noqa: F401
    import categories  # noqa: F401
    import sources  # noqa: F401
    import admin  # noqa: F401
    import group_tools  # noqa: F401  (/ban /mute /id /lock /welcome)
    import groupvideo  # noqa: F401  (Admin > Gruba Video Gönder)

    import autodelete

    autodelete.start()  # gönderilen videoları 3 dk sonra siler

    me = bot.get_me()
    utils.set_bot_username(me.username)
    try:
        from telebot import types

        bot.set_my_commands([types.BotCommand("start", "Botu başlat")])
        # Grup yöneticilerinin komut menüsü
        bot.set_my_commands(
            [types.BotCommand(c, d) for c, d in group_tools.ADMIN_COMMANDS],
            scope=types.BotCommandScopeAllChatAdministrators(),
        )
    except Exception:
        pass

    log.info("Bot başlatıldı: @%s | Adminler: %s", me.username, sorted(config.ADMIN_IDS))
    first = True
    while True:
        try:
            bot.infinity_polling(
                timeout=20,
                long_polling_timeout=20,
                skip_pending=first,  # yalnızca ilk açılışta eski güncellemeleri at; çökme sonrası basılan tuşlar kaybolmasın
                allowed_updates=["message", "callback_query", "channel_post", "my_chat_member"],
            )
        except KeyboardInterrupt:
            log.info("Bot durduruldu.")
            break
        except Exception:
            log.exception("Polling çöktü, 5 sn sonra yeniden başlatılıyor")
            time.sleep(5)
        first = False


if __name__ == "__main__":
    main()
