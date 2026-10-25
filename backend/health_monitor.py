#!/usr/bin/env python3
"""
Health Monitor for GoldVenture Services
Checks critical services and sends email alerts when they fail.
Run via cron every 5 minutes.

Two kinds of check (audit 2026-10-24):
- systemd units: `active`, `reloading` and `activating` all count as up. A
  unit caught mid-reload (gunicorn on a deploy, postgresql on a pg_hba
  prune) used to read as down and be restarted, which turned a
  zero-downtime reload into an outage.
- HTTP probes of the two listeners nginx fronts: Next.js on :3000 (pm2, not
  a systemd unit, so `is-active` never saw it) and gunicorn on :8000. A
  probe alerts after two consecutive failures (one cron tick of slack for a
  deploy or a pm2 reload) and, for pm2, runs `pm2 resurrect` once.
"""

import subprocess
import json
import shutil
import urllib.request
import urllib.error
import os
import sys
from datetime import datetime
from pathlib import Path

# Load environment from .env file
env_file = Path('/var/www/goldventure/backend/.env')
if env_file.exists():
    for line in env_file.read_text().splitlines():
        if '=' in line and not line.startswith('#'):
            key, _, value = line.partition('=')
            os.environ.setdefault(key.strip(), value.strip())

# Configuration
ALERT_EMAIL = 'adamdasovich@gmail.com'
SENDGRID_API_KEY = os.environ.get('EMAIL_HOST_PASSWORD', '')
FROM_EMAIL = 'info@juniorminingintelligence.com'

# Services to monitor (systemd units)
CRITICAL_SERVICES = [
    'gunicorn',
    'daphne',
    'redis-server',
    'postgresql',
    'nginx',
    'celery-worker',
    'celery-scrape',
    'celery-interactive',
    'celery-beat',
    'chromadb',
    'gpu-orchestrator',
]

# systemctl is-active states that mean the unit is up or on its way up.
UP_STATES = {'active', 'reloading', 'activating'}

# HTTP probes: (name, url, remedy). The headers make Django treat the probe
# as the HTTPS request nginx would forward (otherwise SECURE_SSL_REDIRECT
# answers 301) and make Next.js resolve the right host.
HTTP_PROBES = [
    ('frontend-http (pm2 :3000)', 'http://127.0.0.1:3000/', 'pm2'),
    ('api-http (gunicorn :8000)', 'http://127.0.0.1:8000/api/indexes/', None),
]
PROBE_HEADERS = {
    'Host': 'juniorminingintelligence.com',
    'X-Forwarded-Proto': 'https',
    'User-Agent': 'goldventure-health-monitor',
}
PROBE_FAILURES_TO_ALERT = 2

STATE_FILE = Path('/var/run/health_monitor_state')
LOG_FILE = Path('/var/log/health_monitor.log')

def log(msg):
    timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    log_line = f"[{timestamp}] {msg}"
    print(log_line)
    with open(LOG_FILE, 'a') as f:
        f.write(log_line + '\n')

def get_service_state(service_name):
    try:
        result = subprocess.run(
            ['systemctl', 'is-active', service_name],
            capture_output=True, text=True, timeout=10
        )
        return result.stdout.strip()
    except Exception:
        return 'unknown'

def get_service_status(service_name):
    return get_service_state(service_name) in UP_STATES

def get_failed_services():
    return [s for s in CRITICAL_SERVICES if not get_service_status(s)]

def http_probe(url):
    """True when the listener answers with a non-5xx status."""
    req = urllib.request.Request(url, headers=PROBE_HEADERS, method='GET')
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return 200 <= resp.status < 500
    except urllib.error.HTTPError as e:
        # A 4xx is still an answer from a running process; a 5xx is not health.
        return e.code < 500
    except Exception as e:
        log(f"Probe {url} failed: {e}")
        return False

def load_previous_state():
    """{'failed': set(...), 'probe_failures': {name: consecutive_count}}.

    The file was a bare newline list of failed units until 2026-10-24; that
    shape is still read so the first run after the change does not alert on
    every unit as 'recovered'."""
    state = {'failed': set(), 'probe_failures': {}}
    try:
        if STATE_FILE.exists():
            content = STATE_FILE.read_text().strip()
            if not content:
                return state
            if content.startswith('{'):
                data = json.loads(content)
                state['failed'] = set(data.get('failed', []))
                state['probe_failures'] = {
                    k: int(v) for k, v in (data.get('probe_failures') or {}).items()
                }
            else:
                state['failed'] = set(content.split('\n'))
    except Exception:
        pass
    return state

