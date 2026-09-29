"""
News-release classification.

Maps a press-release title to a NI 43-101 ``RELEASE_TYPES`` code so the
catalyst-impact analytics, the daily-briefing tool and other features can
group company news by what kind of event it is.

Pure-Python (no Django imports) so it is safe to import from Celery tasks,
the GPU worker, and management commands alike.

Background: the scrapers never set a real release type — every NewsRelease
was stored with the literal string ``'news_release'`` (not even a valid
choice), collapsing every catalyst study into a single bucket.

This keyword classifier is the fallback. New releases from the scrape tasks
and crawl_news are typed by Jev (core/release_type_decisions.py, roadmap c01)
when its confidence clears settings.JEV['RELEASE_TYPE_MIN_CONFIDENCE'], and
by this function otherwise; the bulk commands (reclassify_release_types,
resync_company_releases) and the GPU worker still use it alone. It must keep
working for callers that have only a title.

The two differ on one boundary: a plan or commencement ("Sirios begins
drilling ...") falls through to 'corporate' here, where Jev keeps the
program's type (drill_results) and marks it not material. Either way it is
not material.
"""

import html
import re

# The valid NewsRelease.RELEASE_TYPES codes. Kept in sync with the model.
VALID_RELEASE_TYPES = frozenset({
    'drill_results', 'financing', 'resource_update', 'study_results',
    'corporate', 'acquisition', 'management', 'other',
})

# Release types treated as "material news events" for the weekly industry
# report, daily briefings, and catalyst-impact analytics. Captures the
# fundamentally-news-moving categories: drilling, resources, economic studies,
# financings, and M&A. Management/corporate/other are administrative.
MATERIAL_RELEASE_TYPES = frozenset({
    'drill_results', 'resource_update', 'study_results',
    'financing', 'acquisition',
})


def is_material_release_type(release_type: str) -> bool:
    """Whether a release_type code counts as a material news event."""
    return release_type in MATERIAL_RELEASE_TYPES

# Words that close a company name without identifying it; skipped while the
# name is stripped from the front of a title.
_LEGAL_SUFFIXES = frozenset({
    'corp', 'corporation', 'inc', 'incorporated', 'ltd', 'limited', 'ltée',
    'ltee', 'plc', 'co', 'company', 'llc', 'lp', 'sa', 'ag', 'nl', 'the',
})


def _normalise(text):
    """Lower-case text with entities decoded and typographic marks flattened.

    Scraped titles carry both: "Electrum&rsquo;s Merger", "PlayNGo &#038;".
    """
    text = html.unescape(text or '')
    for fancy, plain in (('’', "'"), ('‘', "'"), ('“', '"'),
                         ('”', '"'), ('–', '-'), ('—', '-'),
                         ('‑', '-'), (' ', ' ')):
        text = text.replace(fancy, plain)
    return ' '.join(text.lower().split())


def _strip_company_name(text, company_name):
    """
    Remove the issuer's own name from a normalised title.

    Titles open with the issuer's name, and a name can be a keyword: every
    "Discovery Announces ..." from Discovery Silver was typed drill_results
    (27 of 27 in 90 days, including the TSX30 award that became its published
    catalyst on 2026-09-11), as were King Copper Discovery's (12/12) and
    Electrum Discovery's (8/9). Leading tokens are consumed only while they
    belong to the name, each name word at most once, so "Western Exploration
    Announces Exploration Results" keeps its second 'exploration'. A
    multi-word name is also removed wherever it appears whole.
    """
    words = [w for w in re.findall(r"[a-z0-9&]+", _normalise(company_name))
             if w not in _LEGAL_SUFFIXES]
    if not words:
        return text
    if len(words) >= 2:
        whole = r'\b' + r'\W+'.join(map(re.escape, words)) + r"(?:'s)?\b"
        text = re.sub(whole, ' ', text)
    remaining = set(words)
    pos = 0
    for match in re.finditer(r'\S+', text):
        token = re.sub(r"'s$", '', match.group().strip(".,:;()\"'|-"))
        if token in remaining:
            remaining.discard(token)
        elif token not in _LEGAL_SUFFIXES:
            break
        pos = match.end()
    return text[pos:].strip()


