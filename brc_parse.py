#!/usr/bin/env python3
"""
BRC file parser for Car Scanner OBD-II app.

Reverse-engineered format:
  Header:
    - 1 byte length + "CARSCANNERRECORD" magic
    - uint32 LE version
    - length-prefixed strings: VIN, car name, protocol, adapter
  Session timestamp:
    - int64 LE .NET DateTime ticks (100ns since 0001-01-01)
  Records (sequential, each prefixed by a 4-byte marker):
    SENSOR_DEF (0x00D56190):
      4 marker + 4 sensor_id + 1+N full_name + 1+N short_name + 4 format_type
    DATA_POINT (0x01274350):
      4 marker + 8 timestamp_double(s) + 4 sensor_id + 8 value_double
    GPS_DATA (0x1F76FB5C):
      4 marker + 8 timestamp_double(s) + 8 latitude + 8 longitude
"""

import struct
import datetime
import csv
import sys
import os
import json
import argparse
from pathlib import Path

MARKER_SENSOR_DEF = b'\x90\x61\xd5\x00'
MARKER_DATA_POINT = b'\x50\x43\x27\x01'
MARKER_GPS_DATA   = b'\x5c\xfb\x76\x1f'

DOTNET_EPOCH = datetime.datetime(1, 1, 1)


