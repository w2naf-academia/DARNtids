"""Version 2.0 of the MSTID index: stream selection, spectral helpers, storage thinning."""
import datetime

import numpy as np
import pytest

pytest.importorskip('pyDARNmusic')
from darntids import index_v2 as v2

S = datetime.datetime(2014, 1, 15, 16)
E = S + datetime.timedelta(hours=2)
BAND = (10300.0, 11300.0)


def records(freqs, beams=16, sweep_s=60, start=S, stop=E, stid=6, cp=151, rsep=45, frang=180,
            alternate=False):
    """Synthetic FITACF records: full sweeps of `beams` beams every `sweep_s` seconds.

    freqs: one frequency (kHz) for every sweep, or a list cycled sweep by sweep (alternate=True,
    as twofsound does in one file)."""
    out, t, k = [], start, 0
    freqs = list(np.atleast_1d(freqs))
    while t < stop:
        f = freqs[k % len(freqs)] if alternate else freqs[0]
        for b in range(beams):
            tt = t + datetime.timedelta(seconds=b * sweep_s / beams)
            out.append({'time.yr': tt.year, 'time.mo': tt.month, 'time.dy': tt.day,
                        'time.hr': tt.hour, 'time.mt': tt.minute, 'time.sc': tt.second,
                        'time.us': tt.microsecond, 'scan': 1 if b == 0 else 0, 'bmnum': b,
                        'tfreq': f, 'cp': cp, 'stid': stid, 'rsep': rsep, 'frang': frang})
        t += datetime.timedelta(seconds=sweep_s)
        k += 1
    return out


def test_single_compatible_stream_is_kept():
    recs, info = v2.select_stream({None: records(10600)}, S, E, {'ref_band_kHz': BAND})
    assert info['reject'] is None and info['freq_kHz'] == 10600 and len(recs) == 120 * 16


def test_two_channels_choose_the_reference_band():
    by = {'a': records(10500, sweep_s=120), 'b': records(13000, sweep_s=120)}
    recs, info = v2.select_stream(by, S, E, {'ref_band_kHz': BAND})
    assert info['channel'] == 'a' and all(r['tfreq'] == 10500 for r in recs)
    assert len(info['candidates']) == 2 and all(c['usable'] for c in info['candidates'])


def test_alternating_frequencies_in_one_file_are_split():
    by = {None: records([10550, 13230], sweep_s=60, alternate=True)}
    recs, info = v2.select_stream(by, S, E, {'ref_band_kHz': BAND})
    assert info['freq_kHz'] == 10550 and {r['tfreq'] for r in recs} == {10550}
    assert info['tfreq_range_kHz'] == [10050.0, 11050.0]


def test_few_beam_mode_is_not_compatible():
    recs, info = v2.select_stream({None: records(10600, beams=3, sweep_s=9)}, S, E, {'ref_band_kHz': BAND})
    assert recs == [] and info['reject'] == v2.NO_COMPATIBLE_MODE
    assert 'beams per sweep' in info['candidates'][0]['reason']


def test_slow_sounding_channel_loses_to_normal_cadence():
    by = {'a': records(10900, sweep_s=60), 'b': records(9600, sweep_s=840)}
    recs, info = v2.select_stream(by, S, E, {'ref_band_kHz': BAND})
    assert info['channel'] == 'a'
    assert [c['usable'] for c in info['candidates'] if c['channel'] == 'b'] == [False]


def test_mid_window_frequency_switch_is_rejected():
    mid = S + datetime.timedelta(hours=1)
    by = {None: records(10500, stop=mid) + records(14700, start=mid)}
    recs, info = v2.select_stream(by, S, E, {'ref_band_kHz': BAND})
    assert info['reject'] == v2.NO_COMPATIBLE_MODE
    assert all(c['reason'].startswith('span') for c in info['candidates'])


def test_geometry_requirement():
    by = {None: records(10600, rsep=15)}
    _, info = v2.select_stream(by, S, E, {'ref_band_kHz': BAND, 'geometry': (45, 180)})
    assert info['reject'] == v2.NO_COMPATIBLE_MODE
    _, info = v2.select_stream(by, S, E, {'ref_band_kHz': BAND})
    assert info['reject'] is None


def test_needs_a_reference_band():
    with pytest.raises(ValueError):
        v2.select_stream({None: records(10600)}, S, E, {})


def test_empty_window():
    recs, info = v2.select_stream({None: []}, S, E, {'ref_band_kHz': BAND})
    assert recs == [] and info['reject'] == 'No data for this time period.'


