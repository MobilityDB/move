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

The temporal points of a query, decoded once by PyMEOS and interpolated at
each frame by NumPy.

PyMEOS reads each value from its WKB and answers the coordinates and the
timestamps of its instants (tpoint_coords), which Trips holds as arrays, one
row per sequence, so that no point is drawn in the gap between two sequences.
A frame then costs one computation over the arrays rather than one call of
MEOS per value: the way #Arrays of bench/frame_positions.py measures, extended
to the exclusive bounds, the step interpolation, the single instants and the
radii that #MoveTrajectoryItem draws. The module imports nothing of QGIS.
"""

import json
import re
from urllib.parse import quote, urljoin

import numpy as np

# The origin of the timestamps of MEOS, in microseconds since the Unix epoch
MEOS_EPOCH = 946684800000000

# The media type of a value in the binary format MEOS gives every type
BINARY_MEDIA = 'application/octet-stream'


class PyMeosMissing(Exception):
    """The Python of QGIS has no PyMEOS, or one without tpoint_coords."""


# The module pymeos_cffi and the library it wraps, initialized as #main of
# bench/frame_positions.py does, for the calling thread: MEOS keeps its state
# per thread
def load_pymeos():
    try:
        import pymeos_cffi as meos
        from _meos_cffi import ffi, lib
    except ImportError as e:
        raise PyMeosMissing(f"PyMEOS cannot be loaded ({e})") from e
    if not hasattr(meos, 'tpoint_coords'):
        raise PyMeosMissing(
            f"PyMEOS-CFFI {meos.__version__} has no function tpoint_coords")
    meos.meos_initialize('UTC')
    return meos, ffi, lib


class TripsReader:
    """Decodes temporal points, or temporal circular buffers, one at a time,
    as the constructor of #Arrays decodes a list of them."""

    def __init__(self, circles=False):
        """
        :param circles: True for tcbuffer values, whose radius is kept beside
            the position of their center
        :raises PyMeosMissing: without a PyMEOS that has tpoint_coords
        """
        self._meos, self._ffi, self._lib = load_pymeos()
        self._circles = circles
        self._srids = set()
        self._values = 0
        self._x, self._y, self._t, self._r = [], [], [], []
        self._counts, self._lower, self._upper, self._step = [], [], [], []

    def add(self, wkb, srid=None):
        """Decode a value from its WKB.

        :param srid: the SRID of the value, None when its WKB is extended to
            hold it
        """
        temp = self._meos.temporal_from_wkb(bytes(wkb))
        if srid is not None:
            temp = self._meos.tspatial_set_srid(temp, srid)
        self._srids.add(self._meos.tspatial_srid(temp))
        self._values += 1
        point, radius = temp, None
        if self._circles:
            point = self._meos.tcbuffer_to_tgeompoint(temp)
            radius = self._meos.tcbuffer_to_tfloat(temp)
        interp = self._meos.temporal_interp(point)
        if self._meos.temporal_subtype(point) == 'Instant' or interp == 'Discrete':
            self._add_instants(point, radius)
            return
        points = self._sequences(point)
        radii = self._sequences(radius) if self._circles else [None] * len(points)
        for seq, radius_seq in zip(points, radii):
            self._add_sequence(seq, radius_seq, interp == 'Step')
            self._lib.meos_free(seq)
            if radius_seq is not None:
                self._lib.meos_free(radius_seq)

    def trips(self):
        """The values decoded, as arrays.

        :raises ValueError: for no value, or values of several SRIDs
        """
        if not self._counts:
            raise ValueError("there is no value to draw")
        if len(self._srids) > 1:
            raise ValueError(f"the values have multiple SRIDs: {sorted(self._srids)}")
        return Trips(self._srids.pop(), self._values,
                     np.concatenate(self._x), np.concatenate(self._y),
                     np.concatenate(self._t), np.array(self._counts),
                     np.array(self._lower), np.array(self._upper),
                     np.array(self._step),
                     np.concatenate(self._r) if self._circles else None)

    def _sequences(self, temp):
        sequences, count = self._meos.temporal_sequences(temp)
        result = [sequences[i] for i in range(count)]
        self._lib.meos_free(sequences)
        return result

    # The coordinates and Unix microseconds of the instants of a temporal point
    def _coords(self, point):
        x, y, z, t, count = self._meos.tpoint_coords(point)
        arrays = [np.frombuffer(self._ffi.buffer(a, 8 * count), dtype).copy()
                  for a, dtype in ((x, 'f8'), (y, 'f8'), (t, 'i8'))]
        for a in (x, y, z, t):
            if a != self._ffi.NULL:
                self._lib.meos_free(a)
        arrays[2] += MEOS_EPOCH
        return arrays

    # The value of a temporal float at each of its instants
    def _floats(self, temp):
        instants, count = self._meos.temporal_instants(temp)
        result = np.empty(count)
        for i in range(count):
            result[i] = self._meos.tfloat_start_value(instants[i])
            self._lib.meos_free(instants[i])
        self._lib.meos_free(instants)
        return result

    def _append(self, x, y, t, radius):
        self._x.append(x)
        self._y.append(y)
        self._t.append(t)
        if radius is not None:
            r = self._floats(radius)
            if len(r) != len(x):
                raise ValueError(f"{len(x)} centers for {len(r)} radii")
            self._r.append(r)

    def _add_sequence(self, seq, radius, step):
        x, y, t = self._coords(seq)
        self._append(x, y, t, radius)
        self._counts.append(len(x))
        self._lower.append(self._meos.temporal_lower_inc(seq))
        self._upper.append(self._meos.temporal_upper_inc(seq))
        self._step.append(step)

    # Each instant of an instant or a discrete sequence is a row of its own
    def _add_instants(self, point, radius):
        x, y, t = self._coords(point)
        self._append(x, y, t, radius)
        for column, value in ((self._counts, 1), (self._lower, True),
                              (self._upper, True), (self._step, False)):
            column.extend([value] * len(x))


