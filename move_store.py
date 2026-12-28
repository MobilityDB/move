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

The rows of a query kept in a GeoPackage on the machine of the user, which the
layers of the query read.

The files of a project are in one folder of the QGIS profile, named after the
identifier of the project, and stay while a layer of the project reads them, so
a saved project opens with its layers.
"""

import os

import psycopg
from osgeo import ogr
from osgeo import osr

from qgis.core import QgsApplication

# The type and subtype of a field and the expression reading it from a column, by
# the type of the column; an array is read as JSON and a column of any other
# type as text. The field of a timestamp has milliseconds and no time zone, and
# a real is read by its decimal digits, which its double precision value has not
TIMESTAMP = "to_char({}::timestamp(3), 'YYYY-MM-DD\"T\"HH24:MI:SS.MS')"
FIELDS = {
    'smallint': (ogr.OFTInteger, ogr.OFSTNone, '{}'),
    'integer': (ogr.OFTInteger, ogr.OFSTNone, '{}'),
    'bigint': (ogr.OFTInteger64, ogr.OFSTNone, '{}'),
    'real': (ogr.OFTReal, ogr.OFSTNone, '{}::text::double precision'),
    'double precision': (ogr.OFTReal, ogr.OFSTNone, '{}'),
    'numeric': (ogr.OFTReal, ogr.OFSTNone, '{}::double precision'),
    'boolean': (ogr.OFTInteger, ogr.OFSTBoolean, '{}::integer'),
    'date': (ogr.OFTDate, ogr.OFSTNone, "to_char({}, 'YYYY-MM-DD')"),
    'timestamp without time zone': (ogr.OFTDateTime, ogr.OFSTNone, TIMESTAMP),
    'timestamp with time zone': (ogr.OFTDateTime, ogr.OFSTNone, TIMESTAMP),
}
JSON = (ogr.OFTString, ogr.OFSTJSON, 'to_json({})::text')
TEXT = (ogr.OFTString, ogr.OFSTNone, '{}::text')


def field_kind(column_type):
    if column_type in ('json', 'jsonb') or column_type.endswith('[]'):
        return JSON
    return FIELDS.get(column_type, TEXT)


# The type of the tables of each layer type, and the function giving a geometry
# that type
FAMILIES = {
    'multipoint': (ogr.wkbMultiPoint, ogr.ForceToMultiPoint),
    'multilinestring': (ogr.wkbMultiLineString, ogr.ForceToMultiLineString),
    'multipolygon': (ogr.wkbMultiPolygon, ogr.ForceToMultiPolygon),
}


# The layer type of a PostGIS geometry type, None when no layer shows it
def geom_type_family(geom_type):
    geom_type = geom_type.lower()
    if geom_type in ['point', 'multipoint']:
        return 'multipoint'
    if geom_type in ['linestring', 'multilinestring']:
        return 'multilinestring'
    if geom_type in ['polygon', 'multipolygon']:
        return 'multipolygon'
    return None


# The name PostgreSQL gives an identifier
def folded(name):
    if name.startswith('"') and name.endswith('"'):
        return name[1:-1].replace('""', '"')
    return name.lower()


def project_folder(project_id):
    return os.path.join(QgsApplication.qgisSettingsDirPath(), 'move',
                        project_id)


def layer_source(path, table):
    return f"{path}|layername={table}"


def remove_unused(project_id, used):
    """Remove the files of a project but those in use."""
    folder = project_folder(project_id)
    if not os.path.isdir(folder):
        return
    used = {os.path.normcase(os.path.abspath(path)) for path in used}
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if os.path.normcase(os.path.abspath(path)) not in used:
            try:
                os.remove(path)
            except OSError:
                # Windows keeps a file that is still open: the next query
                # removes it
                pass


class Table:
    """The rows of one layer: those whose geometry column has one layer type."""

    def __init__(self, name, column, family, layer):
        self.name = name
        self.column = column
        self.family = family
        self.layer = layer
        self.count = 0


class Store:
    """Writes the rows of a query to a GeoPackage, one table per geometry
    column and layer type."""

    def __init__(self, path, conn, fields, indexed=()):
        """
        :param path: the GeoPackage to create
        :param conn: the connection the reference systems are read from
        :param fields: the name, the type and the subtype of each field
        :param indexed: the names of the fields to index
        """
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._conn = conn
        self._fields = fields
        self._indexed = indexed
        self._srids = {}
        self._tables = {}
        self._source = ogr.GetDriverByName('GPKG').CreateDataSource(path)
        if self._source is None:
            raise OSError(f"{path} cannot be created")
        self._source.StartTransaction()

    def add(self, column, fid, values, wkb, srid, geom_type, own_type=False):
        """Write a row for a geometry column.

        :param fid: the number of the row, which its feature keeps
        :param own_type: True to keep the type of the geometry, which is that
            of every other one of the column, rather than its layer type
        :raises ValueError: for a column of several SRIDs
        """
        family = None if own_type else geom_type_family(geom_type)
        if family is None and not own_type:
            return
        if self._srids.setdefault(column, srid) != srid:
            raise ValueError(
                f"Geometry column {column} has multiple SRIDs: "
                f"{sorted([self._srids[column], srid])}")
        geom = ogr.CreateGeometryFromWkb(bytes(wkb))
        if family is not None:
            geom = FAMILIES[family][1](geom)
        table = self._tables.get((column, family))
        if table is None:
            table = self._create_table(column, family, srid, geom)
        feature = ogr.Feature(table.layer.GetLayerDefn())
        feature.SetFID(fid)
        for i, value in enumerate(values):
            if value is None:
                feature.SetFieldNull(i)
            else:
                feature.SetField(i, value)
        feature.SetGeometryDirectly(geom)
        if table.layer.CreateFeature(feature) != ogr.OGRERR_NONE:
            raise OSError(f"a row of {column} cannot be written")
        table.count += 1

    def close(self):
        """Index the tables and answer them."""
        if self._source.CommitTransaction() != ogr.OGRERR_NONE:
            raise OSError("the rows cannot be written")
        for table in self._tables.values():
            table.layer.SyncToDisk()
            for name in self._indexed:
                self._source.ExecuteSQL(
                    f'create index "{table.name}_{name}" '
                    f'on "{table.name}" ("{name}")')
        self.release()
        return list(self._tables.values())

    def release(self):
        """Close the file. The exception of a row that is not written refers to
        the store, which would keep the file open, and Windows removes no open
        file."""
        for table in self._tables.values():
            table.layer = None
        self._source = None

    def _create_table(self, column, family, srid, geom):
        geom_type = geom.GetGeometryType()
        name = column if family is None else f"{column}_{family}"
        layer = self._source.CreateLayer(
            name, self._reference(srid), geom_type,
            ['FID=move_id', 'GEOMETRY_NAME=move_geom'])
        if layer is None:
            raise OSError(f"the table {name} cannot be created")
        for field, field_type, subtype in self._fields:
            definition = ogr.FieldDefn(field, field_type)
            definition.SetSubType(subtype)
            layer.CreateField(definition)
        table = Table(name, column, family, layer)
        self._tables[(column, family)] = table
        return table

    # The reference system of an SRID as the database defines it, None for one
    # it does not
    def _reference(self, srid):
        with self._conn.cursor() as cur:
            cur.execute("select auth_name, auth_srid, srtext "
                        "from spatial_ref_sys where srid = %s", (srid,))
            row = cur.fetchone()
        if row is None:
            return None
        reference = osr.SpatialReference()
        reference.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        if row[0] != 'EPSG' or reference.ImportFromEPSG(row[1]) != 0:
            if not row[2] or reference.ImportFromWkt(row[2]) != 0:
                return None
        return reference


def store_rows(path, db, sql, columns, geom_columns, own_type=False,
               indexed=(), canceled=lambda: False):
    """Keep the rows of a query in a GeoPackage, and answer its tables, or None
    when canceled, which leaves no file.

    :param sql: a query whose column move_id numbers its rows
    :param columns: the name and the type of each column kept as a field
    :param geom_columns: the name of each geometry column and the one of the
        column of the user it shows
    :raises ValueError: for a geometry column no layer shows
    """
    kinds = [field_kind(column_type) for _, column_type in columns]
    selected = ['move_id'] + [kind[2].format(name)
                              for kind, (name, _) in zip(kinds, columns)]
    for name, _ in geom_columns:
        selected += [f"st_asbinary({name}::geometry)",
                     f"st_srid({name}::geometry)",
                     f"geometrytype({name}::geometry)"]
    n = 1 + len(columns)
    fields = [(folded(name), kind[0], kind[1])
              for kind, (name, _) in zip(kinds, columns)]
    store = None
    done = False
    try:
        with psycopg.connect(
                host=db['host'],
                port=db['port'],
                dbname=db['database'],
                user=db['username'],
                password=db['password']) as conn:
            with conn.cursor(name='move_rows', binary=True) as cur:
                cur.itersize = 5000
                cur.execute(
                    f"select {', '.join(selected)} from ({sql}) as move_rows")
                store = Store(path, conn, fields, indexed)
                for row in cur:
                    if canceled():
                        return None
                    for i, (_, name) in enumerate(geom_columns):
                        wkb, srid, geom_type = row[n + 3 * i:n + 3 * i + 3]
                        if wkb is not None:
                            store.add(folded(name), row[0], row[1:n], wkb,
                                      srid, geom_type, own_type)
                tables = store.close()
        found = {table.column for table in tables}
        for _, name in geom_columns:
            if folded(name) not in found:
                raise ValueError(f"Column {name} has no geometry a layer shows")
        done = True
        return tables
    finally:
        if store is not None:
            store.release()
        if not done and os.path.exists(path):
            os.remove(path)
