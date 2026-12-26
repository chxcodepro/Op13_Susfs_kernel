#!/bin/sh
# Run the actual settings functions against private fixtures, never a phone.
set -e
cd "$(dirname "$0")/.."
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/state" "$T/sys/block/zram0" "$T/proc" "$T/ps/battery" "$T/mod"
sed -e "s|^STATE_DIR=.*|STATE_DIR=$T/state|" -e "s|^MODDIR=.*|MODDIR=$T/mod|" \
    -e "s#/sys/class/power_supply#$T/ps#g" -e "s#/sys/#$T/sys/#g" \
    -e "s#/proc/#$T/proc/#g" ox/common.sh > "$T/common.sh"
sed -n '/^PROFILE_DEFAULT=/,/^case "\${1-}" in/p' ox/oxkm.sh |
  sed -e '$d' -e "s#/sys/#$T/sys/#g" -e "s#/proc/#$T/proc/#g" > "$T/actions.sh"
. "$T/common.sh"
. "$T/actions.sh"
# Avoid the host's config service and any real swap or property operations.
have() { return 1; }
getprop() { echo true; }
setprop() { echo unsafe > "$T/property"; }
resetprop() { echo unsafe > "$T/property"; }
zram_swapdev() { echo /dev/block/zram0; }
zram_swapon() { [ -e "$T/active" ]; }
run_swapoff() { [ "$fault" != busy ] || return 1; rm -f "$T/active"; }
run_mkswap() { [ "$fault" != permanent ]; }
run_swapon() {
  if [ "$fault" = once ] && [ ! -f "$T/failed" ]; then touch "$T/failed"; return 1; fi
  touch "$T/active"
}
zram_set_node() {
  case "$1" in
    reset) echo 0 > "$Z/disksize" ;;
    comp_algorithm) echo "lz4 zstd [$2]" > "$Z/comp_algorithm" ;;
    disksize) echo "$2" > "$Z/disksize" ;;
    *) return 1 ;;
  esac
}
update_override_desc() { :; }
status_text() { echo refreshed; }
check() { if [ "$2" != "$3" ]; then echo "FAIL $1: got [$2], expected [$3]" >&2; exit 1; fi; echo "ok  $1"; }
reject() { if "$@" > "$T/result" 2>&1; then echo "FAIL accepted $*" >&2; exit 1; fi; }
Z="$T/sys/block/zram0"
echo 'MemTotal: 16777216 kB' > "$T/proc/meminfo"
echo '/dev/block/zram0 partition 8388608 0 100' > "$T/proc/swaps"
touch "$Z/reset"
echo 8589934592 > "$Z/disksize"
echo 'lzo-rle [lz4] zstd' > "$Z/comp_algorithm"
echo 9 > "$Z/hybridswap_dev_life"
fault=none
check "property alone is insufficient" "$(ram_expand_apply)" "Allowed by system · HybridSwap unverified"
test ! -e "$T/property"
check "endurance control untouched" "$(cat "$Z/hybridswap_dev_life")" 9
echo 1 > "$Z/hybridswap_core_enable"
check "no active swap" "$(ram_expand_state)" "HybridSwap enabled · swap inactive"
touch "$T/active"
check "driver and swap active" "$(ram_expand_state)" "HybridSwap enabled · swap active"
check "lzo is not lzo-rle" "$(zram_pick_supported lzo)" lz4
reject zram_apply lzo 8589934592 sysfs 0
cfg_set zram_size 17179869184
cfg_set zram_alg lz4
cfg_set profile_zram_link 0
reject cmd_zram_apply
test -e "$T/active"
echo 'hybridswap enable reclaim_in enable' > "$Z/hybridswap_core_enable"
check "OnePlus core and reclaim active" "$(ram_expand_state)" "HybridSwap enabled · swap active"
reject cmd_zram_apply
echo 'hybridswap enable reclaim_in disable' > "$Z/hybridswap_core_enable"
check "OnePlus paused reclaim" "$(ram_expand_state)" "HybridSwap loaded · reclaim paused"
reject cmd_zram_apply
echo 'hybridswap disable reclaim_in disable' > "$Z/hybridswap_core_enable"
check "OnePlus disabled" "$(ram_expand_state)" "HybridSwap disabled"
echo /dev/block/loop1 > "$Z/hybridswap_loop_device"
reject cmd_zram_apply
rm "$Z/hybridswap_core_enable" "$Z/hybridswap_loop_device"
echo 'hybridswap enable reclaim_in enable swapd disable' > "$Z/hybridswap_enable"
check "OnePlus combined node" "$(hybrid_core_state)" enabled
reject cmd_zram_apply
echo 'unexpected' > "$Z/hybridswap_enable"
reject cmd_zram_apply
test -e "$T/active"
rm "$Z/hybridswap_enable"
echo /dev/dm-0 > "$Z/backing_dev"
reject cmd_zram_apply
echo none > "$Z/backing_dev"
OX_BOOT=1
reject cmd_zram_apply
grep -q 'Target not applied' "$T/result"
check "boot keeps active size" "$(zram_disksize)" 8589934592
unset OX_BOOT
cfg_set profile_zram_link 1
cfg_set profile battery
check "linked size" "$(zram_effective_size)" 8589934592
check "manual size preserved" "$(cfg_get zram_size)" 17179869184
cfg_set profile_zram_link 0
fault=busy
reject cmd_zram_apply
test -e "$T/active"
fault=once
reject cmd_zram_apply
grep -q 'Previous swap restored' "$T/result"
zram_match lz4 8589934592
echo "ok  failed activation propagates after verified rollback"
fault=none
cfg_set zram_alg zstd
cmd_zram_apply
zram_match zstd 17179869184
echo "ok  verified live resize"
check "exact WebUI readback" "$(OX_UI=1 zram_live_text)" "$(OX_UI=1 zram_active_text zstd 17179869184)"
check "WebUI capacity in bytes" "$(OX_UI=1 zram_live_text | cut -f1)" 17179869184
cfg_set zram_size 8589934592
fault=permanent
reject cmd_zram_apply
grep -q 'swap is OFF' "$T/result"
test ! -e "$T/active"
echo "ok  failed rollback remains visible"
N="$T/ps/battery"
echo 1 > "$N/bypass_enable"; echo 1 > "$N/charging_enabled"
charge_apply_mode pause
check "pause disables bypass" "$(cat "$N/bypass_enable")" 0
check "pause disables charging" "$(cat "$N/charging_enabled")" 0
charge_apply_mode bypass
check "bypass clears pause" "$(cat "$N/charging_enabled")" 1
check "native bypass" "$(cat "$N/bypass_enable")" 1
charge_apply_mode normal
check "normal clears bypass" "$(cat "$N/bypass_enable")" 0
rm "$N/charging_enabled"
reject charge_apply_mode pause
rm "$N/bypass_enable"
echo 1 > "$N/charging_enabled"
reject charge_apply_mode bypass
check "unsupported bypass leaves gate alone" "$(cat "$N/charging_enabled")" 1
for id in 0 4; do
  policy="$T/sys/devices/system/cpu/cpufreq/policy$id/schedutil"
  mkdir -p "$policy"
  echo 3000 > "$policy/up_rate_limit_us"
  echo 1500 > "$policy/down_rate_limit_us"
  echo 0 > "$policy/iowait_boost_enable"