def _rx(*patterns):
    return re.compile('|'.join(f'(?:{p})' for p in patterns))


# Quantities that belong to an estimate rather than to a drill hole.
_QUANTITY = (
    r'(?:\b\d[\d.,]*\s*(?:moz|koz|mlbs?|blbs?)\b|\bmillion (?:ounces|oz|pounds|lbs)\b'
    r'|\b(?:inferred|indicated|measured)(?: and indicated)? (?:mineral )?(?:resources?|ounces|oz)\b'
    r'|\bm&i\b)'
)

# Checked first. ~30 placements a year are "to fund drilling", and 92 of the
# 736 releases reviewers confirmed as financings (to 2026-09-28) were typed
# something else: LIFE offerings, warrant exercises and strategic investments
# had no keyword at all. Reviewers file warrant exercises as financings.
_FINANCING = _rx(
    r'\bplacem(?:e|n)', r'placement priv', r'\bbought[- ]deal', r'\bprise ferme\b',
    r'\bflow[- ]th(?:rough|ru)', r'\baccr[ée]ditives?\b', r'\bfinancing', r'\bfinancement',
    r'\boffering\b(?! (?:significant|exposure|potential|upside|excellent|strong|robust|a|an|the)\b)',
    r'\bappel public', r'\bprospectus\b', r'\bsubscription receipts?\b', r'\bover[- ]?allotment',
    r'\bbrokered\b', r'\bgross proceeds\b', r'\bproceeds (?:of|from)\b', r'\btranche\b',
    r'\braise[sd]? (?:over |up to |approximately |about |gross proceeds of )?(?:c|us|a|cdn|cad)?\s?\$',
    r'\bcloses? (?:c|us|a|cdn|cad)?\s?\$', r'\blife (?:offering|financing)',
    r'\blisted issuer financing', r'\bdf[ée]c\b', r'\bhard[- ]dollar\b', r'\bat[- ]the[- ]market\b',
    r'\bwarrants? (?:exercis|proceeds)', r'\bwarrant exercise', r'\bearly warrant',
    r'\bexercis\w* (?:of )?(?:[\w$.,&]+ ){0,4}?warrants?\b', r'ausübung von warrants',
    r'\b(?:strategic|equity|cornerstone|anchor) investments?\b', r'\bstrategic equity\b',
    r'\binvestments? (?:from|by|led by|backed by)\b', r'\bstrategic investors?\b',
    r'(?:million|\$[\d.,]+ ?m?) (?:equity )?investment\b',
    r'\bparticipation rights?\b', r'\btop[- ]up (?:rights?|shares)\b',
    r'\bdebentures?\b', r'\bcredit facility', r'\bloan facility', r'\bterm loan\b',
    r'\bdebt (?:financing|facility|commitment)', r'\bconvertible (?:notes?|loans?|debentures?)',
    r'\bsenior (?:secured )?notes\b', r'\bstream(?:ing)? (?:agreement|financing|transaction)',
    r'\broyalty financing', r'\bsale of (?:an? )?[\d.]+% (?:nsr |net smelter returns? )?royalty',
    r'(?:million|\$[\d.,]+ ?m?) (?:[\w-]+ ){0,2}(?:royalty|stream)\b',
)

