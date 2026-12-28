# Source after gfctl-ssh-entry.sh. Keep gfctl-v1 and the physical v1 command.
case $- in *i*)
 if [ -n "${SSH_CONNECTION-}" ] && [ -n "${SSH_TTY-}" ] && [ -t 0 ] && [ -t 1 ] && [ -t 2 ] && [ "$(/usr/bin/id -u)" = 0 ]; then
  alias gfctl='/usr/local/libexec/gfctl-tool/launcher.py'
 fi
;; esac
