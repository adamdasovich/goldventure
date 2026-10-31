"""Functional check of a backend venv against the live database and models.

Read-only: no writes to the database, Chroma, Redis or disk (besides the
HuggingFace cache a model load may fill). Run as:
  cd /var/www/goldventure/backend && <venv>/bin/python /root/functional_check.py
Prints one line per check and a FAILURES count. Cross-encoder scores are
printed so two venvs can be compared.
"""
import os
import sys
import time
import json
import glob
import asyncio
import traceback

sys.path.insert(0, '/var/www/goldventure/backend')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

results = []


def check(name, fn):
    t = time.time()
    try:
        out = fn()
        results.append((name, True, out))
        print(f"ok    {name}: {out} ({time.time() - t:.1f}s)")
    except Exception as e:  # noqa: BLE001
        results.append((name, False, repr(e)))
        print(f"FAIL  {name}: {e!r} ({time.time() - t:.1f}s)")
        traceback.print_exc(limit=2)


def versions():
    import django, rest_framework, torch, transformers, sentence_transformers, pypdf, PIL, crawl4ai, lxml, urllib3
    return dict(django=django.__version__, drf=rest_framework.__version__, torch=torch.__version__,
                cuda=torch.version.cuda, transformers=transformers.__version__,
                sentence_transformers=sentence_transformers.__version__, pypdf=pypdf.__version__,
                pillow=PIL.__version__, crawl4ai=crawl4ai.__version__, lxml=lxml.__version__,
                urllib3=urllib3.__version__)


check('versions', versions)


def django_setup():
    import django
    django.setup()
    from django.conf import settings
    return f"apps={len(settings.INSTALLED_APPS)} debug={settings.DEBUG}"


check('django.setup', django_setup)


def system_check():
    from django.core.management import call_command
    from io import StringIO
    out = StringIO()
    call_command('check', stdout=out)
    return out.getvalue().strip()


check('manage.py check', system_check)


def migrate_plan():
    from django.core.management import call_command
    from io import StringIO
    out = StringIO()
    call_command('migrate', '--plan', stdout=out)
    # Output is "Planned operations:" then either "  No planned migration
    # operations." or one "  app.0001_name" line (plus indented operation
    # lines) per pending migration.
    lines = [l.strip() for l in out.getvalue().splitlines() if l.strip()]
    pending = [l for l in lines[1:] if not l.startswith('No planned') and '.' in l.split()[0]]
    return f"{len(pending)} pending" + (': ' + '; '.join(pending[:5]) if pending else '')


check('migrate --plan (nothing applied)', migrate_plan)


def urls_and_tasks():
    import importlib
    importlib.import_module('config.urls')
    from config.celery import app
    import core.tasks  # noqa: F401
    n = len([t for t in app.tasks if t.startswith('core.')])
    assert 'core.tasks.flush_expired_tokens_task' in app.tasks
    return f"urlconf imported, {n} core tasks registered"


check('urlconf + celery task registry', urls_and_tasks)


def orm_reads():
    from core.models import Company, NewsRelease, DocumentProcessingJob
    from django.contrib.auth import get_user_model
    c = Company.objects.filter(is_active=True).count()
    n = NewsRelease.objects.order_by('-id').values_list('title', flat=True).first()
    j = DocumentProcessingJob.objects.filter(status='pending').count()
    u = get_user_model().objects.count()
    return f"{c} active companies, {u} users, {j} pending jobs, latest release: {str(n)[:50]!r}"


check('ORM reads (Postgres)', orm_reads)


def drf_api():
    from django.test import Client
    from django.conf import settings
    settings.ALLOWED_HOSTS.append('testserver')
    cl = Client()
    out = {}
    for path in ('/api/companies/?page_size=2', '/api/indexes/', '/api/news/releases/?page_size=1'):
        r = cl.get(path, HTTP_X_FORWARDED_FOR='203.0.113.9')
        out[path] = r.status_code
    assert out['/api/companies/?page_size=2'] == 200, out
    return out


check('DRF endpoints via test client', drf_api)


def jwt_roundtrip():
    from rest_framework_simplejwt.tokens import RefreshToken, AccessToken
    from django.contrib.auth import get_user_model
    from django.db import transaction
    User = get_user_model()
    u = User.objects.filter(is_active=True).order_by('id').first()
    # Inside a rolled-back transaction: OutstandingToken rows are not kept.
    with transaction.atomic():
        t = RefreshToken.for_user(u)
        a = AccessToken(str(t.access_token))
        assert int(a['user_id']) == u.id
        has_blacklist = hasattr(t, 'blacklist')
        transaction.set_rollback(True)
    return f"refresh+access ok, blacklist hook present={has_blacklist}"


check('JWT issue/verify (rolled back)', jwt_roundtrip)


def cross_encoder():
    from sentence_transformers import CrossEncoder
    m = CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2')
    pairs = [
        ('gold drill results high grade intercept', 'Company X intersects 12.5 g/t gold over 8 metres at its Ontario project'),
        ('gold drill results high grade intercept', 'Company Y announces closing of private placement for gross proceeds of $2 million'),
        ('private placement financing', 'Company Y announces closing of private placement for gross proceeds of $2 million'),
    ]
    s = [float(x) for x in m.predict(pairs)]
    assert s[0] > s[1], 'reranker ordering wrong (drill query should prefer drill doc)'
    assert s[2] > s[1], 'reranker ordering wrong (financing query should prefer financing doc)'
    return 'scores ' + json.dumps([round(x, 4) for x in s])


