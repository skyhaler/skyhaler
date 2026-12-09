#!/usr/bin/env bash
# Restores the team database dumps into a fresh PostGIS volume.
#
# Mounted into /docker-entrypoint-initdb.d/ of the `db` service, so it runs once, only when the
# data volume is empty, after the image's own 10_postgis.sh. Dumps are read from /dump
# (./data/db on the host, read-only):
#   skyhaler_rf_v2_2023.dump         -> database skyhaler_rf (rf-v2, the backend default)
#   skyhaler_rules_v1_2023_v2.dump   -> database $POSTGRES_DB (rules-v1)
#
# The entrypoint may source this file instead of executing it (e.g. when the exec bit is lost on
# checkout), so it never calls `exit` and guards every command that is allowed to fail.

DUMP_DIR=/dump
RF_DUMP="$DUMP_DIR/skyhaler_rf_v2_2023.dump"
RULES_DUMP="$DUMP_DIR/skyhaler_rules_v1_2023_v2.dump"
RF_DB=skyhaler_rf

_sky_psql() {
	psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --no-password "$@"
}

_sky_restore() {
	# pg_restore exits non-zero for harmless "already exists" errors (extensions, spatial_ref_sys
	# from postgis), so its status is reported but never fails the container.
	local db="$1" file="$2"
	echo "[skyhaler] Restaurare $file -> baza $db ..."
	if pg_restore --no-owner --no-privileges --username "$POSTGRES_USER" --no-password \
		--dbname "$db" "$file"; then
		echo "[skyhaler] pg_restore $db: terminat fără erori."
	else
		echo "[skyhaler] pg_restore $db: terminat cu avertismente (de obicei inofensive," \
			"ex. extensii care există deja). Verifică sumarul de mai jos."
	fi
}

_sky_summary() {
	local db="$1"
	echo "[skyhaler] Sumar baza $db (risk_cells pe model_version):"
	_sky_psql --dbname "$db" -c \
		"SELECT model_version, count(*) AS risk_cells FROM risk_cells GROUP BY model_version ORDER BY model_version;" \
		|| echo "[skyhaler] ATENȚIE: nu pot citi risk_cells din $db."
}

echo "[skyhaler] ===== Restaurare automată a dump-urilor din $DUMP_DIR ====="

if [ -f "$RF_DUMP" ]; then
	_sky_psql --dbname postgres -c "CREATE DATABASE $RF_DB;" || true
	_sky_restore "$RF_DB" "$RF_DUMP"
	_sky_summary "$RF_DB"
else
	echo "[skyhaler] Lipsește $RF_DUMP: creez baza goală $RF_DB (aplicația pornește, dar fără date)."
	_sky_psql --dbname postgres -c "CREATE DATABASE $RF_DB;" || true
fi

if [ -f "$RULES_DUMP" ]; then
	_sky_restore "$POSTGRES_DB" "$RULES_DUMP"
	_sky_summary "$POSTGRES_DB"
else
	echo "[skyhaler] Lipsește $RULES_DUMP: baza $POSTGRES_DB rămâne goală."
fi

if [ ! -f "$RF_DUMP" ] && [ ! -f "$RULES_DUMP" ]; then
	echo "[skyhaler] NICIUN dump găsit. Pune cele două fișiere .dump în data/db/ (vezi data/db/README.md)"
	echo "[skyhaler] și apoi rulează: docker compose down -v && docker compose up --build"
fi

# pg_restore nu copiază statisticile planificatorului; le refacem ca primele interogări să fie rapide.
echo "[skyhaler] Actualizez statisticile (ANALYZE) ..."
vacuumdb --all --analyze-only --username "$POSTGRES_USER" --no-password \
	|| echo "[skyhaler] ATENȚIE: vacuumdb a eșuat (nu e grav)."

echo "[skyhaler] ===== Restaurare terminată ====="
