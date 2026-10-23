module.exports = {
  apps: [
    {
      name: "goldventure-frontend",
      cwd: "/var/www/goldventure/frontend",

      // Next's own binary, not `npm start`. pm2 cluster mode forks a Node
      // entry point through Node's cluster module, and it cannot do that with
      // npm in the way — npm is a shell wrapper, so pm2 would refuse cluster
      // mode or fork a wrapper that owns no listening socket.
      script: "./node_modules/next/dist/bin/next",
      // Loopback only. `next start` binds 0.0.0.0 by default and the droplet
      // has no host firewall, so until 2026-10-23 port 3000 answered the
      // internet directly — past nginx's TLS, bot mitigation and the
      // Server-Action header block. nginx proxies to 127.0.0.1:3000 (not
      // `localhost`, which it resolves to ::1 as well and would then 502 on
      // half its upstream attempts). Next has no HOSTNAME env for `start`;
      // only the flag does this.
      args: "start -H 127.0.0.1",

      // Two instances sharing one listening socket, so `pm2 reload` can cycle
      // them one at a time. A deploy used to restart the single process and the
      // site returned 502 for about a second while Next rebound; with a rolling
      // reload the other instance keeps answering. Measured before the change:
      // 4 consecutive 502s over ~0.87s on every deploy. Two, not "max": the
      // box has 8 vCPUs but gunicorn, three Celery workers and Postgres share
      // them, Next is I/O-bound here, and each instance is ~190 MB resident.
      exec_mode: "cluster",
      instances: 2,

      // Next never calls process.send('ready'), so pm2 must not wait for it:
      // with wait_ready on, every instance would count as failed at
      // listen_timeout and the rolling reload would kill the second instance
      // while the first was still binding — the gap the reload exists to close.
      // listen_timeout is how long pm2 gives an instance to bind before moving
      // on; kill_timeout how long an old instance gets to drain in-flight
      // requests after SIGINT before SIGKILL.
      wait_ready: false,
      listen_timeout: 10000,
      kill_timeout: 8000,

      // Memory: restart an instance gracefully at 600 MB RSS (a leak, not a
      // load). No V8 heap cap: a cap below this threshold turns a genuine
      // heap need into a hard "Reached heap limit" abort, which with
      // max_restarts below could leave both instances stopped; one guard,
      // the graceful one.
      max_memory_restart: "600M",

      // Crash loops: a process that dies within 10 s of starting is a failed
      // start, not an uptime reset; back off exponentially (100 ms doubling)
      // and give up after 10 such failures rather than spinning forever and
      // filling the error log — which is what six deploy-day builds in place
      // did on 2026-08-31 (~15,000 lines).
      min_uptime: "10s",
      max_restarts: 10,
      exp_backoff_restart_delay: 100,

      // One log file per stream for both instances, every line timestamped.
      // Without merge_logs, cluster mode writes goldventure-frontend-0 and -1
      // files that pm2-logrotate rotates separately.
      merge_logs: true,
      time: true,
      log_date_format: "YYYY-MM-DD HH:mm:ss Z",

      env: {
        NODE_ENV: "production",
        PORT: "3000",
        NEXT_PUBLIC_API_URL: "https://juniorminingintelligence.com/api",
        BACKEND_URL: "http://127.0.0.1:8000",
        NEXT_PUBLIC_WS_URL: "wss://juniorminingintelligence.com",
        NEXT_PUBLIC_GA_MEASUREMENT_ID: "G-3F3WN9C8RG",
        // No build/usage beacons from the production server.
        NEXT_TELEMETRY_DISABLED: "1",
      },
    },
  ],
};
