"""Create (or show) the DigitalOcean Cloud Firewall for the main droplet.

Rules (decided 2026-10-23):
  inbound  tcp 22, 80, 443      from anywhere (v4 + v6)
  inbound  tcp 5432             from the tor1 default VPC only (10.118.0.0/20):
                                the GPU worker reaches PostgreSQL over the VPC
                                (gpu_orchestrator.MAIN_SERVER_PRIVATE_IP)
  inbound  icmp                 from anywhere (ping, path MTU)
  outbound tcp/udp/icmp         to anywhere
Everything else inbound is dropped at DigitalOcean's edge: 3000 (Next), 8000
(gunicorn), 8001 (daphne), 8002 (Chroma), 6379 (Redis is loopback anyway;
Chroma too since 2026-11-29).

The token must carry firewall read/write scope; the orchestrator's token is
droplet-only and gets 403. Put it in /root/.do_firewall_token (mode 600) and run:
  python3 /root/create_firewall.py            # dry run: prints the request
  python3 /root/create_firewall.py --apply    # creates it and attaches the droplet
Never prints the token.
"""
import json
import sys
import urllib.request
import urllib.error

NAME = 'goldventure-main'
VPC_RANGE = '10.118.0.0/20'
ANY = {'addresses': ['0.0.0.0/0', '::/0']}


def token():
    with open('/root/.do_firewall_token') as f:
        t = f.read().strip()
    if len(t) < 20:
        sys.exit('token file looks empty')
    return t


def api(method, path, body=None):
    req = urllib.request.Request(
        'https://api.digitalocean.com/v2/' + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={'Authorization': 'Bearer ' + token(), 'Content-Type': 'application/json'},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, (json.load(r) if r.status != 204 else {})
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or '{}')


def metadata(p):
    return urllib.request.urlopen('http://169.254.169.254/metadata/v1/' + p, timeout=5).read().decode().strip()


droplet_id = int(metadata('id'))
body = {
    'name': NAME,
    'inbound_rules': [
        {'protocol': 'tcp', 'ports': '22', 'sources': ANY},
        {'protocol': 'tcp', 'ports': '80', 'sources': ANY},
        {'protocol': 'tcp', 'ports': '443', 'sources': ANY},
        {'protocol': 'tcp', 'ports': '5432', 'sources': {'addresses': [VPC_RANGE]}},
        {'protocol': 'icmp', 'sources': ANY},
    ],
    'outbound_rules': [
        {'protocol': 'tcp', 'ports': 'all', 'destinations': ANY},
        {'protocol': 'udp', 'ports': 'all', 'destinations': ANY},
        {'protocol': 'icmp', 'destinations': ANY},
    ],
    'droplet_ids': [droplet_id],
}

status, existing = api('GET', 'firewalls?per_page=200')  # default page is 20; a miss here would create a duplicate
if status != 200:
    sys.exit(f'GET firewalls -> {status}: {existing}  (token lacks firewall scope?)')
have = [f for f in existing.get('firewalls', []) if f['name'] == NAME]
print(f'droplet {droplet_id}; existing firewalls: {[f["name"] for f in existing.get("firewalls", [])]}')

if '--apply' not in sys.argv:
    print('DRY RUN. Would', 'update' if have else 'create', 'with:')
    print(json.dumps(body, indent=1))
    sys.exit(0)

# Sanity: never attach a rule set without SSH in it.
assert any(r['ports'] == '22' for r in body['inbound_rules'] if r['protocol'] == 'tcp')

if have:
    # PUT replaces the whole firewall: keep every droplet and tag attached
    # since, or an update to the rules would silently detach them.
    body['droplet_ids'] = sorted(set(have[0].get('droplet_ids', [])) | {droplet_id})
    if have[0].get('tags'):
        body['tags'] = have[0]['tags']
    status, out = api('PUT', f'firewalls/{have[0]["id"]}', body)
else:
    status, out = api('POST', 'firewalls', body)
print(status, json.dumps(out)[:600])
if status not in (200, 201, 202):
    sys.exit(1)
fw = out['firewall']
print('firewall', fw['id'], 'status', fw['status'], 'droplets', fw['droplet_ids'])
print('inbound:', [(r['protocol'], r.get('ports'), r['sources']) for r in fw['inbound_rules']])
