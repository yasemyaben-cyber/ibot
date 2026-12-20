# V Coin Telegram Botu

Python + pyTelegramBotAPI (TeleBot) + SQLite ile yazılmış, tamamen Inline Keyboard tabanlı V Coin botu.

## Mimari

```
main.py        Giriş noktası, handler kayıtları, polling
config.py      Token, admin ID'leri, ödül miktarı, varsayılanlar
loader.py      Tek TeleBot nesnesi
database.py    SQLite katmanı (atomik bakiye / referans / satın alma işlemleri)
utils.py       Üyelik kontrolü, güvenli mesaj düzenleme, state, kilitler, user_guard
keyboards.py   Tüm Inline Keyboard tanımları
user.py        /start, üyelik doğrulama, ana menü, bakiye, profil
referral.py    Referans bağlantısı, istatistik, ödül bildirimi
categories.py  Kategoriler, türe göre rastgele içerik satın alma (aynı içerik kişiye 1 kez)
premium_emoji.py  Premium emoji (kategori/buton ikonları, isteğe bağlı otomatik çeviri) + buton rengi
group_tools.py Grup komutları: /ban /unban /mute /unmute /id /lock /welcome
groupvideo.py  Admin > 📤 Gruba Video Gönder (tekli / toplu)
admin.py       Admin paneli (kullanıcı, coin, kategori, istatistik, başlangıç ayarı, duyuru)
test_db.py     Veritabanı birim testleri
```

## Kurulum

1. Python 3.9+ gerekli.
2. Bağımlılıkları kur:
   ```bash
   pip install -r requirements.txt
   ```
3. @BotFather'dan bot oluşturup token al. Kendi Telegram ID'ni @userinfobot ile öğren.
4. Ayarları ver (iki yöntemden biri):
   - Ortam değişkeni:
     ```bash
     export BOT_TOKEN="123456:ABC..."
     export ADMIN_IDS="111111111,222222222"
     ```
   - veya `config.py` içindeki `BOT_TOKEN` ve `ADMIN_IDS` varsayılanlarını düzenle.
5. **Botu zorunlu kanal/gruplara YÖNETİCİ olarak ekle.** Aksi halde Telegram üyelik kontrolüne izin vermez.
6. Çalıştır:
   ```bash
   python main.py
   ```
7. Botta `/admin` yaz (veya ana menüdeki "🛡 Admin Paneli" butonu) ve
   **🎬 Başlangıç Ayarı** bölümünden:
   - **🔘 Zorunlu Giriş Butonları** bölümünden istediğin kadar (en fazla 10) buton ekle; her biri için yazı, bağlantı ve
     kontrol edilecek kanal (`@kullaniciadi` veya `-100...` ID) gir,
   - başlangıç medyasını ve mesajını ayarla,
   - **👁 Önizleme** ile kontrol et.

Özel (davet bağlantılı) kanallar için kontrol alanına `-100...` şeklinde sayısal kanal ID'si girilmelidir.

## Grup yönetimi ve gruba video gönderme

Botu gruba **yönetici** yap (Üyeleri kısıtla + Mesajları sil yetkileri). Komutları yalnızca grup yöneticileri
(ve botun adminleri) kullanabilir. Bot cevapları 30 sn sonra kendiliğinden silinir.

| Komut | Ne yapar |
|---|---|
| `/ban` | Mesaja yanıt vererek ya da `/ban @kullanici` / `/ban 123456` ile gruptan banlar. `/unban` banı kaldırır. |
| `/mute` | Susturur. Süreli: `/mute 30m`, `/mute 2h`, `/mute 1d` (dk / sa / g). Süresizse süre yazma. `/unmute` kaldırır. |
| `/id` | `/id @kullanici`, `/id 123456`, `/id Ad` ya da yanıt vererek. Bilgiler komutu yazan yöneticiye **özelden** gelir, grup mesajı silinir. Yönetici önce bota özelden `/start` yazmış olmalı. |
| `/lock` | Katıldı / ayrıldı / grup adı-fotoğrafı değişti / sesli sohbet gibi servis yazılarını siler. `/lock off` kapatır. |
| `/welcome` | `/welcome Merhaba {isim}, {grup} grubuna hoş geldin!` ile ayarlar (ya da bir mesaja yanıt vererek). Premium emoji ve biçim korunur. `/welcome off` kapatır. Yer tutucular: `{isim}` `{ad}` `{kullanici}` `{id}` `{grup}`. |