check('cross-encoder reranker (sentence-transformers/transformers/torch)', cross_encoder)


def retrieval_module():
    import importlib
    m = importlib.import_module('mcp_servers.retrieval_enhancements')
    names = [n for n in dir(m) if not n.startswith('_')]
    return f"imported, {len(names)} public names"


check('mcp_servers.retrieval_enhancements import', retrieval_module)


def rag_search():
    from mcp_servers.rag_utils import get_rag_manager
    mgr = get_rag_manager()
    docs = mgr.search_documents('gold drill results high grade', n_results=3)
    news = mgr.search_news('private placement closing', n_results=3)
    return f"manager built; search_documents -> {len(docs)} hits, search_news -> {len(news)} hits"


check('RAG manager build + query (Chroma)', rag_search)


def pypdf_read():
    from pypdf import PdfReader
    files = sorted(glob.glob('/var/www/goldventure/backend/media/**/*.pdf', recursive=True))[:3]
    out = []
    for f in files:
        r = PdfReader(f)
        txt = (r.pages[0].extract_text() or '')[:40].replace('\n', ' ')
        out.append(f"{os.path.basename(f)[:30]}: {len(r.pages)}p {txt!r}")
    return out or 'no media PDFs'


check('pypdf reads media PDFs', pypdf_read)


def pillow_read():
    from PIL import Image
    files = sorted(glob.glob('/var/www/goldventure/backend/media/**/*.png', recursive=True)
                   + glob.glob('/var/www/goldventure/backend/media/**/*.jpg', recursive=True))[:3]
    out = []
    for f in files:
        with Image.open(f) as im:
            im.verify()
        with Image.open(f) as im:
            out.append(f"{os.path.basename(f)[:30]}: {im.format} {im.size}")
    return out or 'no media images'


check('Pillow opens media images', pillow_read)


def pdfplumber_import():
    import pdfplumber
    files = sorted(glob.glob('/var/www/goldventure/backend/media/**/*.pdf', recursive=True))[:1]
    if not files:
        return pdfplumber.__version__
    with pdfplumber.open(files[0]) as pdf:
        return f"{pdfplumber.__version__}: {len(pdf.pages)} pages, {len(pdf.pages[0].extract_text() or '')} chars"


check('pdfplumber', pdfplumber_import)


def crawl4ai_fetch():
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig, CacheMode

    async def run():
        async with AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False)) as c:
            r = await c.arun('https://example.com/', config=CrawlerRunConfig(cache_mode=CacheMode.BYPASS, page_timeout=30000))
            return r.success, r.status_code, len(r.html or ''), (r.error_message or '')[:60]
    return asyncio.run(run())


check('crawl4ai 0.9 browser fetch (example.com)', crawl4ai_fetch)


def scraper_imports():
    import importlib
    for mod in ('mcp_servers.website_crawler', 'mcp_servers.company_scraper', 'mcp_servers.management_scraper',
                'mcp_servers.financial_hunter', 'mcp_servers.report_hunter', 'mcp_servers.news_scraper',
                'mcp_servers.socrates_tools', 'mcp_servers.tool_registry', 'claude_integration.client_optimized',
                'core.financing_extraction', 'core.management_extraction', 'core.index_calc', 'core.reports.weekly_industry'):
        importlib.import_module(mod)
    return 'all imported'


check('scraper / assistant module imports', scraper_imports)


def docling_absent():
    # docling left requirements.txt on 2026-10-31: CPU processing is forbidden
    # and the GPU droplet installs its own copy (deploy/requirements-gpu.txt).
    # A venv built from the current file must not carry it, and the CPU
    # fallback must refuse with the policy message, not an ImportError.
    import importlib.util
    from mcp_servers.document_processor_hybrid import HybridDocumentProcessor, CPU_PROCESSING_DISABLED
    if importlib.util.find_spec('docling') is not None:
        raise AssertionError('docling is installed: this venv was not built from the current requirements.txt')
    try:
        HybridDocumentProcessor.__new__(HybridDocumentProcessor).doc_converter
    except RuntimeError as e:
        if CPU_PROCESSING_DISABLED not in str(e):
            raise
        return 'docling absent; CPU fallback raises the policy error'
    raise AssertionError('doc_converter did not raise')


check('docling absent, CPU fallback refuses', docling_absent)


def misc_libs():
    import stripe, yfinance, boto3, channels, daphne, redis, celery, xhtml2pdf, lxml.html, jwt, cryptography
    from lxml import etree
    etree.fromstring('<a><b>x</b></a>')
    return dict(stripe=stripe.VERSION if hasattr(stripe, 'VERSION') else stripe.__version__, yfinance=yfinance.__version__,
                celery=celery.__version__, channels=channels.__version__, daphne=daphne.__version__, redis=redis.__version__)


check('misc library imports', misc_libs)


def redis_cache():
    from django.core.cache import cache
    v = cache.get('__functional_check_absent__')
    return f"cache backend reachable, miss={v is None}"


check('Django cache (Redis)', redis_cache)

fails = [r for r in results if not r[1]]
print(f"\nFAILURES: {len(fails)}")
for n, _, e in fails:
    print(" -", n, e)
sys.exit(1 if fails else 0)
