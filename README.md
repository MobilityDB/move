# <p align=center><ins>MOVE</ins><br/>Interactive Visual Exploration of Moving Objects

QGIS Plugin to display MobilityDB query results

This plugin allows users to query [MobilityDB](https://github.com/MobilityDB/MobilityDB) databases using SELECT statements, and display the resulting spatial and spatio-temporal columns as QGIS layers.

## Prerequisites

 - [QGIS](https://www.qgis.org/en/site/) 3.40 or later, QGIS 4 included
 - [MobilityDB](https://github.com/MobilityDB/MobilityDB)
 - For *Fast preview*, [PyMEOS-CFFI](https://github.com/MobilityDB/PyMEOS-CFFI) 1.4 in the Python of QGIS; without it, *Fast preview* loads its columns as layers

## Installation steps

Installing the plugin is done locally using the [Plugin Builder Tool](http://g-sherman.github.io/plugin_build_tool/).

 1. Clone the [Move github repository](https://github.com/mschoema/move) (or download and unzip the project) in the directory of your choice.
 2. Install the [Plugin Builder Tool](http://g-sherman.github.io/plugin_build_tool/).
 3. Open a terminal in the [move](https://github.com/mschoema/move/tree/master/move) directory and run the following command:
```shell
pbt deploy -y
```
 4. In QGIS, go to Plugins->Manage and Install Plugins->Installed, and check the box next to the plugin.
![Manage and Install Plugin](img/manage_and_install_plugins.png "Install Move plugin")

### PyMEOS-CFFI for Fast preview

*Fast preview* reads the trips with PyMEOS-CFFI, which the Python of QGIS loads from the packages of the user.

 1. On GitHub, signed in, open the latest successful run of [Build the wheels](https://github.com/MobilityDB/PyMEOS-CFFI/actions/workflows/build_wheels.yml?query=branch%3Amaster+is%3Asuccess) of PyMEOS-CFFI, download the artifact of your system and unzip it: `pymeos_cffi-wheels-windows-latest` for Windows, `pymeos_cffi-wheels-macos-15` for macOS 15 or later on Apple silicon, `pymeos_cffi-wheels-macos-15-intel` for the same on Intel, `pymeos_cffi-wheels-ubuntu-latest` for Linux on x86-64. It holds one file `.whl`.
 2. Install that file with the pip of QGIS, which adds beside it only the packages QGIS does not hold. In the commands, `<file>` is the path of the file.

    On Windows, in the *OSGeo4W Shell* that comes with QGIS:
    ```shell
    python -m pip install --user "<file>"
    ```
    On macOS, in the Terminal, where `QGIS.app` is the name of the application of QGIS in the folder *Applications*:
    ```shell
    APP=/Applications/QGIS.app/Contents
    PYTHONHOME=$APP/Frameworks $APP/MacOS/python3.12 -m pip install --user "<file>"
    ```
    On Linux, with the Python that QGIS runs in; where the distribution manages its packages, pip also asks for the option `--break-system-packages`:
    ```shell
    python3 -m pip install --user "<file>"
    ```
 3. Start QGIS again.


## Using the plugin

### Plugin interface

The plugin has a simple interface that can be opened using Database->Move->Open Move Interface, or using the button in the top toolbar.

When opened, the plugin is displayed as a widget at the bottom of the QGIS window, and it has 5 elements:

 1. A combobox to select the database to use.
 2. A textbox to write SQL SELECT queries.
 3. An *Execute Query* button.
 4. A *Refresh Layer* button.
 5. A *Fast preview* checkbox.

![Plugin Interface](img/plugin_interface.png "Plugin Interface")

### Database connection

The plugin detects existing PostGIS database connections, and lists them in its combobox.  
When executing a query, the plugin will use the database connection currently selected in the combobox.  
To refresh the available databases, simply close and re-open the plugin.

#### Database requirements

To work correctly, the plugin requires these database connections to have their username and password stored.  
The user needs the right to read the tables of the query, and no right to create anything: the plugin writes nothing in the database.  
The tables of the query can be in any schema.

#### Files of the layers

The plugin keeps the rows of the layers of a query in GeoPackage files, in the folder `move` of the QGIS profile, with one folder per QGIS project named after an identifier that the project file keeps.  
The layers of a saved project are therefore found again when it is reopened with the same profile, without the database.  
Executing a query, or refreshing a layer, removes the files of the project that no layer of the project uses any more.  
The files of a project that is never opened again stay until their folder is deleted.

### Execute Query

To use the plugin, simply write a SELECT query in the textbox and press the *Execute Query* button to execute it.  
The plugin will create layers for each spatial or spatio-temporal column returned by the query.  
PostgreSQL alone reads the query, so any SELECT query works, `select *` and comments included; its rows are taken from it as a subquery.  
A column with the name of one before it, without regard to case, takes the name with a number, as in `trip_2`.  

Since some queries can be long to execute, all queries are run in the background.  
Checking if a query is still being run can be done by looking at the running tasks at the bottom of the QGIS window.  
When the query execution is completed, the plugin will create the appropriate layers in QGIS.  
This last step might freeze the QGIS window for a moment, but this should only take a few seconds.

**BE CAREFUL: Writing queries that return millions of lines might crash QGIS.**  
Use a LIMIT at the end of the query to restrict the amount of features created.

The message bar at the top of the map states the outcome of each query: the layers it created with their number of features, or why it created none, such as an error of the query, a query returning no rows, or a query returning no column the plugin displays.


#### PostGIS geometries

PostGIS geometry columns create up to three layers depending on the geometry types present in the column:

 - *MultiPoint* layer if there are *Point* or *MultiPoint* geometries in the column
 - *MultiLineString* layer if there are *LineString* or *MultiLineString* geometries in the column
 - *MultiPolygon* layer if there are *Polygon* or *MultiPolygon* geometries in the column

#### MobilityDB temporal points

MobilityDB *tgeompoint*, *tgeogpoint*, *tnpoint* or *tcbuffer* columns will result in a QGIS layer each.  
These layers are marked as temporal, and can be explored using the temporal controller in QGIS. (View->Panels->Temporal Controller Panel)  
For a fluid animation, set the step to a small interval and the frame rate to 60.
The clock of the temporal controller shows the local time of the computer QGIS runs on, whatever the time zone of the database.
In QGIS 4, *Set to Full Range* of the temporal controller shifts the range of any layer by the offset of the local time to UTC ([QGIS issue 67496](https://github.com/qgis/QGIS/issues/67496)), and the layers then draw nothing: type the start and the end of the range instead. *Fast preview* sets the range itself and is not affected.

Each layer holds one feature per chunk of at most 32 segments of a sequence of the temporal points, one per segment of a sequence with step interpolation, and one per instant, and draws each point at its position at the end of the current frame of the temporal controller.
The position is interpolated linearly between the two instants of the chunk around the frame, so a *tgeogpoint* moves along the straight line in longitude and latitude between two instants rather than along the great circle.
An instant, or a sequence reduced to one instant, is drawn while the frame contains it.
A *tnpoint* is drawn through its conversion to a *tgeompoint*, which follows its route.
A *tcbuffer* is drawn as the circle around its center, its center and radius interpolated linearly between the two instants around the frame.

#### MobilityDB temporal geometries

MobilityDB *tgeometry* or *tgeography* columns create up to three temporal layers, one per type of geometry the values take, like PostGIS geometry columns: *MultiPoint*, *MultiLineString* and *MultiPolygon*.
Each layer holds one feature per segment of the temporal geometries, carrying the value of the segment from its start to its end, and the temporal controller shows each value in every frame that overlaps the time the value holds.

### Fast preview

With *Fast preview* checked, the temporal point columns of the next executed query (*tgeompoint*, *tgeogpoint*, *tnpoint* and *tcbuffer*) are not loaded as layers and are kept in no file: the plugin reads their values from the database, decodes them once with PyMEOS, and draws the points directly on the map canvas at each frame of the temporal controller, at the same positions as the layer would, without a map render job.
On the 5439 ship trips of one day of AIS data, 7.5 million instants, the points load in about 8 seconds, against about 67 seconds for the layer, and a frame takes about 12 ms to compute and draw, against about 290 ms for the layer.
The points have no layer in the layers panel, so they cannot be identified, selected, styled, listed in an attribute table or printed in a layout, and they are not saved with the project; executing another query removes them.
They follow the CRS of the map canvas, except for a *tcbuffer*, which Fast preview draws only when the canvas is in the CRS of its data and otherwise loads as a layer.
Temporal geometry columns are always loaded as layers.

### Trips from a file

*Open Trips File*, in the *Database > Move* menu, draws the temporal points of a file as *Fast preview* draws those of a query, without a database.
The file holds one *tgeompoint* or *tgeogpoint* per line in extended hex WKB, as the function `asHexEWKB` of MobilityDB writes it.
The map zooms to the trips and the temporal controller takes their period.
Opening other trips or executing a query removes the points.

### Trips from MobilityAPI

*Open Trips Collection*, in the *Database > Move* menu, draws the temporal points of a collection of [MobilityAPI](https://github.com/MobilityDB/MobilityAPI) in the same way.
It asks for the URL of the collection, such as `http://localhost:8088/collections/ships`, and reads the temporal point of each feature in the binary format of MEOS.
The requests follow the network settings of QGIS.

### Refresh Layer

The layers are related to the query that created them, but they are not updated automatically when the initial tables used in the query are updated. The *Refresh Layer* button refreshes the layer selected in the layers panel by re-executing the query that created it, and redraws the layers created from the same query column.

## Issues and ideas

For any issues or improvement ideas, open a new git issue or send an email to maxime.schoemans@ulb.be

## License

Move is licensed under the terms of the GPL-2.0 License (see the file
[LICENSE](https://github.com/mschoema/move/blob/master/LICENSE)).
