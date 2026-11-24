# History rewrite — 2026-11-25

## Why

The public GitHub repository's history contained data that must not be
public: database dumps, SQLite databases, validation data exports,
downloaded third-party pages, vendored caches and Taadeen public GIS data
with no written reuse terms. The history was rewritten locally with
`git filter-repo` in two runs on 2026-11-25 to remove that data from every
commit on every branch. Credential rotation is a separate decision.

Every commit SHA changed. Anyone with an older clone must re-clone; do not
pull, merge or rebase old history into the rewritten branches.

## What was removed (categories only)

- Database dumps and backups (`*.dump`, `*.backup`, `*.bak`), including
  `data-share/` dumps and portable `transfer/` packages
- SQLite databases (`*.db`, `*.sqlite`, `*.sqlite3`)
- Vendored tool caches and packages (`.cache/`, `.local/`)
- Scratch and generated working files (`tmp/`, `transfer/`)
- Validation data exports under `docs/validation/` (`*.xlsx`, `*.csv`,
  `*.jsonl`, `*.log`, `*.sql`), except the approved FURAS-75 alias register
- 68 large validation evidence JSON files (over 1 MB each)
- Root-level duplicate-audit JSON and a downloaded news page
- Downloaded third-party source pages and JS bundles
- Release SQL drafts (`release/**/*.sql`)
- Log files (`*.log`)
- Taadeen public GIS data (region and governorate GeoJSON, captured
  service CRS metadata)

Kept on purpose: `data-share/README.md`, the FURAS-75 approved alias
register, the FURAS national durable capture manifest (read by tests), the
hero videos, and the geoBoundaries Al-Ahsa boundary
(`app/static/geo/alahsa-governorate.geojson`, attribution in
`app/static/geo/README.md`).

Removed data is preserved only in local, non-uploaded backups.

## Branch tips

| Branch | Original | Final |
|---|---|---|
| `main` | `b48438f4e1ded91549562f812634c3e77886deee` | `81b800cbc466542e3c87dae97fa6774d13490d36` |
| `chore/native-dev-hardening` | `bb90af83c5f07960c3749bef56b8f563e7cb4450` | `5ad554e3e64b213b6468b2312dd3b3dc91dba899` |
| `feature/booklet-coverage-phase1` | `ca90f5e293430e38616e432dd9120daa544e98ef` | `1e9a7c4ed93c7eac4fa07503c229a7f71621a009` |
| `feature/booklet-coverage-phase1b` | `7b1d502e20b5995a28ff65cc78079381d6965e57` | `5d6b0cd57a90e9b666e177f6a90e6e816129428a` |
| `feature/baseline-reestablish` | `6073fe26f9b044fc0f2fb9f1cf51d95a980f0a67` | `4de8b4115e7472b36cc5ce3d952ea580eb4c4f78` |
| `chore/repo-hygiene` | `8c94f53e2ca4cf5fbd10951c2f678f3927d19e80` | `d62f97b680e1a696954d69c4ba86ff544e4663fa` |

`chore/repo-hygiene` was extended during the rewrite work; its original tip
above is the last commit made before the second run.

## Commit map (original → final)

Original SHAs are the commits as they existed before the first run (and,
for the last two hygiene commits, as first created locally). "After run 1"
is the intermediate SHA between the two runs. Use the final SHA.

