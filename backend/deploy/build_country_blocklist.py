#!/usr/bin/env python3
"""Build nginx's country block list: /etc/nginx/snippets/country-ranges.conf.

The file is one `geo $blocked_country { ranges; ... }` block holding the IPv4
ranges of COUNTRIES. nginx/snippets/bot-mitigation.conf answers 444 to every
request it marks, on both hosts, as it does for the crawler-farm ranges in
bot-ranges.conf. The site has no AAAA record and nginx listens on IPv4 only,
so IPv6 ranges are left out.

Why (2026-11-26, the owner's decision). GA4, 28 days: China 437 sessions, 7
engaged, 1.5 s average; Singapore 593 / 26 / 3.5 s; Brazil 106 / 12; Russia
43 / 5. In 7 days of access logs the four sent about 98,000 requests and not
one sign-in or registration. China's are single loads of an
/ask-socrates?q= chip link, each from a different China Unicom / China
Mobile address; Singapore's are the crawler farm again, on Tencent and
Huawei Cloud ranges beside the ones blocked on 2026-11-03; Brazil's and
Russia's are mostly the same crawler on residential proxies (Windows Chrome
at 1280x1200). The cost is the few real readers there, and Yandex's and
Baidu's crawlers.

Brazil was released on 2026-12-04 (the owner's decision, whole site; China,
Russia and Singapore stay). It came up because a reader in a blocked country
gets a broken picture where another site embeds the index chart. The crawler
behind Brazil's numbers exits through many countries, so the block had not
ended it, and GA4 drops that crawler's 1280x1200 sessions by its own filter.

Source: DB-IP's free IP to Country Lite table, a new file each month
(IP Geolocation by DB-IP, https://db-ip.com, CC BY 4.0). Geolocation, as
GA4's country is, not the registry's country: Huawei Cloud ranges registered
in Hong Kong and Mexico that GA4 shows as Singapore are in it as SG.

Usage (as root on the server; stdlib only):

    python3 build_country_blocklist.py                  # dry run: build, compare, write nothing
    python3 build_country_blocklist.py --write PATH     # dry run that also saves the built file
    python3 build_country_blocklist.py --apply          # install, nginx -t, reload
    python3 build_country_blocklist.py --apply --no-reload

To block or release a country, edit COUNTRIES, commit, pull, run --apply.
Monthly from /etc/cron.d/goldventure-country-blocklist (deploy/cron-country-blocklist).

The networks in ALLOW are cut out of the list (link-preview fetchers that
sit in Singapore). After adding a country, replay the access logs against
the built file (--write) and look at the named clients on it before --apply.

So are the ranges the search and AI crawlers' operators publish
(CRAWLER_RANGE_LISTS, fetched at every build; 2026-12-11, the owner's
"AI crawlers stay allowed"). In the 14 days to 2026-12-11 the block refused
157 ChatGPT-User fetches from 9.129.48.x: OpenAI publishes 9.129.0.0/16 for
that fetcher and DB-IP places the range in Singapore. A list that does not
load, holds no IPv4 prefix or names a network wider than MAX_CRAWLER_PREFIX
refuses the build, so the installed file, which kept the last good lists
open, stays in place.

A build is refused when a country has under MIN_RANGES ranges (a cut-off
download would lift a block without a word), when the addresses covered
moved by more than half against the installed file (--force overrides), or
when an address in NEVER is inside it. --apply keeps the installed file if
`nginx -t` fails with the new one.
"""
import argparse
import csv
import datetime
import gzip
import io
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

COUNTRIES = ('CN', 'RU', 'SG')

LIVE = '/etc/nginx/snippets/country-ranges.conf'
# Not beside the live file: a directory nginx is ever pointed at with a
# wildcard loads every file in it (the .bak in sites-enabled, 2026-08-14).
PREVIOUS = '/var/backups/nginx-country-ranges.conf.prev'
URL = 'https://download.db-ip.com/free/dbip-country-lite-%s.csv.gz'
MAX_DOWNLOAD = 60 * 1024 * 1024
MIN_RANGES = 1000

