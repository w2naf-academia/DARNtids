"""Version 2.0 of the SuperDARN MSTID index: the pieces that differ from version 1.0.

Decisions by N. A. Frissell, 31 December 2026 (orchestrator issue #51; recorded in
lws_hemispheres ``mode_catalog/README.md`` and ``index_revision/README.md``):

* **Stream selection.** A window's records are split by channel letter and by frequency group,
  never merged. A group is usable if its sweeps cover enough of the radar's beams, a sweep is
  short enough, and there are enough sweeps to fill the window. The usable group closest to the
  radar's reference band is kept, more sweeps on a tie; records further than ``half_width_kHz``
  from the group's median frequency are dropped, so the frequency cannot change by more than that
  within the window. A window with no usable group is rejected ("No compatible mode.").
* **Band limiting without padding.** Each window is computed from the window alone: polynomial
  detrend, Hann taper, zero-pad, FFT, and the amplitude spectrum weighted by the response |H(f)|
  of the 101-tap band-pass filter used by version 1.0, so the band keeps its shape.
* **Frequencies.** The spectrum's frequency axis is the exact FFT axis, so the zero-frequency
  bin sits at 0 Hz (version 1.0 labeled it +2.28e-5 Hz and counted it as positive).
* **Storage.** Only the datasets needed to recompute every downstream choice are kept:
  the original records (DS000), the limited per-cell series before interpolation (DS001), the
  time-interpolated, zero-filled series (the ``nan_to_num`` stage) and the final spectrum.

Everything here is used only when ``run_music(band_limit='freq_weight', ...)`` is requested;
the default keeps version 1.0 exactly.
"""
import datetime
import glob
import os
import re
from collections import Counter

import numpy as np
from scipy import signal

import pyDARNmusic

NO_COMPATIBLE_MODE = 'No compatible mode.'

DEFAULT_SELECT = dict(
    ref_band_kHz=None,        # (low, high) reference band; required
    min_beam_frac=0.75,       # sweep must cover this share of the radar's beams
    max_sweep_s=120.0,        # longest acceptable nominal sweep
    sweep_tol_s=5.0,          # measured sweeps run a little long (themisscan: 120.002 s)
    min_sweep_frac=0.75,      # the group's records must span this share of the window ...
    max_gap_s=600.0,          # ... with no gap longer than this (the data-quality test's 10 min)
    freq_gap_kHz=1000.0,      # frequency groups split where sorted frequencies jump by more
    min_group_frac=0.05,      # a group needs this share of the window's valid records
    half_width_kHz=500.0,     # records kept within this distance of the group's median
    valid_kHz=(8000.0, 20000.0),
    resample=False,           # merge shorter gates (e.g. 15 km) into geometry's rsep before selection
    resample_min_gs=2,        # sub-gates flagged ground scatter needed for a merged ground-scatter cell
    geometry=None,            # optional (rsep_km, frang_km): gate length must equal rsep_km and the
                              # first range must sit a whole number of gates from frang_km; the
                              # window's gate band is then shifted by that number of gates
)


# ------------------------------------------------------------------------------------------
# Stream selection
# ------------------------------------------------------------------------------------------
def channel_letters(radar, sTime, eTime, data_dir, fit_sfx):
    """Channel letters of the files the loader would read for this window ([] if unlettered)."""
    letters = set()
    day = datetime.datetime(sTime.year, sTime.month, sTime.day) - datetime.timedelta(days=1)
    while day <= eTime:
        pat = os.path.join(data_dir, day.strftime('%Y'), fit_sfx, radar,
                           '{}*{}*.{}.bz2'.format(day.strftime('%Y%m%d'), radar, fit_sfx))
        for p in glob.glob(pat):
            m = re.search(r'\.{}\.([a-z])\.'.format(re.escape(radar)), os.path.basename(p))
            if m:
                letters.add(m.group(1))
        day += datetime.timedelta(days=1)
    return sorted(letters)


def radar_beams(records):
    """(number of beams, source): from pydarn's hardware files, else the most beams seen.

    The fallback can only undercount (a window running a few-beam mode would look complete), so
    its use is reported in the selection record ('n_beams_source')."""
    stid = int(Counter(r['stid'] for r in records).most_common(1)[0][0])
    try:
        import pydarn
        return int(pydarn.SuperDARNRadars.radars[pydarn.RadarID(stid)].hardware_info.beams), 'pydarn'
    except Exception:                                         # noqa: BLE001
        return int(max(r['bmnum'] for r in records)) + 1, 'records'


