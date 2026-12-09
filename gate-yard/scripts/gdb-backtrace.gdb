set pagination off
set confirm off
set print thread-events off
set print address on
printf "\n=== GDB ALL THREAD BACKTRACES ===\n"
info threads
thread apply all bt
printf "\n=== SELECTED THREAD LOCALS ===\n"
thread 1
bt
info locals
quit
