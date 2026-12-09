#!/usr/bin/env bash
# Usage: screen.sh on|off
# Turns the TV / the Pi's HDMI output on or off. Two parts:
#   - HDMI output: xrandr (X11 kiosk) or wlr-randr (Wayland). `vcgencmd display_power` does nothing under the KMS
#     driver (default on Bookworm/Trixie), so it is not used.
#   - HDMI-CEC (needs cec-utils and CEC enabled on the TV): puts the TV itself in standby / wakes it.
# Order: ON  = HDMI output first, then CEC (a TV that never answers CEC must not keep the picture off).
#        OFF = CEC standby first (CEC needs the link up), then HDMI output off.
# Every cec-client call is capped (PITV_CEC_TIMEOUT, default 8 s, plus 1 s kill grace) so the whole script ends well
# inside the 30 s the app allows (ScreenController.TIMEOUT). Always exits 0; a CEC failure only logs a warning.
MODE=${1:-}
case "$MODE" in on|off) ;; *) echo "usage: screen.sh on|off" >&2; exit 2;; esac
export DISPLAY=${DISPLAY:-:0}
OUT=${PITV_OUTPUT:-HDMI-1}
CEC_T=${PITV_CEC_TIMEOUT:-8}
did=0

hdmi() {
  if command -v xrandr >/dev/null && xrandr >/dev/null 2>&1; then
    if [ "$MODE" = off ]; then xrandr --output "$OUT" --off; else xrandr --output "$OUT" --auto; fi && did=1 && echo "xrandr: $OUT $MODE"
  elif command -v wlr-randr >/dev/null && [ -n "${WAYLAND_DISPLAY:-}" ]; then
    wlr-randr --output "${PITV_OUTPUT:-HDMI-A-1}" --"$MODE" && did=1 && echo "wlr-randr: $MODE"
  fi
}

# cec CMD: sends one command; returns its status (124/137 = no answer within the cap).
cec() {
  echo "$1" | timeout -k 1 "$CEC_T" cec-client -s -d 1 >/dev/null 2>&1
  local rc=$?
  if [ $rc -eq 0 ]; then did=1; echo "cec: $1"
  else echo "cec: $1 failed (rc=$rc)" >&2; fi
  return $rc
}

have_cec=0; command -v cec-client >/dev/null && have_cec=1

if [ "$MODE" = off ]; then
  [ $have_cec = 1 ] && cec 'standby 0'
  hdmi
else
  hdmi
  if [ $have_cec = 1 ]; then
    cec 'on 0'; rc=$?
    # Switch the TV input to the Pi. Skip it if the TV did not answer at all (don't wait twice).
    if [ $rc -ne 124 ] && [ $rc -ne 137 ]; then cec 'as'; fi
  fi
fi
[ "$did" = 1 ] || echo "screen.sh: no CEC/xrandr/wlr-randr available; the page still blanks itself at night" >&2
exit 0
