# 0009 Satellite view: the cadastre agency's public images (2026-12-26)

Supersedes the "no satellite layer" part of 0008.

**Decision.** A "Satelit" / "Hartă" button on both maps (Dima's request). Off by default; the last choice is remembered
in the browser (localStorage). Source: "Moldova Satellite Orthophoto", a public WMS without a key, owned by Agenția
Geodezie, Cartografie și Cadastru and listed in the national geoportal (geoportalinds.gov.md, record
646c6c0a-a39d-44cc-8cba-72781971925a). Images taken January 2025 to April 2026. Cars are visible in the centre of
Chișinău, field edges in the villages (looked at one spot of each, 2026-12-26).

- Only the browser requests it, and only while the view is on, so the agency's server then sees the IP and the area.
- The server renders each image on request, so the map asks for few, large (512 px) ones and none while moving.
- **Known limits**: the geoportal record states no licence terms and no guarantee that the server stays up. Personal,
  attributed viewing only: no bulk download, no copies kept. When it fails, the map says so and the pins stay.
  `MAP_SAT_URL` / `MAP_SAT_LAYER` point to another WMS; empty removes the button.

**Alternatives.** Esri World Imagery: works without a key, but its developer pages ask for one and terms for keyless use
are unclear. Mapbox, MapTiler, Google: an account and key. The agency's 2016-2021 aerial photos: older.
