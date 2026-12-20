"""SQLite veritabanı katmanı.

Tüm yazma işlemleri tek bir bağlantı + RLock üzerinden, gerektiğinde
BEGIN IMMEDIATE transaction'ı ile yapılır. Böylece bakiye işlemleri atomiktir
ve eşzamanlı isteklerde çakışma olmaz.
"""
import sqlite3
import threading
import time
from contextlib import contextmanager

import config

MAX_SQL_INT = 2**63 - 1
MAX_BALANCE = 10**15  # bakiye üst sınırı (taşmayı önler)

_lock = threading.RLock()
_conn = None

# Kategori içinde satılabilen içerik türleri (link = Instagram vb. bağlantılar)
# video_long / video_short: süreye göre otomatik ayrılan videolar (sınırlar Admin > Ayarlar'dan değişir).
# "video": eski videolar ve iki sınır arasında kalan (ör. 1-3 dk) videolar.
# album: kaynak kanaldaki albüm (aynı anda atılan çoklu medya). Üyeleri ayrıca tekli olarak da havuzdadır.
# album_long / album_short: içinde uzun video olan / yalnızca kısa video(+foto) içeren albümler; album: diğerleri.
FILE_TYPES = (
    "video_long", "video_short", "video", "album_long", "album_short", "album",
    "photo", "animation", "document", "link",
)
ALBUM_TYPES = ("album", "album_long", "album_short")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id     INTEGER PRIMARY KEY,
    username    TEXT,
    first_name  TEXT,
    balance     INTEGER NOT NULL DEFAULT 0 CHECK (balance >= 0),
    is_banned   INTEGER NOT NULL DEFAULT 0,
    verified    INTEGER NOT NULL DEFAULT 0,
    videos_received INTEGER NOT NULL DEFAULT 0,
    referred_by INTEGER,
    joined_at   INTEGER NOT NULL,
    last_active INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS bans (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    admin_id   INTEGER,
    action     TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS media (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    file_id     TEXT NOT NULL,
    file_type   TEXT NOT NULL,
    price       INTEGER NOT NULL DEFAULT 0 CHECK (price >= 0),
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS referrals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    inviter_id  INTEGER NOT NULL,
    invited_id  INTEGER NOT NULL UNIQUE,
    rewarded    INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL,
    rewarded_at INTEGER
);

CREATE TABLE IF NOT EXISTS transactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL,
    amount        INTEGER NOT NULL,
    type          TEXT NOT NULL,
    description   TEXT,
    balance_after INTEGER NOT NULL,
    admin_id      INTEGER,
    created_at    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS broadcasts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id     INTEGER,
    content_type TEXT,
    preview      TEXT,
    total        INTEGER,
    success      INTEGER,
    failed       INTEGER,
    created_at   INTEGER NOT NULL
);

-- Kategoriye bağlı kaynak kanal/grup: buradaki medyalar rastgele havuza girer
CREATE TABLE IF NOT EXISTS category_sources (
    chat_id     INTEGER PRIMARY KEY,
    category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    title       TEXT,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS category_prices (
    category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    file_type   TEXT NOT NULL,
    price       INTEGER NOT NULL CHECK (price >= 0),
    PRIMARY KEY (category_id, file_type)
);

-- Kullanıcının daha önce aldığı içerikler: aynı içerik aynı kişiye 2. kez verilmez
CREATE TABLE IF NOT EXISTS user_media (
    user_id    INTEGER NOT NULL,
    media_id   INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, media_id)
);

-- Zorunlu giriş (kanal/grup katılım) butonları: istenildiği kadar eklenebilir
CREATE TABLE IF NOT EXISTS join_buttons (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    url        TEXT NOT NULL,
    chat       TEXT NOT NULL DEFAULT '',
    color      TEXT NOT NULL DEFAULT '',
    emoji_id   TEXT NOT NULL DEFAULT '',
    emoji_char TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);

-- Gönderilen videoların zamanlı silinmesi (bot yeniden başlasa da kaybolmaz)
CREATE TABLE IF NOT EXISTS pending_deletes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id    INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    delete_at  INTEGER NOT NULL
);