# Networks kept open inside a blocked country: services with a data centre
# there that fetch pages for readers elsewhere. Found on 2026-11-26 by
# replaying 14 days of logs against the list (every named client whose
# address fell on it): Facebook's link-preview fetcher made 334 requests from
# 57.141.12.0/23 and LinkedIn's 7 of its 18 from LINKEDIN-SG, both placed in
# Singapore. Googlebot, bingbot, Applebot, Stripe, Twitterbot and WhatsApp
# had no address on the list.
ALLOW = {
    '57.141.0.0/16': 'Meta, AS32934 (facebookexternalhit, meta-externalagent)',
    '103.20.92.0/22': 'LinkedIn Singapore, AS14413 (LinkedInBot)',
}

# The crawlers' own published ranges, each a JSON of {"prefixes":
# [{"ipv4Prefix": ...}]}, cut out of the list like ALLOW. All eleven loaded
# on 2026-12-11 (widest prefix OpenAI's ChatGPT-User 9.129.0.0/16).
CRAWLER_RANGE_LISTS = {
    'OpenAI ChatGPT-User': 'https://openai.com/chatgpt-user.json',
    'OpenAI OAI-SearchBot': 'https://openai.com/searchbot.json',
    'OpenAI GPTBot': 'https://openai.com/gptbot.json',
    'Googlebot': 'https://developers.google.com/static/search/apis/ipranges/googlebot.json',
    'Google special crawlers':
        'https://developers.google.com/static/search/apis/ipranges/special-crawlers.json',
    'Google user-triggered fetchers':
        'https://developers.google.com/static/search/apis/ipranges/user-triggered-fetchers.json',
    'Google user-triggered fetchers (Google)':
        'https://developers.google.com/static/search/apis/ipranges/user-triggered-fetchers-google.json',
    'Bingbot': 'https://www.bing.com/toolbox/bingbot.json',
    'PerplexityBot': 'https://www.perplexity.com/perplexitybot.json',
    'Perplexity-User': 'https://www.perplexity.com/perplexity-user.json',
    'Applebot': 'https://search.developer.apple.com/applebot.json',
}
# A published prefix wider than this is refused: a list gone wrong must not
# open a sixteenth of the internet.
MAX_CRAWLER_PREFIX = 12
MAX_LIST_BYTES = 2 * 1024 * 1024

# Addresses that must never be refused. A table that puts one of them in a
# blocked country is wrong, and the build stops.
NEVER = {
    '137.184.168.166': 'this server',
    '24.104.163.58': "the owner's network",
    '66.249.66.1': 'Googlebot',
    '207.46.13.156': 'bingbot',
    '3.18.12.63': 'Stripe webhooks',
    '54.187.174.169': 'Stripe webhooks',
    '57.141.12.10': 'Facebook link previews (ALLOW)',
    '103.20.93.10': 'LinkedIn link previews (ALLOW)',
    '9.129.48.6': "ChatGPT-User (OpenAI's list; refused until 2026-12-11)",
    '8.8.8.8': 'Google DNS (a table sanity check)',
}


def download():
    """The newest table: this month's, or last month's while this month's is
    not published yet. Returns (label, rows)."""
    today = datetime.datetime.now(datetime.timezone.utc).date()
    first = today.replace(day=1)
    months = [first, (first - datetime.timedelta(days=1)).replace(day=1)]
    last_error = None
    for month in months:
        label = month.strftime('%Y-%m')
        request = urllib.request.Request(URL % label, headers={'User-Agent': 'curl/8.5.0'})
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                raw = response.read(MAX_DOWNLOAD + 1)
        except urllib.error.HTTPError as error:
            last_error = 'HTTP %s for %s' % (error.code, label)
            continue
        except OSError as error:
            last_error = '%s for %s' % (error, label)
            continue
        if len(raw) > MAX_DOWNLOAD:
            raise SystemExit('refused: the table for %s is over %d bytes' % (label, MAX_DOWNLOAD))
        text = gzip.decompress(raw).decode('utf-8', errors='replace')
        return label, csv.reader(io.StringIO(text))
    raise SystemExit('refused: no table could be downloaded (%s)' % last_error)