| # | Date | Original SHA | After run 1 | Final SHA | Subject |
|---|---|---|---|---|---|
| 1 | 2026-11-05 | `a5763be8a373d5c90cc8aef189d8509b89e4725f` | `7b2656343348ada6321e69b3035d082800ff1790` | `7b2656343348ada6321e69b3035d082800ff1790` | Create text.txt |
| 2 | 2026-11-05 | `40e7ddd1dcf2e75ec20559dae9e9caff348c7ca3` | `50d163207f72db1435a6f1c1e34289270706e020` | `50d163207f72db1435a6f1c1e34289270706e020` | v1 |
| 3 | 2026-11-05 | `71463ae512a92d7b47159bbcbafe51d006be78e9` | `d5e3c65c6a42f0680d2a9ffb121711a698d32d23` | `d5e3c65c6a42f0680d2a9ffb121711a698d32d23` | Delete line from text.txt |
| 4 | 2026-11-05 | `0e011ca5c7f4de1093788d28f4cb9edff81cd598` | `c261f0f4e7b2f6e1b4d001a4ebfd50b8b1ab7225` | `7b427281c0c0e1a9857bb11de0351833a979cf32` | Beta v |
| 5 | 2026-11-15 | `80680e241b6cb931b39dc5be99de6a2d04651ff6` | `e13129eb09b5d19face62dab3d8c28e607d1f17d` | `63aa08f6fbe8f697d1d195a5b33420ddad6b8d88` | v2 |
| 6 | 2026-11-15 | `4c4515ee0e1bb78a6649c134e6dea7f29afa51b9` | `1620f3c9a5d5a1ba47e95b37f39ebac3eeae7e42` | `e0f4ab90b951a01289d75d8bb6e580136a64cd29` | Merge pull request #1 from yazan01/main |
| 7 | 2026-11-17 | `4be09c5d876132428e83f1e7cfc0a031e1bf2b88` | `2335d6e9e2310a1bf129f414940d9015b28a119b` | `35dc5704523ce13495c2aed94099cfd7316e2359` | 15/11/2026 v |
| 8 | 2026-11-18 | `6b4bb753e6e40b836b08d3457f5b22a1d97d7809` | `1f18b989b1b51ab7dd7f2eb89570f2783d166936` | `10e5bb0cbea8e368bd7479ba014502de0a1c849c` | 18/11/2026 V |
| 9 | 2026-11-22 | `4aac627d3146bd39cf8bf36123fe43baa4ba9563` | `75ab4b45b7b2c42d53f78a1ccde8852c1cbef3c4` | `dc22016a10106f7aa55acf245a3e130818fd1ef5` | restructure application architecture |
| 10 | 2026-11-22 | `841f9e2e874afad567d7af8a0b0add715518286d` | `5e6da6f78291e785f7c40e9d3baaa86b9cc0837f` | `b6d4e11eea1de12648bd62e543feb8ada326aea4` | restructure application architecture 2 |
| 11 | 2026-11-22 | `e1536a5b5c20e350845af13678b0bced81c86a07` | `5449a1ba40ced2a3c3a5bdeb2fefbe60b2adcc72` | `5821cd4713e0d90afec2608d461deeefe0ccff27` | restructure application architecture 3 |
| 12 | 2026-11-23 | `b48438f4e1ded91549562f812634c3e77886deee` | `e9775b74611362f613f3f8bde9ffc0167d0ded0a` | `81b800cbc466542e3c87dae97fa6774d13490d36` | restructure application architecture 4 |
| 13 | 2026-11-23 | `fa933ab501008bfe67a075b19352845b5620dfc4` | `6aacfeefac8eeb8f8278815ff4f584a47c821d72` | `13a0adffcb072326dfad16b2e5fe81a2000cf6b7` | docs: add new-workstation baseline and feature parity audit reports |
| 14 | 2026-11-23 | `de4ac0977508684869cfed88762d765f85d51356` | `e280995ad4c4114409a0fcbbc16adc710e264b8c` | `1ec398a1d4a32ffe7347babc32fd7e8a7e1f7798` | feat(runtime): dev start mode, Garnet secret off argv, frontend no-cache parity |
| 15 | 2026-11-23 | `bb90af83c5f07960c3749bef56b8f563e7cb4450` | `dca1122290d3d911369fc0861c5d046e94227124` | `5ad554e3e64b213b6468b2312dd3b3dc91dba899` | docs: add native dev hardening report |
| 16 | 2026-11-23 | `c208232a58a9d553d90b487f74847dae32a0dc3d` | `2df404731ac8d98afb5f7ae29d3474eefe159940` | `0a77f9818d8ee397ec124e7c4329f1862c8712c3` | feat: booklet coverage phase 1 - access levels, strict auto-publication, refresh, runner, UI |
| 17 | 2026-11-23 | `ca90f5e293430e38616e432dd9120daa544e98ef` | `aa9b197e48e3068af7fc29ab6b92e096a1d03762` | `1e9a7c4ed93c7eac4fa07503c229a7f71621a009` | docs: booklet coverage phase 1 dev validation report and per-opportunity CSV |
| 18 | 2026-11-24 | `162b733bc97034f18daed9c7882266b84c139451` | `8d6fe09a86aadedad95e3d6fbb6fd8a4b822d83b` | `2835c162287fde0bd78b9593b21ea388941d0745` | build: pin pypdf 7.1.1 for booklet first-page text check |
| 19 | 2026-11-24 | `5516942f04490ff44f8622529e627ac18848533d` | `22271ac5d7c2646870dc9d27a5bb4434c7a62b69` | `e820b8c9f73b2edd6bb072fe0929d338de037e49` | feat(documents): booklet phase 1b composite evidence, contracts, supersession |
| 20 | 2026-11-24 | `45efd8979011be5c88dc3f443bf56fd92834f0e6` | `e4d60fad7a347441ba6a6ff42b43f78bc33abd89` | `6319ee0954cca13cc11fcb6892209c2ea900e316` | fix(documents): flag published-document changes only for the same identity |
| 21 | 2026-11-24 | `ddf93bec73e1e9473dfa435946434c28b4ae20b9` | `f8b87179e349b4410e30fffbffdfdc2efb708a14` | `3b1b933af52e41b86d0cdb356a1165424aa77cb9` | test(documents): expect migration head 0030 after the phase 1b supersession revision |
| 22 | 2026-11-24 | `9cabd02448935b798e4fcfcc0f2d9242de5dda6a` | `5321f69d2433471bea5f1e0607a4f4f1e9917468` | `e3754f02ca91c0f65d11a88addb4b5f885cc21b8` | fix(documents): side-effect-free dry run, composite-only categories, confirmed 404 handling |
| 23 | 2026-11-24 | `6e157f8cc79e8f110de1e52189920c7cedeb13e3` | `529190d8256ba4570c6e29950378e06ef3a5a7e8` | `a23defa0bca0d365c7b5b8361851850b1675659f` | fix(documents): confirm identity mismatches in-run and clear stale review flags |
| 24 | 2026-11-24 | `13d15c3b9ea02dc0abe1708fe70f3967745bdfe4` | `b542e59c1948408da1d63fa1acdedb7480dad118` | `2e6fca373de5a9f1f1cd1a620188081335399016` | docs(documents): booklet coverage phase 1b dev validation report |
| 25 | 2026-11-24 | `7b1d502e20b5995a28ff65cc78079381d6965e57` | `a2fe7be78e361bfc36f50c243a19c50eaac16cba` | `5d6b0cd57a90e9b666e177f6a90e6e816129428a` | test(documents): stub PDF phrase check in PostgreSQL concurrency tests; close-out report |
| 26 | 2026-11-24 | `aaef16b9981470a537a0eb3e2cd8ca94417b5fe6` | `16c59ddf7f223ee16c740498d649bf4f19e2eb27` | `80bb5aaf269683bcdf73fcd97ecc498c5909d242` | docs(baseline): re-establish data baseline inventory and readiness report |
| 27 | 2026-11-24 | `6073fe26f9b044fc0f2fb9f1cf51d95a980f0a67` | `d68115d401854f4241f265ee0e5d0d5ab1ddbf97` | `4de8b4115e7472b36cc5ce3d952ea580eb4c4f78` | fix(sources): trust Mozilla roots for kfu and rcjy; document source connectivity diagnosis |
| 28 | 2026-11-24 | `bbc7e0a746cf44c4d786625692d43db41c358ea4` | `b161929f60895460d8d154f85028b5a4a01e715d` | `4bff0e031772b9a924a00cf7693e95fc3b6dc780` | chore(repo): stop tracking data dumps, SQLite DBs, caches and validation exports |
| 29 | 2026-11-25 | `7b9c9794200e21542494934ccddb0aa8591ec0ac` | `31d5ec349bf03a8f53a7a2e28f52762181512a58` | `ae3585b90e9e66c1045483bfb33cd6bbdb5c56f3` | chore(repo): stop tracking downloaded bundles and release SQL drafts |
| 30 | 2026-11-25 | `0c00db2a8f8666455a600f6efeb4058feb29c16a` | `f4ab9095125a6da4bde9e643748065873220dbd5` | `1c0dfc706ae6d68c0e05cd2974645aff17f81cfa` | chore(repo): stop tracking large validation evidence JSON |
| 31 | 2026-11-25 | `8c94f53e2ca4cf5fbd10951c2f678f3927d19e80` | n/a | `d62f97b680e1a696954d69c4ba86ff544e4663fa` | chore(repo): stop tracking Taadeen public GIS data |

The baseline commit pinned in `tests/test_frontend_cache_headers.py`
(`6b4bb75`, "18/11/2026 V") is now `10e5bb0`.
