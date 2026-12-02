"""KKTCarabam yeni site (28.11.2026'dan beri): liste kartı okuyucusu. Gerçek örnek: tests/fixtures/kktcarabam_list_v2.html (02.12.2026)."""
from datetime import datetime, timezone
from pathlib import Path

from application import collect_kktcarabam as kka
from domain.photo_date import kktcarabam_photo_time
from infrastructure.collectors import kktcarabam as site
from infrastructure.collectors.kktcarabam import card_to_listing, parse_list

FIX = Path(__file__).parent / "fixtures"


def _cards():
    return {c.item_id: c for c in parse_list((FIX / "kktcarabam_list_v2.html").read_text())}


def test_new_list_reads_all_26_cards_with_new_numbers():
    cards = _cards()
    assert len(cards) == 26
    assert all(c.new_layout and len(c.item_id) == 9 for c in cards.values())
    assert cards["926202162"].url == "https://www.kktcarabam.com/ilan/926202162/2012-model-volkswagen-polo-1-2-tsi-otomatik-vites"


def test_private_seller_card_becomes_full_listing():
    d = card_to_listing(_cards()["926202162"])
    assert (d["brand"], d["model"], d["variant"], d["year"]) == ("Volkswagen", "Polo", "1.2 TSI", 2012)
    assert (d["transmission"], d["fuel"], d["km"]) == ("otomatik", "benzin", 146388)
    assert (d["price_amount"], d["currency"]) == (6000.0, "GBP")
    assert d["location"] == "Gazimağusa, Çanakkale"
    assert (d["seller_type"], d["seller_handle"]) == ("bireysel", None)
    assert d["posted_at"] == datetime(2026, 12, 1, tzinfo=timezone.utc)  # fotoğraf günü (kart "Bugün" dese de)


def test_dealer_card_multiword_brand_and_miles():
    d = card_to_listing(_cards()["102101591"])  # 2022 Mercedes-Benz E Serisi E 220 d, 72.000 mil, ÇELİK MOTORS
    assert (d["brand"], d["model"], d["variant"]) == ("Mercedes-Benz", "E Serisi E 220 d", None)
    assert d["km"] is None  # mil: km bilinmiyor (çevrilmez)
    assert (d["seller_type"], d["seller_handle"]) == ("galeri", "ÇELİK MOTORS")
    assert d["fuel"] == "dizel"


def test_hidden_price_mild_hybrid_and_lira():
    cards = _cards()
    hidden = card_to_listing(cards["963380170"])  # £ --,---, Mild Hibrit Benzin
    assert hidden["price_amount"] is None and "fiyatsiz" in hidden["urgency_signals"]
    assert hidden["fuel"] == "hibrit"
    lira = card_to_listing(cards["276071047"])  # 150.000 ₺
    assert (lira["price_amount"], lira["currency"]) == (150000.0, "TRY")
    mazda = card_to_listing(cards["601450542"])
    assert (mazda["brand"], mazda["model"], mazda["variant"]) == ("Mazda", "2", "1.5 SKYACTIV-G")


def test_bumped_old_listing_keeps_old_photo_day():
    """Site eski ilanı "Bugün" diye öne çekiyor; ilan tarihi fotoğraf gününden gelir (5132: fotoğraf 19.10.2026)."""
    d = card_to_listing(_cards()["249759259"])
    assert d["posted_at"] == datetime(2026, 10, 19, tzinfo=timezone.utc)


def test_new_photo_address_gives_day_start_local_time():
    url = "https://media.kktcarabam.com/listings/2026/12/02/123530/variants/medium/x.webp"
    now = datetime(2026, 12, 2, 10, tzinfo=timezone.utc)
    assert kktcarabam_photo_time(url, now=now) == datetime(2026, 12, 1, 21, tzinfo=timezone.utc)  # 02.12 00:00 KKTC
    assert kktcarabam_photo_time("https://media.kktcarabam.com/listings/2026/13/02/1/x.webp", now=now) is None


class _Repo:
    def __init__(self):
        self.saved, self.checked = {}, False

    def known_item_ids(self, sid):
        return set()

    def mark_alive(self, sid, ids):
        return 0

    def get_state(self, key):
        raise AssertionError("ilan sayfaları kapalıyken duraklatma kaydı okunmamalı")

    def upsert_listing(self, sid, item_id, data):
        self.saved[item_id] = data
        return True

    def count_recent(self, sid):
        return len(self.saved)

    def mark_checked(self, sid, **kw):
        self.checked = True


class _Session:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_collect_reads_new_list_without_opening_listing_pages(monkeypatch):
    html = (FIX / "kktcarabam_list_v2.html").read_text()
    urls = []
    monkeypatch.setattr(site, "open_session", lambda: _Session())
    monkeypatch.setattr(site, "fetch_html", lambda s, url: urls.append(url) or html)
    monkeypatch.setattr(site, "fetch_detail_html", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ilan sayfası açıldı")))
    monkeypatch.setattr(kka, "gbp_rate", lambda cur: 1.0)
    repo = _Repo()
    stats = kka.collect_kktcarabam(repo, {"id": 1, "name": "KKTCarabam"})
    assert urls == ["https://www.kktcarabam.com/vasita/otomobil"]
    assert stats.seen == 26 and stats.new == 26 and stats.detail_read == 0 and repo.checked
    polo = repo.saved["926202162"]
    assert polo["km"] == 146388 and polo["price_gbp"] == 6000.0 and polo["photo_urls"][0].startswith("https://media.kktcarabam.com/")
