# History rewrite — 2026-11-25

## Why

The public GitHub repository's history contained data that must not be public: database dumps, SQLite
databases, validation data exports, downloaded third-party pages and data, vendored caches, Taadeen and Waha
location data without written reuse terms, and large evidence files. The history was rewritten locally with
`git filter-repo` to remove that data from every commit on every branch. Credential rotation is a separate decision.

Every commit SHA changed. Anyone with an older clone must re-clone; do not pull, merge or rebase old history into
the rewritten branches.

## The three runs (all 2026-11-25, local, before any push)

1. **Run 1**: database dumps and backups, SQLite databases, `.cache/` and `.local/`, `tmp/`, `transfer/`,
   validation data exports, root audit artifacts, downloaded bundles, release SQL, logs, and 68 large validation
   evidence JSON files.
2. **Run 2**: Taadeen public GIS data (region and governorate GeoJSON, captured service CRS metadata).
3. **Run 3**: downloaded Waha public location data (map and inventory), the Invest Saudi reconciliation snapshot,
   23 validation screenshots over 1 MB, and all Python bytecode (`*.pyc`, `*.pyo`, `__pycache__/`).

Each run's input was backed up first (git bundle plus a SHA-256 manifest of every removed data file).
`scripts/repo_guard.py --all-history` reports 0 findings on the result.

## What was removed (categories only)

- Database dumps and backups (`*.dump`, `*.backup`, `*.bak`), including `data-share/` dumps and portable
  `transfer/` packages
- SQLite databases (`*.db`, `*.sqlite`, `*.sqlite3`)
- Vendored tool caches and packages (`.cache/`, `.local/`)
- Scratch and generated working files (`tmp/`, `transfer/`)
- Validation data exports under `docs/validation/` (`*.xlsx`, `*.csv`, `*.jsonl`, `*.log`, `*.sql`), except the
  approved FURAS-75 alias register
- 68 large validation evidence JSON files and 23 validation screenshots (each over 1 MB)
- The Invest Saudi reconciliation snapshot
- Root-level duplicate-audit JSON and a downloaded news page
- Downloaded third-party source pages and JS bundles
- Release SQL drafts (`release/**/*.sql`)
- Log files (`*.log`)
- Taadeen public GIS data (region and governorate GeoJSON, captured service CRS metadata)
- Downloaded Waha public location data (map GeoJSON and location inventory)
- Python bytecode (`*.pyc`, `*.pyo`, `__pycache__/`)

Kept on purpose: `data-share/README.md`, the FURAS-75 approved alias register, the FURAS national durable capture
manifest (read by tests), the hero videos, the hero map runtime, and the geoBoundaries Al-Ahsa boundary
(`app/static/geo/alahsa-governorate.geojson`, attribution in `app/static/geo/README.md`).

Removed data is preserved only in local, non-uploaded backups.

## Branch tips

| Branch | Original (or first local) tip | Final tip |
|---|---|---|
| `main` | `b48438f4e1ded91549562f812634c3e77886deee` | `60829413864819a39a5ec0bdb1dacf52feb9d137` |
| `chore/native-dev-hardening` | `bb90af83c5f07960c3749bef56b8f563e7cb4450` | `41a6df592c4914772bec59e0a21100225e696dc2` |
| `feature/booklet-coverage-phase1` | `ca90f5e293430e38616e432dd9120daa544e98ef` | `5e442be7d6564233fe5cb085b96837d286bfc649` |
| `feature/booklet-coverage-phase1b` | `7b1d502e20b5995a28ff65cc78079381d6965e57` | `4216a6e9c43bbd97a838bf48a86c9b60d0d0d7a6` |
| `feature/baseline-reestablish` | `6073fe26f9b044fc0f2fb9f1cf51d95a980f0a67` | `91f402411c1eb75eead3b9a86180eb2d6644a3e8` |
| `chore/repo-hygiene` | `be8a7b75d3845aa08e3a01b3b1a16cc064494792` | `8f750e35ff7778b48be827fef874eec356cdc8df` |
| `feature/explicit-migrations` | `4ec95bb9fece78fa65cc0c3205d8d3a23fafc040` | `971ec46b2c8037dd42d9ef2e9bb195619925173e` |