def test_fir_response_matches_the_version_1_filter():
    from scipy import signal
    fs = 1 / 60.
    lp = lambda c: signal.firwin(101, c, window='blackman', pass_zero=True, scale=True, fs=fs)
    ir = lp(0.0012) - lp(0.0003)
    f = np.array([0.0, 0.0005, 0.001, 0.004])
    _, h = signal.freqz(ir, worN=f, fs=fs)
    assert np.allclose(v2.fir_response(f, 60.), np.abs(h))
    assert v2.fir_response([0.0], 60.)[0] < 1e-3          # zero frequency is rejected


class _DS:
    def __init__(self, data):
        self.data = data
        self.metadata = {}

    def copy(self, name, comment):
        new = _DS(self.data.copy())
        new.name = name
        return new

    def setActive(self):
        _Obj.current.active = self


class _Obj:
    current = None


def test_detrend_poly_removes_a_quadratic(monkeypatch):
    t = np.arange(119, dtype=float)
    x = (3 + 0.2 * t - 0.01 * t ** 2)[:, None, None] * np.ones((1, 2, 3))
    obj = _Obj()
    obj.active = _DS(x)
    _Obj.current = obj
    monkeypatch.setattr(v2.pyDARNmusic, "getDataSet", lambda o, d: o.active)
    v2.detrend_poly(obj, order=2)
    assert np.allclose(obj.active.data, 0, atol=1e-8)


def test_thin_datasets_keeps_the_raw_series_and_the_active_set():
    class O:
        pass
    o = O()
    for n in ('DS000_originalFit', 'DS001_limitsApplied', 'DS002_beamInterpolated',
              'DS003_timeInterpolated', 'DS004_nan_to_num', 'DS005_detrended', 'DS006_windowed',
              'DS007_zeropad'):
        setattr(o, n, object())
    o.active = o.DS007_zeropad
    removed = v2.thin_datasets(o)
    assert sorted(removed) == ['DS002_beamInterpolated', 'DS003_timeInterpolated',
                               'DS005_detrended', 'DS006_windowed', 'DS007_zeropad']
    assert hasattr(o, 'DS004_nan_to_num') and o.active is not None


def test_band_distance():
    assert v2.band_distance(10500, BAND) == 0
    assert v2.band_distance(13000, BAND) == 1700
    assert v2.band_distance(9800, BAND) == 500


def test_nominal_120_s_sweeps_are_compatible():
    by = {None: records(11000, beams=20, sweep_s=120.002)}
    _, info = v2.select_stream(by, S, E, {'ref_band_kHz': BAND})
    assert info['reject'] is None


def test_box_terminator_fraction_uses_only_the_box():
    class A:
        pass
    o = A(); o.active = A()
    t0 = S
    o.active.time = np.array([t0 + datetime.timedelta(minutes=m) for m in range(0, 121)])
    o.active.fov = {'gates': np.arange(10, 30)}
    term = np.zeros((121, 2, 20), bool)
    term[:, :, 15:] = True                       # gates 25-29 dark
    o.active.terminator = term
    assert v2.box_terminator_fraction(o, S, E, (10, 20)) == 0.0
    assert v2.box_terminator_fraction(o, S, E, (25, 29)) == 1.0
    assert v2.box_terminator_fraction(A(), S, E, (10, 20)) is None


def test_duplicated_records_and_odd_scan_flags_do_not_fool_sweep_detection():
    recs = records(12800, beams=16, sweep_s=60)
    dup = []
    for r in recs:
        r = dict(r, scan=1 if r['bmnum'] in (0, 4) else 0)   # flag at two beams per sweep
        dup += [r, dict(r, **{'time.us': 3000})]              # every record twice, 3 ms apart
    _, info = v2.select_stream({None: dup}, S, E, {'ref_band_kHz': (12300, 13300)})
    assert info['reject'] is None
    c = info['candidates'][0]
    assert c['beams_per_sweep'] == 16 and abs(c['sweep_s'] - 60) < 1


def test_camping_beam_does_not_hide_the_scan():
    recs = records(10600, beams=16, sweep_s=60)
    extra = [dict(r, bmnum=7) for r in recs[::4]]             # beam 7 sampled far more often
    _, info = v2.select_stream({None: recs + extra}, S, E, {'ref_band_kHz': BAND})
    assert info['candidates'][0]['beams_per_sweep'] == 16


def test_one_record_per_beam_and_second_is_kept():
    recs = records(12800, beams=16, sweep_s=60)
    dup = []
    for r in recs:
        dup += [r, dict(r, tfreq=12900, **{'time.us': r['time.us'] + 200000})]   # 0.2 s later
    kept, info = v2.select_stream({None: dup}, S, E, {'ref_band_kHz': (12300, 13300)})
    assert len(kept) == len(recs) and all(k['tfreq'] == 12800 for k in kept)
    assert info['n_duplicates_dropped'] == len(recs) and info['dup_frac'] == 0.5