Notlar:
- `@kullanıcıadı` ve isimle arama, botun grupta **gördüğü** üyeler üzerinden çalışır. Bot kullanıcıyı hiç görmediyse
  mesajına yanıt vererek komutu yaz ya da ID kullan. Daha isabetli arama için BotFather > `/setprivacy` > **Disable**.
- Premium emojinin bot mesajında görünmesi Telegram'ın kuralına bağlıdır; görünmezse normal emojiyle gönderilir.
- Telegram, yöneticilere ban/mute yaptırmaz; bota da yetki verilmemişse işlem yetki hatası verir.

**Admin > 📤 Gruba Video Gönder:** grup seç → kategori seç → video türü (uzun / kısa / video / hepsi) → *Tekli* ya da
*Toplu* (5/10/20/50, hepsi veya elle sayı). Aynı video aynı gruba ikinci kez gitmez (kategori ekranından *Gönderim
Geçmişini Sıfırla*). Toplu gönderim arka planda, Telegram sınırına uygun aralıkla yapılır; ⛔ Durdur ile kesilebilir.
Grup listede yoksa gruba bir mesaj yaz ya da *Grup Ekle* ile ID / @kullanıcıadı gir. Gruba giden videolar 3 dk
otomatik silmeye **tabi değildir**.

## Yeni özellikler

- **Kanal zorunluluğu artık 2 videodan sonra:** Yeni kullanıcı `/start` ile doğrudan menüye girer, kanala katılmadan kategori
  fark etmeksizin **2 video** alabilir (video sayısı toplamdır; fotoğraf/GIF/dosya/link sayılmaz, içinde video olan albüm 1 sayılır).
  2. video gönderilince katılım ekranı gelir; hak dolduktan sonra botun hiçbir bölümü kanal/gruplara katılmadan açılmaz.
  Katılıp **Üyeliğimi Kontrol Et**'e basınca (ya da zaten üye olduğu için herhangi bir tuşa basınca) otomatik doğrulanır.
  Hak sayısı Admin > ⚙️ Ayarlar > **🎬 Ücretsiz Video Hakkı** ile değişir (0 = eskisi gibi baştan zorunlu).
  Hoş geldin coin'i artık ilk `/start`'ta verilir (aksi halde yeni kullanıcı video alamazdı); **davet ödülü** ise hâlâ
  kullanıcı kanallara katılıp doğrulanınca davet edene gider. Yöneticiler muaftır.

- **Zorunlu giriş butonları (sınırsız ekleme):** Admin > 🎬 Başlangıç Ayarı > 🔘 *Zorunlu Giriş Butonları* > ➕ *Yeni Zorunlu Buton Ekle*.
  Yazı → bağlantı → kontrol kanalı/grubu adımlarıyla eklenir; sonradan düzenlenir, silinir. Kullanıcı **hepsine** katılmadan botu
  kullanamaz. Yeni eklenen buton, daha önce doğrulanmış kullanıcılar için de hemen zorunlu olur. Kontrol alanına `-` yazarsan
  buton yalnızca link olur (üyelik kontrol edilmez). Eski 1./2. buton ilk açılışta otomatik bu listeye taşınır.
- **Buton renkleri:** Telegram'ın buton `style` özelliği (🔵 mavi / 🟢 yeşil / 🔴 kırmızı / ⚪ varsayılan).
  - Her zorunlu buton: butonun kendi ekranında **🎨 Renk**
  - Kontrol butonu: Başlangıç Ayarı > **🎨 Rengi**
  - Ana menü, kategori listesi ve içerik türü butonları: Admin > ⚙️ Ayarlar > **🎨 Buton Renkleri**
  Renkler Telegram'ın güncel sürümünde görünür; eski uygulamalarda butonlar gri kalır.
