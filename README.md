# brc_parse — Car Scanner BRC File Parser

Parser for `.brc` files produced by the [Car Scanner](https://www.carscanner.info/) OBD-II app. The BRC format is an undocumented binary format that stores significantly more data than the app's built-in CSV export.

## Why

The app's CSV export omits many OBD-II sensors and provides GPS coordinates only at OBD sample times. Parsing the BRC directly gives you:

- **All recorded sensors** (62 unique OBD-II PIDs observed, vs ~28 in a typical CSV export) including throttle position, intake air temperature, barometric pressure, catalyst temperature, pedal positions, EGR data, fuel level, and more.
- **Raw GPS coordinates** at the GPS receiver's native sample rate, not just forward-filled onto OBD rows.
- **GPS altitude** (the app's CSV column for altitude is always empty; the BRC stores it as sensor ID 816).
- **Full datetime timestamps** and elapsed-seconds offsets for each data point.

## BRC Format (Reverse-Engineered)

```
Header
  1 byte length + "CARSCANNERRECORD" magic
  uint32 LE           version (observed: 2)
  len-prefixed str    VIN
  len-prefixed str    car name
  len-prefixed str    OBD protocol
  len-prefixed str    adapter ID

Session Timestamp
  int64 LE            .NET DateTime ticks (100 ns intervals since 0001-01-01)

Records (sequential, each prefixed by a 4-byte marker)

  SENSOR_DEF  marker 0x00D56190
    uint32     sensor_id
    len+str    full sensor name
    len+str    short display name
    uint32     format/unit type

  DATA_POINT  marker 0x01274350
    float64    timestamp (seconds since session start)
    uint32     sensor_id
    float64    value

  GPS_DATA    marker 0x1F76FB5C
    float64    timestamp (seconds since session start)
    float64    latitude  (decimal degrees, WGS 84)
    float64    longitude (decimal degrees, WGS 84)
```

All multi-byte integers are little-endian. Strings are length-prefixed with a single byte.

## Usage

```
python3 brc_parse.py [OPTIONS] <input ...>
```

`<input>` can be one or more `.brc` files or a directory containing them.

### Show session info

```bash
python3 brc_parse.py data/
```

Prints session metadata, sensor list, data point counts, and GPS bounding box for each file.

### Export CSV

```bash
python3 brc_parse.py data/ --csv --outdir output/
```

Produces one `.csv` per BRC file with columns:

| Column | Description |
|--------|-------------|
| `datetime` | Full ISO timestamp (`YYYY-MM-DD HH:MM:SS.mmm`) |
| `time` | Time of day (`HH:MM:SS.mmm`) |
| `elapsed_s` | Seconds since session start |
| *(sensor columns)* | One column per sensor recorded in that session |
| `Latitude` | GPS latitude (WGS 84) |
| `Longitude` | GPS longitude (WGS 84) |

By default, sensor values are **forward-filled** so every row carries the latest known value for all sensors. Use `--no-fill` for sparse output (only the sensor that changed on that row has a value).

### Generate HTML map

```bash
python3 brc_parse.py data/ --map map.html
```

Creates a self-contained HTML file using Leaflet/OpenStreetMap with all GPS tracks overlaid, color-coded by session, with start/end markers and a clickable legend.

### Export GeoJSON

```bash
python3 brc_parse.py data/ --geojson --outdir output/
```

One `.geojson` per file with a `LineString` track feature and individual `Point` features. Compatible with geojson.io, QGIS, and other GIS tools.

### All at once

```bash
python3 brc_parse.py data/ --csv --geojson --map map.html --outdir output/
```

### Options

| Flag | Description |
|------|-------------|
| `--csv` | Export each file as CSV |
| `--no-fill` | Disable forward-filling in CSV output |
| `--geojson` | Export each file as GeoJSON |
| `--map FILE` | Generate HTML map with all GPS tracks |
| `--info` | Print file summary (default when no export flags given) |
| `--outdir DIR` | Output directory (default: current directory) |

## Known Sensor IDs

IDs observed across 18 recording sessions on a Honda HR-V:

| ID | Sensor |
|----|--------|
| 0 | OBD Module Voltage |
| 4 | Calculated engine load value |
| 5 | Engine coolant temperature |
| 6 | Short term fuel % trim - Bank 1 |
| 11 | Intake manifold absolute pressure |
| 12 | Engine RPM |
| 13 | Vehicle speed |
| 14 | Timing advance |
| 15 | Intake air temperature |
| 16 | MAF air flow rate |
| 17 | Throttle position |
| 22 | Oxygen sensor 2 Bank 1 Voltage |
| 23 | Oxygen sensor 2 Bank 1 Short term fuel trim |
| 41 | Distance traveled with MIL on |
| 60 | Commanded EGR duty |
| 61 | EGR error |
| 62 | Commanded evaporative purge |
| 63 | Fuel level input (V) |
| 64 | # warm-ups since codes cleared |
| 65 | Distance traveled since codes cleared |
| 67 | Barometric pressure |
| 68 | Oxygen sensor 1 Wide Range Current (mA) |
| 69 | Oxygen sensor 1 Wide Range Equivalence ratio |
| 84 | Catalyst temperature Bank 1 Sensor 1 |
| 90 | Control module voltage |
| 91 | Absolute load value |
| 92 | Fuel/Air commanded equivalence ratio |
| 93 | Relative throttle position |
| 95 | Absolute throttle position B |
| 97 | Absolute pedal position D |
| 98 | Absolute pedal position E |
| 100 | Commanded throttle actuator |
| 107 | Ethanol fuel percent |
| 229 | Fuel economizer |
| 230 | Calculated instant fuel rate |
| 231 | Calculated instant fuel consumption |
| 232 | Fuel used |
| 233 | Average speed |
| 234 | Average fuel consumption |
| 235 | Distance travelled |
| 236 | Vehicle acceleration |
| 237 | Calculated boost |
| 238 | Instant engine power (fuel-based) |
| 240 | Instant engine torque (fuel-based) |
| 241 | Speed (GPS) |
| 543 | Average speed (GPS) |
| 630 | Distance travelled (total) |
| 631 | Fuel used (total) |
| 632 | Average fuel consumption (total) |
| 633 | Fuel used price |
| 634 | Fuel used price (total) |
| 635 | Distance to empty |
| 804 | Average fuel consumption 10 sec |
| 806 | Fuel level input (%) |
| 807 | Power from MAF |
| 816 | Altitude (GPS) |
| 900 | Engine RPM x1000 |
| 901 | Free space in fuel tank |
| 913 | Distance travelled (Today) |
| 914 | Fuel used (Today) |
| 915 | Fuel used price (Today) |
| 916 | Average fuel consumption (Today) |
| 917 | Distance travelled (Week) |
| 918 | Fuel used (Week) |
| 919 | Fuel used price (Week) |
| 920 | Average fuel consumption (Week) |

Sensor availability varies per session depending on which PIDs the ECU supports and which the app was configured to poll.

## Requirements

Python 3.8+. No external dependencies (uses only the standard library).
