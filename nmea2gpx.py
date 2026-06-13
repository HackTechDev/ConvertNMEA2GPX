#!/usr/bin/env python3
"""Convert NMEA 0183 GPS log to GPX format.

Uses GPGGA sentences for position/altitude and GPRMC for date.
Only trackpoints with a valid fix (quality >= 1) are included.
"""

import sys
import re
from datetime import datetime, timezone
from pathlib import Path


def nmea_coord_to_decimal(value: str, hemisphere: str) -> float:
    """Convert NMEA DDMM.MMMM or DDDMM.MMMM to decimal degrees."""
    dot = value.index(".")
    deg = int(value[: dot - 2])
    minutes = float(value[dot - 2 :])
    decimal = deg + minutes / 60.0
    if hemisphere in ("S", "W"):
        decimal = -decimal
    return decimal


def verify_checksum(sentence: str) -> bool:
    """Return True if NMEA checksum is valid (or absent)."""
    if "*" not in sentence:
        return True
    data, checksum = sentence.rsplit("*", 1)
    data = data.lstrip("$")
    computed = 0
    for ch in data:
        computed ^= ord(ch)
    try:
        return computed == int(checksum[:2], 16)
    except ValueError:
        return False


def parse_nmea_file(path: Path):
    """Yield (datetime_utc, lat, lon, alt, hdop, num_sats) for valid GPGGA fixes."""
    current_date = None  # (day, month, year) from GPRMC

    with open(path, "r", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()

            # Strip optional leading line-number prefix (e.g. "267\t$GPGGA,...")
            if line and line[0].isdigit():
                parts = line.split("\t", 1)
                if len(parts) == 2:
                    line = parts[1]
                else:
                    # Try splitting on first space
                    parts = line.split(None, 1)
                    if len(parts) == 2 and parts[1].startswith("$"):
                        line = parts[1]

            if not line.startswith("$"):
                continue

            # Strip checksum for field splitting
            sentence = line.lstrip("$")
            sentence_clean = sentence.split("*")[0]
            fields = sentence_clean.split(",")

            if not fields:
                continue

            tag = fields[0]

            # ---- GPRMC: extract date ----
            if tag == "GPRMC" and len(fields) >= 10:
                date_str = fields[9]
                if len(date_str) == 6:
                    try:
                        day = int(date_str[0:2])
                        month = int(date_str[2:4])
                        year = 2000 + int(date_str[4:6])
                        current_date = (day, month, year)
                    except ValueError:
                        pass

            # ---- GPGGA: extract position ----
            elif tag == "GPGGA" and len(fields) >= 10:
                try:
                    fix_quality = int(fields[6]) if fields[6] else 0
                except ValueError:
                    fix_quality = 0

                if fix_quality == 0:
                    continue

                time_str = fields[1]  # HHMMSS.ss
                lat_raw = fields[2]
                lat_hem = fields[3]
                lon_raw = fields[4]
                lon_hem = fields[5]
                num_sats = fields[7]
                hdop = fields[8]
                alt = fields[9]

                if not lat_raw or not lon_raw:
                    continue

                try:
                    lat = nmea_coord_to_decimal(lat_raw, lat_hem)
                    lon = nmea_coord_to_decimal(lon_raw, lon_hem)
                    alt_f = float(alt) if alt else None
                    hdop_f = float(hdop) if hdop else None
                    sats_i = int(num_sats) if num_sats else None
                except (ValueError, IndexError):
                    continue

                # Build UTC datetime
                dt = None
                if len(time_str) >= 6:
                    try:
                        hh = int(time_str[0:2])
                        mm = int(time_str[2:4])
                        ss_full = float(time_str[4:])
                        ss = int(ss_full)
                        us = int(round((ss_full - ss) * 1_000_000))
                        if current_date:
                            d, mo, y = current_date
                            dt = datetime(y, mo, d, hh, mm, ss, us, tzinfo=timezone.utc)
                        else:
                            # No date yet — use epoch date as placeholder
                            dt = datetime(1970, 1, 1, hh, mm, ss, us, tzinfo=timezone.utc)
                    except ValueError:
                        pass

                yield dt, lat, lon, alt_f, hdop_f, sats_i


def to_gpx(points, track_name: str = "GPS Track") -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="nmea2gpx"',
        '     xmlns="http://www.topografix.com/GPX/1/1"',
        '     xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"',
        '     xsi:schemaLocation="http://www.topografix.com/GPX/1/1'
        " http://www.topografix.com/GPX/1/1/gpx.xsd\">",
        "  <trk>",
        f"    <name>{track_name}</name>",
        "    <trkseg>",
    ]

    count = 0
    for dt, lat, lon, alt, hdop, sats in points:
        trkpt = f'      <trkpt lat="{lat:.7f}" lon="{lon:.7f}">'
        lines.append(trkpt)
        if alt is not None:
            lines.append(f"        <ele>{alt:.1f}</ele>")
        if dt is not None:
            lines.append(f"        <time>{dt.strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3]}Z</time>")
        if sats is not None or hdop is not None:
            lines.append("        <extensions>")
            if sats is not None:
                lines.append(f"          <sat>{sats}</sat>")
            if hdop is not None:
                lines.append(f"          <hdop>{hdop:.2f}</hdop>")
            lines.append("        </extensions>")
        lines.append("      </trkpt>")
        count += 1

    lines += [
        "    </trkseg>",
        "  </trk>",
        "</gpx>",
    ]
    return "\n".join(lines), count


def main():
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} <input.txt> [output.gpx]")
        sys.exit(1)

    input_path = Path(sys.argv[1])
    if not input_path.exists():
        print(f"Error: file not found: {input_path}", file=sys.stderr)
        sys.exit(1)

    output_path = Path(sys.argv[2]) if len(sys.argv) >= 3 else input_path.with_suffix(".gpx")
    track_name = input_path.stem

    print(f"Parsing {input_path} ...", file=sys.stderr)
    points = list(parse_nmea_file(input_path))

    gpx_content, count = to_gpx(iter(points), track_name)

    output_path.write_text(gpx_content, encoding="utf-8")
    print(f"Written {count} trackpoints to {output_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
