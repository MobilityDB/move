# -*- coding: utf-8 -*-
"""
/***************************************************************************
 Move
                                 A QGIS plugin
 The Move plugin links MobilityDB to QGIS to visualize moving objects
                              -------------------
        begin                : 2026-12-28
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

The connection to the database, which fails within the time limit QGIS states
for its own connections.
"""

import os
import socket

import psycopg

from qgis.PyQt.QtCore import QSettings


# The address of a host that accepts a connection. The psycopg of QGIS on
# Windows does not see that an address refuses one and waits for it, although
# another address of the same name, as those of localhost, may accept it
def accepting_address(host, port, limit):
    try:
        with socket.create_connection((host, port), limit) as probe:
            return probe.getpeername()[0]
    except OSError as e:
        raise psycopg.OperationalError(
            f"connection to {host}, port {port} failed: {e}") from e


def connect(db):
    """A connection to a database, by the parameters of a connection of QGIS.

    :raises psycopg.OperationalError: when the server does not accept it within
        the time limit
    """
    limit = QSettings().value('PostgreSQL/default_timeout', 30, type=int)
    host, port = db['host'], db['port']
    params = {'connect_timeout': limit}
    # A host that is a folder names a socket, and one may list several hosts
    if os.name == 'nt' and host and not any(c in host for c in '/\\,'):
        params['hostaddr'] = accepting_address(host, port or 5432, limit)
    return psycopg.connect(host=host, port=port, dbname=db['database'],
                           user=db['username'], password=db['password'],
                           **params)