def crawler_networks(lists=None, fetch=None):
    """{ipv4 prefix: label} from every list in CRAWLER_RANGE_LISTS, and
    {label: prefixes read}. Refuses the build (SystemExit) when a list does
    not load, is not the expected JSON, holds no IPv4 prefix, or names a
    network wider than /MAX_CRAWLER_PREFIX."""
    lists = CRAWLER_RANGE_LISTS if lists is None else lists
    fetch = fetch or _fetch_json
    networks, counts = {}, {}
    for label, url in lists.items():
        try:
            data = fetch(url)
            prefixes = [p['ipv4Prefix'] for p in data['prefixes'] if 'ipv4Prefix' in p]
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise SystemExit('refused: crawler list %s (%s) did not load: %s' % (label, url, error))
        if not prefixes:
            raise SystemExit('refused: crawler list %s (%s) holds no IPv4 prefix' % (label, url))
        for text in prefixes:
            try:
                network = ipaddress.IPv4Network(text)
            except ValueError as error:
                raise SystemExit('refused: crawler list %s has %r: %s' % (label, text, error))
            if network.prefixlen < MAX_CRAWLER_PREFIX:
                raise SystemExit('refused: crawler list %s names %s, wider than /%d'
                                 % (label, network, MAX_CRAWLER_PREFIX))
            networks[str(network)] = label
        counts[label] = len(prefixes)
    return networks, counts


def _fetch_json(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'curl/8.5.0'})
    with urllib.request.urlopen(request, timeout=60) as response:
        raw = response.read(MAX_LIST_BYTES + 1)
    if len(raw) > MAX_LIST_BYTES:
        raise ValueError('over %d bytes' % MAX_LIST_BYTES)
    return json.loads(raw.decode('utf-8'))


def build(rows, countries, kept_open=None):
    """([(start, end)] merged and ascending, {cc: [ranges, addresses]}).
    ALLOW and kept_open (the crawler networks) are cut out."""
    found = []
    per_country = {cc: [0, 0] for cc in countries}
    for row in rows:
        if len(row) < 3 or row[2] not in per_country or ':' in row[0]:
            continue
        try:
            start = int(ipaddress.IPv4Address(row[0]))
            end = int(ipaddress.IPv4Address(row[1]))
        except ValueError:
            continue
        if end < start:
            continue
        found.append((start, end))
        per_country[row[2]][0] += 1
        per_country[row[2]][1] += end - start + 1
    found.sort()
    merged = []
    for start, end in found:
        if merged and start <= merged[-1][1] + 1:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return subtract(merged, {**ALLOW, **(kept_open or {})}), per_country


def subtract(merged, networks):
    """The merged ranges less the given networks."""
    holes = sorted((int(n.network_address), int(n.broadcast_address))
                   for n in (ipaddress.IPv4Network(text) for text in networks))
    out = []
    for start, end in merged:
        at = start
        for hole_start, hole_end in holes:
            if hole_end < at or hole_start > end:
                continue
            if hole_start > at:
                out.append((at, hole_start - 1))
            at = max(at, hole_end + 1)
            if at > end:
                break
        if at <= end:
            out.append((at, end))
    return out


def covers(merged, address):
    n = int(ipaddress.IPv4Address(address))
    low, high = 0, len(merged) - 1
    while low <= high:
        mid = (low + high) // 2
        if merged[mid][1] < n:
            low = mid + 1
        elif merged[mid][0] > n:
            high = mid - 1
        else:
            return True
    return False


def render(merged, per_country, label, crawler_counts=None):
    total = sum(end - start + 1 for start, end in merged)
    now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    lines = [
        '# GENERATED by backend/deploy/build_country_blocklist.py. Do not edit:',
        '# change COUNTRIES in that script and run it with --apply.',
        '# Built %s from dbip-country-lite-%s' % (now, label),
        '# (IP Geolocation by DB-IP, https://db-ip.com, CC BY 4.0).',
        '# Sets $blocked_country, which bot-mitigation.conf answers with 444.',
        '# countries: %s' % ' '.join(sorted(per_country)),
    ]
    for cc in sorted(per_country):
        lines.append('# %s ranges=%d addresses=%d' % (cc, per_country[cc][0], per_country[cc][1]))
    for network in sorted(ALLOW):
        lines.append('# kept open: %s  %s' % (network, ALLOW[network]))
    for crawler in sorted(crawler_counts or {}):
        lines.append('# kept open: %d published prefixes of %s  %s'
                     % (crawler_counts[crawler], crawler, CRAWLER_RANGE_LISTS.get(crawler, '')))
    lines.append('# merged ranges=%d addresses=%d' % (len(merged), total))
    lines.append('geo $blocked_country {')
    lines.append('    ranges;')
    lines.append('    default 0;')
    for start, end in merged:
        lines.append('    %s-%s 1;' % (ipaddress.IPv4Address(start), ipaddress.IPv4Address(end)))
    lines.append('}')
    return '\n'.join(lines) + '\n', total


