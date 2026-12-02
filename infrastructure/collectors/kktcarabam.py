"""kktcarabam.com: Cloudflare arkasında; sayfalar gerçek (headless) tarayıcıyla, normal bir ziyaretçi gibi açılır.
Bot kontrolünü çözme/atlatma YOK: tarayıcı modu da engellenirse kaynak atlanır. VPS'te (kktc-browser) oturum,
KibrisArabaAl ile aynı proxy hattından çıkar (`KIBRIS_PROXY_URL`, sahip kararı 16.11.2026); GitHub yedeği doğrudan."""
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

from selectolax.parser import HTMLParser

from domain.duplicates import district
from domain.normalize import canon_fuel, canon_transmission, normalize_brand, normalize_model
from domain.photo_date import kktcarabam_photo_time
from domain.price import parse_price

BASE = "https://www.kktcarabam.com"
# 28.11.2026: site yeni altyapıya geçti; eski /kategori/satilik-otomobil adresi buraya yönleniyor (301). İlan adresleri de değişti:
# /ilan/<9 haneli numara>/<başlık>; eski 6 haneli numaralar yeni sitede yok (eski kayıtlarla numara eşleşmez).
LIST_URL = BASE + "/vasita/otomobil"  # sirala= parametresi robots.txt ile yasak: kullanılmaz
CRAWL_DELAY = 3.0  # nazik hız: ilan sayfası istekleri arasında (diğer tarayıcı-parmak izli kaynaklarla aynı: Mezunum, KibrisCars, SahibindenArabaKibris)
DETAIL_TIMEOUT_MS = 25_000  # tek ilan sayfası için sınır (liste sayfası oturum varsayılanı 60 sn)
PROXY_ENV = "KIBRIS_PROXY_URL"  # KibrisArabaAl ile aynı çıkış hattı (application/kaa_gate.PROXY_ENV ile aynı değişken; VPS'te bot.env'de); koda/loga yazılmaz
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["ocak", "şubat", "mart", "nisan", "mayıs", "haziran", "temmuz", "ağustos", "eylül", "ekim", "kasım", "aralık"])}
_FUEL = {"benzin": "benzin", "dizel": "dizel", "hibrit": "hibrit", "elektrik": "elektrikli", "lpg": "lpg"}


@dataclass(frozen=True)
class Card:
    item_id: str
    url: str
    title: str  # "2013 Model Otomatik Mercedes-Benz E Serisi"
    price_text: str  # "14.999 GBP" / "0 TL"
    label: str = ""  # görsel üstündeki "Mercedes-Benz E Serisi"
    photo_url: str | None = None  # kartın kapak fotoğrafı (liste kartı); yükleme anı adresinde: /uploads/images/YYYY/MM/DD/HH/...
    photo_at: datetime | None = None  # fotoğrafın yükleme anı (UTC; `domain.photo_date`); adres yok/bozuk/tanınmıyorsa None
    # Yeni site kartı (02.12.2026, `article.lc`) bunları da taşır; eski kartta boş kalır
    new_layout: bool = False
    year_text: str = ""  # "2012"
    gear_text: str = ""  # "Otomatik"
    fuel_text: str = ""  # "Benzin", "Mild Hibrit Benzin"
    km_text: str = ""  # "146.388 km" / "72.000 mil"
    seller: str = ""  # "Sahibinden" ya da galeri adı
    person: bool = False  # satıcı simgesi kişi (sahibinden)
    location_text: str = ""  # "Gazimağusa, Çanakkale"


def _photo_url(src: str | None) -> str | None:
    """Kart görselinin adresi (göreli olabilir: site adresine tamamlanır); boş/bozuksa None, hata fırlatmaz."""
    src = (src or "").strip()
    if not src:
        return None
    try:
        return urljoin(BASE + "/", src)
    except ValueError:  # ör. köşeli parantezi eksik adres
        return None


def _text(node, sel: str) -> str:
    n = node.css_first(sel)
    return n.text(strip=True) if n is not None else ""


