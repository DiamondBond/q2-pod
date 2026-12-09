#!/bin/sh
# Only fixed, internally staged filenames. Never invoke a media player.
i=0
while [ "$i" -lt 30 ]; do
    [ -e /tmp/q2-bootanim ] || exit 1
    f=$(printf '/release/assets/q2boot-%03d.jpg' "$i")
    [ -f "$f" ] || break
    /usr/bin/display_logo "$f" &
    p=$!
    n=0
    while kill -0 "$p" 2>/dev/null && [ "$n" -lt 20 ]; do
        usleep 10000
        n=$((n+1))
    done
    if kill -0 "$p" 2>/dev/null; then
        kill -9 "$p" 2>/dev/null
        wait "$p" 2>/dev/null
        exit 1
    fi
    wait "$p" || exit 1
    echo "frame $i"
    i=$((i+1))
    [ "$n" -ge 10 ] || usleep "$(((10-n)*10000))"
done
[ "$i" -gt 0 ]