def ticks_to_datetime(ticks):
    return DOTNET_EPOCH + datetime.timedelta(microseconds=ticks // 10)


def parse_header(data, pos):
    header = {}
    name_len = data[pos]; pos += 1
    header['magic'] = data[pos:pos+name_len].decode('ascii'); pos += name_len
    header['version'] = struct.unpack_from('<I', data, pos)[0]; pos += 4

    for field in ('vin', 'car_name', 'protocol', 'adapter'):
        slen = data[pos]; pos += 1
        header[field] = data[pos:pos+slen].decode('utf-8', errors='replace'); pos += slen

    ticks = struct.unpack_from('<q', data, pos)[0]; pos += 8
    header['session_start'] = ticks_to_datetime(ticks)

    return header, pos


def parse_brc(filepath):
    with open(filepath, 'rb') as f:
        data = f.read()

    header, pos = parse_header(data, 0)
    session_start = header['session_start']

    sensors = {}       # id -> {name, short_name, format_type}
    data_points = []   # [{time, sensor_id, value}, ...]
    gps_points = []    # [{time, lat, lon}, ...]

    while pos + 4 <= len(data):
        marker = data[pos:pos+4]

        if marker == MARKER_GPS_DATA:
            if pos + 28 > len(data):
                break
            ts = struct.unpack_from('<d', data, pos + 4)[0]
            lat = struct.unpack_from('<d', data, pos + 12)[0]
            lon = struct.unpack_from('<d', data, pos + 20)[0]
            gps_points.append({
                'time': session_start + datetime.timedelta(seconds=ts),
                'offset_s': ts,
                'lat': lat,
                'lon': lon,
            })
            pos += 28

        elif marker == MARKER_SENSOR_DEF:
            if pos + 9 > len(data):
                break
            sid = struct.unpack_from('<I', data, pos + 4)[0]
            nlen = data[pos + 8]
            if pos + 10 + nlen > len(data):
                break
            name = data[pos+9:pos+9+nlen].decode('utf-8', errors='replace')
            slen = data[pos+9+nlen]
            end = pos + 10 + nlen + slen + 4
            if end > len(data):
                break
            sname = data[pos+10+nlen:pos+10+nlen+slen].decode('utf-8', errors='replace')
            fmt = struct.unpack_from('<I', data, pos+10+nlen+slen)[0]
            sensors[sid] = {'name': name, 'short_name': sname, 'format_type': fmt}
            pos += 4 + 4 + 1 + nlen + 1 + slen + 4

        elif marker == MARKER_DATA_POINT:
            if pos + 24 > len(data):
                break
            ts = struct.unpack_from('<d', data, pos + 4)[0]
            sid = struct.unpack_from('<I', data, pos + 12)[0]
            val = struct.unpack_from('<d', data, pos + 16)[0]
            data_points.append({
                'time': session_start + datetime.timedelta(seconds=ts),
                'offset_s': ts,
                'sensor_id': sid,
                'value': val,
            })
            pos += 24

        else:
            # Unknown marker — skip byte and try to resync
            pos += 1

    return {
        'header': header,
        'sensors': sensors,
        'data_points': data_points,
        'gps_points': gps_points,
    }


def to_csv(parsed, output_path, forward_fill=True):
    """Write parsed BRC data to a CSV with all sensors, GPS, and forward-filling.

    When forward_fill=True (default), each row carries forward the last known
    value for every sensor and GPS coordinate, so the output is dense and
    suitable for analysis/plotting.  Columns that have never had a value yet
    remain empty.
    """
    session_start = parsed['header']['session_start']
    sensors = parsed['sensors']
    data_points = parsed['data_points']
    gps_points = parsed['gps_points']

    all_sensor_ids = sorted(sensors.keys())
    sensor_names = [sensors[sid]['name'] for sid in all_sensor_ids]

    # Collect all events by timestamp offset
    events = {}

    for dp in data_points:
        key = dp['offset_s']
        if key not in events:
            events[key] = {}
        events[key][dp['sensor_id']] = dp['value']

    for gp in gps_points:
        key = gp['offset_s']
        if key not in events:
            events[key] = {}
        events[key]['lat'] = gp['lat']
        events[key]['lon'] = gp['lon']

    sorted_times = sorted(events.keys())

    columns = ['datetime', 'time', 'elapsed_s'] + sensor_names + ['Latitude', 'Longitude']

    # State for forward-fill
    last = {}  # sensor_id -> value,  'lat' -> value,  'lon' -> value

    with open(output_path, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(columns)

        for ts in sorted_times:
            ev = events[ts]
            dt = session_start + datetime.timedelta(seconds=ts)
            dt_str = dt.strftime('%Y-%m-%d %H:%M:%S.') + f'{dt.microsecond // 1000:03d}'
            time_str = dt.strftime('%H:%M:%S.') + f'{dt.microsecond // 1000:03d}'

            # Update state with new values
            for sid in all_sensor_ids:
                if sid in ev:
                    last[sid] = ev[sid]
            if 'lat' in ev:
                last['lat'] = ev['lat']
                last['lon'] = ev['lon']

            row = [dt_str, time_str, round(ts, 4)]
            for sid in all_sensor_ids:
                if forward_fill:
                    row.append(last.get(sid, ''))
                else:
                    row.append(ev.get(sid, ''))
            row.append(last.get('lat', ''))
            row.append(last.get('lon', ''))

            writer.writerow(row)

    return len(sorted_times)


def to_geojson(parsed, output_path):
    """Write GPS track as GeoJSON for map visualization."""
    gps_points = parsed['gps_points']
    if not gps_points:
        print("  No GPS data in this file.")
        return 0

    session_start = parsed['header']['session_start']

    # Build LineString from GPS points
    coordinates = [[gp['lon'], gp['lat']] for gp in gps_points]

    # Also collect data points for altitude and speed if available
    sensors = parsed['sensors']
    alt_sid = None
    speed_sid = None
    for sid, info in sensors.items():
        if info['name'] == 'Altitude (GPS)':
            alt_sid = sid
        if info['name'] == 'Speed (GPS)':
            speed_sid = sid

    # Build point features with timestamps
    point_features = []
    for gp in gps_points:
        props = {
            'time': gp['time'].isoformat(),
            'offset_s': round(gp['offset_s'], 3),
        }
        point_features.append({
            'type': 'Feature',
            'geometry': {
                'type': 'Point',
                'coordinates': [gp['lon'], gp['lat']],
            },
            'properties': props,
        })

    # Build the track as a LineString
    track_feature = {
        'type': 'Feature',
        'geometry': {
            'type': 'LineString',
            'coordinates': coordinates,
        },
        'properties': {
            'session_start': session_start.isoformat(),
            'vin': parsed['header']['vin'],
            'car': parsed['header']['car_name'],
            'num_points': len(gps_points),
        },
    }

    geojson = {
        'type': 'FeatureCollection',
        'features': [track_feature] + point_features,
    }

    with open(output_path, 'w') as f:
        json.dump(geojson, f, indent=2)

    return len(gps_points)


def to_html_map(parsed_files, output_path):
    """Generate an HTML file with a Leaflet map showing all GPS tracks."""
    tracks = []
    for parsed in parsed_files:
        gps = parsed['gps_points']
        if not gps:
            continue
        coords = [[gp['lat'], gp['lon']] for gp in gps]
        start = parsed['header']['session_start']
        tracks.append({
            'coords': coords,
            'label': start.strftime('%Y-%m-%d %H:%M'),
            'start': start.isoformat(),
            'num_points': len(gps),
        })

    if not tracks:
        print("No GPS data found in any file.")
        return

    tracks_json = json.dumps(tracks)

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Car Scanner GPS Tracks</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>
  body {{ margin: 0; font-family: sans-serif; }}
  #map {{ height: 100vh; width: 100%; }}
  .legend {{
    background: white; padding: 10px; border-radius: 5px;
    box-shadow: 0 1px 5px rgba(0,0,0,.3); max-height: 50vh; overflow-y: auto;
  }}
  .legend h4 {{ margin: 0 0 8px 0; }}
  .legend-item {{ margin: 3px 0; font-size: 13px; cursor: pointer; }}
  .legend-item:hover {{ text-decoration: underline; }}
  .color-box {{
    display: inline-block; width: 14px; height: 14px;
    margin-right: 5px; vertical-align: middle; border-radius: 2px;
  }}
</style>
</head>
<body>
<div id="map"></div>
<script>
const tracks = {tracks_json};
const colors = [
  '#e6194b', '#3cb44b', '#4363d8', '#f58231', '#911eb4',
  '#42d4f4', '#f032e6', '#bfef45', '#fabed4', '#469990',
  '#dcbeff', '#9A6324', '#800000', '#aaffc3', '#808000',
  '#000075', '#a9a9a9', '#000000'
];

const map = L.map('map');
L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
  maxZoom: 19,
  attribution: '&copy; OpenStreetMap contributors'
}}).addTo(map);

