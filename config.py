"""Bot ayarları.

Token ve admin ID'leri iki şekilde verilebilir:
  Ortam değişkeni (Railway > Variables):  BOT_TOKEN, ADMIN_IDS (virgülle ayır: 111,222)
  2) Aşağıdaki varsayılan değerleri doğrudan düzenleyerek.
"""
import os

# ----------------------------------------------------------------------------
# Zorunlu ayarlar
# ----------------------------------------------------------------------------
BOT_TOKEN = os.getenv("BOT_TOKEN", "")

_admin_raw = os.getenv("ADMIN_IDS", "")
ADMIN_IDS = {
    int(x) for x in _admin_raw.replace(" ", "").split(",") if x.lstrip("-").isdigit()
}

# ----------------------------------------------------------------------------
# Genel ayarlar
# ----------------------------------------------------------------------------
DB_PATH = os.getenv("DB_PATH", "vcoin_bot.db")
CURRENCY_NAME = "V Coin"
REFERRAL_REWARD = int(os.getenv("REFERRAL_REWARD", "2"))  # davet başına ödül (Admin > Ayarlar'dan değişir)
START_BALANCE = int(os.getenv("START_BALANCE", "10"))    # üyelik doğrulayan yeni kullanıcıya hoş geldin coin'i (Admin > Ayarlar)
FREE_VIDEOS = int(os.getenv("FREE_VIDEOS", "2"))  # kanal/grup katılımı istenmeden önce alınabilecek video sayısı (Admin > Ayarlar'dan değişir, 0 = baştan zorunlu)
DEFAULT_TYPE_PRICE = int(os.getenv("DEFAULT_TYPE_PRICE", "1"))  # fiyatı girilmemiş kategori/tür için varsayılan
ACTIVE_DAYS = 7              # "aktif kullanıcı" = son N gün içinde işlem yapan
PAGE_SIZE = 8                # liste sayfa boyutu
HISTORY_PAGE_SIZE = 10       # işlem geçmişi sayfa boyutu
MEMBERSHIP_CACHE_TTL = 20    # saniye (buton tıklamalarında API'yi yormamak için)
BROADCAST_DELAY = 0.05       # duyuruda mesajlar arası bekleme (sn)

# ----------------------------------------------------------------------------
# İlk kurulumda veritabanına yazılan varsayılanlar.
# Sonrasında hepsi Admin Paneli > Başlangıç Ayarı üzerinden değiştirilebilir.
# ----------------------------------------------------------------------------
DEFAULT_CHANNELS = {
    1: {
        "title": "📢 1. Kanala Katıl",
        "url": os.getenv("CHANNEL1_URL", "https://t.me/kanal1"),
        "chat": os.getenv("CHANNEL1_CHAT", "@kanal1"),
    },
    2: {
        "title": "💬 2. Gruba Katıl",
        "url": os.getenv("CHANNEL2_URL", "https://t.me/kanal2"),
        "chat": os.getenv("CHANNEL2_CHAT", "@kanal2"),
    },
}

DEFAULT_START_TEXT = (
    "✨ <b>V Coin Dünyasına Hoş Geldin!</b>\n\n"
    "Devam edebilmek için aşağıdaki kanal ve gruba katılman gerekiyor.\n\n"
    "1️⃣ Kanala / gruba katıl\n"
    "2️⃣ <b>Üyeliğimi Kontrol Et</b> butonuna bas\n\n"
    "Doğrulama sonrası kaldığın yerden devam edebilirsin 🚀"
)

DEFAULT_CHECK_BUTTON = "✅ Üyeliğimi Kontrol Et"
