"""Aktifliği kötü Facebook grubundan çıkma (sahip kararı 14.12.2026: "aktifliği kötü sayfalardan çıksın, botta da yanına yazsın";
kapsam "ikisi de": üye olunan grupta Facebook'tan ayrılınır, üye olunmayan grup yalnız okunmaktan çıkar).

Her VPS turunda okuyucunun durum dosyasındaki grup satırlarına (platformlar.facebook.kaynaklar) bakılır. Bir açık grup şu koşulların
HEPSİNDE "aktifliği kötü" sayılır:
- en az MIN_AGE_DAYS gündür listede (kayıt, gölge başlangıcı ve sahibin elle yeniden açışı bundan eski),
- okuyucu onu son READ_FRESH_H saat içinde SORUNSUZ okumuş (hata yok): okunamayan grubun 0'ı "aktiflik kötü" değildir,
- son 7 günde araç gönderisi (arac_7g) ve fiyatlı ilanı (yeni_ilan_7g) LOW_7D'den az.
Olunca: grup 'pasif' yapılır, bot_state'e LEFT_KEY yazılır (dışa aktarımda "cik": true → okuyucu üyeyse Facebook'ta gruptan ayrılır),
/kaynaklar'da "⛔ aktiflik kötü, çıkıldı" yazar, sahibe bir kez haber gider. Sahip /kaynaklar'dan geri açarsa kayıt silinir, REOPEN_KEY
yazılır ve grup MIN_AGE_DAYS boyunca yeniden çıkarılmaz.
Koruma: bir turda MASS_LIMIT'ten çok grup birden kötü görünürse (okuyucu arızası olabilir) hiçbirine dokunulmaz, sahibe günde bir yazılır;
turda en çok PER_RUN grup çıkarılır. Facebook sayfaları (fbp:) bu kurala girmez (katılım/ayrılma yalnız grup)."""
import json
from datetime import datetime, timedelta

from application import sources_cmd
from application.fb_join import SHADOW_KEY
from application.health import notify_owner
from application.social_import import PLATFORM
from domain.source_links import key_of_url

MIN_AGE_DAYS = 14
READ_FRESH_H = 48
LOW_7D = 2  # 7 günde bundan az araç gönderisi VE fiyatlı ilan
PER_RUN = 2
MASS_LIMIT = 5
ONCE_H = 24 * 365
LEFT_KEY = "fb_cikis:{}"  # bot_state: {"zaman_utc", "arac_7g", "ilan_7g"}; varsa grup "aktiflik kötü, çıkıldı"
REOPEN_KEY = "fb_cikis_iptal:{}"  # bot_state: sahibin geri açtığı an (ISO)
LABEL = "aktiflik kötü, çıkıldı"


def _dt(value) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return t if t.tzinfo else None


def _count(v) -> int | None:
    return v if type(v) is int and v >= 0 else None


def left(repo, key: str | None) -> dict | None:
    """Grubun çıkış kaydı (yoksa None)."""
    if not key:
        return None
    try:
        v = json.loads(repo.get_state(LEFT_KEY.format(key)) or "null")
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def reopened(repo, key: str, now: datetime) -> None:
    """Sahip çıkılmış grubu /kaynaklar'dan geri açtı: kayıt silinir (okuyucu artık ayrılmaz), MIN_AGE_DAYS boyunca yeniden çıkarılmaz."""
    if left(repo, key) is None:
        return
    repo.set_state(LEFT_KEY.format(key), "")
    repo.set_state(REOPEN_KEY.format(key), now.isoformat())


def low_activity(row: dict, stats: dict | None, starts: list[datetime | None], now: datetime) -> bool:
    """Saf: tek grup aktifliği kötü mü (modül açıklamasındaki koşullar)."""
    if not isinstance(stats, dict) or stats.get("hata"):
        return False
    read = _dt(stats.get("son_okuma_utc"))
    if read is None or now - read > timedelta(hours=READ_FRESH_H):
        return False
    cars, ads = _count(stats.get("arac_7g")), _count(stats.get("yeni_ilan_7g"))
    if cars is None or ads is None or cars >= LOW_7D or ads >= LOW_7D:
        return False
    oldest_ok = now - timedelta(days=MIN_AGE_DAYS)
    if any(t is None for t in starts[:1]):  # kayıt tarihi bilinmiyor: dokunma
        return False
    return all(t is None or t <= oldest_ok for t in starts)


def prune(repo, data: dict | None, now: datetime, log=print) -> int:
    """Aktifliği kötü açık Facebook gruplarını kapatır; kapatılan sayısı."""
    fb = ((data or {}).get("platformlar") or {}).get(PLATFORM)
    stats = fb.get("kaynaklar") if isinstance(fb, dict) else None
    if not isinstance(stats, dict):
        return 0
    bad = []
    for r in repo.sources(PLATFORM, sources_cmd.OPEN):
        key = key_of_url(PLATFORM, r["url"])
        if not key or not key.startswith("fb:"):
            continue
        starts = [r.get("created_at"), _dt(repo.get_state(SHADOW_KEY.format(key)) or ""), _dt(repo.get_state(REOPEN_KEY.format(key)) or "")]
        if low_activity(r, stats.get(key), starts, now):
            bad.append((r, key, stats[key]))
    if len(bad) > MASS_LIMIT:
        notify_owner(repo, "fb_cikis_toplu", f"⚠️ {len(bad)} Facebook grubu birden \"aktiflik kötü\" göründü; okuyucu arızası olabilir, hiçbirinden "
                     "çıkmadım. Durum düzelmezse bakacağım.", repeat_hours=24)
        log(f"facebook: {len(bad)} grup birden düşük aktif göründü, dokunulmadı")
        return 0
    n = 0
    for r, key, st in bad[:PER_RUN]:
        sources_cmd._set_status(repo, r["id"], sources_cmd.CLOSED)
        repo.set_state(LEFT_KEY.format(key), json.dumps({"zaman_utc": now.isoformat(), "arac_7g": st.get("arac_7g"),
                                                         "ilan_7g": st.get("yeni_ilan_7g")}))
        n += 1
        notify_owner(repo, f"fb_cikis_{key}", f"⛔ \"{r['name']}\" Facebook grubunda aktiflik kötü (7 günde {st.get('arac_7g')} araç gönderisi, "
                     f"{st.get('yeni_ilan_7g')} fiyatlı ilan): gruptan çıkıldı, artık okunmuyor (üyesiysek okuyucu Facebook'ta da ayrılır). "
                     "İstersen /kaynaklar'dan geri açabilirsin.", repeat_hours=ONCE_H)
    if n:
        log(f"facebook: aktifliği kötü {n} gruptan çıkıldı")
    return n
