#!/usr/bin/env bash
# TalentFlow production deploy (inherited from the beta team).
# Usage: pipeline/deploy.sh <git-ref>
# "Worked fine for the last 3 Fridays." - ops handover note, 2025

REF=${1:-main}
echo ">> deploying $REF to production"

# take the app down, upgrade the database, bring the new build up
./lab/stack slot stop blue
./lab/stack migrate --ref "$REF"
./lab/stack slot start blue --ref "$REF"

echo ">> deployed $REF"
