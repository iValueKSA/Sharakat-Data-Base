# Saudi Arabia national outline: SOURCE

- File: `saudi-arabia-national.geojson` (derived; display only)
- Dataset: Natural Earth 1:10m Admin 0 Countries, Saudi Arabia point-of-view variant
  (`ne_10m_admin_0_countries_sau`), version 5.1.1
- Official source used: Natural Earth release files in the official GitHub repository
  https://github.com/nvkelso/natural-earth-vector (folder `10m_cultural`, master branch).
  Downloads: `https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/10m_cultural/ne_10m_admin_0_countries_sau.{shp,shx,dbf,prj,VERSION.txt,README.html}`
- Downloaded: 2026-12-05 (UTC). Raw files kept outside the repository.
- Raw SHA-256 checksums:
  - ne_10m_admin_0_countries_sau.shp  8d6d07c127968afcb21a943c9ff394a120b6dbd1fdba0b0e67238ae8083692bd
  - ne_10m_admin_0_countries_sau.shx  67d9caa2b87e4d362bbd95d33604634e2057eb9749d1b48183a5bd3101929b3f
  - ne_10m_admin_0_countries_sau.dbf  cb9a062ae4dcedf037c12009ef5ec6d5b6c2a2902aefb4bbb7e046e47d743cc5
  - ne_10m_admin_0_countries_sau.prj  a02a27b1d1982c8516d83398e85a3c8b1aef1713c13ef4d84d7bde17430c07c4
- Licence: public domain (Natural Earth terms of use: https://www.naturalearthdata.com/about/terms-of-use/).
  Credit given anyway: "Natural Earth".
- Boundary convention: Natural Earth shows de facto boundaries by default; the Saudi
  point-of-view variant shows the boundaries according to Saudi Arabia's view (de jure).
- Simplification: Douglas-Peucker, tolerance 0.01 degrees (about 1.1 km). Largest
  deviation of any removed vertex from the simplified outline: 0.00998 degrees.
  Vertices: 2,414 before, 698 after. Ring count kept: 13.
- Not used: GASGI (الهيئة العامة للمساحة) open data. Its website did not respond from the
  build machine and no open national boundary download was found, so the step-0 fallback applies.
- Region (admin-1) lines: omitted. Not downloaded.
- Hand-drawn or traced boundaries: none.

## Derived files (SHA-256)
- saudi-arabia-national.geojson: 859794f36efd8cc1bd56fb1f138f20eaf7393a9a54eb5af55d6c9f23dc4e8dd8
- Derived from the Natural Earth raw files above with `ne_sau_to_geojson.py` (Douglas-Peucker, 0.01 degrees).

## Alignment with the Al-Ahsa governorate outline (checked 2026-12-05, read-only)
- Outline: app/static/geo/alahsa-governorate.geojson (geoBoundaries gbOpen SAU ADM2, SHA-256
  9cd3c69e22c7546fbb8f8a2727be121f7ee49fa686ebda86c41aa5d11487f982). It has 6,196 vertices.
- Point-in-polygon test of every governorate vertex against the full-resolution Natural Earth Saudi polygon
  (not the simplified one): 2,121 of 6,196 vertices fall outside it. The largest distance is 2.27 km.
- The outside vertices lie on the Gulf coast near lon 50.14 to 50.27, lat 25.60 to 25.77. They are small coastal
  lobes: a coastline difference between the two sources, not a protrusion. No thin spike of 3 km or more was found.
- Area inside Saudi territory is not in question: the governorate reaches far south into the Rub al-Khali, and that
  is legitimate extent.
- Evidence (outside the repository): map-national-2026-12-05\boundary-check.json, boundary-overlay.png and
  boundary-overlay-zoom.png.
- No change was made to either file.
