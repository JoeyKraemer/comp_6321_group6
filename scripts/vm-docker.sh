#!/usr/bin/env bash
# Manage ClickHouse Docker Compose services across the Fedora Server VMs.
# Run this on the Fedora host; SSH is used underneath, so no per-VM shell is needed.
set -Eeuo pipefail

SCRIPT_NAME=${0##*/}
VM_USER=${VM_USER:-root}
REMOTE_BASE=${REMOTE_BASE:-/root/comp6321}
SSH_CONNECT_TIMEOUT=${SSH_CONNECT_TIMEOUT:-8}
# Reuse one SSH connection per VM so a password (if keys are not set up) is asked
# once per VM, not once per ssh/scp call. Prefer key auth: ssh-copy-id root@<vm-ip>.
SSH_CONTROL_DIR=${SSH_CONTROL_DIR:-$HOME/.ssh/cm}
mkdir -p "$SSH_CONTROL_DIR" && chmod 700 "$SSH_CONTROL_DIR"
SSH_OPTS=(-o ConnectTimeout="$SSH_CONNECT_TIMEOUT"
          -o ControlMaster=auto -o ControlPersist=10m
          -o ControlPath="$SSH_CONTROL_DIR/%C")
LOG_TAIL=${LOG_TAIL:-100}

KEEPER_IP=192.168.122.150
WORKER_1_IP=192.168.122.19
WORKER_2_IP=192.168.122.130
WORKER_3_IP=192.168.122.220
WORKER_4_IP=192.168.122.184

usage() {
  cat <<EOF
Usage: $SCRIPT_NAME <sync-env|start|stop|restart|status|logs|logs-follow> <all|keeper|workers|worker-1|worker-2|worker-3|worker-4>
       $SCRIPT_NAME --command '<shell command>' <all|keeper|workers|worker-1|worker-2|worker-3|worker-4>

Manage the Compose services remotely from the Fedora host. This does not power
VMs on or off; all target VMs must already be running and reachable over SSH.

Examples:
  $SCRIPT_NAME start all
  $SCRIPT_NAME stop all
  $SCRIPT_NAME restart workers
  $SCRIPT_NAME status all
  $SCRIPT_NAME logs worker-2
  $SCRIPT_NAME logs-follow worker-2
  $SCRIPT_NAME sync-env all
  $SCRIPT_NAME sync-env worker-1

Configuration overrides:
  VM_USER=root                  SSH account (default: root)
  REMOTE_BASE=/root/comp6321    Guest directory containing docker/vms/
  LOG_TAIL=100                  Lines shown by logs
  ENV_DIR=docker/environmentals Local directory containing per-VM env files

Custom remote commands:
  --command '<shell command>'   Run a command in each target Compose directory
EOF
}

if [[ ${1:-} == "--command" ]]; then
  if [[ $# -ne 3 || -z ${2:-} ]]; then
    usage >&2
    exit 2
  fi
  ACTION=command
  CUSTOM_COMMAND=$2
  TARGET=$3
elif [[ $# -eq 2 ]]; then
  ACTION=$1
  TARGET=$2
  case "$ACTION" in
    sync-env|start|stop|restart|status|logs|logs-follow) ;;
    *) echo "Unknown action: $ACTION" >&2; usage >&2; exit 2 ;;
  esac
else
  usage >&2
  exit 2
fi

case "$TARGET" in
  all|keeper|workers|worker-1|worker-2|worker-3|worker-4) ;;
  *) echo "Unknown target: $TARGET" >&2; usage >&2; exit 2 ;;
esac
case "$LOG_TAIL" in
  ''|*[!0-9]*) echo "LOG_TAIL must be a positive integer" >&2; exit 2 ;;
esac

# Each entry is: display-name|ip|compose-subdirectory
KEEPER="ch-keeper|$KEEPER_IP|$REMOTE_BASE/docker/vms/ch-keeper"
WORKERS=(
  "ch-worker-1|$WORKER_1_IP|$REMOTE_BASE/docker/vms/ch-worker"
  "ch-worker-2|$WORKER_2_IP|$REMOTE_BASE/docker/vms/ch-worker"
  "ch-worker-3|$WORKER_3_IP|$REMOTE_BASE/docker/vms/ch-worker"
  "ch-worker-4|$WORKER_4_IP|$REMOTE_BASE/docker/vms/ch-worker"
)

run_one() {
  local entry=$1 name=$2 ip=$3 compose_dir=$4 command remote_dir
  case "$ACTION" in
    start)   command='docker compose up -d' ;;
    stop)    command='docker compose stop' ;;
    restart) command='docker compose restart' ;;
    status)  command='docker compose ps' ;;
    logs)        command="docker compose logs --tail $LOG_TAIL" ;;
    logs-follow) command="docker compose logs --tail $LOG_TAIL -f" ;;
    sync-env)    command='' ;;
    command)     command=$CUSTOM_COMMAND ;;
  esac

  printf -v remote_dir '%q' "$compose_dir"
  printf '[%s %s] %s\n' "$name" "$ip" "$ACTION"
  if [[ "$ACTION" == command ]]; then
    remote_command="cd $remote_dir && test -f docker-compose.yml && $command"
  else
    remote_command="cd $remote_dir && test -f docker-compose.yml && test -f .env && docker compose config >/dev/null && $command"
  fi
  ssh "${SSH_OPTS[@]}" "$VM_USER@$ip" "$remote_command"
}

