# API of the tools page

## `GET /v1/servers`

The Servers tool (`web/src/tools/servers-data.js`) reads it; `gateway/worlds.py` answers.

No token, no pass, no parameter. Answer `200`, `application/json`:

```json
{"worlds": [
  {"name": "Moonsea", "region": "EU", "online": true,  "checked_at": "2026-12-25T10:00:00Z"},
  {"name": "Thrane",  "region": "US", "online": null,  "checked_at": null}
]}
```

| Field | |
|---|---|
| `name` | world name, without the region tag |
| `region` | `"US"`, `"EU"` or `""` |
| `online` | `true`, `false`, or `null` when the server could not tell. A failed check is `null`, never `false` |
| `checked_at` | UTC, ISO 8601, when the world was last asked; `null` if never |

Worlds in the order to show them, 100 at most. The page shows as unknown any reading older than 15 minutes. When the game has not
answered lately the route says 503 `busy`. Any status code but 200, or a body without a `worlds` list, reads as "no answer". The page calls it like the
rest of the API (`apiBase` of `web/config/site.json`; the staging token is sent when set).

## How the server learns it

Two addresses the game's launcher reads, asked with a user agent that names the site. The reading follows yourddo (MIT, `src/shared/serverStatus`).

1. World list: `https://gls.ddo.com/GLS.DataCenterServer/Datacenters.xml`, the worlds of the `DatacenterStruct` whose `KeyName` is `DDO`. The ones
   tagged `[Old]` are left out; on 2026-12-25 that leaves Cormyr, Moonsea, Shadowdale and Thrane. Only the `s` value of `StatusServerUrl` is used:
   the address itself is fixed in the code.
2. One world: `https://gls.ddo.com/GLS.DataCenterServer/StatusServer.aspx?s=<that value>`. A world counts as open when at least three of the player
   roles are listed in `allow_billing_role`. This is an inference from who may log in, not a published state.

- A round (one request per world, plus the list once a day) starts only when a visitor asks and the last one is two minutes old: nobody on the page, no
  request to the game. One round at a time, no retry before the next.
- 5 s timeout, no redirect followed, 256 KB at most. A failure sets `online: null` for that world. The list of before is kept when a new one fails.
- A visitor waits 6 s at most, and only when there is no reading of the last 15 minutes.
- Daybreak's terms neither allow nor forbid reading these addresses (checked 2026-12-25); the owner decided to build it the same day. To stop it, take
  the route out of `ROUTES` in `gateway/server.py`: the page then says the service does not answer.
