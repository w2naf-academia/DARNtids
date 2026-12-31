"""create_music_obj() passes its channel argument through to pyDARNmusic.load_fitacf()."""
import datetime

import pytest

pytest.importorskip('pyDARNmusic')
from darntids import more_music


def test_channel_reaches_load_fitacf(monkeypatch):
    seen = {}

    def fake_load_fitacf(radar, sTime, eTime=None, **kw):
        seen.update(kw)
        raise RuntimeError('stop after the call')

    monkeypatch.setattr(more_music.pyDARNmusic, 'load_fitacf', fake_load_fitacf)
    s = datetime.datetime(2022, 1, 15, 16)
    with pytest.raises(RuntimeError):
        more_music.create_music_obj('sas', s, s + datetime.timedelta(hours=2),
                                    fitacf_dir='/nonexistent', fit_sfx='fitacf3', channel='a')
    assert seen.get('channel') == 'a'


def test_default_channel_is_none(monkeypatch):
    seen = {}

    def fake_load_fitacf(radar, sTime, eTime=None, **kw):
        seen.update(kw)
        raise RuntimeError('stop after the call')

    monkeypatch.setattr(more_music.pyDARNmusic, 'load_fitacf', fake_load_fitacf)
    s = datetime.datetime(2022, 1, 15, 16)
    with pytest.raises(RuntimeError):
        more_music.create_music_obj('sas', s, s + datetime.timedelta(hours=2), fit_sfx='fitacf3')
    assert seen.get('channel') is None


def _capture(monkeypatch):
    seen = {}

    def fake_load_fitacf(radar, sTime, eTime=None, **kw):
        seen.update(kw)
        raise RuntimeError('stop after the call')

    monkeypatch.setattr(more_music.pyDARNmusic, 'load_fitacf', fake_load_fitacf)
    return seen


def test_tfreq_range_reaches_load_fitacf(monkeypatch):
    seen = _capture(monkeypatch)
    s = datetime.datetime(2014, 1, 15, 16)
    with pytest.raises(RuntimeError):
        more_music.create_music_obj('pgr', s, s + datetime.timedelta(hours=2), fit_sfx='fitacf3',
                                    tfreq_range=(10000, 11500))
    assert seen.get('tfreq_range') == (10000, 11500)


def test_unset_tfreq_range_is_not_passed(monkeypatch):
    seen = _capture(monkeypatch)
    s = datetime.datetime(2014, 1, 15, 16)
    with pytest.raises(RuntimeError):
        more_music.create_music_obj('pgr', s, s + datetime.timedelta(hours=2), fit_sfx='fitacf3')
    assert 'tfreq_range' not in seen