## Commit map (original → final)

"Original" is the commit as it existed before the first run or, for commits made during this work, as first
created locally. "After run 1" and "After run 2" are intermediate SHAs that never left this computer.
Use the final SHA.

| # | Date | Original SHA | After run 1 | After run 2 | Final SHA | Subject |
|---|---|---|---|---|---|---|
| 1 | 2026-11-05 | `a5763be8a373d5c90cc8aef189d8509b89e4725f` | `7b2656343348` | `7b2656343348` | `7b2656343348ada6321e69b3035d082800ff1790` | Create text.txt |
| 2 | 2026-11-05 | `40e7ddd1dcf2e75ec20559dae9e9caff348c7ca3` | `50d163207f72` | `50d163207f72` | `50d163207f72db1435a6f1c1e34289270706e020` | v1 |
| 3 | 2026-11-05 | `71463ae512a92d7b47159bbcbafe51d006be78e9` | `d5e3c65c6a42` | `d5e3c65c6a42` | `d5e3c65c6a42f0680d2a9ffb121711a698d32d23` | Delete line from text.txt |
| 4 | 2026-11-05 | `0e011ca5c7f4de1093788d28f4cb9edff81cd598` | `c261f0f4e7b2` | `7b427281c0c0` | `27488f712ddec25dba26e2bee7959b156a8cfeee` | Beta v |
| 5 | 2026-11-15 | `80680e241b6cb931b39dc5be99de6a2d04651ff6` | `e13129eb09b5` | `63aa08f6fbe8` | `e751df0532706be001f5b742c47d98b5ae97cc2d` | v2 |
| 6 | 2026-11-15 | `4c4515ee0e1bb78a6649c134e6dea7f29afa51b9` | `1620f3c9a5d5` | `e0f4ab90b951` | `ab4becdb67d2bce52cfbea580cd8c5769de1ca82` | Merge pull request #1 from yazan01/main |
| 7 | 2026-11-17 | `4be09c5d876132428e83f1e7cfc0a031e1bf2b88` | `2335d6e9e231` | `35dc5704523c` | `8241a663839a59fd8d5e70e81899e7e9a1380677` | 15/11/2026 v |
| 8 | 2026-11-18 | `6b4bb753e6e40b836b08d3457f5b22a1d97d7809` | `1f18b989b1b5` | `10e5bb0cbea8` | `6646a6b3a198ab7f8cf7c1cc55d87dedf511dbea` | 18/11/2026 V |
| 9 | 2026-11-22 | `4aac627d3146bd39cf8bf36123fe43baa4ba9563` | `75ab4b45b7b2` | `dc22016a1010` | `8e4433e2911f7aeeb6f7e50b30f57f7af1acdbcd` | restructure application architecture |
| 10 | 2026-11-22 | `841f9e2e874afad567d7af8a0b0add715518286d` | `5e6da6f78291` | `b6d4e11eea1d` | `83b601d35418e74b5448faead68a924b4fe821ff` | restructure application architecture 2 |
| 11 | 2026-11-22 | `e1536a5b5c20e350845af13678b0bced81c86a07` | `5449a1ba40ce` | `5821cd4713e0` | `32e6cb881c0c5cf1a8f949ad3902545be3b16e83` | restructure application architecture 3 |
| 12 | 2026-11-23 | `b48438f4e1ded91549562f812634c3e77886deee` | `e9775b746113` | `81b800cbc466` | `60829413864819a39a5ec0bdb1dacf52feb9d137` | restructure application architecture 4 |
| 13 | 2026-11-23 | `fa933ab501008bfe67a075b19352845b5620dfc4` | `6aacfeefac8e` | `13a0adffcb07` | `5327b5d329d5184706eccedebcff339263a6fa46` | docs: add new-workstation baseline and feature parity audit reports |
| 14 | 2026-11-23 | `de4ac0977508684869cfed88762d765f85d51356` | `e280995ad4c4` | `1ec398a1d4a3` | `592e1b438af7de723e2e90a73cec7bda8c516446` | feat(runtime): dev start mode, Garnet secret off argv, frontend no-cache parity |
| 15 | 2026-11-23 | `bb90af83c5f07960c3749bef56b8f563e7cb4450` | `dca1122290d3` | `5ad554e3e64b` | `41a6df592c4914772bec59e0a21100225e696dc2` | docs: add native dev hardening report |
| 16 | 2026-11-23 | `c208232a58a9d553d90b487f74847dae32a0dc3d` | `2df404731ac8` | `0a77f9818d8e` | `c9cabf0d045efece0e941884be0fd405fb2be18b` | feat: booklet coverage phase 1 - access levels, strict auto-publication, refresh, runner, UI |
| 17 | 2026-11-23 | `ca90f5e293430e38616e432dd9120daa544e98ef` | `aa9b197e48e3` | `1e9a7c4ed93c` | `5e442be7d6564233fe5cb085b96837d286bfc649` | docs: booklet coverage phase 1 dev validation report and per-opportunity CSV |
| 18 | 2026-11-24 | `162b733bc97034f18daed9c7882266b84c139451` | `8d6fe09a86aa` | `2835c162287f` | `bbe7c137d70f3f426b6548036922722fbcd5e80c` | build: pin pypdf 7.1.1 for booklet first-page text check |
| 19 | 2026-11-24 | `5516942f04490ff44f8622529e627ac18848533d` | `22271ac5d7c2` | `e820b8c9f73b` | `6167222b8ed2a959fb6f2b001ff1b2955d640ca8` | feat(documents): booklet phase 1b composite evidence, contracts, supersession |
| 20 | 2026-11-24 | `45efd8979011be5c88dc3f443bf56fd92834f0e6` | `e4d60fad7a34` | `6319ee0954cc` | `1de7d9b9eb9c49e3e3f1a441bfcbacf0694e7451` | fix(documents): flag published-document changes only for the same identity |
| 21 | 2026-11-24 | `ddf93bec73e1e9473dfa435946434c28b4ae20b9` | `f8b87179e349` | `3b1b933af52e` | `2d11002e692dbc96f28c6f0933e8977ad677d4d2` | test(documents): expect migration head 0030 after the phase 1b supersession revision |
| 22 | 2026-11-24 | `9cabd02448935b798e4fcfcc0f2d9242de5dda6a` | `5321f69d2433` | `e3754f02ca91` | `c70a0855a9be5eb73f1289769484960442caff9a` | fix(documents): side-effect-free dry run, composite-only categories, confirmed 404 handling |
| 23 | 2026-11-24 | `6e157f8cc79e8f110de1e52189920c7cedeb13e3` | `529190d8256b` | `a23defa0bca0` | `588b6282e71b549c9a99cb6fe81a5ba7ecca5666` | fix(documents): confirm identity mismatches in-run and clear stale review flags |
| 24 | 2026-11-24 | `13d15c3b9ea02dc0abe1708fe70f3967745bdfe4` | `b542e59c1948` | `2e6fca373de5` | `5d3780c3019430315b40045a461b2a4e33cbc5b2` | docs(documents): booklet coverage phase 1b dev validation report |
| 25 | 2026-11-24 | `7b1d502e20b5995a28ff65cc78079381d6965e57` | `a2fe7be78e36` | `5d6b0cd57a90` | `4216a6e9c43bbd97a838bf48a86c9b60d0d0d7a6` | test(documents): stub PDF phrase check in PostgreSQL concurrency tests; close-out report |
| 26 | 2026-11-24 | `aaef16b9981470a537a0eb3e2cd8ca94417b5fe6` | `16c59ddf7f22` | `80bb5aaf2696` | `39c55f08a7941c6236125c43eb2865ab231b1054` | docs(baseline): re-establish data baseline inventory and readiness report |
| 27 | 2026-11-24 | `6073fe26f9b044fc0f2fb9f1cf51d95a980f0a67` | `d68115d40185` | `4de8b4115e74` | `91f402411c1eb75eead3b9a86180eb2d6644a3e8` | fix(sources): trust Mozilla roots for kfu and rcjy; document source connectivity diagnosis |
| 28 | 2026-11-24 | `bbc7e0a746cf44c4d786625692d43db41c358ea4` | `b161929f6089` | `4bff0e031772` | `e4633c563142c10cc49e7e8dcb6a90360a408e2e` | chore(repo): stop tracking data dumps, SQLite DBs, caches and validation exports |
| 29 | 2026-11-25 | `7b9c9794200e21542494934ccddb0aa8591ec0ac` | `31d5ec349bf0` | `ae3585b90e9e` | `c30bf2f9fb33a0f9438f3389ae67a92be0cc7161` | chore(repo): stop tracking downloaded bundles and release SQL drafts |
| 30 | 2026-11-25 | `0c00db2a8f8666455a600f6efeb4058feb29c16a` | `f4ab9095125a` | `1c0dfc706ae6` | `914fe43c5d678e8724c53b20159e7386e97ebf4d` | chore(repo): stop tracking large validation evidence JSON |
| 31 | 2026-11-25 | `8c94f53e2ca4cf5fbd10951c2f678f3927d19e80` | n/a | `d62f97b680e1` | `94babac3960941f75f329cc7416c5eb8b48ca0e7` | chore(repo): stop tracking Taadeen public GIS data |
| 32 | 2026-11-25 | `be8a7b75d3845aa08e3a01b3b1a16cc064494792` | n/a | n/a | `8f750e35ff7778b48be827fef874eec356cdc8df` | docs(repo): record history rewrite map; repin cache-header baseline SHA |
| 33 | 2026-11-25 | `898c61aca560b6a322350b2f1736fc81c59d4dde` | n/a | n/a | `472357e0570920ccf24bbb71b87a481db276b825` | feat(runtime): explicit backup-gated migrations; fail-closed DATABASE_URL |
| 34 | 2026-11-25 | `799bac730b490bbd35509ad9921f6c3cfba3132d` | n/a | n/a | `bff578c16ceb9c5ca0015ec9739fde0a3083db2a` | feat(app): no implicit schema changes; fail-closed BACKUP_DIR; transfers outside repo |
| 35 | 2026-11-25 | `0a8ef129600964186346be2202d701c93473a206` | n/a | n/a | `0a48a6cb0271392655a550421c23f246c5c567ec` | fix(models): single declaration of OpportunityDocument.supersedes_document_id |
| 36 | 2026-11-25 | `db677e46a8afb619697301d720958f2558928991` | n/a | n/a | `2a5cc7596372e633a94fdc8c01b1ee31467b4b98` | chore(app): log schema guard success; fail-closed ATTACHMENT_DIR; SHA-free nginx baseline test |
| 37 | 2026-11-25 | `823121a1425f24e795b88536b895fd90b588a714` | n/a | n/a | `b4ee73449a23c8e29b8f0b7313e0c331d5493f30` | feat(security): repository guard for forbidden paths, large blobs and secrets (V3) |
| 38 | 2026-11-25 | `44d6b7e9dd5abc24e2a66327b7d8fce0a86433f5` | n/a | n/a | `cfb8d06ebefa7f109b2bdbc628dfafb155923fb0` | chore(repo): stop tracking downloaded Waha public location data |
| 39 | 2026-11-25 | `4ec95bb9fece78fa65cc0c3205d8d3a23fafc040` | n/a | n/a | `971ec46b2c8037dd42d9ef2e9bb195619925173e` | chore(repo): drop large evidence files; guard Python bytecode; allowlist runtime.js |

The nginx baseline that `tests/test_frontend_cache_headers.py` reproduces is stored as
`tests/fixtures/baseline-nginx.conf`; the test does not depend on any commit SHA. (That baseline is commit
`6b4bb75`, "18/11/2026 V", now `6646a6b`.)
