# data/db: team database dumps

`docker compose up --build` restores these two files automatically into a fresh database volume:

| File                             | Database      | Model      |
| -------------------------------- | ------------- | ---------- |
| `skyhaler_rf_v2_2023.dump`       | `skyhaler_rf` | `rf-v2` (default) |
| `skyhaler_rules_v1_2023_v2.dump` | `skyhaler`    | `rules-v1` |

1. Download both `.dump` files from the team's **private** Google Drive folder.
2. Put them in this folder (`data/db/`), with exactly these names.
3. Run `docker compose down -v && docker compose up --build` (the restore only runs on an empty volume).

**Never commit, upload or share these files.** They are derived from imagery licensed for the
ROSPIN masterclass only (see `AGENTS.md`). `data/` is git-ignored; only this README is tracked.
