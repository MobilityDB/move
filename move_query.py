import psycopg
import uuid

from qgis.PyQt.QtCore import QTimeZone

from .move_connection import connect
from .move_store import store_rows
from .move_trips import TripsReader


# The name of the time zone of QGIS, whose local time the fields of the layers
# of the temporal columns hold: a date and time field of QGIS is a local time
def local_time_zone():
    return bytes(QTimeZone.systemTimeZoneId()).decode()


# Temporal types drawn as a moving point, with the cast to tgeompoint that
# gives their coordinates
TPOINT_CASTS = {
    'tgeompoint': '',
    'tgeogpoint': '::tgeompoint',
    'tnpoint': '::tgeompoint',
}
# Temporal type drawn as a moving circle
TCIRCLE_TYPES = ['tcbuffer']
# Temporal types drawn as the geometry they hold, with the cast to geometry
# of their values
TGEOM_CASTS = {
    'tgeometry': '',
    'tgeography': '::geometry',
}
TEMPORAL_TYPES = list(TPOINT_CASTS) + TCIRCLE_TYPES + list(TGEOM_CASTS)
# Number of segments of a linear sequence held by one feature of a temporal
# point layer, which bounds both the number of features of the layer and the
# number of vertices the map interpolates for each of them in a frame
TPOINT_CHUNK_SEGMENTS = 32


# Names the queries of the plugin and the tables of a GeoPackage use, which a
# column of the user takes with a number
OWN_NAMES = ('move_id', 'move_geom', 'move_start_t', 'move_end_t',
             'move_lower_inc', 'move_upper_inc', 'move_radius', 'move_tpoint',
             'move_seq', 'move_piece', 'move_points', 'move_radii', 'move_inst',
             'move_m', 'move_k', 'move_n', 'move_tgeom', 'move_seg')


# The names of the columns, each told apart from those before it and from the
# names of the plugin, without regard to case, as a GeoPackage tells names apart
def distinct_names(names):
    taken = set(OWN_NAMES)
    distinct = []
    for name in names:
        candidate, n = name, 1
        while candidate.lower() in taken:
            n += 1
            candidate = f"{name}_{n}"
        taken.add(candidate.lower())
        distinct.append(candidate)
    return distinct


def quoted(name):
    return '"' + name.replace('"', '""') + '"'