done
queue="$T/sys/block/sda/queue"
mkdir -p "$queue"
echo '[mq-deadline] adios' > "$queue/scheduler"
capture_orig_once
capture_orig_once
check "all CPU knobs captured once" "$(grep -c /schedutil/ "$ORIG_DB")" 6
apply_profile balanced
check "balanced keeps firmware scheduler" "$(cat "$queue/scheduler")" mq-deadline
restore_orig
check "restore CPU down rate" "$(cat "$policy/down_rate_limit_us")" 1500
check "restore CPU iowait" "$(cat "$policy/iowait_boost_enable")" 0

# The manager action button must stop when the underlying CLI fails.
sed "s|^MODDIR=.*|MODDIR=$T/mod|" action.sh > "$T/action.sh"
mkdir -p "$T/mod/ox"
cat > "$T/mod/ox/oxkm.sh" <<'SH'
echo "$*" >> "$TRACE"
case "$1" in
  set|cycle|dexopt-start) exit 1 ;;
  ram-expand) echo "HybridSwap disabled" ;;
esac
SH
export TRACE="$T/trace"
check "action only reports the driver state" "$(sh "$T/action.sh" ram-expand)" "HybridSwap disabled"
check "action does not change system expansion" "$(cat "$TRACE")" ram-expand
for arg in cycle performance zram-lz4 dexopt; do
  : > "$TRACE"
  reject sh "$T/action.sh" "$arg"
  check "action stops on failure: $arg" "$(grep -c . "$TRACE")" 1
done
getconf() { echo 16384; }
check "16K page alignment" "$(zram_target_bytes 8589934593)" 8589950976
echo 'MemTotal: 16777217 kB' > "$T/proc/meminfo"
check "auto target uses the same alignment" "$(zram_target_bytes auto)" 12884918272
reject zram_target_bytes invalid