def _parse_new_cards(tree: HTMLParser) -> list[Card]:
    """Yeni site kartı (02.12.2026 örneği: tests/fixtures/kktcarabam_list_v2.html). Kartta yıl, vites, yakıt, km, satıcı ve konum yazar.
    Karttaki "Bugün / 5 gün önce" yazısı KULLANILMAZ: site eski ilanı öne çekince de "Bugün" yazıyor (örnekte 13 eski ilan). İlanın açılış günü
    için kapak fotoğrafının adresindeki tarih kullanılır (`domain.photo_date`)."""
    cards = []
    for art in tree.css("article.lc"):
        link = art.css_first("a.lc__link")
        href = link.attributes.get("href", "") if link is not None else ""
        m = re.search(r"/ilan/(\d{5,})(?:/|$)", href)
        if not m:
            continue
        specs = {}
        for li in art.css("li.lcs__item"):
            v = li.css_first(".lcs__v")
            specs[li.attributes.get("data-field") or ""] = v.text(strip=True) if v is not None else ""
        img = art.css_first("img.lc__img")
        photo = _photo_url((img.attributes.get("src") or img.attributes.get("data-src")) if img is not None else None)
        ico = art.css_first(".lc__seller-ico")
        cards.append(Card(
            m.group(1), urljoin(BASE + "/", href), _text(art, "h3.lc__title"), _text(art, ".lc__price"), "", photo,
            kktcarabam_photo_time(photo), new_layout=True, year_text=specs.get("yil", ""), gear_text=specs.get("vites_tipi", ""),
            fuel_text=specs.get("yakit_turu", ""), km_text=specs.get("kilometre", ""), seller=_text(art, ".lc__seller-name"),
            person="is-person" in (ico.attributes.get("class") or "" if ico is not None else ""), location_text=_text(art, ".lc__loc"),
        ))
    return cards


def parse_list(html: str) -> list[Card]:
    tree = HTMLParser(html)
    if tree.css_first("article.lc") is not None:  # yeni site (28.11.2026'dan beri)
        return _parse_new_cards(tree)
    cards = []
    for a in tree.css("a.ilan"):
        href = a.attributes.get("href", "")
        m = re.search(r"/(\d{5,})-", href)
        if not m:
            continue
        h3, price = a.css_first("h3"), a.css_first(".fiyat")
        span = a.css_first(".resim span")
        img = a.css_first(".resim img")
        photo = _photo_url(img.attributes.get("src") if img is not None else None)
        cards.append(
            Card(
                m.group(1),
                href,
                h3.text(strip=True) if h3 else "",
                price.text(strip=True) if price else "",
                span.text(strip=True) if span else "",
                photo,
                kktcarabam_photo_time(photo),
            )
        )
    return cards