# Notices and identity changes, checked before any result bucket: a notice
# about results is not a result ("Honey Badger Silver to showcase the PC
# Silver Mine PEA results at ... investor conference" was typed
# study_results), and a new name or an award can carry any keyword.
_CORPORATE_FIRST = _rx(
    r'\bconference\b', r'\bwebinar', r'\bwebcast', r'\bpresent(?:s|ing)? at\b', r'\bto present\b',
    r'\bpresentation\b', r'\bshowcas', r'\bparticipat\w* (?:in|at)\b', r'\bto participate\b',
    r'\bto attend\b', r'\bto host\b', r'\bsite visit', r'\bfireside\b', r'\bcore shack\b',
    r'\bpodcast', r'\binterview', r'\bexplains\b', r'\bspeaks (?:to|with)\b', r'\bin conversation\b',
    r'\bvideo\b', r'\binvestor (?:day|call)\b',
    r"\b(?:at|attend|attends|attending) (?:the )?(?:[\w&'-]+ ){0,5}(?:summit|forum|expo|symposium|convention|show)\b",
    r'\bname change', r'\bchange of name', r'\bchanges? (?:its |corporate )?name', r'\bnew name\b',
    r'\brenam', r'\bchangement de nom', r'\bnew (?:trading )?symbol', r'\bticker\b',
    r'\btrading symbol', r'\bsymbol change',
    r'\b(?:commences|begins|begin|to begin|to commence|starts|start) trading', r'\btrades as\b',
    r'\bto trade\b', r'\blisting\b', r'\bto list\b', r'\blists? on\b', r'\bapproved to list',
    r'\buplist', r'\bdelist', r'\bdtc[- ]eligib', r'\botcq[xb]\b', r'\bdepositary shares\b',
    r'\binclusion (?:in|into|to)\b', r'\bindex\b', r'\btsx30\b', r'\bventure 50\b', r'\baward',
    r'\brecognition\b', r'\btop[- ]performing\b',
)

# Metallurgy before drilling: a recovery test quotes g/t too.
_METALLURGY = _rx(
    r'\bm[ée]tallurg', r'\bflotation\b', r'\brecover(?:y|ies)\b', r'\bleach(?:ing)? test',
    r'\bcolumn leach', r'\bbottle roll', r'\btest ?work\b', r'\bbench[- ]scale',
    r'\d% (?:\w+ ){0,3}extraction\b',
)

# An estimate being announced, as opposed to drilling that mentions one.
_RESOURCE_STRONG = _rx(
    r'\b(?:resource|mre|reserve)\w*\b.{0,80}' + _QUANTITY,
    _QUANTITY + r'.{0,80}\b(?:resource|mre|reserve)',
    r"\b(?:increases?|defines|announces|delivers|reports) (?:[\w&'-]+ ){0,3}(?:mineral resource|mre\b|resource estimate)",
    r'\b(?:inferred|indicated|measured)(?: and indicated)? (?:mineral )?resources?\b',
)

_DRILL = _rx(
    r'\bdrill', r'\bforage', r'\bsondage', r'\bassay', r'\bintercept', r'\bintersect',
    r'\bmetres? of\b', r'\bmeters? of\b', r'(?:\d|\b)g/t\b', r'(?:\d|\b)gpt\b',
    r'\bgt (?:au|ag|aueq|ageq)\b', r'\bhigh[- ]grade\b', r'\bchannel sampl', r'\bstep[- ]out',
    r'\btrench', r'\bsoil (?:sampling|geochem)', r'\bgeophysic', r'\bip survey', r'\bairborne\b',
    r'\bmag(?:netic)? surveys?', r'\banomal', r'\bradioactiv', r'\bgrab samples?', r'\bgrading\b',
    r'\bexploration (?:results|update|program|programme|campaign)',
    r'\bextends? (?:the )?(?:[\w-]+ ){0,3}(?:mineraliz|mineralis|zone|trend|strike|footprint|deposit|system)',
    r'\bexpands? (?:the )?(?:[\w-]+ ){0,3}(?:mineraliz|mineralis|zone|footprint|strike|trend)',
    r'\bconfirms? (?:[\w-]+ ){0,4}(?:deposit|mineraliz|zone|continuity|discovery)',
    r'\bmineraliz', r'\bmineralis', r'\bminéralis', r'\bdiscover', r'\bvisible gold',
    r'\bmassive sul(?:ph|f)ide',
)

