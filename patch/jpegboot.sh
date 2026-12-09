#!/bin/sh
# Only fixed, internally staged filenames. Never invoke a media player.
choice=$(sed -n '1p' /mnt/data/startup-choice 2>/dev/null)
case "$choice" in
    a|b) prefix="/mnt/data/startup-$choice/boot-"
         [ "$(cat /mnt/data/startup-$choice/fps 2>/dev/null)" = 10 ] || exit 1 ;;
    default) exit 1 ;;
    *) prefix="/release/assets/q2boot-" ;;
esac
[ -f "${prefix}000.jpg" ] || exit 1
[ "$1" = --ready ] && exit 0
i=0
while [ "$i" -lt 30 ]; do
    f=$(printf '%s%03d.jpg' "$prefix" "$i")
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