run_entry() {
  local entry=$1 name ip dir
  IFS='|' read -r name ip dir <<< "$entry"
  run_one "$entry" "$name" "$ip" "$dir"
}

sync_env_entry() {
  local name=$1 ip=$2 compose_dir=$3 env_file=$4 local_env remote_dir remote_tmp
  local_env="${ENV_DIR:-docker/environmentals}/$env_file"
  if [[ ! -f "$local_env" ]]; then
    echo "Missing local env file: $local_env" >&2
    return 1
  fi
  if grep -Eq '^CLICKHOUSE_PASSWORD=(CHANGE_ME.*|replace-with-a-strong-password)?$' "$local_env"; then
    echo "Set a strong CLICKHOUSE_PASSWORD in $local_env before syncing." >&2
    return 1
  fi

  printf -v remote_dir '%q' "$compose_dir"
  printf -v remote_tmp '%q' "$compose_dir/.env.vm-docker-tmp"
  printf '[%s %s] syncing %s\n' "$name" "$ip" "$local_env"
  ssh "${SSH_OPTS[@]}" "$VM_USER@$ip" \
    "mkdir -p $remote_dir && chmod 700 $remote_dir"
  scp -q "${SSH_OPTS[@]}" "$local_env" \
    "$VM_USER@$ip:$compose_dir/.env.vm-docker-tmp"
  ssh "${SSH_OPTS[@]}" "$VM_USER@$ip" \
    "chmod 600 $remote_tmp && mv -f $remote_tmp $remote_dir/.env"
}

sync_keeper_env() {
  sync_env_entry ch-keeper "$KEEPER_IP" "$REMOTE_BASE/docker/vms/ch-keeper" ch-keeper.env
}

sync_worker_env() {
  local index=$1 name="ch-worker-$1" ip compose_dir
  case "$index" in
    1) ip=$WORKER_1_IP ;;
    2) ip=$WORKER_2_IP ;;
    3) ip=$WORKER_3_IP ;;
    4) ip=$WORKER_4_IP ;;
    *) echo "Invalid worker index: $index" >&2; return 2 ;;
  esac
  compose_dir="$REMOTE_BASE/docker/vms/ch-worker"
  sync_env_entry "$name" "$ip" "$compose_dir" "$name.env"
}

start_all() {
  run_entry "$KEEPER"
  # Give Keeper a moment to initialize before workers connect.
  sleep 5
  local worker
  for worker in "${WORKERS[@]}"; do run_entry "$worker"; done
}

stop_all() {
  local worker
  # Stop ClickHouse workers before their Keeper dependency.
  for worker in "${WORKERS[@]}"; do run_entry "$worker"; done
  run_entry "$KEEPER"
}

restart_all() {
  stop_all
  start_all
}

case "$TARGET" in
  all)
    case "$ACTION" in
      sync-env)
        sync_keeper_env
        for index in 1 2 3 4; do sync_worker_env "$index"; done
        ;;
      start) start_all ;;
      stop) stop_all ;;
      restart) restart_all ;;
      status|logs)
        run_entry "$KEEPER"
        local_worker=''
        for local_worker in "${WORKERS[@]}"; do run_entry "$local_worker"; done
        ;;
      logs-follow)
        echo "Use logs-follow with one target (keeper or worker-N), not all." >&2
        exit 2
        ;;
      command)
        run_entry "$KEEPER"
        for local_worker in "${WORKERS[@]}"; do run_entry "$local_worker"; done
        ;;
    esac
    ;;
  keeper)
    if [[ "$ACTION" == sync-env ]]; then
      sync_keeper_env
    else
      run_entry "$KEEPER"
    fi
    ;;
  workers)
    worker=''
    if [[ "$ACTION" == sync-env ]]; then
      for index in 1 2 3 4; do sync_worker_env "$index"; done
    else
      if [[ "$ACTION" == start ]]; then sleep 2; fi
      for worker in "${WORKERS[@]}"; do run_entry "$worker"; done
    fi
    ;;
  worker-1|worker-2|worker-3|worker-4)
    index=${TARGET#worker-}
    if [[ "$ACTION" == sync-env ]]; then
      sync_worker_env "$index"
    else
      run_entry "${WORKERS[$((index - 1))]}"
    fi
    ;; 
  *)
    echo "Unknown target: $TARGET" >&2
    usage >&2
    exit 2
    ;;
esac