_RESOURCE = _rx(
    r'\bresource estimat', r'\bmineral resources?\b', r'\bresource update', r'\bupdated resource',
    r'\bmaiden resource', r'\bresource expansion', r'\bincreases resource', r'\bexpands resource',
    r'\breserve estimat', r'\bmineral reserves?\b', r'\bmre\b', r'\bestimation des ressources',
    r'\bmeasured and indicated', r'\bm&i\b', r'\b(?:inferred|indicated) (?:mineral )?resources?',
)

_STUDY = _rx(
    r'\bpreliminary economic assessment', r'\bfeasibility', r'\bpre-feasibility',
    r'\bprefeasibility', r'\beconomic assessment', r'\bscoping study', r'\bmine plan\b',
    r'\bpea\b', r'\bpfs\b', r'\bdfs\b', r'\bnpv\b', r'\bétude de faisabilité',
    r'\bévaluation économique',
)

_ACQUISITION = _rx(
    r'\bacquisition', r'\bacquires?\b', r'\bto acquire', r'\bacquiert', r'\boption agreement',
    r'\boptions? (?:the |its |an? )?(?:[\w-]+ ){0,4}(?:property|properties|claims|project)',
    r'\boptioned\b', r'\bearn[- ]in',
    r'\b(?:forms?|enters?|signs?|creates?|announces?|completes?|into) (?:an? )?(?:[\w-]+ ){0,3}joint venture',
    r'\bjoint venture agreement', r'\bdefinitive agreement', r'\barrangement\b', r'\bmerger',
    r'\bmerges', r'\bamalgamation', r'\btake[- ]?over', r'\bbusiness combination', r'\bdivest',
    r'\bcompletes sale', r'\bsells?\b', r'\bto sell\b', r'\bsale of\b',
    r'\b(?:property|asset|project) sale\b', r'\bshare exchange\b', r'\bpurchase',
    r'\bletter of intent', r'\bconsolidates ownership',
    r'\bconsolidat\w* (?:\w+ ){0,4}(?:land|claims|district|property|package)', r'\bspin[- ]?out\b',
)

_MANAGEMENT = _rx(
    r'\bappoint', r'\bnomination', r'\bresign', r'\bsteps down', r'\bnew (?:ceo|cfo|president|chair)',
    r'\bboard of directors', r'\bto the board', r'\bboard changes?\b', r'\bmanagement changes?\b',
    r'\bstrengthens (?:its )?(?:board|team|management|leadership|technical team)',
    r'\bexpands (?:its )?(?:senior )?(?:leadership|management|technical team)',
    r'\badvisory (?:board|team)', r'\btechnical team', r'\bleadership', r'\bnames\b', r'\bhires',
    r"\bconseil d.administration", r'\badministrateurs?\b', r'\bau sein de sa direction',
    r"\bdirector's interest",
)

_CORPORATE = _rx(
    r'\bannual general', r'\bagm\b', r'\bspecial meeting', r'\bmeeting of shareholders',
    r'\bmeeting results', r'\bvoting results', r'\bresults of (?:the )?(?:annual|special)',
    r'\bproxy', r'\bcorporate update', r'\bshares for debt', r'\bdebt settlement',
    r'\bstock options?', r'\bgrants? (?:of )?(?:stock |incentive )?(?:options|rsus?|security)',
    r'\boptions? grant', r'\bequity grants?', r'\bsecurity-based compensation', r'\brepric',
    r'\bwarrant (?:extension|amendment)', r'\bshare consolidation', r'\breverse (?:stock )?split',
    r'\bfinancial (?:results|statements)', r'\bmd&a\b', r'\bannual report', r'\byear-end',
    r'\b(?:q[1-4]|first|second|third|fourth)[- ](?:quarter|20\d\d)', r'\bquarterly',
    r'\bhalf[- ]year', r'\bearnings\b', r'\brevenue', r'\bproduction\b', r'\bguidance\b',
    r'\brestatement', r'\binvestor relations', r'\bmarket[- ]mak', r'\bmarketing', r'\bengag',
    r'\bescrow', r'\bnormal course issuer bid', r'\bdividend', r'\binvestor\b', r'\bupdate\b',
    r'\bmise à jour', r'\bpermit', r'\bpermis\b', r'\bapproval\b', r'\bstak(?:e|es|ing)\b',
    r'\benvironmental', r'\bfirst nations?\b', r'\bagreement\b', r'\bgrant\b', r'\bclarif',
    r'\bconstruction',
)