def installed():
    """(countries, addresses) of the installed file, or (None, None)."""
    try:
        with open(LIVE, encoding='utf-8') as f:
            head = f.read(4000)
    except OSError:
        return None, None
    countries = re.search(r'^# countries: (.+)$', head, re.M)
    total = re.search(r'^# merged ranges=\d+ addresses=(\d+)$', head, re.M)
    return (tuple(countries.group(1).split()) if countries else None,
            int(total.group(1)) if total else None)


def nginx_test():
    result = subprocess.run(['nginx', '-t'], capture_output=True, text=True)
    return result.returncode == 0, (result.stderr or result.stdout).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--apply', action='store_true', help='install the file, test nginx, reload')
    parser.add_argument('--no-reload', action='store_true', help='with --apply: install and test only')
    parser.add_argument('--write', metavar='PATH', help='also save the built file here (dry run)')
    parser.add_argument('--countries', help='comma-separated codes, instead of COUNTRIES (for a trial)')
    parser.add_argument('--force', action='store_true', help='accept a large change in addresses covered')
    args = parser.parse_args()

    countries = tuple(sorted(c.strip().upper() for c in args.countries.split(','))) \
        if args.countries else tuple(sorted(COUNTRIES))
    kept_open, crawler_counts = crawler_networks()
    label, rows = download()
    merged, per_country = build(rows, countries, kept_open)
    text, total = render(merged, per_country, label, crawler_counts)

    print('crawler lists: %d prefixes from %d lists (%s)' % (
        len(kept_open), len(crawler_counts),
        ', '.join('%s %d' % (k, v) for k, v in sorted(crawler_counts.items()))))
    print('table: dbip-country-lite-%s' % label)
    for cc in countries:
        print('  %s  %6d ranges  %11d addresses' % (cc, per_country[cc][0], per_country[cc][1]))
    print('  merged: %d ranges, %d addresses (%.1f%% of IPv4)' % (
        len(merged), total, 100.0 * total / 2 ** 32))

    short = [cc for cc in countries if per_country[cc][0] < MIN_RANGES]
    if short:
        raise SystemExit('refused: under %d ranges for %s' % (MIN_RANGES, ', '.join(short)))
    inside = ['%s (%s)' % (address, why) for address, why in NEVER.items() if covers(merged, address)]
    if inside:
        raise SystemExit('refused: the list would block ' + '; '.join(inside))

    old_countries, old_total = installed()
    if old_total is None:
        print('installed: none')
    else:
        print('installed: %s, %d addresses (%+.1f%%)' % (
            ' '.join(old_countries or ()), old_total, 100.0 * (total - old_total) / old_total))
        same_set = old_countries == countries
        if same_set and not (0.5 <= total / old_total <= 1.5) and not args.force:
            raise SystemExit('refused: addresses covered moved by more than half for the same '
                             'countries; look at the table, then --force')

    if args.write:
        with open(args.write, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        print('written:', args.write)
    if not args.apply:
        print('dry run: nothing installed (--apply installs)')
        return

    had_previous = os.path.exists(LIVE)
    if had_previous:
        shutil.copy2(LIVE, PREVIOUS)
    staged = LIVE + '.tmp'
    with open(staged, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    os.chmod(staged, 0o644)
    os.replace(staged, LIVE)
    ok, output = nginx_test()
    if not ok:
        if had_previous:
            shutil.copy2(PREVIOUS, LIVE)
            print('nginx -t failed with the new file; the previous one is back in place')
        else:
            print('nginx -t failed; %s is left in place (nothing includes it unless the '
                  'site conf already does)' % LIVE)
        print(output)
        raise SystemExit(1)
    print('installed:', LIVE, '(nginx -t ok)')
    if args.no_reload:
        print('not reloaded (--no-reload)')
        return
    reload_ = subprocess.run(['systemctl', 'reload', 'nginx'], capture_output=True, text=True)
    if reload_.returncode != 0:
        print(reload_.stderr.strip())
        raise SystemExit('nginx reload failed')
    print('nginx reloaded')


if __name__ == '__main__':
    main()