def _pairs(lines: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for i, l in enumerate(lines[:-1]):
        if l.endswith(":") and l not in out and not lines[i + 1].endswith(":"):
            out[l] = lines[i + 1]
    return out


def parse_detail(html: str, card: Card) -> dict | None:
    """İlan sayfasından alanlar. None = bu kartın ilan sayfası değil ya da okunamadı (şablon/engel sayfası: "Yıl:" yok; sayfadaki
    "İlan No:" kartın numarasından farklı: yönlendirme/yanlış sayfa, başka aracın km'si karta karışmasın).
    İlan tarihi (`posted_at`) sayfada yalnız GÜN olarak yazar ("1 Ekim 2026"; saat yok): UTC gece yarısı olarak saklanır, diğer siteler gibi
    (KibrisArabaAl, KibrisCars). Bu an KKTC saatiyle (Asia/Famagusta, yazın +3, kışın +2) AYNI takvim gününe düşer (02:00/03:00): `to_kktc`
    ile gösterilen gün de, `notify.posted_age_text`'in yazdığı gün de ilandaki gündür. Gerçek yayın saati o günün içinde herhangi biri
    olabilir: hesaplanan yaş gerçekten en çok 3 saat az, en çok 21 saat fazla çıkar (4 günlük tazelik penceresinde önemsiz; fazla
    görünmek güvenli yöndür: şüpheli ilan taze sayılmaz)."""
    tree = HTMLParser(html)
    for n in tree.css("script,style,noscript,svg"):
        n.decompose()
    lines = [l.strip() for l in tree.body.text(separator="\n").splitlines() if l.strip()]
    f = _pairs(lines)
    if "Yıl:" not in f:
        return None
    page_no = re.sub(r"\D", "", f.get("İlan No:", ""))
    if page_no and page_no != card.item_id:
        return None

    # Marka/model: breadcrumb "2. El Araçlar | Otomobil | Suzuki | Swift | 1.2 | 2024 Model ..."
    brand = model = None
    for k, l in enumerate(lines):
        if l in ("2. El Araçlar", "Sıfır Km Araçlar") and k + 3 < len(lines) and not lines[k + 1].startswith("("):
            brand, model = lines[k + 2], lines[k + 3]  # lines[k+1] = kategori (Otomobil, SUV ...)
            break
    km = re.sub(r"\D", "", f.get("Kilometre:", ""))
    price = parse_price(card.price_text)
    steer = f.get("Direksiyon Tipi:", "").lower()
    posted = None
    m = re.fullmatch(r"(\d{1,2}) (\w+) (\d{4})", f.get("İlan Tarihi:", ""), re.I)
    if m and m.group(2).lower() in _MONTHS:
        posted = datetime(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1)), tzinfo=timezone.utc)
    # Satıcı: 'Güvenlik' başlığından sonra gelen firma adı satırı; ardından "Şehir / İlçe" satırı gelmelidir. Güvenlik başlığının altında
    # donanım satırları varsa ("ABS"...) firma adı DEĞİL bir donanım okunurdu: şablon doğrulanamazsa satıcı boş kalır (yanlış ad yazılmaz)
    seller = None
    g = lines.index("Güvenlik") if "Güvenlik" in lines else None
    if g is not None and g + 2 < len(lines) and " / " in lines[g + 2]:
        seller = lines[g + 1]
    location = None
    for i, l in enumerate(lines):
        if l == "/" and i > 0 and i + 1 < len(lines) and "İlan No:" in lines[i + 2 : i + 4]:
            location = f"{lines[i - 1]} / {lines[i + 1]}"
            break
    return {
        "brand": brand,
        "model": model,
        "year": int(re.sub(r"\D", "", f["Yıl:"])) if re.sub(r"\D", "", f["Yıl:"]) else None,
        "km": int(km) if km and int(km) > 0 else None,
        "fuel": _FUEL.get(f.get("Yakıt Türü:", "").lower()),
        "transmission": canon_transmission(f.get("Vites Tipi:", "")) or None,
        "steering": "RHD" if "sağ" in steer else "LHD" if "sol" in steer else None,
        "location": location,
        "price_raw": card.price_text,
        "price_amount": price.amount if price else None,
        "currency": price.currency if price else None,
        "currency_guess": price.currency_guess if price else False,
        "raw_text": card.title,
        "posted_at": posted,
        "seller_handle": seller,
        "seller_type": "galeri" if seller and seller.isupper() else "bilinmiyor",
        "urgency_signals": [] if price else ["fiyatsiz"],
        "url": card.url,
    }


def proxy_url() -> str | None:
    """İlan sayfalarının açılacağı hat: KibrisArabaAl ile aynı proxy (ortam değişkeni; VPS'te bot.env'de tanımlı).
    Tanımlı değilse ya da boşsa (GitHub yedeği) None: doğrudan. Değer asla log'a ya da koda yazılmaz (içinde parolası var)."""
    return os.environ.get(PROXY_ENV) or None


def open_session():
    """Gerçek headless tarayıcı oturumu (Scrapling). with bloğunda kullanılır; liste ve ilan sayfaları AYNI oturumda açılır.
    VPS'te oturum KibrisArabaAl ile aynı proxyden çıkar (`proxy_url`); bozuk proxy adresi oturumu açmaz (tur hatayla biter,
    kalp atışı yazılmaz: GitHub yedeği devralır)."""
    from scrapling.fetchers import DynamicSession

    return DynamicSession(headless=True, network_idle=True, timeout=60000, proxy=proxy_url())


def fetch_html(session, url: str) -> str | None:
    page = session.fetch(url)
    return page.html_content if page.status == 200 and page.html_content else None


