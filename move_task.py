import os

import psycopg

from qgis.core import QgsBlockingNetworkRequest
from qgis.core import QgsTask
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest

from .move_store import project_folder
from .move_trips import PyMeosMissing
from .move_trips import read_trips_collection
from .move_trips import read_trips_file


class MoveTask(QgsTask):
    def __init__(self, description, query, project_id, db, finished_fnc,
                 failed_fnc):
        super(MoveTask, self).__init__(description, QgsTask.CanCancel)
        self.query = query
        self.project_id = project_id
        self.db = db
        self.finished_fnc = finished_fnc
        self.failed_fnc = failed_fnc
        self.result_params = None
        self.error_msg = None

    def finished(self, result):
        if result:
            self.finished_fnc(self.db, self.query, self.result_params)
        else:
            self.failed_fnc(self.error_msg)


# Keeps the geometry columns of a query, or one temporal column of it, in a
# GeoPackage
class MoveStoreTask(MoveTask):
    def __init__(self, description, query, project_id, db, col_id,
                 finished_fnc, failed_fnc):
        super(MoveStoreTask, self).__init__(description, query, project_id,
                                            db, finished_fnc, failed_fnc)
        self.col_id = col_id

    def run(self):
        name = 'geom' if self.col_id is None else str(self.col_id)
        path = os.path.join(project_folder(self.project_id),
                            f"{self.query.id}_{name}.gpkg")
        try:
            tables = self.query.store(path, self.db, self.col_id,
                                      self.isCanceled)
        except psycopg.Error as e:
            self.error_msg = e.diag.message_primary or str(e)
            return False
        except (OSError, RuntimeError, ValueError) as e:
            # GDAL raises RuntimeError where its exceptions are in use
            self.error_msg = str(e)
            return False
        self.result_params = {
            'col_id': self.col_id, 'path': path, 'tables': tables}
        return tables is not None


# As #MoveStoreTask, for the temporal points Fast preview draws: the task reads
# and decodes the values of the column, without a file
class MoveTripsTask(MoveTask):
    def __init__(self, description, query, project_id, db, col_id,
                 finished_fnc, failed_fnc):
        super(MoveTripsTask, self).__init__(description, query, project_id,
                                            db, finished_fnc, failed_fnc)
        self.col_id = col_id

    def run(self):
        self.result_params = {'col_id': self.col_id}
        try:
            self.result_params['trips'] = self.query.read_trips(
                self.db, self.col_id, self.isCanceled)
        except PyMeosMissing as e:
            self.result_params['missing'] = str(e)
        except psycopg.Error as e:
            self.error_msg = e.diag.message_primary or str(e)
            return False
        except Exception as e:
            # MEOS raises exceptions of its own, and one leaving the task would
            # leave the query without an outcome
            self.error_msg = str(e)
            return False
        return not self.isCanceled()


# As #MoveTripsTask, for the temporal points of a file
class MoveFileTask(QgsTask):
    def __init__(self, description, path, finished_fnc, failed_fnc):
        super(MoveFileTask, self).__init__(description, QgsTask.CanCancel)
        self.path = path
        self.finished_fnc = finished_fnc
        self.failed_fnc = failed_fnc
        self.trips = None
        self.error_msg = None

    def run(self):
        try:
            self.trips = read_trips_file(self.path, self.isCanceled)
        except (PyMeosMissing, OSError, ValueError) as e:
            self.error_msg = str(e)
            return False
        return not self.isCanceled()

    def finished(self, result):
        if result:
            self.finished_fnc(self.path, self.trips)
        elif self.error_msg:
            self.failed_fnc(self.error_msg)


# As #MoveFileTask, for the temporal points of a collection of MobilityAPI
class MoveCollectionTask(MoveFileTask):
    def run(self):
        try:
            self.trips = read_trips_collection(
                self.path, self.get, self.isCanceled)
        except (PyMeosMissing, OSError, ValueError) as e:
            if not self.isCanceled():
                self.error_msg = str(e)
            return False
        return not self.isCanceled()

    # The bytes at a URL, by the network settings of QGIS: its proxy, its
    # certificates and its time limit. A canceled task ends after the request
    # in progress: a feedback canceled from another thread can leave the
    # request waiting for ever
    def get(self, url, media):
        request = QNetworkRequest(QUrl(url))
        request.setRawHeader(b'Accept', media.encode())
        blocking = QgsBlockingNetworkRequest()
        # Read from the server, not from the cache of QGIS, which answers a
        # request made before with the value it had then
        error = blocking.get(request, True)
        if error != QgsBlockingNetworkRequest.NoError:
            raise OSError(f"{url}: {blocking.errorMessage()}")
        # A request that reaches the time limit can end without an error
        if blocking.reply().attribute(
                QNetworkRequest.Attribute.HttpStatusCodeAttribute) is None:
            raise OSError(f"{url}: no answer within the time limit of QGIS")
        return bytes(blocking.reply().content())
