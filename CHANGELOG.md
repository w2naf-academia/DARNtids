# Changelog

All notable changes to DARNtids are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this
project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html). While the
major version is `0`, breaking changes increment the **minor** version.

## [Unreleased]


### Changed

- `run_helper.get_events_and_run()` hands windows to the worker pool one at a time
  (`chunksize=1`). With the default chunking, each processing pass ended with a single process
  working through the last radar's chunk while the others were idle.

### Added

- **Version 2.0 of the MSTID index, opt-in** (`darntids.index_v2`; new `run_music()` parameters,
  all defaulting to version 1.0 behavior). Decisions by N. A. Frissell, 2026-12-31
  (w2naf-academia/MSTID-Climatology-Paper-2026-Project#51):
  - `stream_select={...}`: per window, records are loaded channel by channel and split into
    frequency groups; a group is usable if its sweeps cover at least 75% of the radar's beams,
    a sweep takes at most 120 s (5 s tolerance), there are enough sweeps to cover 75% of the
    window, and (optionally) its range-gate geometry matches. The usable group closest to the
    radar's reference band is kept, records within 0.5 MHz of its median frequency only. Windows
    with no usable group are rejected with `No compatible mode.` (Mongo `no_compatible_mode`,
    reject message `No Compatible Mode`). The choice and every candidate are stored as JSON in
    DS000 metadata `stream_selection` and under the Mongo document's `v2` field.
  - `band_limit='freq_weight'`, `detrend_order=2`: the window is loaded without filter padding;
    each cell is detrended with a polynomial, Hann-tapered, zero-padded and transformed, and the
    amplitude spectrum is weighted by |H(f)| of the version 1.0 FIR. The frequency axis is the
    exact FFT axis (version 1.0 labeled the zero-frequency bin +2.28e-5 Hz).
  - `gate_band=(lo, hi)`: a fixed gate band for the whole run, clipped to the gates each window
    holds; `auto_range()` is still computed and recorded (`v2.auto_range_limits`, with ground-
    scatter counts within that box in `v2.auto_range_gs`) but not applied.
  - `thin_storage=True`: the HDF5 file keeps DS000, DS001, the `nan_to_num` stage and the final
    spectrum (`active`) only.
  - Tests: `tests/test_index_v2.py`.
  - Sweep cadence and beams per sweep are measured from each beam's revisit interval (records
    reduced to one per beam and second), not from the records' scan flag, which some files set
    at more than one beam per sweep while repeating every record (KAP, September and October
    2022: read as one-beam, zero-second sweeps and rejected).
  - The gate band starts, per window, at the first gate whose ground-scatter-mapped range is
    finite on every beam; a band that still cannot be applied rejects the window (`Gate band
    could not be applied.`) instead of raising, which had ended the whole worker pool (BKS
    2025-04-04, FHE 2010-05-01: NaN mapped range at gate 9).
  - One record per beam and second is kept (the first); the number dropped is recorded as
    `n_duplicates_dropped` and `dup_frac` in the selection record. Some files hold two records per
    beam a fraction of a second apart (KAP in September 2013, 2020 and 2022), which otherwise
    interleave into a jagged series (NAF's decision, 2027-01-01).
  - The geometry requirement accepts a first range a whole number of gates from the reference
    (45 km gates starting at 225, 360 or 90 km, not only 180 km) and shifts that window's gate band
    by the same number of gates (`gate_shift` in the selection record and DS000 metadata), so the
    band covers the same ranges (NAF's decision, 2027-01-01; PGR and SAS 2010-2012 and 2015, BKS
    2011 had been rejected).
  - `select['resample']`: records with gates shorter than the geometry's (15 km pcodescan and
    pcodesound) are merged into its 45 km gates before selection: three 15 km sub-gates per cell,
    kept as ground scatter if at least `resample_min_gs` (2) are, power averaged in linear units,
    other fitted quantities averaged; per-range arrays averaged; `resampled_from_rsep` recorded
    (NAF, 2027-01-01: "Try converting the 15 km to 45 km").
  - Coverage in the compatibility test is the span of the group's records (at least 75% of the
    window) with no gap longer than `max_gap_s` (600 s), in place of sweeps x sweep length, which
    undercounted modes interleaving two frequencies (icescan at GBR and KAP, 2013-2015). `span_s`
    and `max_gap_s` are recorded per candidate (NAF's decision, 2027-01-02).
  - Mongo `v2.auto_range_terminator_fraction`: darkness within the `auto_range` box, so version
    1.0's daylight criterion can be applied to that box afterwards (`terminator_fraction` itself
    covers the whole gate band).