# Evidence that a drill, resource or study title reports an outcome.
_RESULT_EVIDENCE = _rx(
    r'\bresults?\b', r'\brésultats?\b', r'\bintersect', r'\bintercept', r'\bassay',
    r'\bgrading\b', r'\bgrades?\b', r'(?:\d|\b)g/t\b', r'(?:\d|\b)gpt\b',
    r'\bgt (?:au|ag|aueq|ageq)\b', r'\d\.\d+ ?%', r'\bppm\b', r'\bppb\b', r'\bcps\b', r'\bhits?\b',
    r'\breturns?\b(?! to\b)', r'\bstrikes\b', r'\bsamples up to\b', r'\bobservations\b', r'\bdiscover',
    r'\bvisible gold', r'\bmassive sul(?:ph|f)ide', r'\bmineraliz', r'\bmineralis',
    r'\bminéralis', r'\banomal', r'\bconfirms?\b', r'\bextends?\b', r'\bexpanding\b',
    r'\bexpands? (?:the )?(?:[\w-]+ ){0,4}(?:zone|mineral|footprint|strike|trend|deposit|system|halo)',
    r'\bnpv\b', r'\birr\b', r'\brobust\b', r'\brecover(?:y|ies)\b', r'\bfiles?\b', r'\bfiling\b',
    r'\bdelivers?\b', r'\boutlining\b', r'\bcompletion of\b',
    r'\bpositive (?:pea|pfs|dfs|feasibility|preliminary|economic|metallurg|drill|results|assay|intercept|scoping)',
)
# "Assays pending" is the opposite of a result: "Drilling Commences ...;
# Assays Pending" was typed drill_results on the word "assay".
_RESULT_EVIDENCE_EXCEPTIONS = re.compile(
    r'\bassays? (?:are |remain )?(?:pending|awaited|expected|to follow)\b', re.IGNORECASE
)

# A measured outcome in the title. Enough to outrank a notice word: "Drill
# Hole Intersects 250 m of Mineralization Including Video" and "Intersects
# 12 m of 5 g/t Au; Hosts Webinar" are results, not notices. "Results" alone
# is not enough ("... Second Quarter Results Conference Call"). On a year of
# stored titles this retypes 17 corporate rows as drill_results, 15 of them
# Freegold's, whose "Golden Summit" project read as an event.
_STRONG_RESULT = _rx(
    r'\bintersect', r'\bintercept', r'(?:\d|\b)g/t\b', r'(?:\d|\b)gpt\b', r'\d\.\d+ ?%',
    r'\bppm\b', r'\bnpv\b', r'\birr\b',
)
# Someone talking about a result is still an interview: "CEO discusses
# 202-Metre Intercept ... Betweenplays Interview".
_MEDIA_NOTICE = _rx(
    r'\binterview', r'\bpodcast', r'\bspeaks (?:to|with)\b', r'\bdiscusses\b', r'\bfeatured\b',
    r'\bin conversation\b', r'\bfireside\b', r'\bcore shack\b',
)