const bounds = L.latLngBounds();
const layers = {{}};

tracks.forEach((track, i) => {{
  const color = colors[i % colors.length];
  const polyline = L.polyline(track.coords, {{
    color: color, weight: 4, opacity: 0.8
  }}).addTo(map);

  // Start marker
  if (track.coords.length > 0) {{
    L.circleMarker(track.coords[0], {{
      radius: 6, color: color, fillColor: color, fillOpacity: 1
    }}).bindPopup('<b>Start:</b> ' + track.label + '<br>Points: ' + track.num_points)
      .addTo(map);
    // End marker
    const last = track.coords[track.coords.length - 1];
    L.circleMarker(last, {{
      radius: 6, color: color, fillColor: '#fff', fillOpacity: 1, weight: 2
    }}).bindPopup('<b>End:</b> ' + track.label)
      .addTo(map);
  }}

  track.coords.forEach(c => bounds.extend(c));
  layers[track.label] = polyline;
}});

if (tracks.length > 0) {{
  map.fitBounds(bounds, {{ padding: [30, 30] }});
}}

// Legend
const legend = L.control({{ position: 'topright' }});
legend.onAdd = function() {{
  const div = L.DomUtil.create('div', 'legend');
  div.innerHTML = '<h4>Sessions (' + tracks.length + ')</h4>';
  tracks.forEach((track, i) => {{
    const color = colors[i % colors.length];
    div.innerHTML += '<div class="legend-item" onclick="map.fitBounds(layers[\\'' +
      track.label.replace("'", "\\\\'") + '\\'].getBounds(), {{padding:[30,30]}})">' +
      '<span class="color-box" style="background:' + color + '"></span>' +
      track.label + ' (' + track.num_points + ' pts)</div>';
  }});
  return div;
}};
legend.addTo(map);
</script>
</body>
</html>"""

    with open(output_path, 'w') as f:
        f.write(html)

    print(f"Map written to {output_path} with {len(tracks)} tracks")


def main():
    parser = argparse.ArgumentParser(description='Parse Car Scanner BRC files')
    parser.add_argument('input', nargs='+', help='BRC files or directory containing them')
    parser.add_argument('--csv', action='store_true', help='Export each file as CSV')
    parser.add_argument('--no-fill', action='store_true', help='Disable forward-filling in CSV (sparse output)')
    parser.add_argument('--geojson', action='store_true', help='Export each file as GeoJSON')
    parser.add_argument('--map', metavar='FILE', help='Generate HTML map with all GPS tracks')
    parser.add_argument('--info', action='store_true', help='Print file summary info')
    parser.add_argument('--outdir', default='.', help='Output directory (default: current)')
    args = parser.parse_args()

    # Collect input files
    brc_files = []
    for inp in args.input:
        p = Path(inp)
        if p.is_dir():
            brc_files.extend(sorted(p.glob('*.brc')))
        elif p.is_file() and p.suffix == '.brc':
            brc_files.append(p)
        else:
            print(f"Skipping: {inp}")

    if not brc_files:
        print("No BRC files found.")
        sys.exit(1)

    # Default to --info if no output format specified
    if not (args.csv or args.geojson or args.map):
        args.info = True

    os.makedirs(args.outdir, exist_ok=True)
    all_parsed = []

    for brc_file in brc_files:
        parsed = parse_brc(brc_file)
        all_parsed.append(parsed)

        h = parsed['header']
        n_dp = len(parsed['data_points'])
        n_gps = len(parsed['gps_points'])
        n_sensors = len(parsed['sensors'])

        if args.info:
            print(f"\n{'='*60}")
            print(f"File: {brc_file.name}")
            print(f"  Session:  {h['session_start']}")
            print(f"  VIN:      {h['vin']}")
            print(f"  Car:      {h['car_name']}")
            print(f"  Protocol: {h['protocol']}")
            print(f"  Adapter:  {h['adapter']}")
            print(f"  Sensors:  {n_sensors}")
            print(f"  Data pts: {n_dp}")
            print(f"  GPS pts:  {n_gps}")
            if n_gps > 0:
                lats = [g['lat'] for g in parsed['gps_points']]
                lons = [g['lon'] for g in parsed['gps_points']]
                print(f"  GPS bbox: lat [{min(lats):.6f}, {max(lats):.6f}]"
                      f"  lon [{min(lons):.6f}, {max(lons):.6f}]")
            if parsed['sensors']:
                print(f"  Sensor list:")
                for sid in sorted(parsed['sensors']):
                    s = parsed['sensors'][sid]
                    print(f"    [{sid:4d}] {s['name']}")

        if args.csv:
            out = Path(args.outdir) / (brc_file.stem + '.csv')
            rows = to_csv(parsed, out, forward_fill=not args.no_fill)
            print(f"  CSV: {out} ({rows} rows)")

        if args.geojson:
            out = Path(args.outdir) / (brc_file.stem + '.geojson')
            pts = to_geojson(parsed, out)
            if pts:
                print(f"  GeoJSON: {out} ({pts} points)")

    if args.map:
        to_html_map(all_parsed, args.map)


if __name__ == '__main__':
    main()