# A query of the user, which PostgreSQL alone reads: every query of the plugin
# takes its rows from it as a subquery
class MoveQuery:
    def __init__(self, raw_sql):
        super(MoveQuery, self).__init__()
        self.id = uuid.uuid4().hex[:12]
        self.raw_sql = raw_sql
        self.returned_no_rows = False
        self.error_msg = None

    # The query as a subquery; the lines around it end a comment of the user
    def subquery(self):
        return f"(\n{self.raw_sql.rstrip().rstrip(';')}\n) as move_query"

    # Ask the database for the name and the type of each column, and whether
    # there is a row
    def resolve_types(self, db):
        try:
            with connect(db) as conn:
                described = conn.execute(
                    f"select * from {self.subquery()} limit 0").description
                types = conn.execute(
                    "select oid::regtype::text from unnest(%s::oid[]) "
                    "with ordinality as types (oid, i) order by i",
                    ([column.type_code for column in described],)).fetchall()
                row = conn.execute(
                    f"select 1 from {self.subquery()} limit 1").fetchone()
        except psycopg.Error as e:
            self.error_msg = e.diag.message_primary or str(e)
            return False
        if row is None:
            self.error_msg = "Query returned 0 tuples"
            self.returned_no_rows = True
            return False
        self.column_names = distinct_names(
            [column.name for column in described])
        # The names as SQL writes them
        self.columns = [quoted(name) for name in self.column_names]
        self.column_types = [name for name, in types]
        return True

    def get_column_ids_by_type(self, types, inclusive=True):
        if isinstance(types, str):
            types = [types]
        ids = []
        for i, t in enumerate(self.column_types):
            if ((inclusive and t in types)
                    or (not inclusive and t not in types)):
                ids.append(i)
        return ids

    def geom_cols(self):
        return self.get_column_ids_by_type(['geometry', 'geography'])

    def temp_cols(self):
        return self.get_column_ids_by_type(TEMPORAL_TYPES)

    def other_cols(self):
        return self.get_column_ids_by_type(
            ['geometry', 'geography'] + TEMPORAL_TYPES, False)

    def has_geom_columns(self):
        return len(self.geom_cols()) > 0

    def has_temp_columns(self):
        return len(self.temp_cols()) > 0

    # The name and type of each column that is neither spatial nor temporal
    def fields(self):
        return [(self.columns[i], self.column_types[i])
                for i in self.other_cols()]

    # Keep the geometry columns, or the temporal column of an identifier, in a
    # GeoPackage, and answer its tables, or None once canceled answers true
    def store(self, path, db, col_id, canceled):
        if col_id is None:
            names = [self.columns[col] for col in self.geom_cols()]
            return store_rows(path, db, self.get_geom_select_sql(),
                              self.fields(), [(name, name) for name in names],
                              canceled=canceled)
        column_type = self.column_types[col_id]
        times = [(name, 'timestamp without time zone')
                 for name in ('move_start_t', 'move_end_t')]
        fields = self.fields() + times
        moving = column_type not in TGEOM_CASTS
        if moving:
            sql = self.get_tpoint_select_sql(col_id)
            fields += [('move_lower_inc', 'boolean'),
                       ('move_upper_inc', 'boolean')]
            if column_type in TCIRCLE_TYPES:
                fields.append(('move_radius', 'text'))
        else:
            sql = self.get_tgeom_select_sql(col_id)
        return store_rows(path, db, sql, fields,
                          [('move_geom', self.columns[col_id])],
                          own_type=moving,
                          indexed=[name for name, _ in times],
                          canceled=canceled)

    # The temporal points of a column, decoded by PyMEOS as they arrive, or None
    # once canceled answers true; connects as #store_rows does
    def read_trips(self, db, col_id, canceled):
        reader = TripsReader(self.column_types[col_id] in TCIRCLE_TYPES)
        with connect(db) as conn:
            with conn.cursor(name='move_trips', binary=True) as cur:
                cur.execute(self.get_trips_select_sql(col_id))
                for wkb, in cur:
                    if canceled():
                        return None
                    reader.add(wkb)
        return reader.trips()

    # The columns of the given identifiers, after others of the plugin
    def get_select_sql(self, ids, own_columns=()):
        selected = [*own_columns, *(self.columns[i] for i in ids)]
        return (f"select {', '.join(selected)} from {self.subquery()} "
                f"({', '.join(self.columns)})")

    def get_geom_select_sql(self):
        return self.get_select_sql(sorted(self.other_cols() + self.geom_cols()),
                                   ['row_number() over () as move_id'])

    # The values of a temporal point column in WKB with their SRID, built as in
    # #get_tpoint_select_sql; a tnpoint is converted in the database, which
    # holds the network it moves on
    def get_trips_select_sql(self, col_id):
        name = self.columns[col_id]
        cast = ("::tgeompoint" if self.column_types[col_id] == 'tnpoint'
                else "")
        return (f"select asEWKB({name}{cast}) from "
                f"({self.get_select_sql([col_id])}) as move_rows "
                f"where {name} is not null")

    def get_tpoint_select_sql(self, col_id):
        inner_sql = self.get_select_sql(sorted(self.other_cols() + [col_id]))
        cols = "".join(f"{self.columns[i]}, " for i in self.other_cols())
        # The coordinates are read from tgeompoint values, and from the center
        # and radius of tcbuffer values
        col_type = self.column_types[col_id]
        cast = TPOINT_CASTS.get(col_type, "")
        if col_type in TCIRCLE_TYPES:
            point = "point(getValue(move_inst))"
            radius_col = """
            st_astext(st_makeline(case when cardinality(move_radii) = 1
                then move_radii || move_radii else move_radii end)) as move_radius,"""
            radius_agg = """,
                    array_agg(st_makepointm(radius(getValue(move_inst)), 0, move_m)
                        order by move_m) as move_radii"""
            radius_sel = ", move_radii"
        else:
            point = "getValue(move_inst)"
            radius_col = ""
            radius_agg = ""
            radius_sel = ""

        # One row per piece of each sequence: a chunk of at most
        # TPOINT_CHUNK_SEGMENTS segments of a linear sequence, a segment of a
        # step sequence, or an instant. Its geometry is the line through the
        # instants of the piece whose M is the number of seconds since the
        # start of the piece, and a chunk includes the timestamp it shares
        # with the next chunk only as the first one of the next chunk
        n = TPOINT_CHUNK_SEGMENTS
        sql = f"""
        with temp_1 as (
            {inner_sql}
        ), temp_2 as (
            select {cols}
                {self.columns[col_id]}{cast} as move_tpoint
            from temp_1
        ), temp_3 as (
            select {cols}
                unnest(case
                    when tempSubtype(move_tpoint) = 'Instant' then array[move_tpoint]
                    when interp(move_tpoint) = 'Discrete' then segments(move_tpoint)
                    else sequences(move_tpoint) end) as move_seq
            from temp_2
        ), temp_4 as (
            select {cols}
                move_seq as move_piece,
                true as move_lower_inc,
                true as move_upper_inc
            from temp_3
            where numInstants(move_seq) = 1
            union all
            select {cols}
                move_piece,
                lowerInc(move_piece::tstzspan),
                upperInc(move_piece::tstzspan)
            from temp_3, unnest(segments(move_seq)) as move_piece
            where numInstants(move_seq) > 1 and interp(move_seq) = 'Step'
            union all
            select {cols}
                atTime(move_seq, span(timestampN(move_seq, {n} * move_k + 1),
                    timestampN(move_seq, least({n} * move_k + {n + 1}, move_n)),
                    true, true)),
                move_k > 0 or lowerInc(move_seq::tstzspan),
                move_k = (move_n - 2) / {n} and upperInc(move_seq::tstzspan)
            from temp_3, numInstants(move_seq) as move_n,
                generate_series(0, (move_n - 2) / {n}) as move_k
            where move_n > 1 and interp(move_seq) <> 'Step'
        ), temp_5 as (
            select {cols}
                move_piece, move_lower_inc, move_upper_inc, move_points{radius_sel}
            from temp_4, lateral (
                select
                    array_agg(st_makepointm(st_x({point}), st_y({point}), move_m)
                        order by move_m) as move_points{radius_agg}
                from unnest(instants(move_piece)) as move_inst,
                    extract(epoch from getTimestamp(move_inst)
                        - startTimestamp(move_piece)) as move_m
            ) as move_vertices
        )
        select
            row_number() over () as move_id,
            {cols}
            st_setsrid(st_makeline(case when cardinality(move_points) = 1
                then move_points || move_points else move_points end),
                SRID(move_piece)) as move_geom,{radius_col}
            startTimestamp(move_piece) at time zone '{local_time_zone()}' as move_start_t,
            endTimestamp(move_piece) at time zone '{local_time_zone()}' as move_end_t,
            move_lower_inc,
            move_upper_inc
        from temp_5"""
        return sql

    def get_tgeom_select_sql(self, col_id):
        inner_sql = self.get_select_sql(sorted(self.other_cols() + [col_id]))
        cols = "".join(f"{self.columns[i]}, " for i in self.other_cols())

        # One row per segment, holding the value of the segment from move_start_t
        # to move_end_t; an instant is a segment with equal start and end timestamps
        sql = f"""
        with tracks as (
            {inner_sql}
        ), segs as (
            select {cols}
                unnest(case when tempSubtype(move_tgeom) = 'Instant'
                    then array[move_tgeom] else segments(move_tgeom) end) as move_seg
            from (
                select {cols}
                    {self.columns[col_id]} as move_tgeom
                from tracks
            ) shifted
        )
        select
            row_number() over () as move_id,
            {cols}
            startValue(move_seg){TGEOM_CASTS[self.column_types[col_id]]} as move_geom,
            startTimestamp(move_seg) at time zone '{local_time_zone()}' as move_start_t,
            endTimestamp(move_seg) at time zone '{local_time_zone()}' as move_end_t
        from segs"""
        return sql

    def __str__(self):
        return self.raw_sql