# A plan, a commencement or a permit: activity, not an outcome. 71-84 of the
# ~555 drill_results in the 90 days to 2026-09-28 were of this kind, and all
# of them counted as "hard news" on the public signal-to-noise page.
_PLAN_EVIDENCE = _rx(
    r'\bcommenc', r'\bbegins?\b', r'\bbegan\b', r'\bbeginning\b', r'\bstarts?\b', r'\bstarted\b',
    r'\binitiat', r'\blaunch', r'\blance\b', r'\bentreprend', r'\bdébut', r'mobili[sz]', r'\bresum',
    r'\bkicks? off\b', r'\barriv', r'\btargeting\b', r'\bdelay', r'\bsets? the stage',
    r'\bplans?\b', r'\bplanned\b', r'\bprepar', r'\bapprêt', r'\breadiness\b', r'\bready\b',
    r'\bunderway\b', r'\bunder way\b', r'\bset to\b',
    r'\bto (?:begin|commence|start|drill|test|launch|advance|expand|evaluate)\b',
    r'\bfully[- ]funded\b', r'\bpermit', r'\bpermis\b', r'\bapprov', r'\bnotice of',
    r'\bstak(?:e|es|ed|ing)\b', r'\bselects?\b', r'\bengag', r'\bcontractor\b', r'\bdrill pads?\b',
    r'\bcomplet\w* (?:[\w,-]+ ){0,5}(?:drill|drilling|program|programme|campaign|survey|hole|field)',
    r'\btoward', r'\bon track\b', r'\bprogress\b', r'\bschedul', r'\bupcoming\b', r'\bproposed\b',
    r'\bdrill targets?\b', r'\bdrill[- ]ready\b', r'\bfor (?:[\w-]+ ){0,3}drill',
    r'\bincreas\w* (?:[\w-]+ ){0,3}(?:drill|drilling|program)', r'\bsecures\b', r'\bd[ée]marches',
    r'\bmaiden (?:drill|drilling) program',
    r'\b(?:drill(?:ing)?|exploration|field|work) (?:program|programme|campaign|season)\b',
)

_RESULT_TYPES = frozenset({'drill_results', 'resource_update', 'study_results'})

# The first bucket whose pattern matches wins.
_CLASSIFICATION_RULES = [
    ('financing', _FINANCING),
    ('corporate', _CORPORATE_FIRST),
    ('study_results', _METALLURGY),
    ('resource_update', _RESOURCE_STRONG),
    ('drill_results', _DRILL),
    ('resource_update', _RESOURCE),
    ('study_results', _STUDY),
    ('acquisition', _ACQUISITION),
    ('management', _MANAGEMENT),
    ('corporate', _CORPORATE),
]


def classify_release_type(title: str, company_name: str = '') -> str:
    """
    Classify a press-release title into a NewsRelease release-type code.

    Returns one of the ``VALID_RELEASE_TYPES`` codes; falls back to ``'other'``
    when no pattern matches. Pass `company_name` whenever it is known: the
    issuer's own name is removed from the front of the title first, so a
    company called "... Discovery" is not classified by its name.

    A drill, resource or study title that describes a plan, commencement or
    permit rather than an outcome skips those buckets and falls through,
    ending as 'corporate' if nothing else matches.
    """
    if not title:
        return 'other'
    text = _normalise(title)
    if company_name:
        text = _strip_company_name(text, company_name)
    plan_only = None
    for release_type, pattern in _CLASSIFICATION_RULES:
        if not pattern.search(text):
            continue
        if (pattern is _CORPORATE_FIRST and _STRONG_RESULT.search(text)
                and not _MEDIA_NOTICE.search(text)):
            continue
        if release_type in _RESULT_TYPES:
            if plan_only is None:
                plan_only = (
                    _PLAN_EVIDENCE.search(text) is not None
                    and _RESULT_EVIDENCE.search(_RESULT_EVIDENCE_EXCEPTIONS.sub(' ', text)) is None
                )
            if plan_only:
                continue
        return release_type
    return 'corporate' if plan_only else 'other'
