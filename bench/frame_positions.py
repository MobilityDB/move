# -*- coding: utf-8 -*-
"""
/***************************************************************************
 Move
                                 A QGIS plugin
 The Move plugin links MobilityDB to QGIS to visualize moving objects
                              -------------------
        begin                : 2026-12-27
        git sha              : $Format:%H$
        copyright            : (C) 2026 by MobilityDB
        email                : maxime.schoemans@ulb.be
 ***************************************************************************/

/***************************************************************************
 *                                                                         *
 *   This program is free software; you can redistribute it and/or modify  *
 *   it under the terms of the GNU General Public License as published by  *
 *   the Free Software Foundation; either version 2 of the License, or     *
 *   (at your option) any later version.                                   *
 *                                                                         *
 ***************************************************************************/

The time to compute the position of every trip at a frame of the animation: MEOS called
per trip and frame through pymeos_cffi, against NumPy over the arrays that tpoint_coords
answers once per trip. Both methods compute the same frames, taking turns, and the run
stops if one draws another trip than the other.

    python bench/frame_positions.py trips.hexwkb [--sizes 100,1000,0] [--frames 60]

The file holds one temporal point per line in hexadecimal WKB.
"""
import argparse
import struct
from itertools import islice
from statistics import median
from time import perf_counter

import numpy as np
import pymeos_cffi as meos
from _meos_cffi import ffi, lib


class PerFeature:
    """MEOS interpolates each trip at each frame."""

    def __init__(self, temps):
        self.temps = temps

    def positions(self, t):
        ids, xs, ys = [], [], []
        for i, temp in enumerate(self.temps):
            geo = meos.tgeo_value_at_timestamptz(temp, t, True)
            if geo is None:
                continue
            ewkb = meos.geo_as_ewkb(geo[0], 4)
            lib.meos_free(geo[0])
            x, y = struct.unpack_from('<dd', ewkb, len(ewkb) - 16)
            ids.append(i)
            xs.append(x)
            ys.append(y)
        return np.array(ids, dtype=np.int64), np.array(xs), np.array(ys)


class Arrays:
    """NumPy interpolates all the trips at once over the arrays of tpoint_coords, one row per
    sequence, so a trip is drawn in no gap between its sequences."""

    def __init__(self, temps):
        xs, ys, ts, counts, owner = [], [], [], [], []
        for i, temp in enumerate(temps):
            sequences, count = meos.temporal_sequences(temp)
            for k in range(count):
                seq = sequences[k]
                if not (meos.temporal_lower_inc(seq) and meos.temporal_upper_inc(seq)):
                    raise SystemExit(f'trip {i}: a sequence with an exclusive bound')
                x, y, _, t, n = meos.tpoint_coords(seq)
                xs.append(np.frombuffer(ffi.buffer(x, 8 * n), dtype=np.float64).copy())
                ys.append(np.frombuffer(ffi.buffer(y, 8 * n), dtype=np.float64).copy())
                ts.append(np.frombuffer(ffi.buffer(t, 8 * n), dtype=np.int64).copy())
                counts.append(n)
                owner.append(i)
        self.x, self.y, self.t = map(np.concatenate, (xs, ys, ts))
        self.owner = np.array(owner, dtype=np.int64)
        self.first = np.concatenate(([0], np.cumsum(counts)))
        self.start = self.t[self.first[:-1]]
        self.end = self.t[self.first[1:] - 1]
        # A key increasing over all the vertices: the row, then the time in it
        self.origin = int(self.start.min())
        self.span = int(self.end.max()) - self.origin + 1
        row = np.repeat(np.arange(len(counts), dtype=np.int64), counts)
        self.key = row * self.span + (self.t - self.origin)

    def positions(self, t):
        rows = np.nonzero((self.start <= t) & (t <= self.end))[0]
        i = np.searchsorted(self.key, rows * self.span + (t - self.origin), side='right') - 1
        j = np.minimum(i + 1, self.first[rows + 1] - 1)
        gap = self.t[j] - self.t[i]
        f = np.where(gap > 0, (t - self.t[i]) / np.where(gap > 0, gap, 1), 0.0)
        return (self.owner[rows], self.x[i] + f * (self.x[j] - self.x[i]),
                self.y[i] + f * (self.y[j] - self.y[i]))


def main():
    args = argparse.ArgumentParser()
    args.add_argument('file')
    args.add_argument('--sizes', default='100,250,500,1000,2000,5000,0')
    args.add_argument('--frames', type=int, default=60)
    args = args.parse_args()
    meos.meos_initialize('UTC')
    sizes = [int(s) for s in args.sizes.split(',')]
    with open(args.file) as lines:
        temps = [meos.temporal_from_hexwkb(line.strip())
                 for line in islice(lines, None if 0 in sizes else max(sizes))]
    print('trips\tprepare_ms\tper_feature_ms\tarrays_ms\tratio\tmax_diff')
    for size in sizes:
        some = temps[:size] if size else temps
        begin = perf_counter()
        arrays = Arrays(some)
        prepare = perf_counter() - begin
        methods = [PerFeature(some), arrays]
        spent = [[], []]
        diff = 0.0
        times = np.linspace(arrays.start.min(), arrays.end.max(), args.frames)
        for k, t in enumerate(times.astype(np.int64)):
            answers = [None, None]
            for m in ((0, 1) if k % 2 else (1, 0)):
                begin = perf_counter()
                answers[m] = methods[m].positions(int(t))
                spent[m].append((perf_counter() - begin) * 1000)
            (i0, x0, y0), (i1, x1, y1) = answers
            if not np.array_equal(i0, i1):
                raise SystemExit(f'{size} trips, frame {k}: {len(i0)} drawn by MEOS, '
                                 f'{len(i1)} by the arrays')
            if len(i0):
                diff = max(diff, np.abs(x0 - x1).max(), np.abs(y0 - y1).max())
        a, b = map(median, spent)
        print(f'{len(some)}\t{prepare * 1000:.1f}\t{a:.3f}\t{b:.3f}\t{a / b:.1f}\t{diff:.2g}')


if __name__ == '__main__':
    main()