def save_state(failed, probe_failures):
    STATE_FILE.write_text(json.dumps({
        'failed': sorted(failed),
        'probe_failures': probe_failures,
    }))

def send_email(subject, body):
    if not SENDGRID_API_KEY:
        log("No SendGrid API key configured")
        return False

    data = {
        "personalizations": [{"to": [{"email": ALERT_EMAIL}]}],
        "from": {"email": FROM_EMAIL},
        "subject": subject,
        "content": [{"type": "text/plain", "value": body}]
    }

    req = urllib.request.Request(
        'https://api.sendgrid.com/v3/mail/send',
        data=json.dumps(data).encode('utf-8'),
        headers={
            'Authorization': f'Bearer {SENDGRID_API_KEY}',
            'Content-Type': 'application/json'
        },
        method='POST'
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            log(f"Email sent: {subject}")
            return True
    except urllib.error.HTTPError as e:
        log(f"SendGrid error {e.code}: {e.read().decode()}")
        return False
    except Exception as e:
        log(f"Email failed: {e}")
        return False

def attempt_restart(service_name):
    # Re-read the state right before acting: a unit seen `reloading` or
    # `activating` is coming up on its own, and postgresql in particular must
    # never be restarted under a reload.
    state = get_service_state(service_name)
    if state in UP_STATES:
        log(f"Not restarting {service_name}: state is {state}")
        return True
    try:
        log(f"Auto-restarting {service_name} (state: {state})...")
        subprocess.run(['systemctl', 'restart', service_name], timeout=60)
        return True
    except Exception as e:
        log(f"Restart failed: {e}")
        return False

def pm2_resurrect():
    """Bring back the saved pm2 process list (the frontend). Once per outage."""
    pm2 = shutil.which('pm2') or '/usr/local/bin/pm2'
    try:
        log("Frontend probe failed twice; running pm2 resurrect...")
        result = subprocess.run([pm2, 'resurrect'], capture_output=True, text=True, timeout=60)
        log(f"pm2 resurrect exit {result.returncode}: {(result.stdout or result.stderr).strip()[:300]}")
        return result.returncode == 0
    except Exception as e:
        log(f"pm2 resurrect failed: {e}")
        return False

def run_probes(previous_counts):
    """Returns (failed_probe_names, new_counts). A probe counts as failed
    once it has missed PROBE_FAILURES_TO_ALERT times in a row."""
    failed = set()
    counts = {}
    for name, url, remedy in HTTP_PROBES:
        if http_probe(url):
            counts[name] = 0
            continue
        counts[name] = previous_counts.get(name, 0) + 1
        if counts[name] >= PROBE_FAILURES_TO_ALERT:
            failed.add(name)
        if counts[name] == PROBE_FAILURES_TO_ALERT and remedy == 'pm2':
            pm2_resurrect()
    return failed, counts

def main():
    previous = load_previous_state()
    previous_failed = previous['failed']

    failed_units = set(get_failed_services())
    failed_probes, probe_counts = run_probes(previous['probe_failures'])
    current_failed = failed_units | failed_probes

    newly_failed = current_failed - previous_failed
    recovered = previous_failed - current_failed

    # Auto-restart newly failed services (units only; probes have their own remedy)
    restart_results = {}
    for service in sorted(newly_failed & set(CRITICAL_SERVICES)):
        restart_results[service] = attempt_restart(service)

    # Re-check after restarts
    if restart_results:
        import time
        time.sleep(5)
        failed_units = set(get_failed_services())
        current_failed = failed_units | failed_probes
        newly_failed = current_failed - previous_failed
        recovered = previous_failed - current_failed

    # Send alerts
    if newly_failed:
        subject = f"🔴 ALERT: {len(newly_failed)} GoldVenture service(s) DOWN"
        body = f"""GoldVenture Health Monitor Alert
Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')}
Server: 137.184.168.166

FAILED SERVICES:
""" + '\n'.join(f"  - {s}" for s in sorted(newly_failed)) + """

SSH to investigate: ssh root@137.184.168.166
"""
        send_email(subject, body)

    if recovered:
        subject = f"🟢 RECOVERED: {len(recovered)} GoldVenture service(s) back online"
        body = f"""Services recovered:
""" + '\n'.join(f"  - {s}" for s in sorted(recovered))
        send_email(subject, body)

    save_state(current_failed, probe_counts)

    if current_failed:
        log(f"DOWN: {', '.join(sorted(current_failed))}")
        sys.exit(1)
    else:
        pending = [n for n, c in probe_counts.items() if c]
        log("All healthy" + (f" (probe miss, watching: {', '.join(pending)})" if pending else ""))
        sys.exit(0)

if __name__ == '__main__':
    main()