- **Uzun / Kısa video:** Her kategoride yeni **🎥 Uzun Video** ve **📱 Kısa Video** butonları. Video eklenirken (elle yükleme,
  kaynak kanal otomatik ekleme ve 🔎 Tara) süresine göre türü otomatik belirlenir:
  **kısa = 60 sn ve altı**, **uzun = 180 sn (3 dk) ve üstü**. Arada kalan videolar ve eski videolar «🎬 Video» altında durur
  (eskiler yeniden sınıflandırılmaz). Sınırlar Admin > ⚙️ Ayarlar > *Kısa/Uzun Video Sınırı* ile değişir; fiyatlar
  *Fiyatları Ayarla*'da türe göre ayrı girilir.
- **Premium emoji korunur:** Kategori eklerken/adını değiştirirken, zorunlu buton ve kontrol butonu yazısını girerken
  gönderdiğin premium emoji en başta aynen kullanılır (butonda ikon, başlıkta emoji). Normal emojiler artık
  **otomatik değiştirilmez** (istersen Admin > ✨ Premium Emoji > *Otomatik Çeviri* ile açılır).

- **Hoş geldin coin'i:** Yeni kullanıcıya ilk `/start`'ta **10 V Coin** (1 kez). Admin > ⚙️ Ayarlar'dan değişir.
- **Davet ödülü:** Geçerli davet başına **2 V Coin**. Admin > ⚙️ Ayarlar'dan değişir.
- **Kategori + tür fiyatı:** Admin > Kategoriler > kategori > 💎 *Fiyatları Ayarla*. Video / Fotoğraf / GIF / Dosya / Link için ayrı fiyat.
- **Link kategorileri (Instagram vb.):** Admin > kategori > *Medya / Link Ekle* ile link yapıştır (her satıra bir link, toplu eklenir).
  Kullanıcı *Link* butonuna basınca kategoriden **rastgele** biri gelir; **aynı link aynı kişiye 2. kez gönderilmez**.
  Aynı kural video/foto/GIF/dosya için de geçerlidir. Hepsini alan kullanıcıdan ücret alınmaz.
- **Kanal / grup havuzu:** Admin > kategori > 📡 *Kaynak Kanal / Grup*. Botu kanala **yönetici** (gruba üye/yönetici) olarak ekle,
  kanaldan bir mesajı bota ilet veya `@kullaniciadi` / `-100...` ID gönder. Bağlandıktan sonra atılan video/foto/GIF/dosyalar
  **otomatik** havuza girer. Eski içerikler için *🔎 Tara*: kanaldaki son mesajın ID'sini (post linkinin son sayısı) gir.
  Kullanıcı türe basınca havuzdan rastgele biri gider (aynı içerik kişiye 1 kez). Kanalda silinen mesaj havuzdan kendiliğinden düşer.
  Admin > ⚙️ Ayarlar'dan gönderim *Kopya* (kaynak adı görünmez) veya *İlet* olarak seçilir.
  Kanal "içeriği koru" modundaysa Telegram kopyalamaya/iletmeye izin vermez.
- **Otomatik emoji çevirisi (isteğe bağlı, varsayılan KAPALI):** Admin > ✨ Premium Emoji'den premium emojileri bota tanıt,
  *Otomatik Çeviri*'yi aç; botun tüm yazı ve buton başlıklarında normal emoji premium sürümüyle değişir.
  Not: Telegram, bot mesajlarında premium emojiyi yalnızca **bot sahibinin hesabı Telegram Premium ise** gösterir.
  Buton ikonları/renkleri için kütüphane güncel olmalı: `pip install -U pyTelegramBotAPI`.

- **Albümler elle kurulur:** Otomatik albüm algılama kapalıdır (kaynak kanal/grup ve tarama medyaları tekli kaydedilir).
  Admin > kategori > **🗂 Albüm Oluştur**: albüme koyacağın foto/video/dosyaları sırayla gönder (kanaldan iletebilir ya da
  albümü tek seferde atabilirsin, 2-10 öğe), **✅ Albümü Kaydet**'e bas. Üyeler tekli olarak satılmaz, yalnızca albüm gider.
  Albümün türü videoların süresine göre belirlenir: içinde uzun video varsa **🎥 Uzun Albüm**, videoların hepsi kısaysa
  **📱 Kısa Albüm**, diğerleri **🗂 Albüm**. Fiyat *Fiyatları Ayarla*'da türe göre girilir. Albümü *Medyaları Listele*'den
  silince üyeleri de silinir. Dosyalar yalnızca dosyalarla, foto ve video birlikte albüm olur (Telegram kuralı).