def test_first_range_a_whole_gate_off_is_accepted_and_shifted():
    _, info = v2.select_stream({None: records(10600, frang=225)}, S, E, {'ref_band_kHz': BAND, 'geometry': (45, 180)})
    assert info['reject'] is None and info['gate_shift'] == 1
    _, info = v2.select_stream({None: records(10600, frang=90)}, S, E, {'ref_band_kHz': BAND, 'geometry': (45, 180)})
    assert info['reject'] is None and info['gate_shift'] == -2
    _, info = v2.select_stream({None: records(10600, frang=200)}, S, E, {'ref_band_kHz': BAND, 'geometry': (45, 180)})
    assert info['reject'] == v2.NO_COMPATIBLE_MODE


def test_resample_15_km_gates_into_45_km():
    r = records(10600, beams=1, sweep_s=60)[0]
    r.update(rsep=15, frang=180, nrang=9,
             slist=np.array([0, 1, 2, 3, 4, 6, 7, 8], dtype=np.int16),
             gflg=np.array([1, 1, 0, 1, 1, 1, 0, 0], dtype=np.int8),
             qflg=np.ones(8, dtype=np.int8),
             p_l=np.array([10., 20., 30., 5., 5., 7., 7., 7.]),
             v=np.array([1., 3., 100., 2., 4., 9., 9., 9.]),
             pwr0=np.arange(9, dtype=float))
    out = v2.resample_gates(r, 45, 180, min_gs=2)
    # cell 0: sub-gates 0,1 are GS (2 of 3) -> kept; power = linear mean of 10 and 20 dB
    # cell 1: sub-gates 3,4 GS -> kept; cell 2: only sub-gate 6 GS -> dropped
    assert list(out['slist']) == [0, 1]
    assert abs(out['p_l'][0] - 10 * np.log10((10 + 100) / 2)) < 1e-6 and abs(out['p_l'][1] - 5) < 1e-6
    assert list(out['v']) == [2., 3.] and list(out['gflg']) == [1, 1]
    assert out['rsep'] == 45 and out['nrang'] == 3 and list(out['pwr0']) == [1., 4., 7.]
    assert out['_resampled_from_rsep'] == 15


def test_resampled_window_passes_the_geometry_test():
    recs = []
    for r in records(10600, beams=20, sweep_s=60):
        recs.append(dict(r, rsep=15, nrang=6, slist=np.arange(6, dtype=np.int16), gflg=np.ones(6, dtype=np.int8),
                         qflg=np.ones(6, dtype=np.int8), p_l=np.full(6, 20.)))
    cfg = {'ref_band_kHz': BAND, 'geometry': (45, 180)}
    _, info = v2.select_stream({None: recs}, S, E, cfg)
    assert info['reject'] == v2.NO_COMPATIBLE_MODE
    kept, info = v2.select_stream({None: recs}, S, E, dict(cfg, resample=True))
    assert info['reject'] is None and info['resampled_from_rsep'] == 15 and kept[0]['rsep'] == 45


def test_resample_record_without_echoes():
    r = {k: v for k, v in records(10600, beams=1)[0].items()}
    r.update(rsep=15, frang=180, nrang=9, pwr0=np.arange(9, dtype=float))
    out = v2.resample_gates(r, 45, 180)
    assert 'slist' not in out and out['rsep'] == 45 and out['nrang'] == 3 and list(out['pwr0']) == [1., 4., 7.]


def test_interleaved_frequencies_cover_the_window():
    # icescan-like: two sweeps at 14.2 MHz, one at 10.4 MHz, repeating, 60 s per sweep
    recs = records([14200, 14200, 10400], beams=16, sweep_s=60, alternate=True)
    _, info = v2.select_stream({None: recs}, S, E, {'ref_band_kHz': (10200, 11200)})
    c = {round(x['freq_kHz']): x for x in info['candidates']}
    assert c[10400]['usable'] is False and c[10400]['reason'].startswith('sweep')   # 180 s revisit
    assert c[14200]['usable'] is True                                                # holes of 60 s only
    assert info['freq_kHz'] == 14200


def test_long_gap_rejects_a_group():
    mid = S + datetime.timedelta(minutes=50)
    recs = records(10600, stop=mid) + records(10600, start=mid + datetime.timedelta(minutes=15))
    _, info = v2.select_stream({None: recs}, S, E, {'ref_band_kHz': BAND})
    assert info['reject'] == v2.NO_COMPATIBLE_MODE and info['candidates'][0]['reason'].startswith('gap')
