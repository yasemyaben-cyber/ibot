"""Veritabanı mantığı testleri (token/ağ gerektirmez).

Çalıştırma:  python -m unittest test_db.py -v
"""
import os
import tempfile
import threading
import unittest

import config

config.DB_PATH = os.path.join(tempfile.mkdtemp(), "test.db")

import database as db  # noqa: E402


def _rows(cid):
    return db._one("SELECT COUNT(*) AS n FROM media WHERE category_id=?", (cid,))["n"]


class VCoinDBTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()

    def test_referral_rewarded_once(self):
        db.upsert_user(1, "inviter", "Inviter")
        _, created = db.upsert_user(2, "invited", "Invited", referrer=1)
        self.assertTrue(created)
        res = db.reward_referral(2)
        self.assertEqual(res, (1, config.REFERRAL_REWARD, config.REFERRAL_REWARD))
        self.assertIsNone(db.reward_referral(2))  # ikinci kez ödül yok
        self.assertEqual(db.get_user(1)["balance"], config.REFERRAL_REWARD)
        self.assertEqual(db.referral_stats(1)["count"], 1)

    def test_self_referral_blocked(self):
        user, _ = db.upsert_user(3, "self", "Self", referrer=3)
        self.assertIsNone(user["referred_by"])
        self.assertIsNone(db.reward_referral(3))

    def test_existing_user_cannot_be_referred(self):
        db.upsert_user(4, "a", "A")
        db.upsert_user(5, "b", "B")
        _, created = db.upsert_user(4, "a", "A", referrer=5)
        self.assertFalse(created)
        self.assertIsNone(db.reward_referral(4))

    def test_unknown_referrer_ignored(self):
        user, _ = db.upsert_user(6, "x", "X", referrer=999999)
        self.assertIsNone(user["referred_by"])

    def test_admin_balance_and_insufficient(self):
        db.upsert_user(10, "u", "U")
        self.assertEqual(db.change_balance(10, 5, "admin_add", "t", 1), ("ok", 5))
        self.assertEqual(db.change_balance(10, -9, "admin_remove", "t", 1), ("insufficient", 5))
        self.assertEqual(db.change_balance(10, -5, "admin_remove", "t", 1), ("ok", 0))
        self.assertEqual(db.change_balance(424242, 1, "admin_add")[0], "no_user")
        self.assertEqual(db.count_transactions(10), 2)

    def test_welcome_bonus_once(self):
        db.upsert_user(50, "w", "W")
        self.assertEqual(db.grant_welcome(50), 10)
        self.assertIsNone(db.grant_welcome(50))  # ikinci kez yok
        self.assertEqual(db.get_user(50)["balance"], 10)
        self.assertIsNone(db.grant_welcome(777777))  # kullanıcı yok

    def test_referral_reward_from_setting(self):
        db.upsert_user(60, "i", "I")
        db.upsert_user(61, "j", "J", referrer=60)
        db.set_setting("referral_reward", "2")
        self.assertEqual(db.reward_referral(61), (60, 2, 2))
        db.set_setting("referral_reward", "5")
        db.upsert_user(62, "k", "K", referrer=60)
        self.assertEqual(db.reward_referral(62), (60, 5, 7))
        db.set_setting("referral_reward", "2")

    def test_prices_per_category_and_type(self):
        cid = db.add_category("Fiyat Testi")
        self.assertEqual(db.get_prices(cid)["video"], config.DEFAULT_TYPE_PRICE)
        self.assertTrue(db.set_price(cid, "video", 3))
        self.assertTrue(db.set_price(cid, "photo", 0))
        self.assertTrue(db.set_price(cid, "video", 4))  # güncelleme
        p = db.get_prices(cid)
        self.assertEqual((p["video"], p["photo"]), (4, 0))
        self.assertFalse(db.set_price(cid, "yok", 1))
        self.assertFalse(db.set_price(cid, "video", -1))

    def test_random_never_repeats_per_user(self):
        db.upsert_user(70, "r", "R")
        db.upsert_user(71, "s", "S")
        cid = db.add_category("Instagram")
        urls = {f"https://instagram.com/reel/{i}" for i in range(5)}
        for u in urls:
            db.add_media(cid, "instagram.com", u, "link")
        db.add_media(cid, "", "VID", "video")  # başka tür karışmamalı
        db.set_price(cid, "link", 2)
        db.change_balance(70, 100, "admin_add")
        db.change_balance(71, 100, "admin_add")
        got = []
        for _ in range(5):
            status, bal, media, price = db.purchase_random(70, cid, "link")
            self.assertEqual((status, price), ("ok", 2))
            got.append(media["file_id"])
        self.assertEqual(set(got), urls)  # 5 farklı link, tekrar yok
        self.assertEqual(db.get_user(70)["balance"], 90)
        status, bal, media, _ = db.purchase_random(70, cid, "link")
        self.assertEqual((status, bal), ("empty", 90))  # bitti, ücret alınmadı
        # başka kullanıcı aynı linkleri yine alabilir
        self.assertEqual(db.purchase_random(71, cid, "link")[0], "ok")
        self.assertEqual(db.unseen_counts(71, cid).get("link"), 4)
        self.assertEqual(db.unseen_counts(70, cid).get("link", 0), 0)

    def test_video_counter_counts_any_category_and_only_videos(self):
        db.upsert_user(300, "v", "V")
        db.change_balance(300, 50, "admin_add")
        c1, c2 = db.add_category("VidA"), db.add_category("VidB")
        for cid in (c1, c2):
            db.add_media(cid, "", f"V{cid}a", "video_short")
            db.add_media(cid, "", f"V{cid}b", "video_long")
            db.add_media(cid, "", f"P{cid}", "photo")
        self.assertEqual(db.videos_received(300), 0)
        db.purchase_random(300, c1, "photo")  # fotoğraf sayılmaz
        self.assertEqual(db.videos_received(300), 0)
        self.assertEqual(db.purchase_random(300, c1, "video_short")[0], "ok")
        self.assertEqual(db.purchase_random(300, c2, "video_long")[0], "ok")  # farklı kategori de sayılır
        self.assertEqual(db.videos_received(300), 2)

    def test_video_counter_not_charged_on_empty_or_insufficient(self):
        db.upsert_user(301, "v", "V")
        cid = db.add_category("VidC")
        db.add_media(cid, "", "X1", "video")
        db.set_price(cid, "video", 5)
        self.assertEqual(db.purchase_random(301, cid, "video")[0], "insufficient")
        self.assertEqual(db.videos_received(301), 0)
        self.assertEqual(db.purchase_random(301, cid, "video_short")[0], "empty")
        self.assertEqual(db.videos_received(301), 0)

    def test_video_counter_rolled_back_on_refund(self):
        db.upsert_user(302, "v", "V")
        db.change_balance(302, 5, "admin_add")
        cid = db.add_category("VidD")
        db.add_media(cid, "", "Y1", "video_long")
        status, _, media, price = db.purchase_random(302, cid, "video_long")
        self.assertEqual((status, db.videos_received(302)), ("ok", 1))
        db.refund_random(302, media["id"], price)
        self.assertEqual(db.videos_received(302), 0)
        db.refund_random(302, media["id"], price)  # ikinci iade sayacı eksiye düşürmez
        self.assertEqual(db.videos_received(302), 0)

    def test_free_videos_setting_default_and_change(self):
        self.assertEqual(db.get_free_videos(), config.FREE_VIDEOS)
        db.set_setting("free_videos", "5")
        self.assertEqual(db.get_free_videos(), 5)
        db.set_setting("free_videos", str(config.FREE_VIDEOS))

    def test_random_insufficient_does_not_charge_or_mark_seen(self):
        db.upsert_user(80, "p", "P")
        cid = db.add_category("Pahalı")
        db.add_media(cid, "x", "F1", "video")
        db.set_price(cid, "video", 5)
        db.change_balance(80, 4, "admin_add")
        status, bal, _, price = db.purchase_random(80, cid, "video")
        self.assertEqual((status, bal, price), ("insufficient", 4, 5))
        self.assertEqual(db.unseen_counts(80, cid)["video"], 1)
        db.change_balance(80, 1, "admin_add")
        self.assertEqual(db.purchase_random(80, cid, "video")[0], "ok")
        self.assertEqual(db.get_user(80)["balance"], 0)

    def test_refund_makes_media_available_again(self):
        db.upsert_user(90, "q", "Q")
        cid = db.add_category("İade")
        db.add_media(cid, "x", "F1", "photo")
        db.set_price(cid, "photo", 3)
        db.change_balance(90, 3, "admin_add")
        status, bal, media, price = db.purchase_random(90, cid, "photo")
        self.assertEqual((status, bal), ("ok", 0))
        self.assertEqual(db.refund_random(90, media["id"], price), 3)
        self.assertEqual(db.unseen_counts(90, cid)["photo"], 1)
        self.assertEqual(db.purchase_random(90, cid, "photo")[0], "ok")

    def test_free_type_costs_nothing(self):
        db.upsert_user(95, "f", "F")
        cid = db.add_category("Bedava")
        db.add_media(cid, "x", "F1", "photo")
        db.set_price(cid, "photo", 0)
        status, bal, _, price = db.purchase_random(95, cid, "photo")
        self.assertEqual((status, bal, price), ("ok", 0, 0))

    def test_concurrent_random_is_safe(self):
        db.upsert_user(30, "c", "C")
        cid = db.add_category("Eşzamanlı")
        for i in range(10):
            db.add_media(cid, "M", f"F{i}", "photo")
        db.set_price(cid, "photo", 5)
        db.change_balance(30, 10, "admin_add")
        results = []

        def buy():
            results.append(db.purchase_random(30, cid, "photo"))

        threads = [threading.Thread(target=buy) for _ in range(10)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        oks = [r for r in results if r[0] == "ok"]
        self.assertEqual(len(oks), 2)
        self.assertEqual(len({r[2]["id"] for r in oks}), 2)  # iki farklı içerik
        self.assertEqual(db.get_user(30)["balance"], 0)

    def test_link_exists_and_media_cascade_clears_seen(self):
        db.upsert_user(97, "l", "L")
        cid = db.add_category("Link")
        mid = db.add_media(cid, "h", "https://a.b/c", "link")
        self.assertTrue(db.link_exists(cid, "https://a.b/c"))
        self.assertFalse(db.link_exists(cid, "https://a.b/d"))
        db.change_balance(97, 5, "admin_add")
        db.purchase_random(97, cid, "link")
        db.delete_media(mid)
        self.assertEqual(db.unseen_counts(97, cid), {})

    def test_source_channel_pool(self):
        cid = db.add_category("Kanal Havuzu")
        cid2 = db.add_category("Başka")
        self.assertTrue(db.add_source(cid, -1001, "Kanalım"))
        self.assertFalse(db.add_source(cid2, -1001, "Kanalım"))  # başka kategoriye bağlanamaz
        self.assertTrue(db.add_source(cid, -1001, "Yeni Ad"))  # aynı kategoriye tekrar: güncelle
        self.assertEqual(db.get_source(-1001)["title"], "Yeni Ad")
        self.assertIsNotNone(db.add_source_media(cid, "video", -1001, 10))
        self.assertIsNone(db.add_source_media(cid, "video", -1001, 10))  # aynı mesaj iki kez girmez
        self.assertTrue(db.source_media_exists(cid, -1001, 10))
        for i in (11, 12, 13):
            db.add_source_media(cid, "video", -1001, i)
        db.upsert_user(120, "s", "S")
        db.set_price(cid, "video", 0)
        seen = set()
        for _ in range(4):
            status, _, media, _ = db.purchase_random(120, cid, "video")
            self.assertEqual(status, "ok")
            self.assertEqual(media["source_chat"], -1001)
            seen.add(media["source_msg"])
        self.assertEqual(seen, {10, 11, 12, 13})
        self.assertEqual(db.purchase_random(120, cid, "video")[0], "empty")
        self.assertTrue(db.remove_source(-1001))
        self.assertEqual(db.type_counts(cid)["video"], 4)  # içerikler kalır

    def test_ban_and_unban(self):
        db.upsert_user(40, "b", "B")
        self.assertTrue(db.set_ban(40, True, 1))
        self.assertEqual(db.get_user(40)["is_banned"], 1)
        self.assertNotIn(40, db.broadcast_targets())
        self.assertTrue(db.set_ban(40, False, 1))
        self.assertIn(40, db.broadcast_targets())
        self.assertFalse(db.set_ban(555555, True, 1))

    def test_category_cascade_and_duplicates(self):
        cid = db.add_category("Silinecek")
        self.assertIsNone(db.add_category("Silinecek"))
        mid = db.add_media(cid, "x", "f", "photo", 1)
        self.assertTrue(db.delete_category(cid))
        self.assertIsNone(db.get_media(mid))

    def test_settings_persist(self):
        db.set_setting("check_btn_text", "Kontrol")
        self.assertEqual(db.get_setting("check_btn_text"), "Kontrol")
        self.assertEqual(len(db.get_channels()), 2)

    # ---- yeni özellikler ----
    def test_video_classification_by_duration(self):
        db.set_setting("video_short_max", "60")
        db.set_setting("video_long_min", "180")
        self.assertEqual(db.classify_video(45), "video_short")
        self.assertEqual(db.classify_video(60), "video_short")   # 1 dk ve altı
        self.assertEqual(db.classify_video(180), "video_long")   # 3 dk ve üstü
        self.assertEqual(db.classify_video(600), "video_long")
        self.assertEqual(db.classify_video(120), "video")         # arada kalan
        self.assertEqual(db.classify_video(None), "video")        # süresi bilinmeyen / eski
        db.set_setting("video_short_max", "0")                    # 0 = kısa tür kapalı
        self.assertEqual(db.classify_video(10), "video")
        db.set_setting("video_short_max", "60")

    def test_new_video_types_sold_and_priced(self):
        cid = db.add_category("Videolar")
        db.upsert_user(700, "v", "V")
        db.change_balance(700, 10, "admin_add")
        db.add_media(cid, "u", "f1", "video_long")
        db.add_media(cid, "k", "f2", "video_short")
        self.assertEqual(db.type_counts(cid), {"video_long": 1, "video_short": 1})
        self.assertTrue(db.set_price(cid, "video_long", 3))
        status, bal, media, price = db.purchase_random(700, cid, "video_long")
        self.assertEqual((status, bal, media["file_type"], price), ("ok", 7, "video_long", 3))
        # kısa video ayrı havuz: uzun video alınınca etkilenmez
        self.assertEqual(db.purchase_random(700, cid, "video_short")[0], "ok")
        self.assertEqual(db.purchase_random(700, cid, "video_long")[0], "empty")

    def test_new_type_price_not_zeroed_after_restart(self):
        cid = db.add_category("Yeniden Baslat")
        db.add_media(cid, "u", "f", "video_short")
        db.init_db()  # yeniden başlatma: fiyat göçü tekrar çalışıp ücretsiz yapmamalı
        self.assertEqual(db.get_prices(cid)["video_short"], config.DEFAULT_TYPE_PRICE)

    def test_join_buttons_crud_and_limit(self):
        base = db.count_join_buttons()
        bid = db.add_join_button("Yeni Kanal", "https://t.me/yeni", "@yeni", "555", "🔥")
        self.assertEqual(db.count_join_buttons(), base + 1)
        b = db.get_join_button(bid)
        self.assertEqual((b["title"], b["emoji_id"], b["emoji_char"], b["color"]), ("Yeni Kanal", "555", "🔥", ""))
        self.assertTrue(db.set_join_color(bid, "success"))
        self.assertFalse(db.set_join_color(bid, "pembe"))
        self.assertEqual(db.get_join_button(bid)["color"], "success")
        self.assertTrue(db.update_join_button(bid, "Başka", "https://t.me/b", "", "", ""))
        self.assertEqual(db.get_join_button(bid)["chat"], "")
        self.assertIn(bid, [c["id"] for c in db.get_channels()])
        self.assertTrue(db.delete_join_button(bid))
        self.assertEqual(db.count_join_buttons(), base)
        ids = []
        while db.count_join_buttons() < db.MAX_JOIN_BUTTONS:
            ids.append(db.add_join_button("x", "https://t.me/x"))
        self.assertIsNone(db.add_join_button("fazla", "https://t.me/x"))  # sınır
        for i in ids:
            db.delete_join_button(i)

    def test_category_premium_emoji_kept(self):
        cid = db.add_category("Premium Kat", "999", "🔥")
        cat = db.get_category(cid)
        self.assertEqual((cat["emoji_id"], cat["emoji_char"]), ("999", "🔥"))
        # emojisiz yeniden adlandırma mevcut emojiyi korur
        self.assertTrue(db.rename_category(cid, "Premium Kat 2"))
        cat = db.get_category(cid)
        self.assertEqual((cat["name"], cat["emoji_id"]), ("Premium Kat 2", "999"))
        # yeni premium emoji verilirse değişir
        self.assertTrue(db.rename_category(cid, "Premium Kat 2", "111", "⭐"))
        self.assertEqual(db.get_category(cid)["emoji_id"], "111")
        # emojisiz kategori
        self.assertEqual(db.get_category(db.add_category("Düz Kat"))["emoji_id"], "")

    def test_overflow_inputs_safe(self):
        self.assertIsNone(db.find_user("9" * 40))  # SQLite INTEGER sınırını aşan ID
        db.upsert_user(800, "o", "O")
        self.assertEqual(db.change_balance(800, db.MAX_BALANCE + 1, "admin_add")[0], "overflow")
        self.assertEqual(db.get_user(800)["balance"], 0)

    def test_scheduled_deletes_and_duration(self):
        db.schedule_delete(1, 11, -1)   # süresi dolmuş
        db.schedule_delete(1, 12, 3600)  # ileride
        due = [r for r in db.due_deletes() if r["chat_id"] == 1]
        self.assertEqual([r["message_id"] for r in due], [11])
        db.done_delete(due[0]["id"])
        self.assertEqual([r for r in db.due_deletes() if r["chat_id"] == 1], [])
        cid = db.add_category("Sureli")
        mid = db.add_media(cid, "", "f", "video_long", duration=250)
        self.assertEqual(db.get_media(mid)["duration"], 250)

    def test_album_created_with_members_and_sold_separately(self):
        cid = db.add_category("Albumlu")
        db.add_source(cid, -2002, "kanal")
        self.assertTrue(db.add_source_media(cid, "video_long", -2002, 10, 200, "G1"))
        self.assertIsNone(db.ensure_album(cid, -2002, "G1"))  # tek üye: albüm değil
        self.assertTrue(db.add_source_media(cid, "video_short", -2002, 11, 20, "G1"))
        aid = db.ensure_album(cid, -2002, "G1")
        self.assertTrue(aid)
        self.assertIsNone(db.ensure_album(cid, -2002, "G1"))  # ikinci kez oluşmaz
        self.assertTrue(db.add_source_media(cid, "video_long", -2002, 12, 300))  # tekli, albümsüz
        counts = db.type_counts(cid)
        self.assertEqual((counts["album_long"], counts["video_long"], counts["video_short"]), (1, 2, 1))  # içinde uzun video var
        album = db.get_media(aid)
        self.assertEqual(db.album_member_msgs(album), [10, 11])  # tekli 12 albüme girmez
        self.assertTrue(db.album_has_video(album))
        # albüm ayrı satın alınır ve ayrı fiyatlanır
        db.upsert_user(900, "a", "A"); db.change_balance(900, 10, "admin_add")
        db.set_price(cid, "album", 5)
        db.set_price(cid, "album_long", 5)
        status, bal, m, price = db.purchase_random(900, cid, "album_long")
        self.assertEqual((status, bal, price), ("ok", 5, 5))
        self.assertEqual(db.purchase_random(900, cid, "album_long")[0], "empty")

    def test_extra_admins(self):
        self.assertFalse(db.is_extra_admin(4242))
        self.assertTrue(db.add_extra_admin(4242, 1))
        self.assertFalse(db.add_extra_admin(4242, 1))  # zaten admin
        self.assertTrue(db.is_extra_admin(4242))
        self.assertEqual([a["user_id"] for a in db.list_extra_admins()], [4242])
        self.assertTrue(db.remove_extra_admin(4242))
        self.assertFalse(db.is_extra_admin(4242))


    def test_manual_album_detected(self):
        cid = db.add_category("ElleAlbum")
        db.add_media(cid, "", "f1", "photo", group_id="MG1", pos=101)
        self.assertIsNone(db.ensure_manual_album(cid, "MG1"))  # tek üye: albüm değil
        db.add_media(cid, "", "f3", "video_short", duration=10, group_id="MG1", pos=103)
        db.add_media(cid, "", "f2", "photo", group_id="MG1", pos=102)
        aid = db.ensure_manual_album(cid, "MG1")
        self.assertTrue(aid)
        self.assertIsNone(db.ensure_manual_album(cid, "MG1"))  # ikinci kez oluşmaz
        album = db.get_media(aid)
        self.assertEqual([r["file_id"] for r in db.album_members(album)], ["f1", "f2", "f3"])  # yükleme sırası
        self.assertTrue(db.album_has_video(album))
        self.assertEqual(db.type_counts(cid)["album_short"], 1)  # tüm videolar kısa
        # başka kategoride aynı grup kimliği karışmaz
        cid2 = db.add_category("ElleAlbum2")
        db.add_media(cid2, "", "x1", "photo", group_id="MG1", pos=1)
        self.assertIsNone(db.ensure_manual_album(cid2, "MG1"))

    def test_album_type_follows_members(self):
        cid = db.add_category("AlbumTur")
        db.add_source(cid, -3003, "grup")
        db.add_source_media(cid, "video_short", -3003, 1, 20, "K1")
        db.add_source_media(cid, "video_short", -3003, 2, 30, "K1")
        aid = db.ensure_album(cid, -3003, "K1")
        self.assertEqual(db.get_media(aid)["file_type"], "album_short")
        db.add_source_media(cid, "video_long", -3003, 3, 400, "K1")  # geç gelen uzun üye
        self.assertIsNone(db.ensure_album(cid, -3003, "K1"))
        self.assertEqual(db.get_media(aid)["file_type"], "album_long")
        self.assertEqual(db.album_member_msgs(db.get_media(aid)), [1, 2, 3])
        # yalnızca foto albümü
        db.add_source_media(cid, "photo", -3003, 10, None, "P1")
        db.add_source_media(cid, "photo", -3003, 11, None, "P1")
        pid = db.ensure_album(cid, -3003, "P1")
        self.assertEqual(db.get_media(pid)["file_type"], "album")
        c = db.type_counts(cid)
        self.assertEqual((c["album_long"], c["album"]), (1, 1))
        self.assertNotIn("album_short", c)

    def test_regroup_by_date_without_group_id(self):
        cid = db.add_category("SaatAlbum")
        db.add_source(cid, -4004, "kanal")
        # 5,6,7 aynı saniyede ardışık = albüm; 8 farklı saniye = tekli; 20,21 ardışık değil saatler farklı
        for mid, d, ft in ((5, 1000, "video_short"), (6, 1000, "photo"), (7, 1000, "photo"), (8, 1005, "photo"),
                           (20, 2000, "photo"), (22, 2000, "photo")):
            db.add_source_media(cid, ft, -4004, mid, None, None, d)
        self.assertTrue(db.source_media_scanned(cid, -4004, 5))
        self.assertEqual(db.regroup_by_date(cid, -4004), 1)
        c = db.type_counts(cid)
        self.assertEqual(c["album_short"], 1)  # içinde yalnızca kısa video var
        album = [r for r in db.list_media(cid, 50) if r["file_type"].startswith("album")][0]
        self.assertEqual(db.album_member_msgs(album), [5, 6, 7])
        self.assertEqual(db.regroup_by_date(cid, -4004), 0)  # tekrar çalışınca yenisi oluşmaz

    def test_manual_album_build_hides_members(self):
        cid = db.add_category("ElleKur")
        db.add_media(cid, "", "tekli1", "photo")
        items = [
            {"ftype": "photo", "file_id": "aaaaaaaa1", "duration": None},
            {"ftype": "video_short", "file_id": "bbbbbbbb2", "duration": 15},
        ]
        self.assertIsNone(db.create_manual_album(cid, items[:1]))  # 1 öğe: albüm olmaz
        aid = db.create_manual_album(cid, items)
        self.assertTrue(aid)
        album = db.get_media(aid)
        self.assertEqual(album["file_type"], "album_short")
        self.assertEqual([r["file_id"] for r in db.album_members(album)], ["aaaaaaaa1", "bbbbbbbb2"])
        c = db.type_counts(cid)  # üyeler tekli sayılmaz
        self.assertEqual((c.get("photo"), c.get("album_short"), c.get("video_short")), (1, 1, None))
        db.upsert_user(950, "x", "X"); db.change_balance(950, 50, "admin_add")
        st, _, m, _ = db.purchase_random(950, cid, "photo")
        self.assertEqual(m["file_id"], "tekli1")  # albüm üyesi tekli satılmaz
        self.assertEqual(db.purchase_random(950, cid, "photo")[0], "empty")
        self.assertEqual(db.count_media(cid), 2)
        self.assertTrue(db.delete_media(aid))  # albüm silinince üyeleri de gider
        self.assertEqual(_rows(cid), 1)

    def test_run_serialized_skips_stale_navigation(self):
        import time
        import utils
        order = []
        gate = threading.Event()

        def slow():
            gate.wait(2)
            order.append("first")

        t1 = threading.Thread(target=utils.run_serialized, args=(777, slow))
        t1.start()
        time.sleep(0.2)
        results = {}

        def press(name, skippable=True):
            results[name] = utils.run_serialized(777, lambda: order.append(name), skippable=skippable)

        ts = []
        for name in ("a", "b", "c"):  # arka arkaya hızlı tıklamalar
            th = threading.Thread(target=press, args=(name,))
            ts.append(th)
            th.start()
            time.sleep(0.05)
        gate.set()
        for th in [t1] + ts:
            th.join(5)
        self.assertEqual(order, ["first", "c"])  # yalnızca en son tıklama çalışır
        self.assertEqual((results["a"], results["b"], results["c"]), (False, False, True))
        # veri değiştiren işlem atlanmaz
        done = []
        a = threading.Thread(target=utils.run_serialized, args=(778, lambda: (time.sleep(0.3), done.append(1)), False))
        b = threading.Thread(target=utils.run_serialized, args=(778, lambda: done.append(2), False))
        a.start(); time.sleep(0.05); b.start(); a.join(3); b.join(3)
        self.assertEqual(done, [1, 2])

    def test_stats(self):
        s = db.get_stats()
        for key in ("users", "active", "banned", "referrals", "distributed", "spent", "categories", "media"):
            self.assertIn(key, s)

    def test_group_settings_and_members(self):
        db.touch_group(-1001, "Grup A", "grupa", "supergroup")
        g = db.get_group(-1001)
        self.assertEqual((g["lock_on"], g["welcome_on"]), (0, 0))
        db.set_group_lock(-1001, True)
        db.set_group_welcome(-1001, True, "Merhaba {isim}")
        db.touch_group(-1001, "Grup A (yeni ad)", "grupa", "supergroup")  # ayarları bozmaz
        g = db.get_group(-1001)
        self.assertEqual((g["lock_on"], g["welcome_on"], g["welcome_text"]), (1, 1, "Merhaba {isim}"))
        db.set_group_welcome(-1001, False)
        self.assertEqual(db.get_group(-1001)["welcome_text"], "Merhaba {isim}")  # kapatınca metin silinmez
        db.touch_member(-1001, 501, "Ahmet_K", "Ahmet", "Yilmaz")
        self.assertEqual([r["user_id"] for r in db.find_members("@ahmet_k")], [501])
        self.assertEqual([r["user_id"] for r in db.find_members("Ahmet Yilmaz")], [501])
        self.assertEqual([r["user_id"] for r in db.find_members("501")], [501])
        self.assertEqual(db.find_members("yok", -1001), [])

    def test_group_video_pool(self):
        cid = db.add_category("GrupVideoKat")
        for i, ft in enumerate(["video_long", "video_short", "video", "photo"]):
            db._exec(
                "INSERT INTO media (category_id, title, file_id, file_type, price, created_at) VALUES (?, '', ?, ?, 0, 1)",
                (cid, f"gv{i}", ft),
            )
        gid = -1002
        self.assertEqual(sum(db.video_pool_counts(gid, cid).values()), 3)  # foto sayılmaz
        one = db.pick_group_videos(gid, cid, ("video_long", "video_short", "video"), 1)
        self.assertEqual(len(one), 1)
        db.mark_group_sent(gid, one[0]["id"])
        self.assertEqual(sum(db.video_pool_counts(gid, cid).values()), 2)  # aynı video tekrar seçilmez
        self.assertEqual(len(db.pick_group_videos(gid, cid, ("video_long", "video_short", "video"), 0)), 2)
        self.assertEqual(sum(db.video_pool_counts(-1003, cid).values()), 3)  # başka grup etkilenmez
        db.reset_group_sent(gid, cid)
        self.assertEqual(sum(db.video_pool_counts(gid, cid).values()), 3)

    def test_postpone_delete(self):
        db.schedule_delete(1, 2, -5)
        row = [r for r in db.due_deletes() if r["message_id"] == 2][0]
        db.postpone_delete(row["id"], 60)
        self.assertFalse([r for r in db.due_deletes() if r["id"] == row["id"]])
        db.done_delete(row["id"])


if __name__ == "__main__":
    unittest.main()