def _rec_time(r):
    return datetime.datetime(r['time.yr'], r['time.mo'], r['time.dy'], r['time.hr'],
                             r['time.mt'], r['time.sc'], r['time.us'])


def resample_gates(rec, target_rsep, ref_frang, min_gs=2):
    """Merge a record's short range gates into gates of target_rsep km (NAF, 2027-01-01: "Try
    converting the 15 km to 45 km").

    Applies when the gate length divides target_rsep and the first range sits a whole number of
    target gates from ref_frang; otherwise the record is returned unchanged (and the geometry test
    then rejects it). With 15 km gates from 180 km, sub-gates 3m, 3m+1 and 3m+2 cover exactly
    45 km gate m. A merged cell is kept as ground scatter if at least min_gs of its sub-gates are
    flagged ground scatter; its power is the linear-power mean of those sub-gates, in dB, and every
    other fitted quantity is their mean. Per-range arrays (pwr0) are averaged in groups. The record
    is marked '_resampled_from_rsep'.
    """
    rsep, frang = int(rec['rsep']), int(rec['frang'])
    if rsep == target_rsep or target_rsep % rsep or (frang - ref_frang) % target_rsep:
        return rec
    k = target_rsep // rsep
    nrang = int(rec['nrang'])
    if 'slist' not in rec:
        # A record with no echoes carries no per-gate arrays; only its geometry changes.
        out = dict(rec)
        for key, v in rec.items():
            if isinstance(v, np.ndarray) and v.ndim == 1 and len(v) == nrang:
                out[key] = np.asarray(v)[:(nrang // k) * k].reshape(nrang // k, k).mean(axis=1).astype(v.dtype)
        out['rsep'] = type(rec['rsep'])(target_rsep)
        out['nrang'] = type(rec['nrang'])(nrang // k)
        out['_resampled_from_rsep'] = rsep
        return out
    slist = np.asarray(rec['slist'], dtype=int)
    n = len(slist)
    gflg = np.asarray(rec['gflg'])
    per_gate = [key for key, v in rec.items() if key != 'slist' and isinstance(v, np.ndarray)
                and v.ndim == 1 and len(v) == n]
    per_range = [key for key, v in rec.items() if isinstance(v, np.ndarray) and v.ndim == 1
                 and len(v) == nrang and key not in per_gate and key != 'slist']
    out = dict(rec)
    cells, rows = [], []
    for m in np.unique(slist // k):
        idx = np.where((slist // k == m) & (gflg == 1))[0]
        if len(idx) >= min_gs:
            cells.append(m)
            rows.append(idx)
    out['slist'] = np.asarray(cells, dtype=np.asarray(rec['slist']).dtype)
    for key in per_gate:
        v = np.asarray(rec[key])
        if key in ('gflg', 'qflg'):
            new = np.ones(len(cells), dtype=v.dtype)
        elif key == 'p_l':
            new = np.array([10 * np.log10(np.mean(10 ** (v[i] / 10.))) for i in rows], dtype=v.dtype)
        elif np.issubdtype(v.dtype, np.integer):
            new = np.array([int(round(np.mean(v[i]))) for i in rows], dtype=v.dtype)
        else:
            new = np.array([np.mean(v[i]) for i in rows], dtype=v.dtype)
        out[key] = new
    new_nrang = nrang // k
    for key in per_range:
        v = np.asarray(rec[key])[:new_nrang * k]
        out[key] = v.reshape(new_nrang, k).mean(axis=1).astype(np.asarray(rec[key]).dtype)
    out['rsep'] = type(rec['rsep'])(target_rsep)
    out['nrang'] = type(rec['nrang'])(new_nrang)
    out['_resampled_from_rsep'] = rsep
    return out


def frequency_groups(records, cfg):
    """Split records into frequency groups; returns a list of (median_kHz, records)."""
    lo, hi = cfg['valid_kHz']
    good = [r for r in records if lo <= r['tfreq'] <= hi]
    if not good:
        return []
    good.sort(key=lambda r: r['tfreq'])
    tf = np.array([r['tfreq'] for r in good], float)
    cut = np.concatenate([[0], np.cumsum(np.diff(tf) > cfg['freq_gap_kHz'])])
    groups = []
    for g in np.unique(cut):
        recs = [r for r, c in zip(good, cut) if c == g]
        if len(recs) >= cfg['min_group_frac'] * len(good):
            recs.sort(key=_rec_time)
            groups.append((float(np.median([r['tfreq'] for r in recs])), recs))
    return groups


def describe_group(recs):
    """Sweep cadence, beams per sweep, sweeps, control program and geometry of a record group.

    Measured from each beam's revisit interval, not from the records' scan flag: some files
    repeat every record and set the flag at more than one beam per sweep (KAP, September and
    October 2022), which a flag-based count reads as one-beam, zero-second sweeps. Records are
    first reduced to one per (beam, time to the second). A beam counts as swept if it holds at least half as
    many records as the median beam, so a camping beam sampled far more often (themisscan) neither
    hides the scan nor counts twice, and a beam visited only briefly is not counted. sweep_s is the median over swept beams of their median
    revisit interval; n_sweeps the median number of records per swept beam.
    """
    d = dict(n_records=len(recs), cp=int(Counter(int(r['cp']) for r in recs).most_common(1)[0][0]),
             rsep=int(Counter(r['rsep'] for r in recs).most_common(1)[0][0]),
             frang=int(Counter(r['frang'] for r in recs).most_common(1)[0][0]),
             n_sweeps=0, sweep_s=np.nan, beams_per_sweep=0.0, span_s=0.0, max_gap_s=np.nan)
    times = {}
    for r in recs:
        # Truncated to the second: repeated records can differ by microseconds (KAP 2022).
        times.setdefault(int(r['bmnum']), set()).add(
            int((_rec_time(r).replace(microsecond=0) - datetime.datetime(1970, 1, 1)).total_seconds()))
    counts = {b: len(t) for b, t in times.items()}
    if not counts:
        return d
    typical = float(np.median(list(counts.values())))
    swept = [b for b, n in counts.items() if n >= 0.5 * typical and n >= 2]
    if not swept:
        return d
    revisit = [float(np.median(np.diff(sorted(times[b])))) for b in swept]
    d['sweep_s'] = float(np.median(revisit))
    d['n_sweeps'] = int(np.median([counts[b] for b in swept]))
    d['beams_per_sweep'] = float(len(swept))
    # Span and largest gap of the group's records (any beam), for the coverage test: a group
    # interleaved with another frequency (icescan: two sweeps here, one there) is sampled with
    # short regular holes and still covers the window; one that runs for only part of the window
    # (a frequency switch) does not.
    allt = np.array(sorted(set().union(*times.values())), dtype=float)
    if len(allt) >= 2:
        d['span_s'] = float(allt[-1] - allt[0])
        d['max_gap_s'] = float(np.max(np.diff(allt)))
    return d


def compatible(desc, n_beams, window_s, cfg):
    """(usable, reason) for one group under the version 2.0 compatibility test."""
    if desc['n_sweeps'] < 1 or not np.isfinite(desc['sweep_s']) or desc['sweep_s'] <= 0:
        return False, 'no complete sweeps'
    if desc['beams_per_sweep'] < cfg['min_beam_frac'] * n_beams:
        return False, 'beams per sweep {:.0f} of {}'.format(desc['beams_per_sweep'], n_beams)
    if desc['sweep_s'] > cfg['max_sweep_s'] + cfg['sweep_tol_s']:
        return False, 'sweep {:.0f} s'.format(desc['sweep_s'])
    # Coverage (NAF, 2027-01-02): the records span at least min_sweep_frac of the window with no gap
    # longer than max_gap_s. (Until then: n_sweeps x sweep_s, which undercounted interleaved modes.)
    if desc['span_s'] < cfg['min_sweep_frac'] * window_s:
        return False, 'span {:.0f} of {:.0f} s'.format(desc['span_s'], window_s)
    if not np.isfinite(desc['max_gap_s']) or desc['max_gap_s'] > cfg['max_gap_s']:
        return False, 'gap {:.0f} s'.format(desc['max_gap_s'])
    if cfg['geometry'] is not None:
        g_rsep, g_frang = cfg['geometry']
        if desc['rsep'] != g_rsep or (desc['frang'] - g_frang) % g_rsep != 0:
            return False, 'geometry rsep {} frang {}'.format(desc['rsep'], desc['frang'])
    return True, 'ok'


def band_distance(f_kHz, band):
    lo, hi = band
    return 0.0 if lo <= f_kHz <= hi else float(min(abs(f_kHz - lo), abs(f_kHz - hi)))


def select_stream(records_by_channel, sTime, eTime, select):
    """Choose one channel and frequency group for a window.

    records_by_channel: {letter or None: [records]} for the window (no padding).
    Returns (records, info). records is [] when no group is usable; info then carries
    reject=NO_COMPATIBLE_MODE. info always lists every candidate group and its verdict.
    """
    cfg = dict(DEFAULT_SELECT, **(select or {}))
    if cfg['ref_band_kHz'] is None:
        raise ValueError('stream selection needs ref_band_kHz')
    if cfg['resample'] and cfg['geometry'] is not None:
        g_rsep, g_frang = cfg['geometry']
        records_by_channel = {ch: [resample_gates(r, g_rsep, g_frang, cfg['resample_min_gs']) for r in recs]
                              for ch, recs in records_by_channel.items()}
    allrecs = [r for recs in records_by_channel.values() for r in recs]
    info = dict(candidates=[], channel=None, freq_kHz=None, cp=None, n_sweeps=None,
                tfreq_range_kHz=None, reject=None)
    if not allrecs:
        info['reject'] = 'No data for this time period.'
        return [], info
    n_beams, src = radar_beams(allrecs)
    info.update(n_beams=n_beams, n_beams_source=src)
    window_s = (eTime - sTime).total_seconds()
    best = None
    for letter, recs in records_by_channel.items():
        for f_med, grecs in frequency_groups(recs, cfg):
            desc = describe_group(grecs)
            ok, why = compatible(desc, n_beams, window_s, cfg)
            cand = dict(channel=letter, freq_kHz=round(f_med, 1), usable=ok, reason=why,
                        **{k: (None if isinstance(v, float) and not np.isfinite(v) else v)
                           for k, v in desc.items()})
            info['candidates'].append(cand)
            if ok:
                key = (band_distance(f_med, cfg['ref_band_kHz']), -desc['n_sweeps'])
                if best is None or key < best[0]:
                    best = (key, letter, f_med, grecs, desc)
    if best is None:
        info['reject'] = NO_COMPATIBLE_MODE
        return [], info
    _, letter, f_med, grecs, desc = best
    lo, hi = f_med - cfg['half_width_kHz'], f_med + cfg['half_width_kHz']
    kept = [r for r in records_by_channel[letter] if lo <= r['tfreq'] <= hi]
    kept.sort(key=_rec_time)
    # One record per beam and second (the first). Some files hold two records per beam a fraction
    # of a second apart, at slightly different frequencies and both labeled channel 0 (KAP in
    # September 2013, 2020 and 2022); merged, they interleave into a jagged series. NAF,
    # 2027-01-01: keep the first and record how many were dropped.
    seen, single = set(), []
    for r in kept:
        key = (int(r['bmnum']), r['time.yr'], r['time.mo'], r['time.dy'], r['time.hr'], r['time.mt'], r['time.sc'])
        if key not in seen:
            seen.add(key)
            single.append(r)
    n_dup = len(kept) - len(single)
    # Whole gates between this mode's first range and the reference first range (NAF, 2027-01-01):
    # a mode starting at 225 km with 45 km gates has gate_shift +1, so the band moves down one gate
    # to cover the same ranges.
    gate_shift = 0
    if cfg['geometry'] is not None:
        gate_shift = int((desc['frang'] - cfg['geometry'][1]) // cfg['geometry'][0])
    resampled = sorted({r.get('_resampled_from_rsep') for r in grecs if r.get('_resampled_from_rsep')})
    info.update(rsep=desc['rsep'], frang=desc['frang'], gate_shift=gate_shift,
                resampled_from_rsep=resampled[0] if resampled else None)
    info.update(channel=letter, freq_kHz=round(f_med, 1), cp=desc['cp'], n_sweeps=desc['n_sweeps'],
                tfreq_range_kHz=[round(lo, 1), round(hi, 1)], n_records=len(single),
                n_duplicates_dropped=n_dup, dup_frac=round(n_dup / len(kept), 4) if kept else 0.0)
    return single, info


def load_selected(radar, sTime, eTime, data_dir, fit_sfx, select):
    """Load a window's records channel by channel and select one stream (see select_stream)."""
    letters = channel_letters(radar, sTime, eTime, data_dir, fit_sfx)
    by_channel = {}
    for letter in (letters or [None]):
        kw = {} if letter is None else {'channel': letter}
        by_channel[letter] = pyDARNmusic.load_fitacf(radar, sTime, eTime, data_dir=data_dir,
                                                     fit_sfx=fit_sfx, **kw)
    return select_stream(by_channel, sTime, eTime, select)


# ------------------------------------------------------------------------------------------
# Spectral processing without padding
# ------------------------------------------------------------------------------------------
def fir_response(f_hz, sample_period_s, numtaps=101, cutoff_low=0.0003, cutoff_high=0.0012,
                 window='blackman'):
    """|H(f)| of version 1.0's band-pass filter (difference of two low-passes, as in
    pyDARNmusic.music.filter), evaluated at frequencies f_hz."""
    fs = 1.0 / sample_period_s
    lp = lambda c: signal.firwin(int(numtaps), c, window=window, pass_zero=True, scale=True, fs=fs)
    ir = lp(cutoff_high) - lp(cutoff_low)
    _, h = signal.freqz(ir, worN=np.abs(np.asarray(f_hz, float)), fs=fs)
    return np.abs(h)


def detrend_poly(dataObj, order=2, dataSet='active', newDataSetName='detrended'):
    """Remove a least-squares polynomial of the given order from each cell's time series."""
    cur = pyDARNmusic.getDataSet(dataObj, dataSet)
    x = cur.data
    nt = x.shape[0]
    t = np.arange(nt, dtype=float)
    flat = x.reshape(nt, -1)
    coef = np.polynomial.polynomial.polyfit(t, flat, int(order))
    fit = np.polynomial.polynomial.polyval(t, coef).T
    new = cur.copy(newDataSetName, 'Detrended (polynomial order {})'.format(order))
    new.data = (flat - fit).reshape(x.shape)
    new.setActive()
    return new


def exact_frequencies(dataObj):
    """Replace the active spectrum's frequency axis with the exact fftshift(fftfreq) axis."""
    cur = dataObj.active
    n = cur.spectrum.shape[0]
    cur.freqVec = np.fft.fftshift(np.fft.fftfreq(n, cur.samplePeriod()))
    return cur.freqVec


def weight_spectrum(dataObj, numtaps=101, cutoff_low=0.0003, cutoff_high=0.0012):
    """Multiply the active spectrum by |H(f)| of version 1.0's band-pass filter."""
    cur = dataObj.active
    w = fir_response(cur.freqVec, cur.samplePeriod(), numtaps, cutoff_low, cutoff_high)
    cur.spectrum = (cur.spectrum * w.reshape((-1, 1, 1))).astype(cur.spectrum.dtype)
    cur.metadata['spectrum_weight'] = 'abs(H(f)) of FIR numtaps={} cutoff=[{}, {}] Hz'.format(
        int(numtaps), cutoff_low, cutoff_high)
    return w


# ------------------------------------------------------------------------------------------
# Storage and bookkeeping
# ------------------------------------------------------------------------------------------
KEEP_PREFIXES = ('DS000_', 'DS001_')
KEEP_SUFFIXES = ('_nan_to_num',)


def thin_datasets(dataObj):
    """Delete recomputable intermediate datasets before saving; returns the names removed.

    The final dataset stays reachable as dataObj.active, which saveMusicArrayToHDF5 writes as
    the 'active' group, so its DS### copy is dropped too (it would be written twice)."""
    removed = []
    for name in [n for n in dir(dataObj) if re.match(r'DS\d{3}_', n)]:
        if name.startswith(KEEP_PREFIXES) or name.endswith(KEEP_SUFFIXES):
            continue
        delattr(dataObj, name)
        removed.append(name)
    return removed


def gs_counts(dataObj, sTime, eTime, gate_limits):
    """orig_rti counts (as more_music.get_orig_rti_info) for DS000 within given gate limits,
    all beams. gate_limits are inclusive (lo, hi) gate numbers."""
    cur = dataObj.DS000_originalFit
    gates = np.asarray(cur.fov['gates'])
    tsel = np.logical_and(cur.time >= sTime, cur.time < eTime)
    gsel = np.logical_and(gates >= gate_limits[0], gates <= gate_limits[1])
    arr = cur.data[tsel][:, :, gsel]
    cnt = int(np.isfinite(arr).sum())
    possible = int(arr.size)
    return dict(cnt=cnt, possible=possible, fraction=(cnt / possible if possible else np.nan),
                mean=(float(np.nanmean(arr)) if cnt else np.nan))


def to_jsonable(obj):
    """Convert numpy scalars, tuples and datetimes in nested structures for Mongo/JSON."""
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, float) and not np.isfinite(obj):
        return None
    return obj


def box_terminator_fraction(dataObj, sTime, eTime, gate_limits):
    """Share of (time, beam, gate) samples in darkness within given inclusive gate limits, over
    the active dataset, timed as mongo_tools.dataObj_update_mongoDb() times terminator_fraction
    (strictly inside the window). None if the active dataset carries no terminator."""
    cur = getattr(dataObj, 'active', None)
    if cur is None or not hasattr(cur, 'terminator'):
        return None
    gates = np.asarray(cur.fov['gates'])
    gsel = np.logical_and(gates >= gate_limits[0], gates <= gate_limits[1])
    tsel = np.logical_and(cur.time > sTime, cur.time < eTime)
    term = np.asarray(cur.terminator)[tsel][:, :, gsel]
    return float(term.mean()) if term.size else None
