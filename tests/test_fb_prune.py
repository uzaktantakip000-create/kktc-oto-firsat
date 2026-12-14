"""Aktifliği kötü Facebook grubundan çıkma (application/fb_prune; sahip kararı 14.12.2026). Sahte veritabanı; Telegram yok; grup kimlikleri uydurma."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from application import fb_prune, sources_cmd

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
OLD = NOW - timedelta(days=30)


def src(i, key, status="aktif", name=None, created=OLD):
    return {"id": i, "platform": "facebook", "name": name or f"Grup {i}", "url": f"https://www.facebook.com/groups/{key}/", "status": status,
            "created_at": created}


def stat(cars=0, ads=0, read=NOW - timedelta(hours=3), err=None):
    return {"arac_7g": cars, "yeni_ilan_7g": ads, "son_okuma_utc": read.isoformat() if read else None, "hata": err}


def status(**rows):
    return {"surum": 1, "platformlar": {"facebook": {"kaynaklar": {f"fb:{k}": v for k, v in rows.items()}}}}


class Repo:
    def __init__(self, rows):
        self.rows, self.state, self.set = list(rows), {}, []

    def sources(self, platform, statuses):
        return [r for r in self.rows if r["status"] in statuses]

    def get_state(self, k, default=None):
        return self.state.get(k, default)

    def set_state(self, k, v):
        self.state[k] = v


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(fb_prune, "notify_owner", lambda repo, key, text, repeat_hours=24, **e: out.append((key, text)) or True)

    def set_status(repo, sid, st):
        repo.set.append((sid, st))
        next(r for r in repo.rows if r["id"] == sid)["status"] = st
    monkeypatch.setattr(sources_cmd, "_set_status", set_status)
    return out


def test_dead_group_is_closed_marked_and_reported_once(sent):
    repo = Repo([src(1, "111", name="Ölü Grup"), src(2, "222")])
    assert fb_prune.prune(repo, status(**{"111": stat(cars=1, ads=0), "222": stat(cars=40, ads=5)}), NOW, log=lambda _: None) == 1
    assert repo.set == [(1, "pasif")]
    rec = fb_prune.left(repo, "fb:111")
    assert rec["arac_7g"] == 1 and rec["ilan_7g"] == 0
    assert sent[0][0] == "fb_cikis_fb:111" and "Ölü Grup" in sent[0][1] and "aktiflik kötü" in sent[0][1]
    assert fb_prune.prune(repo, status(**{"111": stat(cars=1)}), NOW, log=lambda _: None) == 0  # artık açık değil: yeniden işlenmez


@pytest.mark.parametrize("st, created", [
    (stat(cars=0, err="fb-10: akış bulunamadı"), OLD),  # okunamayan grubun 0'ı aktiflik değil
    (stat(cars=0, read=None), OLD),  # hiç okunmadı
    (stat(cars=0, read=NOW - timedelta(hours=60)), OLD),  # okuma bayat
    (stat(cars=2, ads=0), OLD),  # sınırda: 2 araç gönderisi yeterli
    (stat(cars=0, ads=3), OLD),  # fiyatlı ilan çıkıyor
    (stat(cars=0), NOW - timedelta(days=5)),  # yeni eklenen grup: 14 gün dolmadı
    (stat(cars=0), None),  # kayıt tarihi bilinmiyor
])
def test_groups_that_are_not_proven_dead_are_left_alone(sent, st, created):
    repo = Repo([src(1, "111", created=created)])
    assert fb_prune.prune(repo, status(**{"111": st}), NOW, log=lambda _: None) == 0 and repo.set == [] and sent == []


def test_recent_shadow_start_or_owner_reopen_protects_the_group(sent):
    repo = Repo([src(1, "111"), src(2, "222")])
    repo.state["fb_golge_bas:fb:111"] = (NOW - timedelta(days=3)).isoformat()
    repo.state[fb_prune.REOPEN_KEY.format("fb:222")] = (NOW - timedelta(days=10)).isoformat()
    assert fb_prune.prune(repo, status(**{"111": stat(), "222": stat()}), NOW, log=lambda _: None) == 0


def test_many_dead_at_once_looks_like_a_reader_fault_and_touches_nothing(sent):
    keys = [str(100 + i) for i in range(fb_prune.MASS_LIMIT + 1)]
    repo = Repo([src(i, k) for i, k in enumerate(keys)])
    assert fb_prune.prune(repo, status(**{k: stat() for k in keys}), NOW, log=lambda _: None) == 0
    assert repo.set == [] and [k for k, _ in sent] == ["fb_cikis_toplu"]


def test_at_most_per_run_groups_close_in_one_round(sent):
    keys = ["101", "102", "103"]
    repo = Repo([src(i, k) for i, k in enumerate(keys)])
    assert fb_prune.prune(repo, status(**{k: stat() for k in keys}), NOW, log=lambda _: None) == fb_prune.PER_RUN


def test_pages_and_missing_status_are_ignored(sent):
    repo = Repo([{"id": 9, "name": "Sayfa", "url": "https://www.facebook.com/kibrisaraba/", "status": "aktif", "created_at": OLD}])
    assert fb_prune.prune(repo, {"surum": 1, "platformlar": {"facebook": {"kaynaklar": {"fbp:kibrisaraba": stat()}}}}, NOW) == 0
    assert fb_prune.prune(repo, None, NOW) == 0 and fb_prune.prune(repo, {"platformlar": {}}, NOW) == 0


def test_list_shows_left_label_and_reopening_clears_it(sent, monkeypatch):
    repo = Repo([src("1", "111", status="pasif", name="Ölü Grup")])
    repo.state[fb_prune.LEFT_KEY.format("fb:111")] = json.dumps({"zaman_utc": NOW.isoformat()})
    monkeypatch.setattr(sources_cmd.selfwatch, "read_social", lambda *a: None)
    assert sources_cmd._social_row_line("facebook", repo.rows[0], repo) == "⛔ Ölü Grup — aktiflik kötü, çıkıldı"
    assert sources_cmd._social_row_line("facebook", src("2", "222", status="pasif", name="Kapalı"), repo) == "⏸ Kapalı — kapalı"
    fb_prune.reopened(repo, "fb:111", NOW)
    assert fb_prune.left(repo, "fb:111") is None and repo.state[fb_prune.REOPEN_KEY.format("fb:111")] == NOW.isoformat()
    assert sources_cmd._social_row_line("facebook", repo.rows[0], repo) == "⏸ Ölü Grup — kapalı"