- **`run_music(..., tfreq_range=(low, high))`** and the same argument on `create_music_obj()`
  pass a transmit-frequency range (kHz) to `pyDARNmusic.load_fitacf()`, so only records inside it
  are used; recorded in the run parameters. For modes that alternate frequencies inside one file.
  Unset by default, and not passed on when unset, so older pyDARNmusic releases still work.

- **`channel` option for `run_music()` and `create_music_obj()`.** Passed to
  `pyDARNmusic.load_fitacf()` (which gains the same argument), it reads one channel's files plus
  files with no channel letter, and is recorded in the window's runfile and in the
  `musicArray` metadata. The default, `None`, reads every channel as before, so existing runs
  are unchanged. Radars that write one file per channel on different frequencies (PGR and SAS
  from 2019 in VT's FITACF3 delivery) were otherwise merged into one time series.

- `fit_sfx` is now a parameter of `darntids.more_music.run_music()` and is passed through
  `create_music_obj()` to `pyDARNmusic.load_fitacf()`. It names both the directory level and
  the file extension the loader globs for:
  `<fitacf_dir>/<year>/<fit_sfx>/<radar>/*.<fit_sfx>.bz2`. Use `'fitacf'` for FITACF 2.5
  (the default, and what every previous run used) and `'fitacf3'` for FITACF3.
- `darntids.classify.common_freq_grid()` and `resample_spectra()`, so the grid and the
  resampling each have a single definition, plus the named constant `FREQ_GRID_STEP_HZ`
  replacing an inlined `0.00005` ([#6]).
- `load_data_dict(..., fvec_new=...)` accepts an explicit frequency grid. Pass an earlier
  run's grid to place a recomputation over a different date range on the same footing as
  that run ([#6]).
- `classify_mstid_events()` records the grid as `freq_grid` on each MongoDB document,
  alongside the four index values it defines, so a consumer combining two runs can check
  comparability instead of assuming it ([#6]).
- A `tests/` suite (`pytest`). `tests/test_classify_spectra.py` covers the grid definition
  and the list-independence property below; three of its cases fail against the previous
  implementation ([#6]).

### Fixed

- `run_single_event.py` no longer aborts a parallel run when two workers start at once in a
  fresh work directory. It checked for the `log` directory and then created it, so the second
  worker raised `FileExistsError`, exited 1, and `multiprocessing.Pool.map` stopped the whole
  run after its first pass, with no spectra, index or classification written. Directory
  creation in that path, and in `more_music.py`, now uses `os.makedirs(..., exist_ok=True)`.
- **BEHAVIOUR CHANGE**: `darntids.classify.load_data_dict()` now interpolates each window's
  spectrum onto the common frequency grid from that window's **own** native `freqVec`,
  rather than from the outer join of every loaded window's grid ([#6]).

  The previous implementation filled the joined frame with `DataFrame.interpolate()`, whose
  default `method='linear'` is documented as *"Ignore the index and treat the values as
  equally spaced"*. The joined index is a union of near-but-not-identical grids and is not
  equally spaced, so the fill was positional rather than in frequency. The consequence was
  that a window's `intSpect` depended on **which other windows were in the list**, which
  meant the MSTID index could not be recomputed over a different date range from the same
  MUSIC HDF5 files and be compared window for window against an earlier run.

  Native `freqVec` lengths do vary across the archive (366 for most windows, about 10% at
  363, with occasional 354, 204 and 183), so mixed lists are the normal case. Measured on
  real spectra: adding a single 354-bin window to a six-window all-366 list moved the other
  windows' `intSpect` by ~0.8% (max 1.3%); the same comparison under the fix moves them by
  exactly zero.

  **This changes computed values** by a few tenths of a percent per window. Index products
  exported before this change are not bit-reproducible under it. Re-derive rather than mix
  values from both sides of this change in one analysis.

- `create_music_obj()` accepted a `fit_sfx` argument but never forwarded it to
  `load_fitacf()`, which then fell back to its own `'fitacf'` default. A caller that set
  `fit_sfx` in its run dictionary was silently ignored and read the FITACF 2.5 tree. The
  parameter now reaches the loader.

  This had no effect on any published result, because every run to date used FITACF 2.5
  and relied on a naming convention that let the despeckled tree match the `'fitacf'` glob:
  files named `*.fitexfilter.fitacf.bz2` sitting under a `fitacf` directory level. That
  convention still works and is unchanged. What it could not express is a second fit
  product, which is why the parameter now has to work.

### Removed

- **BREAKING**: the classification cache is gone from `darntids.classify.load_data_dict()`,
  along with its `use_cache`, `cache_dir` and `read_only` parameters ([#8]). Drop those
  keywords from any caller; passing one now raises `TypeError` rather than being ignored.

  The cache never persisted anything. It wrote with `saveMusicArrayToHDF5()`, which iterates
  `dir(obj)` and keeps only values that are dicts, lists, or named `DS*`/`active*`; for a
  plain dict, `dir()` returns dict methods, so nothing matched and the file was written
  empty. Nothing noticed because `classify_mstid_list.py` clears the cache directory before
  every run, so the load branch was unreachable.

  **The failure mode had it ever been reached was a quiet wrong answer.**
  `loadMusicArrayFromHDF5()` would have returned `None`, and the caller reports `None` as
  "No data for given time period. Spectral classification not possible." and exits
  successfully. A season that should have been classified would have produced nothing, with
  a message blaming the data rather than the cache.

  `load_data_dict()` now returns `None` for exactly one reason: no window in the list
  yielded a spectrum. That message names the list and category, and the caller's "no data"
  report is now unambiguous.

[#6]: https://github.com/w2naf-academia/DARNtids/issues/6
[#8]: https://github.com/w2naf-academia/DARNtids/issues/8

## [0.2.0] - 2026-08-02

### Removed

- **BREAKING**: the `boxcar_filter` parameter has been removed from
  `darntids.more_music.run_music()` (previously defaulted to `True`). Remove the key from any
  configuration dictionary handed to `run_helper.create_music_run_list()`.

  `run_music()` raises `TypeError` with an explanatory message if the key is still present.
  This guard is deliberate: the function accepts `**kwargs`, which would otherwise swallow
  `boxcar_filter` silently, letting a configuration that asked for despeckling run without
  any and produce a plausible-looking but differently-filtered MSTID index.

  When enabled, it called `pyDARNmusic.boxcarFilter()` — a crude in-Python median-filter
  reimplementation that was never used to produce the MSTID index. Salt-and-pepper
  despeckling is performed upstream by the `fitexfilter` binary (A. J. Ribeiro; RST
  `FilterRadarScan`) before this pipeline reads the fitacf. See
  [Stage 0 of the pipeline documentation](docs/pipeline.md#stage-0-upstream-despeckle-prerequisite).

  **Migration**: delete `boxcar_filter` from your config. If you were relying on it being
  `True`, despeckle upstream with `fitexfilter` instead — the two are not equivalent.

### Added

- `hdf5_api` (the MUSIC HDF5 reader) is now installed as an importable top-level module via
  `py-modules`. It was **not shipped at all** in the 0.1.0 distribution, so `import hdf5_api`
  failed after a normal `pip install darntids` and only worked from a source checkout with
  the repository root on `sys.path`.

### Fixed

- `run_DARNtids.py` no longer contains a syntax error. The line setting
  `terminator_fraction_threshold` read `1.0.` (trailing period), which made the script fail
  to parse.
- `[project.urls]` metadata now points at the active `w2naf-academia/DARNtids` repository
  rather than the deprecated `w2naf/DARNtids` mirror.

### Documentation

- Added **Stage 0: Upstream Despeckle** to `docs/pipeline.md`, documenting the `fitexfilter`
  prerequisite, its default parameters (3×3×3 boxcar, threshold 0.4, camping beams combined),
  and the fact that it recomputes the ground-scatter flag the MSTID index depends on.
- `docs/configuration.md` `fitacf_dir` now states that DARNtids performs no despeckling of
  its own and that reproducing the published index requires despeckled input.

## [0.1.0]

Initial packaged release on PyPI.

SuperDARN Traveling Ionospheric Disturbance Analysis Toolkit — the MSTID detection and
classification pipeline supporting Frissell et al. (2016) and subsequent work.
