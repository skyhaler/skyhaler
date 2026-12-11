# Study-area boundaries

`bucharest.geojson` is the Bucharest study-area boundary. Sector boundaries are not committed by
default; export them privately as `processing/aoi/sectors.geojson` (also ignored) after checking the
result.

Source: **OpenStreetMap contributors, ODbL 1.0**. Download date: **YYYY-MM-DD (fill in locally)**.
Keep this attribution on every map, figure or slide derived from these boundaries.

Run the following query in [Overpass Turbo](https://overpass-turbo.eu/) and export GeoJSON:

```overpass
[out:json][timeout:60];
rel(377733);map_to_area->.b;
rel(area.b)["boundary"="administrative"]["name"~"^Sector"];
out geom;
```

This query is untested. Check that the export contains exactly six sector polygons and adjust the
name filter if necessary. The loader ignores non-polygonal Overpass label nodes but rejects missing
or duplicate sector names. Do not commit `sectors.geojson` unless the team explicitly agrees to
track this ODbL data with attribution.
