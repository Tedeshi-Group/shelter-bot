#!/usr/bin/env bash
set -euo pipefail

ZAPRET_DIR="${ZAPRET_DIR:-/opt/zapret}"
ZAPRET_ENABLED="${ZAPRET_ENABLED:-1}"
ZAPRET_QNUM="${ZAPRET_QNUM:-200}"
ZAPRET_DEBUG="${ZAPRET_DEBUG:-0}"
ZAPRET_HOSTLIST="${ZAPRET_HOSTLIST:-/etc/zapret/discord-hosts.txt}"
ZAPRET_FAKE_TLS="${ZAPRET_FAKE_TLS:-${ZAPRET_DIR}/files/fake/tls_clienthello_www_google_com.bin}"
ZAPRET_DPI_DESYNC="${ZAPRET_DPI_DESYNC:-fake,fakedsplit}"
ZAPRET_DPI_SPLIT_POS="${ZAPRET_DPI_SPLIT_POS:-1,midsld}"
ZAPRET_DPI_FOOLING="${ZAPRET_DPI_FOOLING:-badseq,ts}"
ZAPRET_DPI_BADSEQ="${ZAPRET_DPI_BADSEQ:-2}"
ZAPRET_DPI_BADACK="${ZAPRET_DPI_BADACK:--66000}"
ZAPRET_DPI_TS_INC="${ZAPRET_DPI_TS_INC:--600000}"
ZAPRET_DPI_REPEATS="${ZAPRET_DPI_REPEATS:-8}"
ZAPRET_TCP_PORTS="${ZAPRET_TCP_PORTS:-443,2053,2083,2087,2096,8443}"
ZAPRET_FWMARK="${ZAPRET_FWMARK:-0x40000000}"
ZAPRET_PIDFILE="/tmp/nfqws.pid"