def read_trips_file(path, canceled=lambda: False):
    """The temporal points of a file holding one value per line in extended
    hex WKB, as asHexEWKB writes them, decoded as #read_trips of #MoveQuery
    decodes the values of a column, or None when canceled.

    :raises ValueError: naming the first line that holds no temporal point
    """
    reader = TripsReader()
    with open(path, encoding='ascii', errors='replace') as lines:
        for number, line in enumerate(lines, 1):
            if canceled():
                return None
            if not line.strip():
                continue
            try:
                reader.add(bytes.fromhex(line))
            except Exception as e:
                # MEOS raises exceptions of its own
                raise ValueError(f"line {number}: {e}") from e
    return reader.trips()


def crs_srid(uri):
    """The SRID of a coordinate reference system named as OGC API names one.

    :raises ValueError: for a system that is not of EPSG
    """
    if uri.endswith('/CRS84'):
        return 4326
    code = re.search(r'/EPSG/[^/]+/(\d+)$', uri)
    if code is None:
        raise ValueError(f"the reference system {uri} has no EPSG code")
    return int(code.group(1))


def read_trips_collection(url, get, canceled=lambda: False):
    """The temporal points of the moving features of a collection of
    MobilityAPI, in the binary format, or None when canceled. The features are
    listed page by page without their geometry, which a server that does not
    know exclude-properties answers with them, and the collection states the
    SRID, which the binary format leaves out.

    :param url: the URL of the collection
    :param get: the function answering the bytes at a URL in a media type,
        empty for a feature without a value
    :raises ValueError: naming the first feature that holds no temporal point
    """
    def document(address):
        try:
            answer = json.loads(get(address, 'application/json'))
        except ValueError as e:
            raise ValueError(f"{address} answers no JSON") from e
        if not isinstance(answer, dict):
            raise ValueError(f"{address} answers no JSON object")
        return answer

    reader = TripsReader()
    url = url.rstrip('/')
    crs = document(url).get('crs')
    if not crs:
        raise ValueError(f"{url} is no collection of MobilityAPI")
    srid = crs_srid(crs[0])
    page = f"{url}/items?exclude-properties=geometry"
    while page is not None:
        items = document(page)
        for feature in items.get('features', []):
            if canceled():
                return None
            fid = quote(str(feature['id']), safe='')
            value = get(f"{url}/items/{fid}/tgsequence", BINARY_MEDIA)
            if not value:
                continue
            try:
                reader.add(value, srid)
            except Exception as e:
                # MEOS raises exceptions of its own
                raise ValueError(f"feature {feature['id']}: {e}") from e
        # The link to the next page, which the last page has not, may be a
        # path from the origin of the server
        page = next((urljoin(page, link['href'])
                     for link in items.get('links', [])
                     if link.get('rel') == 'next'), None)
    return reader.trips()


class Trips:
    """The instants of temporal points as arrays, one row per sequence, as
    #Arrays holds them."""

    def __init__(self, srid, value_count, x, y, t, counts, lower, upper, step,
                 radius=None):
        """
        :param srid: the SRID of the coordinates
        :param value_count: the number of temporal points
        :param x, y: the coordinates of the instants, row after row
        :param t: their timestamps, in microseconds since the Unix epoch
        :param counts: the number of instants of each row
        :param lower, upper: whether each row includes its bounds
        :param step: whether each row keeps a position until the next instant
        :param radius: the radius at each instant, None for points
        """
        self.srid = srid
        self.value_count = value_count
        self.radius = radius
        self._x, self._y, self._t = x, y, t
        self._lower, self._upper, self._step = lower, upper, step
        last = np.cumsum(counts)
        self._first, self._last = last - counts, last - 1
        self._start, self._end = t[self._first], t[self._last]

    @property
    def period(self):
        """The first and last timestamps, in microseconds since the epoch."""
        return int(self._start.min()), int(self._end.max())

    @property
    def extent(self):
        """The least and greatest coordinates: x, y, x, y."""
        return tuple(float(v) for v in (self._x.min(), self._y.min(),
                                        self._x.max(), self._y.max()))

    def positions(self, frame_start, frame_end):
        """The points drawn in the frame between two timestamps, in
        microseconds since the epoch: x, y, and the radii or None.

        A moving point is at its position at the end of the frame, a row of
        one instant is drawn while the frame contains it.
        """
        t = frame_end
        start, end = self._start, self._end
        instant = (start == end) & (frame_start <= start) & (start <= t)
        moving = (start != end) \
            & ((start < t) | (self._lower & (start == t))) \
            & ((t < end) | (self._upper & (t == end)))
        rows = np.nonzero(instant | moving)[0]
        i = self._instant_at(rows, t)
        j = np.minimum(i + 1, self._last[rows])
        gap = self._t[j] - self._t[i]
        moves = (gap > 0) & ~self._step[rows]
        f = np.where(moves, (t - self._t[i]) / np.where(gap > 0, gap, 1), 0.0)

        def at(values):
            return values[i] + f * (values[j] - values[i])
        return (at(self._x), at(self._y),
                None if self.radius is None else at(self.radius))

    # The last instant of each row at or before t, by a binary search over all
    # the rows at once
    def _instant_at(self, rows, t):
        low, high = self._first[rows], self._last[rows]
        while np.any(low < high):
            middle = (low + high + 1) // 2
            before = self._t[middle] <= t
            low = np.where(before, middle, low)
            high = np.where(before, high, middle - 1)
        return low
