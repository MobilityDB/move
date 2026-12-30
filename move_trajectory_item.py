# -*- coding: utf-8 -*-
"""
/***************************************************************************
 Move
                                 A QGIS plugin
 The Move plugin links MobilityDB to QGIS to visualize moving objects
                              -------------------
        begin                : 2026-10-09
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

A map canvas item drawing temporal points directly with QPainter, the Fast
preview mode of the plugin.

The item holds the values PyMEOS decoded from the query (#Trips). On each
frame of the temporal controller, positions computes the point of every value
at the end of the frame, with NumPy over all the values at once, and paint
draws the points without a map render job. The points are those the geometry
generator of #add_tpoint_layer draws for the layer of the same column. The
item has no layer in the layer tree, so it offers no identify, selection,
attribute table or print layout.
"""

import numpy as np

from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform,
                       QgsDateTimeRange, QgsGeometry, QgsProject,
                       QgsRectangle)
from qgis.gui import QgsMapCanvasItem
from qgis.PyQt.QtCore import QDateTime, QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QBrush, QColor, QPainter, QPen


# A 2D point in WKB, as the members of a MultiPoint
POINT_WKB = np.dtype([('order', 'u1'), ('type', '<u4'), ('x', '<f8'), ('y', '<f8')])
# The color and the size of the points in the browser viewers of the ecosystem, without their border,
# which makes drawing them a quarter slower
POINT_COLOR = QColor(23, 120, 190, 230)
POINT_RADIUS_PX = 4


def frame_msecs(time):
    """The milliseconds since the epoch of a bound of a frame, whose clock time
    is read as a local date and time, as the fields of a layer are: the temporal
    controller of QGIS labels it UTC."""
    return QDateTime(time.date(), time.time()).toMSecsSinceEpoch()


class MoveTrajectoryItem(QgsMapCanvasItem):

    def __init__(self, canvas, trips):
        """
        :param canvas: the map canvas the item draws on
        :param trips: the #Trips to draw, with a radius for a tcbuffer
        :raises NotImplementedError: for tcbuffer values in another CRS than
            the canvas
        """
        self._canvas = canvas
        self._trips = trips
        self._crs = QgsCoordinateReferenceSystem(f"EPSG:{trips.srid}")
        self._circles = trips.radius is not None
        self._project()
        self._drawable = True
        # The canvas owns the item from here on, once nothing can refuse it
        super(MoveTrajectoryItem, self).__init__(canvas)
        self._canvas.temporalRangeChanged.connect(self.update)
        self._canvas.extentsChanged.connect(self.update)
        self._canvas.destinationCrsChanged.connect(self._on_crs_changed)

    # ------------------------------------------------------------------
    # Coordinates in the CRS of the canvas
    # ------------------------------------------------------------------
    def _project(self):
        """Set the transform of the points computed in the CRS of the data to
        the CRS of the canvas, None when the two are the same. A layer
        computes the point in the CRS of its data and the map transforms
        it, which is what the transform of the drawn points repeats."""
        dest = self._canvas.mapSettings().destinationCrs()
        if not dest.isValid() or not self._crs.isValid() or dest == self._crs:
            self._transform = None
            return
        if self._circles:
            raise NotImplementedError(
                "Fast preview draws a tcbuffer only in the CRS of its data")
        self._transform = QgsCoordinateTransform(
            self._crs, dest, QgsProject.instance())

    def _on_crs_changed(self):
        try:
            self._project()
            self._drawable = True
        except NotImplementedError:
            self._drawable = False
        self.update()

    def _to_canvas(self, x, y):
        """Transform points to the CRS of the canvas as one MultiPoint."""
        if self._transform is None or len(x) == 0:
            return x, y
        points = np.empty(len(x), dtype=POINT_WKB)
        points['order'] = 1
        points['type'] = 1
        points['x'] = x
        points['y'] = y
        wkb = (b'\x01' + np.uint32(4).tobytes() + np.uint32(len(x)).tobytes()
               + points.tobytes())
        geom = QgsGeometry()
        geom.fromWkb(wkb)
        geom.transform(self._transform)
        out = np.frombuffer(bytes(geom.asWkb()), dtype=POINT_WKB, offset=9)
        return out['x'].copy(), out['y'].copy()

    def extent(self):
        """The rectangle of the instants in the CRS of the canvas."""
        extent = QgsRectangle(*self._trips.extent)
        if self._transform is None:
            return extent
        return self._transform.transformBoundingBox(extent)

    def period(self):
        """The range of the instants as the temporal controller states one:
        the local time, labelled UTC, as #frame_msecs reads it back."""
        start, end = self._trips.period
        bounds = [QDateTime.fromMSecsSinceEpoch(t)
                  for t in (start // 1000, -(-end // 1000))]
        return QgsDateTimeRange(*(
            QDateTime(t.date(), t.time(), Qt.TimeSpec.UTC) for t in bounds))

    # ------------------------------------------------------------------
    # Positions at a frame
    # ------------------------------------------------------------------
    def positions(self, frame_start, frame_end):
        """The points drawn for the frame from frame_start to frame_end
        (milliseconds since the epoch): x and y in the CRS of the canvas,
        and the radius of each circle, None for points."""
        if not self._drawable:
            return np.empty(0), np.empty(0), None
        x, y, r = self._trips.positions(frame_start * 1000, frame_end * 1000)
        x, y = self._to_canvas(x, y)
        return x, y, r

    # ------------------------------------------------------------------
    # QGraphicsItem
    # ------------------------------------------------------------------
    def updatePosition(self):
        self.prepareGeometryChange()
        self.update()

    def boundingRect(self):
        s = self._canvas.size()
        return QRectF(0, 0, s.width(), s.height())

    def paint(self, painter, option, widget):
        trange = self._canvas.temporalRange()
        if not trange.begin().isValid() or not trange.end().isValid():
            return
        x, y, r = self.positions(frame_msecs(trange.begin()),
                                 frame_msecs(trange.end()))
        if len(x) == 0:
            return
        # The affine map from map coordinates to pixels of the canvas
        m2p = self._canvas.getCoordinateTransform()
        c = self._canvas.extent().center()
        o = m2p.transform(c.x(), c.y())
        ex = m2p.transform(c.x() + 1, c.y())
        ey = m2p.transform(c.x(), c.y() + 1)
        dx, dy = x - c.x(), y - c.y()
        px = o.x() + dx * (ex.x() - o.x()) + dy * (ey.x() - o.x())
        py = o.y() + dx * (ex.y() - o.y()) + dy * (ey.y() - o.y())

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QBrush(POINT_COLOR))
        painter.setPen(QPen(Qt.PenStyle.NoPen))
        if self._circles:
            radii = r / m2p.mapUnitsPerPixel()
        else:
            radii = np.full(len(px), POINT_RADIUS_PX, dtype=float)
        for cx, cy, rad in zip(px.tolist(), py.tolist(), radii.tolist()):
            painter.drawEllipse(QPointF(cx, cy), rad, rad)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def cleanup(self):
        for signal, slot in ((self._canvas.temporalRangeChanged, self.update),
                             (self._canvas.extentsChanged, self.update),
                             (self._canvas.destinationCrsChanged,
                              self._on_crs_changed)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        scene = self._canvas.scene()
        if scene is not None and self.scene() is scene:
            scene.removeItem(self)

    def value_count(self):
        return self._trips.value_count