if [[ $# -eq 0 ]]; then
    echo "[zapret] ERROR: no command provided to entrypoint" >&2
    exit 1
fi

if [[ "${ZAPRET_ENABLED}" != "1" ]]; then
    echo "[zapret] disabled (ZAPRET_ENABLED=${ZAPRET_ENABLED})"
    exec "$@"
fi

ARCH="$(uname -m)"
NFQWS_BIN="${ZAPRET_DIR}/binaries/linux-${ARCH}/nfqws"
if [[ ! -x "${NFQWS_BIN}" ]]; then
    NFQWS_BIN="${ZAPRET_DIR}/binaries/linux-x86_64/nfqws"
fi
if [[ ! -x "${NFQWS_BIN}" ]]; then
    echo "[zapret] ERROR: nfqws binary not found in ${ZAPRET_DIR}/binaries/" >&2
    exit 1
fi

if [[ ! -f "${ZAPRET_HOSTLIST}" ]]; then
    echo "[zapret] ERROR: hostlist not found: ${ZAPRET_HOSTLIST}" >&2
    exit 1
fi

if [[ ! -f "${ZAPRET_FAKE_TLS}" ]]; then
    echo "[zapret] ERROR: fake TLS blob not found: ${ZAPRET_FAKE_TLS}" >&2
    exit 1
fi

# Best-effort conntrack tweak inside container netns.
sysctl -w net.netfilter.nf_conntrack_tcp_be_liberal=1 2>/dev/null || true

# Route only outbound Discord-capable TCP ports from this container's own netns
# to NFQUEUE (--queue-bypass guarantees networking keeps working if nfqws stops).
# Private / loopback / LAN / Docker-network destinations return immediately.
iptables -t mangle -N ZAPRET_OUT 2>/dev/null || iptables -t mangle -F ZAPRET_OUT
iptables -t mangle -A ZAPRET_OUT -o lo -j RETURN
for net in 127.0.0.0/8 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 224.0.0.0/4; do
    iptables -t mangle -A ZAPRET_OUT -d "${net}" -j RETURN
done
iptables -t mangle -A ZAPRET_OUT -p tcp \
    -m multiport --dports "${ZAPRET_TCP_PORTS}" \
    -m mark ! --mark "${ZAPRET_FWMARK}/${ZAPRET_FWMARK}" \
    -j NFQUEUE --queue-num "${ZAPRET_QNUM}" --queue-bypass
iptables -t mangle -C OUTPUT -j ZAPRET_OUT 2>/dev/null || iptables -t mangle -A OUTPUT -j ZAPRET_OUT

NFQWS_ARGS=(
    --qnum="${ZAPRET_QNUM}"
    --debug="${ZAPRET_DEBUG}"
    --filter-tcp="${ZAPRET_TCP_PORTS}"
    --hostlist="${ZAPRET_HOSTLIST}"
    --dpi-desync="${ZAPRET_DPI_DESYNC}"
    --dpi-desync-split-pos="${ZAPRET_DPI_SPLIT_POS}"
    --dpi-desync-fooling="${ZAPRET_DPI_FOOLING}"
    --dpi-desync-badseq-increment="${ZAPRET_DPI_BADSEQ}"
    --dpi-desync-badack-increment="${ZAPRET_DPI_BADACK}"
    --dpi-desync-ts-increment="${ZAPRET_DPI_TS_INC}"
    --dpi-desync-fake-tls="@${ZAPRET_FAKE_TLS}"
    --dpi-desync-fake-tls-mod=rnd,dupsid,sni=www.google.com
    --dpi-desync-repeats="${ZAPRET_DPI_REPEATS}"
)

if [[ -n "${ZAPRET_EXTRA_ARGS:-}" ]]; then
    # shellcheck disable=SC2206
    EXTRA_ARGS=( ${ZAPRET_EXTRA_ARGS} )
    NFQWS_ARGS+=("${EXTRA_ARGS[@]}")
fi

if ! "${NFQWS_BIN}" --dry-run "${NFQWS_ARGS[@]}" >/dev/null 2>&1; then
    echo "[zapret] ERROR: invalid nfqws arguments:" >&2
    "${NFQWS_BIN}" --dry-run "${NFQWS_ARGS[@]}" || true
    exit 1
fi

rm -f "${ZAPRET_PIDFILE}"
NFQWS_LOOP_PID=""
CHILD_PID=""

cleanup() {
    if [[ -n "${CHILD_PID}" ]]; then
        kill -TERM "${CHILD_PID}" 2>/dev/null || true
    fi
    if [[ -n "${NFQWS_LOOP_PID}" ]]; then
        kill -TERM "${NFQWS_LOOP_PID}" 2>/dev/null || true
        wait "${NFQWS_LOOP_PID}" 2>/dev/null || true
    fi
}
trap cleanup TERM INT

(
    CURRENT_NFQ_PID=""
    trap 'if [[ -n "${CURRENT_NFQ_PID}" ]]; then kill -TERM "${CURRENT_NFQ_PID}" 2>/dev/null || true; wait "${CURRENT_NFQ_PID}" 2>/dev/null || true; fi; rm -f "${ZAPRET_PIDFILE}"; exit 0' TERM INT
    FIRST_RUN=1
    while true; do
        rm -f "${ZAPRET_PIDFILE}"
        if [[ "${FIRST_RUN}" == "1" ]]; then
            echo "[zapret] starting nfqws (qnum=${ZAPRET_QNUM}, ports=${ZAPRET_TCP_PORTS})"
        else
            echo "[zapret] WARNING: nfqws exited, restarting in 2s..." >&2
            sleep 2
        fi
        START_TS="$(date +%s)"
        "${NFQWS_BIN}" --pidfile="${ZAPRET_PIDFILE}" "${NFQWS_ARGS[@]}" &
        CURRENT_NFQ_PID=$!
        set +e
        wait "${CURRENT_NFQ_PID}"
        RC=$?
        set -e
        CURRENT_NFQ_PID=""
        ELAPSED=$(( $(date +%s) - START_TS ))
        if [[ "${FIRST_RUN}" == "1" && "${RC}" -ne 0 && "${ELAPSED}" -lt 2 ]]; then
            exit "${RC}"
        fi
        FIRST_RUN=0
    done
) &
NFQWS_LOOP_PID=$!

STARTED=0
for _ in 1 2 3 4 5 6 7 8 9 10; do
    if [[ -f "${ZAPRET_PIDFILE}" ]]; then
        pid="$(cat "${ZAPRET_PIDFILE}" 2>/dev/null || true)"
        if [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null; then
            STARTED=1
            break
        fi
    fi
    sleep 0.2
done

if [[ "${STARTED}" != "1" ]]; then
    echo "[zapret] ERROR: nfqws failed to start. Check cap_add (NET_ADMIN, NET_RAW) and host kernel modules nfnetlink_queue + xt_NFQUEUE." >&2
    cleanup
    exit 1
fi

echo "[zapret] nfqws started (qnum=${ZAPRET_QNUM}, ports=${ZAPRET_TCP_PORTS}, hostlist=${ZAPRET_HOSTLIST})"

"$@" &
CHILD_PID=$!
set +e
wait "${CHILD_PID}"
EXIT_CODE=$?
set -e

cleanup
exit "${EXIT_CODE}"
