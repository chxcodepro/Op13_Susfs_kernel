#!/system/bin/sh
# X1 Kernel Manager - service (after boot)
. /data/adb/modules/ox_op13_kernel_manager/ox/common.sh 2>/dev/null || exit 0

# v2.18.1: SOTER key fixer starts first, as its own process. It waits for
# boot_completed and then runs the original module's 5-minute loop at once
# (it used to start only after ZRAM/RAM-expansion setup, ~70 s later).
# v2.21.0: developer mode recorder (only if you turned it on).
command -v dev_start >/dev/null 2>&1 && dev_start

command -v soter_boot_loop >/dev/null 2>&1 && soter_boot_loop

# ColorOS owns ZRAM initialization and HybridSwap. No delayed property writes.
OX_BOOT=1 sh /data/adb/modules/ox_op13_kernel_manager/ox/oxkm.sh apply >/dev/null 2>&1 || log "Boot settings partially applied"
