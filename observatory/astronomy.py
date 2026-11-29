"""Small, dependency-free spherical-astronomy helpers.

Angles are in degrees.  Azimuth is measured clockwise from true north.
Right ascension is stored in degrees internally; the generated catalogue also
contains an ``ra_hours`` convenience field.
"""

import math


def normalize_degrees(angle):
    """Normalize an angle to the half-open interval [0, 360)."""
    value = math.fmod(angle, 360.0)
    if value < 0.0:
        value += 360.0
    return 0.0 if abs(value) < 1e-15 else value


def wrap_degrees_signed(angle):
    """Wrap an angle to [-180, 180)."""
    value = normalize_degrees(angle + 180.0) - 180.0
    return 0.0 if abs(value) < 1e-15 else value


def shortest_angle_difference(target, reference):
    """Return the signed shortest rotation from reference to target."""
    return wrap_degrees_signed(target - reference)


def format_minute(minute):
    """Format minutes after local midnight as HH:MM.

    Values outside [0, 1440) are kept readable with a day marker, which is
    useful for late-night schedules although the generated scenario stays
    within one civil day.
    """
    rounded = int(round(minute))
    day, minute_of_day = divmod(rounded, 1440)
    hour, minute_part = divmod(minute_of_day, 60)
    suffix = "" if day == 0 else " (+{}d)".format(day)
    return "{:02d}:{:02d}{}".format(hour, minute_part, suffix)


def julian_day(year, month, day, hour_utc=0.0):
    """Julian day for a Gregorian calendar date and fractional UTC hour."""
    year_i = int(year)
    month_i = int(month)
    day_value = float(day) + float(hour_utc) / 24.0
    if month_i <= 2:
        year_i -= 1
        month_i += 12
    century = year_i // 100
    correction = 2 - century + century // 4
    return (
        math.floor(365.25 * (year_i + 4716))
        + math.floor(30.6001 * (month_i + 1))
        + day_value
        + correction
        - 1524.5
    )


def julian_day_from_local(date_text, local_minute, utc_offset_hours=8.0):
    """Convert a local civil date/minute to a Julian day in UTC."""
    year_text, month_text, day_text = date_text.split("-")
    local_hours = float(local_minute) / 60.0
    utc_hours = local_hours - float(utc_offset_hours)
    return julian_day(
        int(year_text),
        int(month_text),
        int(day_text),
        utc_hours,
    )


def gmst_degrees(jd):
    """Greenwich mean sidereal time in degrees (IAU 1982 approximation)."""
    days = jd - 2451545.0
    centuries = days / 36525.0
    gmst = (
        280.46061837
        + 360.98564736629 * days
        + 0.000387933 * centuries * centuries
        - centuries * centuries * centuries / 38710000.0
    )
    return normalize_degrees(gmst)


def local_sidereal_time_degrees(
    date_text,
    local_minute,
    longitude_deg,
    utc_offset_hours=8.0,
):
    """Local apparent sidereal time approximated by local mean sidereal time."""
    jd = julian_day_from_local(date_text, local_minute, utc_offset_hours)
    return normalize_degrees(gmst_degrees(jd) + float(longitude_deg))


def visibility_threshold_deg(magnitude):
    """Minimum altitude required by the generated visibility model.

    Fainter objects need to be higher above the horizon.  The cap keeps the
    model usable for very faint catalogue entries.
    """
    return min(80.0, max(5.0, 10.0 + 3.0 * float(magnitude)))


def horizontal_from_equatorial(ra_deg, dec_deg, latitude_deg, lst_deg):
    """Convert equatorial RA/Dec to altitude/azimuth."""
    ra = math.radians(float(ra_deg))
    dec = math.radians(float(dec_deg))
    latitude = math.radians(float(latitude_deg))
    hour_angle = math.radians(normalize_degrees(float(lst_deg) - float(ra_deg)))

    sin_altitude = (
        math.sin(dec) * math.sin(latitude)
        + math.cos(dec) * math.cos(latitude) * math.cos(hour_angle)
    )
    sin_altitude = max(-1.0, min(1.0, sin_altitude))
    altitude = math.degrees(math.asin(sin_altitude))

    azimuth = math.degrees(
        math.atan2(
            -math.cos(dec) * math.sin(hour_angle),
            math.sin(dec) * math.cos(latitude)
            - math.cos(dec) * math.sin(latitude) * math.cos(hour_angle),
        )
    )
    return altitude, normalize_degrees(azimuth)


def equatorial_from_horizontal(altitude_deg, azimuth_deg, latitude_deg, lst_deg):
    """Convert altitude/azimuth to equatorial RA/Dec.

    The inverse is used by the deterministic sample generator so that the
    generated catalogue has an auditable physical meaning.
    """
    altitude = math.radians(float(altitude_deg))
    azimuth = math.radians(float(azimuth_deg))
    latitude = math.radians(float(latitude_deg))

    sin_dec = (
        math.sin(altitude) * math.sin(latitude)
        + math.cos(altitude) * math.cos(latitude) * math.cos(azimuth)
    )
    sin_dec = max(-1.0, min(1.0, sin_dec))
    dec = math.asin(sin_dec)

    hour_angle = math.atan2(
        -math.sin(azimuth) * math.cos(altitude),
        math.sin(altitude) * math.cos(latitude)
        - math.cos(altitude) * math.sin(latitude) * math.cos(azimuth),
    )
    ra = normalize_degrees(float(lst_deg) - math.degrees(hour_angle))
    return ra, math.degrees(dec)