-- Admin panelinden eklenen yöneticiler (config'teki ana adminler bunun dışındadır, silinemez)
CREATE TABLE IF NOT EXISTS admins (
    user_id    INTEGER PRIMARY KEY,
    added_by   INTEGER,
    created_at INTEGER NOT NULL
);

-- Botun bulunduğu gruplar: /lock, /welcome ayarları burada tutulur
CREATE TABLE IF NOT EXISTS tg_groups (
    chat_id      INTEGER PRIMARY KEY,
    title        TEXT NOT NULL DEFAULT '',
    username     TEXT NOT NULL DEFAULT '',
    chat_type    TEXT NOT NULL DEFAULT '',
    active       INTEGER NOT NULL DEFAULT 1,
    lock_on      INTEGER NOT NULL DEFAULT 0,
    welcome_on   INTEGER NOT NULL DEFAULT 0,
    welcome_text TEXT NOT NULL DEFAULT '',
    updated_at   INTEGER NOT NULL
);

-- Gruplarda görülen üyeler (@kullanıcıadı / isimle arama için)
CREATE TABLE IF NOT EXISTS group_members (
    chat_id    INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    username   TEXT NOT NULL DEFAULT '',
    first_name TEXT NOT NULL DEFAULT '',
    last_name  TEXT NOT NULL DEFAULT '',
    last_seen  INTEGER NOT NULL,
    PRIMARY KEY (chat_id, user_id)
);

-- Admin panelinden gruba atılan videolar (aynı video aynı gruba tekrar atılmaz)
CREATE TABLE IF NOT EXISTS group_sent (
    chat_id  INTEGER NOT NULL,
    media_id INTEGER NOT NULL,
    sent_at  INTEGER NOT NULL,
    PRIMARY KEY (chat_id, media_id)
);

CREATE INDEX IF NOT EXISTS idx_gm_user    ON group_members(user_id);
CREATE INDEX IF NOT EXISTS idx_pd_time    ON pending_deletes(delete_at);
CREATE INDEX IF NOT EXISTS idx_tx_user    ON transactions(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_um_user    ON user_media(user_id);
CREATE INDEX IF NOT EXISTS idx_media_cat  ON media(category_id);
CREATE INDEX IF NOT EXISTS idx_ref_inv    ON referrals(inviter_id);
"""


def reclassify_albums():
    """Eski 'album' kayıtlarını (ve sınır ayarı değişince hepsini) uzun/kısa türüne göre günceller."""
    for r in _all("SELECT id, category_id, source_chat, group_id, file_type FROM media WHERE file_type IN ('album','album_long','album_short')"):
        kind = _album_kind(r["category_id"], r["source_chat"], r["group_id"])
        if kind != r["file_type"]:
            _exec("UPDATE media SET file_type=? WHERE id=?", (kind, r["id"]))


def _default_settings():
    d = {
        "start_text": config.DEFAULT_START_TEXT,
        "start_media_type": "",
        "start_media_id": "",
        "check_btn_text": config.DEFAULT_CHECK_BUTTON,
        "start_balance": str(config.START_BALANCE),
        "referral_reward": str(config.REFERRAL_REWARD),
        "emoji_map": "{}",
        "emoji_buttons": "1",
        "emoji_autoconvert": "0",  # normal emojileri otomatik premiuma çevirme (varsayılan kapalı)
        "send_mode": "copy",
        "video_short_max": "60",   # saniye: bu süre ve altı = kısa video
        "video_long_min": "180",   # saniye: bu süre ve üstü = uzun video
        "free_videos": str(config.FREE_VIDEOS),  # kanal katılımı istenmeden önce alınabilecek video sayısı
    }
    for n, ch in config.DEFAULT_CHANNELS.items():
        d[f"ch{n}_title"] = ch["title"]
        d[f"ch{n}_url"] = ch["url"]
        d[f"ch{n}_chat"] = ch["chat"]
    return d


def _now():
    return int(time.time())


@contextmanager
def tx():
    """Atomik transaction. İç içe kullanılmaz."""
    with _lock:
        _conn.execute("BEGIN IMMEDIATE")
        try:
            yield _conn
        except BaseException:
            _conn.execute("ROLLBACK")
            raise
        else:
            _conn.execute("COMMIT")


def _one(sql, params=()):
    with _lock:
        return _conn.execute(sql, params).fetchone()


def _all(sql, params=()):
    with _lock:
        return _conn.execute(sql, params).fetchall()


def _exec(sql, params=()):
    with _lock:
        cur = _conn.execute(sql, params)
        return cur.rowcount, cur.lastrowid


def init_db():
    global _conn
    _conn = sqlite3.connect(config.DB_PATH, check_same_thread=False, isolation_level=None)
    _conn.row_factory = sqlite3.Row
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.execute("PRAGMA foreign_keys=ON")
    _conn.execute("PRAGMA busy_timeout=5000")
    _conn.executescript(SCHEMA)
    for k, v in _default_settings().items():
        _conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
    # Eski sürümden geçiş: kaynak kanal/grup mesaj bilgisi için medya tablosuna sütunlar
    cols = {r["name"] for r in _conn.execute("PRAGMA table_info(media)")}
    if "source_chat" not in cols:
        _conn.execute("ALTER TABLE media ADD COLUMN source_chat INTEGER")
        _conn.execute("ALTER TABLE media ADD COLUMN source_msg INTEGER")
    _conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_media_src ON media(category_id, source_chat, source_msg) "
        "WHERE source_chat IS NOT NULL"
    )
    # Eski sürümden geçiş: medyaların tek tek fiyatı yerine kategori+tür fiyatı kullanılır.
    # Fiyatı henüz girilmemiş her (kategori, tür) için eski medya fiyatlarının ortalaması yazılır.
    # YALNIZCA 1 kez çalışır (aksi halde yeni türler yeniden başlatmada sessizce 0 fiyata düşerdi).
    if get_setting("price_migrated") != "1":
        _conn.execute(
            "INSERT OR IGNORE INTO category_prices (category_id, file_type, price) "
            "SELECT category_id, file_type, CAST(ROUND(AVG(price)) AS INTEGER) FROM media "
            "GROUP BY category_id, file_type"
        )
        set_setting("price_migrated", "1")
    reload_admins()
    # Video süresi (otomatik silme uyarısı için) ve albüm grup kimliği
    if "duration" not in cols:
        _conn.execute("ALTER TABLE media ADD COLUMN duration INTEGER")
    if "group_id" not in cols:
        _conn.execute("ALTER TABLE media ADD COLUMN group_id TEXT")
    if "in_album" not in cols:  # elle kurulan albümün üyesi: tekli olarak satılmaz/sayılmaz
        _conn.execute("ALTER TABLE media ADD COLUMN in_album INTEGER NOT NULL DEFAULT 0")
    if "src_date" not in cols:  # kaynaktaki orijinal gönderi saati (albüm kimliği yoksa albümü saatten tanımak için)
        _conn.execute("ALTER TABLE media ADD COLUMN src_date INTEGER")
    if "pos" not in cols:  # elle yüklenen albüm üyelerinin sırası (yükleme mesajının id'si)
        _conn.execute("ALTER TABLE media ADD COLUMN pos INTEGER")
    _conn.execute("CREATE INDEX IF NOT EXISTS idx_media_grp ON media(source_chat, group_id)")
    _conn.execute("DROP INDEX IF EXISTS idx_media_album")  # eski sürüm yalnızca 'album' türünü kapsıyordu
    _conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_media_album2 ON media(category_id, group_id) "
        "WHERE file_type IN ('album','album_long','album_short')"
    )
    # Ücretsiz video hakkı: kullanıcının şimdiye kadar aldığı video sayısı (kanal zorunluluğu bunu sayar)
    ucols = {r["name"] for r in _conn.execute("PRAGMA table_info(users)")}
    if "videos_received" not in ucols:
        _conn.execute("ALTER TABLE users ADD COLUMN videos_received INTEGER NOT NULL DEFAULT 0")
    # Kategori başlığı için premium emoji sütunları
    ccols = {r["name"] for r in _conn.execute("PRAGMA table_info(categories)")}
    if "emoji_id" not in ccols:
        _conn.execute("ALTER TABLE categories ADD COLUMN emoji_id TEXT NOT NULL DEFAULT ''")
        _conn.execute("ALTER TABLE categories ADD COLUMN emoji_char TEXT NOT NULL DEFAULT ''")
    # Eski sürümden geçiş: sabit 1./2. buton -> join_buttons tablosu (yalnızca 1 kez)
    if get_setting("join_migrated") != "1":
        if not _one("SELECT 1 FROM join_buttons LIMIT 1"):
            for n in (1, 2):
                title, url, chat = get_setting(f"ch{n}_title"), get_setting(f"ch{n}_url"), get_setting(f"ch{n}_chat")
                if url or chat:
                    _conn.execute(
                        "INSERT INTO join_buttons (title, url, chat, created_at) VALUES (?, ?, ?, ?)",
                        (title or f"Kanal {n}", url or "", chat or "", _now()),
                    )
        set_setting("join_migrated", "1")
    reclassify_albums()


# ----------------------------------------------------------------------------
# Yöneticiler (panelden eklenenler)
# ----------------------------------------------------------------------------
_extra_admins = set()


def reload_admins():
    global _extra_admins
    _extra_admins = {r["user_id"] for r in _all("SELECT user_id FROM admins")}


def is_extra_admin(user_id):
    return user_id in _extra_admins


def list_extra_admins():
    return _all("SELECT a.*, u.username, u.first_name FROM admins a LEFT JOIN users u ON u.user_id=a.user_id ORDER BY a.created_at")


def add_extra_admin(user_id, added_by=None):
    """True: eklendi, False: zaten yönetici."""
    if abs(user_id) > MAX_SQL_INT:
        return False
    n, _ = _exec("INSERT OR IGNORE INTO admins (user_id, added_by, created_at) VALUES (?, ?, ?)", (user_id, added_by, _now()))
    reload_admins()
    return n > 0


def remove_extra_admin(user_id):
    n, _ = _exec("DELETE FROM admins WHERE user_id=?", (user_id,))
    reload_admins()
    return n > 0


# ----------------------------------------------------------------------------
# Ayarlar
# ----------------------------------------------------------------------------
def get_setting(key, default=""):
    row = _one("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row and row["value"] is not None else default


def set_setting(key, value):
    _exec(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def _int_setting(key, default):
    try:
        return max(0, int(get_setting(key, str(default))))
    except (TypeError, ValueError):
        return default


def get_start_balance():
    return _int_setting("start_balance", config.START_BALANCE)


def get_referral_reward():
    return _int_setting("referral_reward", config.REFERRAL_REWARD)


def get_free_videos():
    """Kanallara katılmadan önce alınabilecek video sayısı (0 = baştan zorunlu)."""
    return _int_setting("free_videos", config.FREE_VIDEOS)


def videos_received(user_id):
    row = _one("SELECT videos_received FROM users WHERE user_id=?", (user_id,))
    return row["videos_received"] if row else 0


def _is_video_item(c, media):
    """Bu içerik 'video alındı' sayılır mı? Video türleri ve içinde video olan albümler."""
    ft = media["file_type"]
    if ft.startswith("video"):
        return True
    if ft in ALBUM_TYPES:
        return c.execute(
            "SELECT 1 FROM media WHERE category_id=? AND source_chat IS ? AND group_id=? "
            "AND file_type LIKE 'video%' LIMIT 1",
            (media["category_id"], media["source_chat"], media["group_id"]),
        ).fetchone() is not None
    return False


MAX_JOIN_BUTTONS = 10
JOIN_COLORS = ("", "primary", "success", "danger")  # "" = varsayılan (gri)


def get_channels():
    """Zorunlu giriş butonları (üyelik kontrolü ve başlangıç ekranı bunu kullanır)."""
    return _all("SELECT * FROM join_buttons ORDER BY id")


def get_join_button(btn_id):
    return _one("SELECT * FROM join_buttons WHERE id=?", (btn_id,))


def count_join_buttons():
    return _one("SELECT COUNT(*) AS n FROM join_buttons")["n"]


def add_join_button(title, url, chat="", emoji_id="", emoji_char=""):
    """Yeni zorunlu buton ekler. Sınır aşılırsa None, aksi halde yeni id döner."""
    if count_join_buttons() >= MAX_JOIN_BUTTONS:
        return None
    _, rid = _exec(
        "INSERT INTO join_buttons (title, url, chat, emoji_id, emoji_char, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (title, url, chat or "", emoji_id or "", emoji_char or "", _now()),
    )
    return rid


def update_join_button(btn_id, title, url, chat="", emoji_id="", emoji_char=""):
    n, _ = _exec(
        "UPDATE join_buttons SET title=?, url=?, chat=?, emoji_id=?, emoji_char=? WHERE id=?",
        (title, url, chat or "", emoji_id or "", emoji_char or "", btn_id),
    )
    return n > 0


def set_join_color(btn_id, color):
    if color not in JOIN_COLORS:
        return False
    n, _ = _exec("UPDATE join_buttons SET color=? WHERE id=?", (color, btn_id))
    return n > 0


def delete_join_button(btn_id):
    n, _ = _exec("DELETE FROM join_buttons WHERE id=?", (btn_id,))
    return n > 0


# ----------------------------------------------------------------------------
# Video türü (süreye göre)
# ----------------------------------------------------------------------------
def get_video_limits():
    """(kısa_video_en_fazla_sn, uzun_video_en_az_sn). 0 = o tür kapalı."""
    return _int_setting("video_short_max", 60), _int_setting("video_long_min", 180)


def classify_video(duration):
    """Video süresine (sn) göre tür: video_short | video_long | video (arada kalan / süresi bilinmeyen)."""
    try:
        d = int(duration)
    except (TypeError, ValueError):
        return "video"
    short_max, long_min = get_video_limits()
    if short_max > 0 and d <= short_max:
        return "video_short"
    if long_min > 0 and d >= long_min:
        return "video_long"
    return "video"


# ----------------------------------------------------------------------------
# Kullanıcılar
# ----------------------------------------------------------------------------
def get_user(user_id):
    return _one("SELECT * FROM users WHERE user_id=?", (user_id,))


def find_user(query):
    q = (query or "").strip()
    if not q:
        return None
    if q.lstrip("-").isdigit():
        n = int(q)
        if abs(n) > MAX_SQL_INT:  # SQLite INTEGER sınırı: aşırı büyük sayı = böyle bir kullanıcı yok
            return None
        return get_user(n)
    return _one("SELECT * FROM users WHERE LOWER(username)=LOWER(?)", (q.lstrip("@"),))


def upsert_user(user_id, username, first_name, referrer=None):
    """Kullanıcıyı oluşturur/günceller. (row, created) döner.

    Referans yalnızca kullanıcı İLK KEZ oluşturulurken kaydedilir; kendi kendini
    davet etme ve mevcut kullanıcıyı referans gösterme engellenir.
    """
    now = _now()
    with tx() as c:
        row = c.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        created = False
        if row is None:
            ref = None
            if (
                referrer
                and referrer != user_id
                and c.execute("SELECT 1 FROM users WHERE user_id=?", (referrer,)).fetchone()
            ):
                ref = referrer
            c.execute(
                "INSERT INTO users (user_id, username, first_name, referred_by, joined_at, last_active) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, username, first_name, ref, now, now),
            )
            if ref:
                c.execute(
                    "INSERT OR IGNORE INTO referrals (inviter_id, invited_id, created_at) VALUES (?, ?, ?)",
                    (ref, user_id, now),
                )
            created = True
        else:
            c.execute(
                "UPDATE users SET username=?, first_name=?, last_active=? WHERE user_id=?",
                (username, first_name, now, user_id),
            )
        row = c.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
    return row, created


def set_verified(user_id):
    _exec("UPDATE users SET verified=1 WHERE user_id=?", (user_id,))


def set_ban(user_id, banned, admin_id=None):
    with tx() as c:
        cur = c.execute("UPDATE users SET is_banned=? WHERE user_id=?", (1 if banned else 0, user_id))
        if cur.rowcount == 0:
            return False
        c.execute(
            "INSERT INTO bans (user_id, admin_id, action, created_at) VALUES (?, ?, ?, ?)",
            (user_id, admin_id, "ban" if banned else "unban", _now()),
        )
    return True


def broadcast_targets():
    rows = _all("SELECT user_id FROM users WHERE is_banned=0")
    return [r["user_id"] for r in rows]


# ----------------------------------------------------------------------------
# Coin işlemleri
# ----------------------------------------------------------------------------
def change_balance(user_id, amount, tx_type, description="", admin_id=None):
    """Atomik bakiye değişimi. (status, yeni_bakiye) döner.
    status: ok | no_user | insufficient | overflow
    """
    with tx() as c:
        row = c.execute("SELECT balance FROM users WHERE user_id=?", (user_id,)).fetchone()
        if not row:
            return "no_user", 0
        new = row["balance"] + amount
        if new < 0:
            return "insufficient", row["balance"]
        if new > MAX_BALANCE:
            return "overflow", row["balance"]
        c.execute("UPDATE users SET balance=? WHERE user_id=?", (new, user_id))
        c.execute(
            "INSERT INTO transactions (user_id, amount, type, description, balance_after, admin_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, amount, tx_type, description, new, admin_id, _now()),
        )
    return "ok", new


def grant_welcome(user_id):
    """Hoş geldin bonusunu (ilk üyelik doğrulamasında) YALNIZCA 1 kez verir.
    Verilen miktarı döner; daha önce verildiyse / miktar 0 ise None."""
    with tx() as c:
        user = c.execute("SELECT balance FROM users WHERE user_id=?", (user_id,)).fetchone()
        if not user:
            return None
        if c.execute(
            "SELECT 1 FROM transactions WHERE user_id=? AND type='welcome'", (user_id,)
        ).fetchone():
            return None
        amount = get_start_balance()
        if amount <= 0:
            return None
        new = user["balance"] + amount
        c.execute("UPDATE users SET balance=? WHERE user_id=?", (new, user_id))
        c.execute(
            "INSERT INTO transactions (user_id, amount, type, description, balance_after, created_at) "
            "VALUES (?, ?, 'welcome', 'Hoş geldin bonusu', ?, ?)",
            (user_id, amount, new, _now()),
        )
    return amount


def _price(c, cat_id, file_type):
    row = c.execute(
        "SELECT price FROM category_prices WHERE category_id=? AND file_type=?", (cat_id, file_type)
    ).fetchone()
    return row["price"] if row else config.DEFAULT_TYPE_PRICE


def purchase_random(user_id, cat_id, file_type):
    """Kategoriden, kullanıcının DAHA ÖNCE ALMADIĞI rastgele bir içerik satın alır.
    (status, bakiye, media_row, fiyat) döner.
    status: ok | no_user | empty | insufficient
    'empty' ve 'insufficient' durumlarında ücret alınmaz.
    """
    with tx() as c:
        user = c.execute("SELECT balance FROM users WHERE user_id=?", (user_id,)).fetchone()
        if not user:
            return "no_user", 0, None, 0
        price = _price(c, cat_id, file_type)
        media = c.execute(
            "SELECT m.* FROM media m WHERE m.category_id=? AND m.file_type=? AND m.in_album=0 "
            "AND NOT EXISTS (SELECT 1 FROM user_media um WHERE um.user_id=? AND um.media_id=m.id) "
            "ORDER BY RANDOM() LIMIT 1",
            (cat_id, file_type, user_id),
        ).fetchone()
        if not media:
            return "empty", user["balance"], None, price
        if user["balance"] < price:
            return "insufficient", user["balance"], media, price
        new = user["balance"] - price
        c.execute("UPDATE users SET balance=? WHERE user_id=?", (new, user_id))
        c.execute(
            "INSERT INTO user_media (user_id, media_id, created_at) VALUES (?, ?, ?)",
            (user_id, media["id"], _now()),
        )
        if _is_video_item(c, media):
            c.execute("UPDATE users SET videos_received=videos_received+1 WHERE user_id=?", (user_id,))
        if price > 0:
            c.execute(
                "INSERT INTO transactions (user_id, amount, type, description, balance_after, created_at) "
                "VALUES (?, ?, 'purchase', ?, ?, ?)",
                (user_id, -price, f"Rastgele {file_type} (#{media['id']})", new, _now()),
            )
    return "ok", new, media, price


def refund_random(user_id, media_id, price):
    """Gönderim başarısız olursa ücreti iade eder ve içeriği 'alınmadı' yapar. Yeni bakiyeyi döner."""
    with tx() as c:
        removed = c.execute("DELETE FROM user_media WHERE user_id=? AND media_id=?", (user_id, media_id)).rowcount
        media = c.execute("SELECT * FROM media WHERE id=?", (media_id,)).fetchone()
        if removed and media and _is_video_item(c, media):
            c.execute(
                "UPDATE users SET videos_received=MAX(videos_received-1, 0) WHERE user_id=?", (user_id,)
            )
        row = c.execute("SELECT balance FROM users WHERE user_id=?", (user_id,)).fetchone()
        if not row:
            return 0
        new = row["balance"] + price
        if price > 0:
            c.execute("UPDATE users SET balance=? WHERE user_id=?", (new, user_id))
            c.execute(
                "INSERT INTO transactions (user_id, amount, type, description, balance_after, created_at) "
                "VALUES (?, ?, 'refund', ?, ?, ?)",
                (user_id, price, f"İade: #{media_id}", new, _now()),
            )
    return new


def count_transactions(user_id):
    return _one("SELECT COUNT(*) AS n FROM transactions WHERE user_id=?", (user_id,))["n"]


def list_transactions(user_id, limit, offset=0):
    return _all(
        "SELECT * FROM transactions WHERE user_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
        (user_id, limit, offset),
    )


# ----------------------------------------------------------------------------
# Referans
# ----------------------------------------------------------------------------
def reward_referral(invited_id):
    """Doğrulanan kullanıcının bekleyen referansını ödüllendirir (yalnızca 1 kez).
    (inviter_id, ödül, inviter_yeni_bakiye) veya None döner."""
    with tx() as c:
        ref = c.execute(
            "SELECT * FROM referrals WHERE invited_id=? AND rewarded=0", (invited_id,)
        ).fetchone()
        if not ref:
            return None
        inviter = c.execute(
            "SELECT balance FROM users WHERE user_id=?", (ref["inviter_id"],)
        ).fetchone()
        if not inviter:
            return None
        reward = get_referral_reward()
        c.execute(
            "UPDATE referrals SET rewarded=1, rewarded_at=? WHERE id=? AND rewarded=0",
            (_now(), ref["id"]),
        )
        new = inviter["balance"] + reward
        c.execute("UPDATE users SET balance=? WHERE user_id=?", (new, ref["inviter_id"]))
        c.execute(
            "INSERT INTO transactions (user_id, amount, type, description, balance_after, created_at) "
            "VALUES (?, ?, 'referral', ?, ?, ?)",
            (ref["inviter_id"], reward, f"Referans: {invited_id}", new, _now()),
        )
    return ref["inviter_id"], reward, new


def referral_stats(user_id):
    n = _one(
        "SELECT COUNT(*) AS n FROM referrals WHERE inviter_id=? AND rewarded=1", (user_id,)
    )["n"]
    coins = _one(
        "SELECT COALESCE(SUM(amount), 0) AS s FROM transactions WHERE user_id=? AND type='referral'",
        (user_id,),
    )["s"]
    return {"count": n, "coins": coins}


# ----------------------------------------------------------------------------
# Kategoriler & medya
# ----------------------------------------------------------------------------
def list_categories():
    return _all("SELECT * FROM categories ORDER BY name COLLATE NOCASE")


def get_category(cat_id):
    return _one("SELECT * FROM categories WHERE id=?", (cat_id,))


def add_category(name, emoji_id="", emoji_char=""):
    try:
        _, rid = _exec(
            "INSERT INTO categories (name, emoji_id, emoji_char, created_at) VALUES (?, ?, ?, ?)",
            (name, emoji_id or "", emoji_char or "", _now()),
        )
        return rid
    except sqlite3.IntegrityError:
        return None


def rename_category(cat_id, name, emoji_id="", emoji_char=""):
    """Ad değişir. Yeni adda premium emoji yoksa mevcut premium emoji korunur."""
    try:
        if emoji_id:
            n, _ = _exec(
                "UPDATE categories SET name=?, emoji_id=?, emoji_char=? WHERE id=?",
                (name, emoji_id, emoji_char or "", cat_id),
            )
        else:
            n, _ = _exec("UPDATE categories SET name=? WHERE id=?", (name, cat_id))
        return n > 0
    except sqlite3.IntegrityError:
        return False


def delete_category(cat_id):
    n, _ = _exec("DELETE FROM categories WHERE id=?", (cat_id,))
    return n > 0


def get_prices(cat_id):
    """{tür: fiyat} — fiyatı girilmemiş türler için varsayılan fiyat."""
    out = {t: config.DEFAULT_TYPE_PRICE for t in FILE_TYPES}
    for r in _all("SELECT file_type, price FROM category_prices WHERE category_id=?", (cat_id,)):
        out[r["file_type"]] = r["price"]
    return out


def set_price(cat_id, file_type, price):
    if file_type not in FILE_TYPES or price < 0:
        return False
    _exec(
        "INSERT INTO category_prices (category_id, file_type, price) VALUES (?, ?, ?) "
        "ON CONFLICT(category_id, file_type) DO UPDATE SET price=excluded.price",
        (cat_id, file_type, price),
    )
    return True


def type_counts(cat_id):
    """Kategorideki toplam içerik sayısı: {tür: adet}."""
    rows = _all("SELECT file_type, COUNT(*) AS n FROM media WHERE category_id=? AND in_album=0 GROUP BY file_type", (cat_id,))
    return {r["file_type"]: r["n"] for r in rows}


def unseen_counts(user_id, cat_id):
    """Kullanıcının henüz almadığı içerik sayısı: {tür: adet}."""
    rows = _all(
        "SELECT m.file_type, COUNT(*) AS n FROM media m WHERE m.category_id=? AND m.in_album=0 "
        "AND NOT EXISTS (SELECT 1 FROM user_media um WHERE um.user_id=? AND um.media_id=m.id) "
        "GROUP BY m.file_type",
        (cat_id, user_id),
    )
    return {r["file_type"]: r["n"] for r in rows}


# ---- kaynak kanal / grup ----
def add_source(cat_id, chat_id, title):
    """False: bu sohbet zaten başka bir kategoriye bağlı."""
    row = _one("SELECT category_id FROM category_sources WHERE chat_id=?", (chat_id,))
    if row and row["category_id"] != cat_id:
        return False
    _exec(
        "INSERT INTO category_sources (chat_id, category_id, title, created_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title",
        (chat_id, cat_id, title, _now()),
    )
    return True


def remove_source(chat_id):
    n, _ = _exec("DELETE FROM category_sources WHERE chat_id=?", (chat_id,))
    return n > 0


def get_source(chat_id):
    return _one("SELECT * FROM category_sources WHERE chat_id=?", (chat_id,))


def list_sources(cat_id):
    return _all("SELECT * FROM category_sources WHERE category_id=? ORDER BY created_at", (cat_id,))


def add_source_media(cat_id, file_type, src_chat, src_msg, duration=None, group_id=None, src_date=None):
    """Kaynaktaki mesajı havuza ekler. Zaten varsa None, yeni kayıtsa id döner."""
    try:
        _, rid = _exec(
            "INSERT INTO media (category_id, title, file_id, file_type, price, created_at, source_chat, source_msg, duration, group_id, src_date) "
            "VALUES (?, '', '', ?, 0, ?, ?, ?, ?, ?, ?)",
            (cat_id, file_type, _now(), src_chat, src_msg, duration, group_id or None, src_date),
        )
        return rid
    except sqlite3.IntegrityError:
        return None


def _album_kind(cat_id, src_chat, group_id):
    """Albümün türü, üye videolarının süresine göre: içinde uzun video varsa album_long;
    videoların hepsi kısaysa album_short; diğer durumlar (foto, arada kalan video...) album."""
    rows = _all(
        "SELECT file_type FROM media WHERE category_id=? AND source_chat IS ? AND group_id=? "
        "AND file_type NOT LIKE 'album%'",
        (cat_id, src_chat, group_id),
    )
    kinds = {r["file_type"] for r in rows}
    if "video_long" in kinds:
        return "album_long"
    vids = {k for k in kinds if k.startswith("video")}
    if vids == {"video_short"}:
        return "album_short"
    return "album"


def _ensure_album(cat_id, src_chat, group_id):
    """Aynı albümden (media_group_id) en az 2 üye varsa TEK albüm kaydı oluşturur; zaten varsa türünü
    (uzun/kısa) güncel üyelere göre yeniler. Yeni kayıt açıldıysa id, aksi halde None döner."""
    if not group_id:
        return None
    with _lock:
        rows = _all(
            "SELECT source_msg FROM media WHERE category_id=? AND source_chat IS ? AND group_id=? "
            "AND file_type NOT LIKE 'album%'",
            (cat_id, src_chat, group_id),
        )
        if len(rows) < 2:
            return None
        kind = _album_kind(cat_id, src_chat, group_id)
        exist = _one(
            "SELECT id, file_type FROM media WHERE category_id=? AND group_id=? AND source_chat IS ? "
            "AND file_type IN ('album','album_long','album_short')",
            (cat_id, group_id, src_chat),
        )
        if exist:
            if exist["file_type"] != kind:
                _exec("UPDATE media SET file_type=? WHERE id=?", (kind, exist["id"]))
                # fiyat/kullanıcı kayıtları id'ye bağlı olduğundan satın alınmışlık korunur
            return None
        msg = -min(r["source_msg"] for r in rows) if src_chat is not None else None
        try:
            _, rid = _exec(
                "INSERT INTO media (category_id, title, file_id, file_type, price, created_at, source_chat, source_msg, group_id) "
                "VALUES (?, '', '', ?, 0, ?, ?, ?, ?)",
                (cat_id, kind, _now(), src_chat, msg, group_id),
            )
            return rid
        except sqlite3.IntegrityError:
            return None


def ensure_album(cat_id, src_chat, group_id):
    """Kaynak kanal/grup albümü (bkz. _ensure_album)."""
    return _ensure_album(cat_id, src_chat, group_id)


def album_member_msgs(media):
    """Kaynak kanal albümünün mesaj id'leri (sıralı)."""
    rows = _all(
        "SELECT source_msg FROM media WHERE category_id=? AND source_chat IS ? AND group_id=? AND file_type NOT LIKE 'album%' "
        "ORDER BY source_msg",
        (media["category_id"], media["source_chat"], media["group_id"]),
    )
    return [r["source_msg"] for r in rows]


def album_members(media):
    """Elle yüklenen albümün üyeleri (yükleme sırasıyla)."""
    return _all(
        "SELECT * FROM media WHERE category_id=? AND source_chat IS NULL AND group_id=? AND file_type NOT LIKE 'album%' "
        "ORDER BY COALESCE(pos, id), id",
        (media["category_id"], media["group_id"]),
    )


def album_has_video(media):
    return _one(
        "SELECT 1 FROM media WHERE category_id=? AND source_chat IS ? AND group_id=? AND file_type LIKE 'video%'",
        (media["category_id"], media["source_chat"], media["group_id"]),
    ) is not None


def source_media_scanned(cat_id, src_chat, src_msg):
    """Mesaj havuzda VE albüm bilgisi (grup kimliği ya da gönderi saati) kayıtlı mı?
    Eski sürümde taranan, saati kayıtsız mesajlar bir kez daha taranır."""
    return _one(
        "SELECT 1 FROM media WHERE category_id=? AND source_chat=? AND source_msg=? "
        "AND (group_id IS NOT NULL OR src_date IS NOT NULL)",
        (cat_id, src_chat, src_msg),
    ) is not None


def update_source_meta(cat_id, src_chat, src_msg, duration, group_id, src_date, file_type):
    _exec(
        "UPDATE media SET duration=COALESCE(?, duration), group_id=COALESCE(?, group_id), src_date=?, file_type=? "
        "WHERE category_id=? AND source_chat=? AND source_msg=? AND file_type NOT LIKE 'album%'",
        (duration, group_id or None, src_date, file_type, cat_id, src_chat, src_msg),
    )


def regroup_by_date(cat_id, src_chat):
    """Albüm kimliği (media_group_id) gelmediyse: ardışık mesaj numaralı ve AYNI saniyede gönderilmiş
    en az 2 medyayı albüm sayar (Telegram albüm öğelerini aynı anda yayınlar). Oluşan albüm sayısını döner."""
    rows = _all(
        "SELECT source_msg, src_date FROM media WHERE category_id=? AND source_chat=? AND group_id IS NULL "
        "AND src_date IS NOT NULL AND file_type NOT LIKE 'album%' ORDER BY source_msg",
        (cat_id, src_chat),
    )
    clusters, cur = [], []
    for r in rows:
        if cur and r["source_msg"] == cur[-1]["source_msg"] + 1 and r["src_date"] == cur[-1]["src_date"]:
            cur.append(r)
        else:
            if len(cur) >= 2:
                clusters.append(cur)
            cur = [r]
    if len(cur) >= 2:
        clusters.append(cur)
    made = 0
    for cl in clusters:
        gid = f"d{cl[0]['src_date']}_{cl[0]['source_msg']}"
        for r in cl:
            _exec(
                "UPDATE media SET group_id=? WHERE category_id=? AND source_chat=? AND source_msg=?",
                (gid, cat_id, src_chat, r["source_msg"]),
            )
        if _ensure_album(cat_id, src_chat, gid):
            made += 1
    return made


def source_media_exists(cat_id, src_chat, src_msg):
    return _one(
        "SELECT 1 FROM media WHERE category_id=? AND source_chat=? AND source_msg=?",
        (cat_id, src_chat, src_msg),
    ) is not None


def link_exists(cat_id, url):
    return _one(
        "SELECT 1 FROM media WHERE category_id=? AND file_type='link' AND file_id=?", (cat_id, url)
    ) is not None


def add_media(cat_id, title, file_id, file_type, price=0, duration=None, group_id=None, pos=None, in_album=0):
    """Elle yüklenen içerik. group_id: Telegram albümünün (media_group_id) kimliği."""
    _, rid = _exec(
        "INSERT INTO media (category_id, title, file_id, file_type, price, created_at, duration, group_id, pos, in_album) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (cat_id, title, file_id, file_type, price, _now(), duration, group_id or None, pos, 1 if in_album else 0),
    )
    return rid


def create_manual_album(cat_id, items):
    """Adminin elle seçtiği medyalardan TEK albüm kurar. items: [{ftype, file_id, duration, title}] (2-10 adet).
    Üyeler tekli olarak satılmaz (in_album=1). Albüm kaydının id'sini döner; 2'den az öğe varsa None."""
    if len(items) < 2:
        return None
    gid = f"m{_now()}_{items[0]['file_id'][-8:]}"
    with tx() as c:
        for i, it in enumerate(items):
            c.execute(
                "INSERT INTO media (category_id, title, file_id, file_type, price, created_at, duration, group_id, pos, in_album) "
                "VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, 1)",
                (cat_id, it.get("title") or "", it["file_id"], it["ftype"], _now(), it.get("duration"), gid, i),
            )
    return _ensure_album(cat_id, None, gid) or None


def ensure_manual_album(cat_id, group_id):
    """Elle yüklenen albüm (bkz. _ensure_album)."""
    return _ensure_album(cat_id, None, group_id)


# ---- zamanlı silme ----
def schedule_delete(chat_id, message_id, delay):
    _exec(
        "INSERT INTO pending_deletes (chat_id, message_id, delete_at) VALUES (?, ?, ?)",
        (chat_id, message_id, _now() + int(delay)),
    )


def due_deletes(limit=50):
    return _all("SELECT * FROM pending_deletes WHERE delete_at<=? ORDER BY delete_at LIMIT ?", (_now(), limit))


def done_delete(row_id):
    _exec("DELETE FROM pending_deletes WHERE id=?", (row_id,))


def postpone_delete(row_id, delay):
    _exec("UPDATE pending_deletes SET delete_at=? WHERE id=?", (_now() + int(delay), row_id))


def get_media(media_id):
    return _one("SELECT * FROM media WHERE id=?", (media_id,))


def count_media(cat_id):
    return _one("SELECT COUNT(*) AS n FROM media WHERE category_id=? AND in_album=0", (cat_id,))["n"]


def list_media(cat_id, limit, offset=0):
    return _all(
        "SELECT * FROM media WHERE category_id=? AND in_album=0 ORDER BY id DESC LIMIT ? OFFSET ?",
        (cat_id, limit, offset),
    )


def delete_media(media_id):
    m = get_media(media_id)
    if m and m["file_type"] in ALBUM_TYPES and m["source_chat"] is None and m["group_id"]:
        _exec(  # elle kurulan albümün üyeleri de silinir
            "DELETE FROM media WHERE category_id=? AND source_chat IS NULL AND group_id=? AND in_album=1",
            (m["category_id"], m["group_id"]),
        )
    n, _ = _exec("DELETE FROM media WHERE id=?", (media_id,))
    return n > 0


# ----------------------------------------------------------------------------
# İstatistik & duyuru geçmişi
# ----------------------------------------------------------------------------
def get_stats():
    since = _now() - config.ACTIVE_DAYS * 86400
    return {
        "users": _one("SELECT COUNT(*) AS n FROM users")["n"],
        "active": _one(
            "SELECT COUNT(*) AS n FROM users WHERE is_banned=0 AND last_active>=?", (since,)
        )["n"],
        "banned": _one("SELECT COUNT(*) AS n FROM users WHERE is_banned=1")["n"],
        "referrals": _one("SELECT COUNT(*) AS n FROM referrals WHERE rewarded=1")["n"],
        "distributed": _one(
            "SELECT COALESCE(SUM(amount), 0) AS s FROM transactions "
            "WHERE type IN ('admin_add', 'referral', 'welcome')"
        )["s"],
        "spent": -_one(
            "SELECT COALESCE(SUM(amount), 0) AS s FROM transactions "
            "WHERE type IN ('purchase', 'refund')"
        )["s"],
        "categories": _one("SELECT COUNT(*) AS n FROM categories")["n"],
        "media": _one("SELECT COUNT(*) AS n FROM media")["n"],
    }


def log_broadcast(admin_id, content_type, preview, total, success, failed):
    _exec(
        "INSERT INTO broadcasts (admin_id, content_type, preview, total, success, failed, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (admin_id, content_type, (preview or "")[:200], total, success, failed, _now()),
    )


# ---- gruplar (moderasyon + gruba video) ----
def touch_group(chat_id, title="", username="", chat_type="", active=1):
    """Grubu kaydeder/günceller (ayarlarını bozmaz)."""
    _exec(
        "INSERT INTO tg_groups (chat_id, title, username, chat_type, active, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title, username=excluded.username, "
        "chat_type=excluded.chat_type, active=excluded.active, updated_at=excluded.updated_at",
        (chat_id, title or "", username or "", chat_type or "", 1 if active else 0, _now()),
    )


def get_group(chat_id):
    return _one("SELECT * FROM tg_groups WHERE chat_id=?", (chat_id,))


def list_groups(active_only=True):
    sql = "SELECT * FROM tg_groups"
    if active_only:
        sql += " WHERE active=1"
    return _all(sql + " ORDER BY title COLLATE NOCASE")


def set_group_lock(chat_id, on):
    _exec("UPDATE tg_groups SET lock_on=? WHERE chat_id=?", (1 if on else 0, chat_id))


def set_group_welcome(chat_id, on, text=None):
    if text is None:
        _exec("UPDATE tg_groups SET welcome_on=? WHERE chat_id=?", (1 if on else 0, chat_id))
    else:
        _exec("UPDATE tg_groups SET welcome_on=?, welcome_text=? WHERE chat_id=?", (1 if on else 0, text, chat_id))


def touch_member(chat_id, user_id, username, first_name, last_name):
    _exec(
        "INSERT INTO group_members (chat_id, user_id, username, first_name, last_name, last_seen) VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(chat_id, user_id) DO UPDATE SET username=excluded.username, first_name=excluded.first_name, "
        "last_name=excluded.last_name, last_seen=excluded.last_seen",
        (chat_id, user_id, username or "", first_name or "", last_name or "", _now()),
    )


def find_members(query, chat_id=None, limit=10):
    """Görülen üyelerde arama: sayı = ID, @ad = kullanıcı adı, diğerleri ad/soyad/kullanıcı adı içinde geçer.
    Aynı kullanıcı birden fazla grupta görülmüşse tek satır (en yeni) döner."""
    q = (query or "").strip()
    if not q:
        return []
    where, params = [], []
    if q.lstrip("-").isdigit():
        n = int(q)
        if abs(n) > MAX_SQL_INT:
            return []
        where.append("user_id=?")
        params.append(n)
    elif q.startswith("@") or (" " not in q and q.replace("_", "").isalnum() and q.isascii()):
        # önce tam kullanıcı adı; yoksa aşağıdaki bulanık arama devreye girer
        rows = _all(
            "SELECT user_id, username, first_name, last_name, MAX(last_seen) AS last_seen FROM group_members "
            "WHERE LOWER(username)=LOWER(?) GROUP BY user_id ORDER BY last_seen DESC LIMIT ?",
            (q.lstrip("@"), limit),
        )
        if rows:
            return rows
        like = "%" + q.lstrip("@").replace("%", "").replace("_", "\\_") + "%"
        where.append("(username LIKE ? ESCAPE '\\' OR first_name LIKE ? ESCAPE '\\' OR last_name LIKE ? ESCAPE '\\')")
        params += [like, like, like]
    else:
        like = "%" + q.replace("%", "").replace("_", "\\_") + "%"
        where.append("(username LIKE ? ESCAPE '\\' OR first_name LIKE ? ESCAPE '\\' OR last_name LIKE ? ESCAPE '\\' "
                     "OR (first_name || ' ' || last_name) LIKE ? ESCAPE '\\')")
        params += [like, like, like, like]
    if chat_id is not None:
        where.append("chat_id=?")
        params.append(chat_id)
    params.append(limit)
    return _all(
        "SELECT user_id, username, first_name, last_name, MAX(last_seen) AS last_seen FROM group_members "
        f"WHERE {' AND '.join(where)} GROUP BY user_id ORDER BY last_seen DESC LIMIT ?",
        tuple(params),
    )


def member_groups(user_id, limit=5):
    return _all(
        "SELECT g.title, g.chat_id FROM group_members m JOIN tg_groups g ON g.chat_id=m.chat_id "
        "WHERE m.user_id=? ORDER BY m.last_seen DESC LIMIT ?",
        (user_id, limit),
    )


def search_bot_users(query, limit=10):
    """Botun kendi kullanıcı tablosunda ad / kullanıcı adı araması."""
    q = (query or "").strip()
    if not q:
        return []
    like = "%" + q.lstrip("@").replace("%", "").replace("_", "\\_") + "%"
    return _all(
        "SELECT * FROM users WHERE username LIKE ? ESCAPE '\\' OR first_name LIKE ? ESCAPE '\\' "
        "ORDER BY last_active DESC LIMIT ?",
        (like, like, limit),
    )


def video_pool_counts(chat_id, cat_id):
    """Gruba henüz atılmamış video sayıları: {tür: adet} (yalnızca video türleri, albüm üyeleri hariç)."""
    rows = _all(
        "SELECT m.file_type, COUNT(*) AS n FROM media m WHERE m.category_id=? AND m.in_album=0 "
        "AND m.file_type LIKE 'video%' "
        "AND NOT EXISTS (SELECT 1 FROM group_sent gs WHERE gs.chat_id=? AND gs.media_id=m.id) "
        "GROUP BY m.file_type",
        (cat_id, chat_id),
    )
    return {r["file_type"]: r["n"] for r in rows}


def pick_group_videos(chat_id, cat_id, ftypes, limit):
    """Gruba daha önce atılmamış rastgele videolar (limit=0 → hepsi)."""
    marks = ",".join("?" for _ in ftypes)
    sql = (
        f"SELECT m.* FROM media m WHERE m.category_id=? AND m.in_album=0 AND m.file_type IN ({marks}) "
        "AND NOT EXISTS (SELECT 1 FROM group_sent gs WHERE gs.chat_id=? AND gs.media_id=m.id) ORDER BY RANDOM()"
    )
    params = [cat_id, *ftypes, chat_id]
    if limit and limit > 0:
        sql += " LIMIT ?"
        params.append(limit)
    return _all(sql, tuple(params))


def mark_group_sent(chat_id, media_id):
    _exec("INSERT OR IGNORE INTO group_sent (chat_id, media_id, sent_at) VALUES (?, ?, ?)", (chat_id, media_id, _now()))


def reset_group_sent(chat_id, cat_id):
    n, _ = _exec(
        "DELETE FROM group_sent WHERE chat_id=? AND media_id IN (SELECT id FROM media WHERE category_id=?)",
        (chat_id, cat_id),
    )
    return n
