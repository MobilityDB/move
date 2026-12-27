# The positions of a frame

`frame_positions.py` measures the time to compute the position of every trip at a frame of the animation, without drawing it, in two ways:

- *MEOS per trip*: `tgeo_value_at_timestamptz` called through `pymeos_cffi` for each trip and frame, its answer read from EWKB.
- *Arrays*: `tpoint_coords` called once per sequence of a trip, then NumPy interpolating all the trips of a frame at once.

Both compute the same 60 frames, spread evenly over the time of the trips, and take turns at going first.
The run stops if one draws another trip than the other, and prints the largest difference between their coordinates.

```
python bench/frame_positions.py trips.hexwkb
```

The file holds one temporal point per line in hexadecimal WKB.
The script needs NumPy and a `pymeos_cffi` built for the MEOS library it loads.

## Data

The two sets are those of the [benchmark of MobilityDeck](https://github.com/MobilityDB/MobilityDeck/tree/main/bench), which states how to prepare them:

- `ais`, the ships of one day (Danish Maritime Authority, 1 June 2023): 5439 trips and 7 516 525 instants.
- `stib`, the bus, tram and metro runs of one day in Brussels (STIB-MIVB, 16 November 2026): 23 875 trips and 1 513 338 instants, some with gaps.

## Results

Each time is the median over the 60 frames, then over three passes, in milliseconds.
*Arrays built* is the time to build the arrays, once for all the frames.
The ratio is the median of the ratios of the three passes.

| Set | Trips | MEOS per trip | Arrays | Ratio | Arrays built |
|---|---:|---:|---:|---:|---:|
| `ais` | 100 | 0.251 | 0.038 | 6.7 | 18 |
| `ais` | 250 | 0.684 | 0.056 | 12.1 | 48 |
| `ais` | 500 | 1.340 | 0.078 | 17.5 | 62 |
| `ais` | 1000 | 2.687 | 0.116 | 24.0 | 91 |
| `ais` | 2000 | 6.714 | 0.251 | 26.7 | 264 |
| `ais` | 5000 | 18.974 | 0.722 | 26.3 | 804 |
| `ais` | 5439 | 20.504 | 0.782 | 26.5 | 862 |
| `stib` | 100 | 0.136 | 0.036 | 3.7 | 3 |
| `stib` | 250 | 0.318 | 0.039 | 8.1 | 6 |
| `stib` | 500 | 0.657 | 0.047 | 14.1 | 12 |
| `stib` | 1000 | 1.301 | 0.057 | 22.8 | 29 |
| `stib` | 2000 | 3.498 | 0.083 | 38.2 | 43 |
| `stib` | 5000 | 5.991 | 0.097 | 61.6 | 108 |
| `stib` | 23 875 | 30.930 | 0.228 | 137.3 | 511 |

A frame at 60 frames per second lasts 16.7 ms.
The coordinates of the two methods differ by at most 7.1e-15 degrees.

The times are those of an AMD Ryzen 9 5900HX under WSL 2, with MEOS of MobilityDB `61d4638b1ba` and PyMEOS-CFFI `65fb634` generated from the catalog of the same commit, Python 3.12 and NumPy 2.5.5.
