#!/bin/bash
# Every test of the project viewer, site builder and report.
#
#     bash tests/web-project/run_all.sh [--quick] [--real OUT] [--part served|file|hostile]
#
# --part: only one of them, so that CI runs them side by side. served: unit tests, site and report, every browser test
# over http; file: the viewer opened from disk and as one file; hostile: a pull request's hostile data. Without it: everything.
#
# Needs node 22, Python 3.11 (+ Pillow and cairosvg for the report images) and, for the browser
# tests, playwright (`npm install` in this directory) with a Chromium that can start. On the fleet
# container `source /workspace/projects/kipr-tools/bin/pw-env` provides the libraries.
# Screenshots go to $SHOTS (default: a temp dir, printed at the end).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
quick=""
real=""
part=""
while [ $# -gt 0 ]; do
    case "$1" in
        --quick) quick="--quick" ;;
        --real) real="$2"; shift ;;
        --part) part="$2"; shift; case "$part" in served|file|hostile) ;; *) echo "--part served|file|hostile" >&2; exit 2 ;; esac ;;
        *) echo "unknown option $1" >&2; exit 2 ;;
    esac
    shift
done
work=$(mktemp -d)
shots=${SHOTS:-$work/shots}
mock="$work/mock"

if [ -z "$part" ] || [ "$part" = served ]; then
echo "== node unit tests"
node --test "$here/unit.test.mjs"
echo "== python: site builder + report"
(cd "$root" && python3 -m unittest discover -s tests/web-project -p 'test_*.py')
fi
echo "== mock OUT + site + report"
python3 "$here/make_mock.py" --out "$mock" --site
(cd "$root" && python3 -m kipr.project.report --out "$mock")
if [ -z "$part" ] || [ "$part" = served ]; then
echo "== screenshots (http)"
node "$here/screens.mjs" --site "$mock" --shots "$shots/http" $quick
echo "== view state kept across layers / sheets (mode, slider, zoom, boxes; back / forward, reload, tabs)"
node "$here/persist.mjs" --site "$mock" --shots "$shots/persist"
echo "== one version, parts and nets, soldermask"
node "$here/select.mjs" --site "$mock" --shots "$shots/select"
echo "== stage fills the window (1920x1080, 2560x1440, 390x844)"
node "$here/stage_height.mjs" --site "$mock" --shots "$shots/stage"
fi
if [ -z "$part" ] || [ "$part" = file ]; then
echo "== screenshots (file://, like an unzipped artifact)"
node "$here/screens.mjs" --site "$mock" --shots "$shots/file" --mode file --quick
node "$here/persist.mjs" --site "$mock" --mode file
echo "== one file, from disk without network: every view, kept state, and each control against the served viewer"
(cd "$root" && python3 -m kipr.project.single --out "$mock")
node "$here/screens.mjs" --site "$mock" --shots "$shots/single" --mode single --quick
node "$here/persist.mjs" --site "$mock" --mode single
node "$here/single.mjs" --site "$mock" --shots "$shots/single-used"
node "$here/select.mjs" --site "$mock" --mode single
fi
if [ -z "$part" ] || [ "$part" = hostile ]; then
echo "== xss"
node "$here/xss_check.mjs" --site "$mock" --mode both
fi
if [ -n "$real" ]; then
    echo "== real OUT: $real (copied)"
    cp -r "$real" "$work/real"
    (cd "$root" && python3 -m kipr.project.site --out "$work/real" && python3 -m kipr.project.report --out "$work/real")
    node "$here/screens.mjs" --site "$work/real" --shots "$shots/real" $quick
fi
echo "all tests${part:+ of the $part part} passed; screenshots in $shots"
