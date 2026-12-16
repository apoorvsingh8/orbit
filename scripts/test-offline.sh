#!/bin/sh
set -eu

cd "$(dirname "$0")/.."

# Live launchd checks are opt-in and outside the normal test suite.
unset PROJECT_OS_TEST_LAUNCHD PROJECT_OS_TEST_INTEGRATED_LAUNCHD PROJECT_OS_TEST_V5_ACTIVITY
unset ORBIT_TEST_TEAM_LIVE PROJECT_OS_SMOKE_PROVIDER PROJECT_OS_SMOKE_MODEL PROJECT_OS_SMOKE_INCLUDED_QUOTA PROJECT_OS_V17_LIVE_ACCEPT

python="${PYTHON:-python3}"
"$python" -B -m unittest discover -s tests
for component in OS02 OS03 OS04 OS05 OS06 OS07
do
    "$python" -B -m unittest discover -s "workstreams/$component"
done