- **Hızlı tıklama koruması:** Admin tuşları kullanıcı başına sırayla işlenir; çok hızlı basılırsa sırada bekleyen eski
  *gezinme* tıklamaları atlanır, en son basılan menü açılır. Veri değiştiren işlemler (silme, ban, onay vb.) asla atlanmaz.
  Flood (429) durumunda mesaj silinip yeniden gönderilmez, kısa beklenip tekrar denenir.

- **Sessiz tarama (Tarama Kanalı):** Telegram botlara kanal geçmişini okutmaz; eski mesajın türü ancak iletilerek öğrenilir.
  Bu iletmelerin sohbetine düşmemesi için Admin > kategori > Kaynak > 🔎 Tara ekranından **🗂 Tarama Kanalı Ayarla**:
  boş, özel bir kanal aç, botu yönetici yap, o kanaldan bir mesaj ilet. Tarama mesajları orada okunup silinir; sana hiçbir şey
  düşmez ve admin menüleri yavaşlamaz. Ayarlı değilse eski davranış (admin sohbeti) sürer.

## Railway'e yükleme

1. Projeyi GitHub'a it (`.gitignore` veritabanı ve logu dışarıda tutar) → Railway > New Project > Deploy from GitHub.
   Başlatma komutu `railway.json` içinde (`python main.py`); bot web değil **worker**'dır, port açmasına gerek yok.
2. **Variables:** `BOT_TOKEN`, `ADMIN_IDS` (virgülle), `DB_PATH=/data/vcoin_bot.db`.
3. **Volume ekle:** Service > Settings > Volumes > mount path `/data`. Bu olmadan her deploy'da veritabanı sıfırlanır.
4. Mevcut verini taşıyacaksan, tek parça hazırlanmış `vcoin_bot.db` dosyasını volume'a koy (Railway CLI: `railway ssh`
   ile `/data`'ya yükle) ve yüklemeden önce botu durdur. Yeni başlıyorsan gerek yok, bot ilk açılışta oluşturur.
5. Aynı tokenla **iki yerde birden** çalıştırma (eski PC/sunucu kapalı olmalı), yoksa Telegram "409 Conflict" verir.

## Test

```bash
python -m unittest test_db.py -v
```

Test akışı (manuel):
1. Admin hesabıyla bota gir, başlangıç ayarlarını yap, bir kategori + medya ekle (fiyat belirle).
2. İkinci bir hesapla admin'in referans bağlantısıyla bota gir.
3. Kanallara katılmadan 2 video al → 2. videodan sonra katılım ekranı gelmeli; "Üyeliğimi Kontrol Et" eksik kanalları listelemeli.
4. Katıl, tekrar kontrol et → menü açılmalı, davet edene +2 V Coin gitmeli.
5. Kategoriler → medya → yetersiz bakiye uyarısı; admin coin ekler; satın al → medya gelir, bakiye düşer.
6. Admin: ban / ban kaldır, istatistikler, duyuru.

## Notlar

- Tüm kalıcı veri `vcoin_bot.db` dosyasındadır (`DB_PATH` ile değiştirilebilir). Yeniden başlatmada veri kaybolmaz.
  Yedek için bu dosyayı kopyalaman yeterli.
- Admin giriş adımları (ör. "tutar gönder") bellekte tutulur; bot yeniden başlarsa yarım kalan adım iptal olur, veriler etkilenmez.
- Referans ödülü: kullanıcı **ilk kez** referans bağlantısıyla gelirse kaydedilir; kanallara katılıp doğrulamayı geçince
  **bir kez** ödüllendirilir. Kendi kendini veya mevcut kullanıcıyı davet etmek geçersizdir.
- Medya satın alma atomiktir; gönderim başarısız olursa ücret otomatik iade edilir.
- Duyuru içeriğinde kalın/italik gibi biçimlendirmeler korunur.
- Loglar `bot.log` dosyasına yazılır.