def fetch_detail_html(session, url: str, timeout_ms: int = DETAIL_TIMEOUT_MS) -> str | None:
    """Tek ilan sayfası, AYNI tarayıcı oturumunda ve sınırlı süreyle (Scrapling oturumu hata alırsa kendi içinde 3 kez dener: en kötü
    durum ~3 x timeout; toplam süreyi toplayıcı bütçesi sınırlar). 200 değilse ya da gövde boşsa None; ağ/zaman aşımı hatası FIRLATIR
    (çağıran yakalar)."""
    page = session.fetch(url, timeout=timeout_ms)
    return page.html_content if page.status == 200 and page.html_content else None


def polite_sleep() -> None:
    time.sleep(CRAWL_DELAY)


# Liste kartının TAŞIDIĞI alanlar sayfayla çelişirse kart kalır: bu alanlar için sayfa yalnız kontrol amaçlıdır.
# Karta ait olmayan alanlar (km, ilan tarihi, satıcı adı, direksiyon) sayfadan DOLDURULUR. Direksiyon: kartta yok ve emsal seçimi bilinmeyen
# direksiyonu SAĞ sayar (domain/comparables.py); soldan direksiyonlu (ucuz) araç sağ direksiyonlularla kıyaslanıp sahte ucuz görünmesin.
_FILL_FROM_PAGE = ("km", "posted_at", "seller_handle", "steering")
_UNKNOWN_LOCATION = (None, "", "other")  # kart adresinde şehir yoksa ("other") sayfadaki konum doldurur


def merge_detail(card_data: dict, detail: dict) -> tuple[dict, list[str]]:
    """Kart ilanına (`card_to_listing`) ilan sayfasının (`parse_detail`) alanlarını ekler. Dönen: (birleşmiş ilan, çelişen alan adları).
    Fiyat, marka, model, yıl, vites, yakıt kartta olduğu gibi KALIR; kartta olmayan km, ilan tarihi, satıcı adı ve (kartta şehir yoksa)
    konum sayfadan gelir. Sayfadaki değer kartla ÇELİŞİRSE (yıl, normalleştirilmiş marka/model, yakıt, vites, ilçe) kart değeri kalır ve
    alanın adı çelişenler listesine girer. Kart değeri olmayan ya da sayfada bulunmayan alan çelişki sayılmaz."""
    out = dict(card_data)
    conflicts: list[str] = []
    for key in _FILL_FROM_PAGE:
        if out.get(key) is None and detail.get(key) is not None:
            out[key] = detail[key]
    if out.get("location") in _UNKNOWN_LOCATION and detail.get("location"):
        out["location"] = detail["location"]

    def differs(card_value, page_value) -> bool:
        return card_value is not None and page_value is not None and card_value != page_value

    if differs(card_data.get("year"), detail.get("year")):
        conflicts.append("year")
    brands = (normalize_brand(card_data.get("brand")), normalize_brand(detail.get("brand")))
    if differs(*brands):
        conflicts.append("brand")
    elif differs(normalize_model(brands[0], card_data.get("model")), normalize_model(brands[1], detail.get("model"))):
        conflicts.append("model")
    if differs(canon_fuel(card_data.get("fuel")), canon_fuel(detail.get("fuel"))):
        conflicts.append("fuel")
    if differs(canon_transmission(card_data.get("transmission")) or None, canon_transmission(detail.get("transmission")) or None):
        conflicts.append("transmission")
    if differs(district(card_data.get("location")), district(detail.get("location"))):
        conflicts.append("location")
    return out, conflicts


_CITIES = {"lefkosa", "girne", "gazimagusa", "magusa", "iskele", "guzelyurt", "lefke", "lapta", "alsancak", "other"}


