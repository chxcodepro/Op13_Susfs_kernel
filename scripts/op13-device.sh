# Sourced by AnyKernel3 before touching the active boot partition.
op13_check_device() {
  case "$1" in 6.6|6.6.*|6.6-*) ;; *) return 1 ;; esac
  case "$2" in PJZ110|CPH2653) ;; *) return 1 ;; esac
  # Recovery may expose just one identifier. Reject conflicting signals.
  case "$3" in SM8750|SM8750-*|sm8750|sm8750-*|"") ;; *) return 1 ;; esac
  case "$4" in sun|"") ;; *) return 1 ;; esac
  [ -n "$3$4" ]
}