def card_to_listing(card: Card) -> dict | None:
    """Sadece liste kartından ilan çıkarır (km, ilan tarihi, satıcı yok): bunlar yeni kartlar için ilan sayfasından eklenir (`merge_detail`);
    sayfa açılamazsa ilan böyle, kart haliyle kaydedilir.

    Başlık: '2013 Model Otomatik Mercedes-Benz E Serisi'; adres: '/263800-mercedes-benz-e-serisi-girne-dizel-otomatik'.
    Yeni site kartı (`Card.new_layout`) `_new_card_to_listing` ile okunur.
    """
    if card.new_layout:
        return _new_card_to_listing(card)
    m = re.match(r"(\d{4}) Model (\w+) ", card.title)
    if not m or not card.label:
        return None
    price = parse_price(card.price_text)
    slug_tokens = card.url.rstrip("/").rsplit("/", 1)[-1].split("-")
    fuel = next((_FUEL[t] for t in slug_tokens if t in _FUEL), None)
    city = next((t for t in slug_tokens if t in _CITIES), None)
    brand, _, model = card.label.partition(" ")
    return {
        "brand": brand,
        "model": model or None,
        "year": int(m.group(1)),
        "transmission": canon_transmission(m.group(2)),
        "fuel": fuel,
        "location": city,
        "price_raw": card.price_text,
        "price_amount": price.amount if price else None,
        "currency": price.currency if price else None,
        "currency_guess": price.currency_guess if price else False,
        "raw_text": card.title,
        "urgency_signals": [] if price else ["fiyatsiz"],
        "seller_type": "bilinmiyor",
        "url": card.url,
    }


def _new_fuel(text: str) -> str | None:
    """Yeni kartın yakıt yazısı: "Mild Hibrit Benzin" -> hibrit (sıra önemli: hibrit, benzin kelimesinden önce bakılır)."""
    t = (text or "").lower()
    for key, val in (("hibrit", "hibrit"), ("elektrik", "elektrikli"), ("dizel", "dizel"), ("lpg", "lpg"), ("benzin", "benzin")):
        if key in t:
            return val
    return None


def _new_km(text: str) -> int | None:
    """"146.388 km" -> 146388. Birim mil ise ("72.000 mil") km bilinmiyor sayılır (çevrilmez; `domain.freetext_parser` ile aynı kural)."""
    t = (text or "").strip().lower()
    if not t.endswith("km"):
        return None
    digits = re.sub(r"\D", "", t)
    return int(digits) if digits and int(digits) > 0 else None


def _new_card_to_listing(card: Card) -> dict | None:
    """Yeni site kartı -> ilan. Başlık: '2012 Model Volkswagen Polo 1.2 TSI Otomatik Vites': marka ilk kelime, model motor hacmine ("1.2")
    kadar, gerisi varyant. Yıl/vites/yakıt/km kartın kendi alanlarından. İlan tarihi (`posted_at`) = kapak fotoğrafının yüklendiği GÜN (UTC gece
    yarısı, diğer siteler gibi); fotoğraf tarihi yoksa boş. Gizli fiyat ("£ --,---") fiyatsız sayılır."""
    year = re.sub(r"\D", "", card.year_text)
    m = re.match(r"(\d{4}) Model (.+)$", card.title.strip())
    if not m or not year:
        return None
    name = re.sub(r"\s+(?:Yarı Otomatik|Otomatik|Manuel|Tiptronik|Triptonik|[^\s]+) Vites$", "", m.group(2).strip())
    brand, _, rest = name.partition(" ")
    if not brand or not rest:
        return None
    words = rest.split()
    cut = next((i for i, w in enumerate(words) if re.fullmatch(r"\d\.\d", w)), len(words))
    model = " ".join(words[:cut]) or rest
    variant = " ".join(words[cut:]) or None
    price = parse_price(card.price_text)
    posted = card.photo_at
    if posted is not None:
        local_day = (posted + timedelta(hours=3)).date()  # fotoğraf anı KKTC gününe (photo_date: yerel saat -3 sa ile UTC'ye çevrildi)
        posted = datetime(local_day.year, local_day.month, local_day.day, tzinfo=timezone.utc)
    person = card.person or card.seller.strip().lower() == "sahibinden"
    seller = None if person or not card.seller.strip() else card.seller.strip()
    return {
        "brand": brand,
        "model": model,
        "variant": variant,
        "year": int(year),
        "transmission": canon_transmission(card.gear_text) or None,
        "fuel": _new_fuel(card.fuel_text),
        "km": _new_km(card.km_text),
        "location": card.location_text or None,
        "price_raw": card.price_text,
        "price_amount": price.amount if price else None,
        "currency": price.currency if price else None,
        "currency_guess": price.currency_guess if price else False,
        "raw_text": card.title,
        "posted_at": posted,
        "seller_handle": seller,
        "seller_type": "bireysel" if person else "galeri" if seller else "bilinmiyor",
        "urgency_signals": [] if price else ["fiyatsiz"],
        "url": card.url,
    }
