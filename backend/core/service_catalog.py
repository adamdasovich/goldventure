"""
The service directory's fixed data: the category tree, which mention roles
each top-level category can hold, and the seed list of firms the stored
releases already name most often.

`manage.py seed_service_directory` writes these (idempotent). The seed firms
carry names and aliases only, never a guessed website: the website is the
domain a claimant's email will be checked against, so it comes from a
superuser's onboarding (which attaches to the seeded row by name) or from
the firm itself.

The counts in the comments are regex counts over the 12 months to
2026-11-09 (6,842 releases with text from 359 companies), before any
review: what made each firm worth seeding.
"""

from urllib.parse import urlparse

# (slug, name, kind, [(child slug, child name), ...])
CATEGORY_TREE = [
    ('laboratories', 'Laboratories and assaying', 'service', [
        ('geochemical-assaying', 'Fire assay and geochemistry'),
        ('metallurgical-testing', 'Metallurgical testing'),
        ('sample-preparation', 'Sample preparation'),
    ]),
    ('drilling', 'Drilling', 'service', [
        ('diamond-drilling', 'Diamond core drilling'),
        ('rc-drilling', 'Reverse circulation drilling'),
        ('specialty-drilling', 'Directional, sonic and other drilling'),
    ]),
    ('geophysics', 'Geophysics', 'service', [
        ('airborne-geophysics', 'Airborne surveys'),
        ('ground-geophysics', 'Ground surveys'),
        ('borehole-geophysics', 'Borehole surveys'),
    ]),
    ('geological-consulting', 'Geological consulting', 'service', [
        ('resource-estimation', 'Resource estimation and NI 43-101 reports'),
        ('exploration-services', 'Exploration management and mapping'),
    ]),
    ('engineering', 'Engineering and studies', 'service', [
        ('mine-engineering', 'Mine engineering, PEA, PFS and FS'),
        ('process-engineering', 'Process plant design'),
    ]),
    ('environmental', 'Environmental and permitting', 'service', [
        ('environmental-baseline', 'Environmental baseline studies'),
        ('permitting', 'Permitting'),
    ]),
    ('community-relations', 'Indigenous and community relations', 'service', []),
    ('field-logistics', 'Field logistics', 'service', [
        ('camps', 'Camps and catering'),
        ('aviation', 'Helicopters and aviation'),
        ('core-handling', 'Core logging and storage'),
    ]),
    ('surveying', 'Surveying and remote sensing', 'service', []),
    ('equipment', 'Equipment and supplies', 'service', []),
    ('legal-financial', 'Legal, audit and accounting', 'service', []),
    ('software', 'Software and data', 'service', []),
    ('dealers', 'Investment dealers', 'dealer', [
        ('underwriting', 'Underwriting and agency'),
        ('retail-brokerage', 'Retail brokerage'),
        ('equity-research', 'Equity research'),
    ]),
]

# The roles a firm can be found in, by its categories' top level. A lab is
# never a lead agent and a dealer never an assay lab, whatever sentence
# names them.
ROLES_BY_TOP_CATEGORY = {
    'laboratories': ('assay_lab',),
    'drilling': ('driller',),
    'geophysics': ('geophysics', 'consultant'),
    'geological-consulting': ('report_author', 'consultant'),
    'engineering': ('report_author', 'consultant'),
    'environmental': ('consultant',),
    'community-relations': ('consultant',),
    'surveying': ('consultant',),
    'dealers': ('lead_agent', 'finder'),
}
# A firm with no category yet.
DEFAULT_ROLES_BY_KIND = {
    'service': ('consultant',),
    'dealer': ('lead_agent', 'finder'),
}


def top_level_slugs():
    return [slug for slug, _n, _k, _c in CATEGORY_TREE]


def all_category_slugs():
    out = []
    for slug, _name, _kind, children in CATEGORY_TREE:
        out.append(slug)
        out.extend(c for c, _ in children)
    return out


def top_of(slug: str) -> str:
    for top, _name, _kind, children in CATEGORY_TREE:
        if slug == top or slug in {c for c, _ in children}:
            return top
    return ''


def kind_of_category(slug: str) -> str:
    """'service' or 'dealer': the kind of the category's top level."""
    top = top_of(slug)
    return next((kind for s, _name, kind, _children in CATEGORY_TREE if s == top), '')


def roles_for(kind: str, category_slugs) -> tuple:
    roles = []
    for slug in category_slugs:
        for role in ROLES_BY_TOP_CATEGORY.get(top_of(slug), ()):
            if role not in roles:
                roles.append(role)
    return tuple(roles) or DEFAULT_ROLES_BY_KIND.get(kind, ())


def domain_of(url: str) -> str:
    """'https://www.ALSglobal.com/en' -> 'alsglobal.com'; '' for no URL."""
    url = (url or '').strip()
    if not url:
        return ''
    if '://' not in url:
        url = 'https://' + url
    host = (urlparse(url).hostname or '').lower().rstrip('.')
    return host[4:] if host.startswith('www.') else host


# (name, kind, [category slugs], [(alias, case_sensitive), ...])
# Aliases are tried longest first, so a short form never steals a longer
# one's match. Acronyms are case-sensitive.
SEED_FIRMS = [
    # Laboratories. ALS 787 releases / 174 companies, SGS 327 / 79,
    # Actlabs 225 / 42, Bureau Veritas 140 / 35, MSALABS 135 / 35.
    ('ALS', 'service', ['geochemical-assaying', 'metallurgical-testing'],
     [('ALS Global', False), ('ALS Canada', False), ('ALS Minerals', False), ('ALS Chemex', False),
      ('ALS', True)]),
    # Its own firm (geoscience data and airborne surveys), seeded so that its
    # longer alias claims "ALS GoldSpot" before "ALS" can (2026-11-09 dry run).
    ('ALS GoldSpot Discoveries', 'service', ['exploration-services', 'airborne-geophysics'],
     [('ALS GoldSpot Discoveries', False), ('ALS GoldSpot', False)]),
    ('SGS', 'service', ['geochemical-assaying', 'metallurgical-testing'],
     [('SGS Canada', False), ('SGS Minerals', False), ('SGS Lakefield', False), ('SGS', True)]),
    ('Bureau Veritas', 'service', ['geochemical-assaying'],
     [('Bureau Veritas Commodities', False), ('Bureau Veritas', False)]),
    ('Actlabs', 'service', ['geochemical-assaying'],
     [('Activation Laboratories', False), ('Actlabs', False)]),
    ('MSALABS', 'service', ['geochemical-assaying'],
     [('MSALABS', False), ('MSA Labs', False)]),
    ('Intertek', 'service', ['geochemical-assaying'], [('Intertek', False)]),
    ('AGAT Laboratories', 'service', ['geochemical-assaying'],
     [('AGAT Laboratories', False), ('AGAT', True)]),
    ('Paragon Geochemical', 'service', ['geochemical-assaying'], [('Paragon Geochemical', False)]),
    ('Swastika Laboratories', 'service', ['geochemical-assaying'], [('Swastika Laboratories', False)]),
    ('Base Metallurgical Laboratories', 'service', ['metallurgical-testing'],
     [('Base Metallurgical Laboratories', False), ('Base Met Labs', False)]),

    # Drilling: rarely named by firm (Major Drilling 12 releases / 7).
    ('Major Drilling', 'service', ['diamond-drilling', 'rc-drilling'], [('Major Drilling', False)]),
    ('Orbit Garant Drilling', 'service', ['diamond-drilling'], [('Orbit Garant', False)]),
    ('Boart Longyear', 'service', ['diamond-drilling', 'rc-drilling'], [('Boart Longyear', False)]),
    ('Forage Fusion', 'service', ['diamond-drilling'], [('Forage Fusion', False)]),
    ('Cyr Drilling', 'service', ['diamond-drilling'], [('Cyr Drilling', False)]),
    ('Rodren Drilling', 'service', ['diamond-drilling'], [('Rodren Drilling', False), ('Rodren', False)]),
    ('Foraco', 'service', ['diamond-drilling', 'rc-drilling'], [('Foraco', False)]),

    # Geophysics.
    ('Abitibi Geophysics', 'service', ['ground-geophysics', 'borehole-geophysics'],
     [('Abitibi Geophysics', False)]),
    ('Dias Geophysical', 'service', ['ground-geophysics'], [('Dias Geophysical', False)]),
    ('Geotech', 'service', ['airborne-geophysics'], [('Geotech Ltd', False), ('Geotech Airborne', False)]),
    ('Crone Geophysics', 'service', ['ground-geophysics', 'borehole-geophysics'],
     [('Crone Geophysics', False)]),
    ('Expert Geophysics', 'service', ['airborne-geophysics'], [('Expert Geophysics', False)]),

    # Consultants and engineers. SLR 178 / 43, SRK 160 / 44 (and 318 report
    # documents), Micon 63 / 10, Ausenco 54 / 24, APEX 51 / 12, WSP 47 / 22.
    ('SLR Consulting', 'service', ['resource-estimation', 'environmental-baseline'],
     [('SLR Consulting', False), ('SLR', True)]),
    ('SRK Consulting', 'service', ['resource-estimation', 'mine-engineering'],
     [('SRK Consulting', False), ('SRK', True)]),
    ('Micon International', 'service', ['resource-estimation', 'mine-engineering'],
     [('Micon International', False), ('Micon', False)]),
    ('P&E Mining Consultants', 'service', ['resource-estimation'],
     [('P&E Mining Consultants', False), ('P&E', True)]),
    ('WSP', 'service', ['mine-engineering', 'environmental-baseline'],
     [('WSP Canada', False), ('WSP Golder', False), ('Golder Associates', False), ('WSP', True)]),
    ('Ausenco', 'service', ['process-engineering', 'mine-engineering'], [('Ausenco', False)]),
    ('APEX Geoscience', 'service', ['exploration-services', 'resource-estimation'],
     [('APEX Geoscience', False)]),
    ('Caracle Creek International Consulting', 'service', ['exploration-services', 'resource-estimation'],
     [('Caracle Creek', False)]),
    ('AGP Mining Consultants', 'service', ['resource-estimation', 'mine-engineering'],
     [('AGP Mining Consultants', False)]),
    ('Moose Mountain Technical Services', 'service', ['resource-estimation', 'mine-engineering'],
     [('Moose Mountain Technical Services', False)]),
    ('Mercator Geological Services', 'service', ['resource-estimation'],
     [('Mercator Geological Services', False)]),
    ('Tetra Tech', 'service', ['mine-engineering', 'environmental-baseline'], [('Tetra Tech', False)]),
    ('Hatch', 'service', ['mine-engineering', 'process-engineering'], [('Hatch Ltd', False)]),
    ('Lycopodium', 'service', ['process-engineering'], [('Lycopodium', False)]),
    ('G Mining Services', 'service', ['mine-engineering'], [('G Mining Services', False)]),

    # Investment dealers. Canaccord 121 / 67, Haywood 65 / 35, BMO 58 / 33,
    # Red Cloud 55 / 24, Cormark 53 / 25, Stifel 48 / 27, Research Capital
    # 47 / 27, Ventum 35 / 25, Raymond James 33 / 21.
    ('Canaccord Genuity', 'dealer', ['underwriting', 'equity-research'],
     [('Canaccord Genuity', False), ('Canaccord', False)]),
    ('Haywood Securities', 'dealer', ['underwriting', 'retail-brokerage'],
     [('Haywood Securities', False)]),
    ('BMO Capital Markets', 'dealer', ['underwriting', 'equity-research'],
     [('BMO Capital Markets', False), ('BMO Nesbitt Burns', False)]),
    ('Red Cloud Securities', 'dealer', ['underwriting'], [('Red Cloud Securities', False)]),
    ('Cormark Securities', 'dealer', ['underwriting', 'equity-research'],
     [('Cormark Securities', False), ('Cormark', False)]),
    ('Stifel Canada', 'dealer', ['underwriting', 'equity-research'],
     [('Stifel Nicolaus Canada', False), ('Stifel GMP', False), ('Stifel Canada', False), ('Stifel', False)]),
    ('Research Capital Corporation', 'dealer', ['underwriting', 'retail-brokerage'],
     [('Research Capital Corporation', False), ('Research Capital', False)]),
    ('Ventum Financial', 'dealer', ['underwriting', 'retail-brokerage'],
     [('Ventum Financial', False), ('Ventum Capital Markets', False), ('Ventum', False)]),
    ('Raymond James Canada', 'dealer', ['underwriting', 'retail-brokerage'],
     [('Raymond James Ltd', False), ('Raymond James', False)]),
    ('Beacon Securities', 'dealer', ['underwriting'], [('Beacon Securities', False)]),
    ('Paradigm Capital', 'dealer', ['underwriting', 'equity-research'], [('Paradigm Capital', False)]),
    ('Clarus Securities', 'dealer', ['underwriting'], [('Clarus Securities', False)]),
    ('Eventus Capital', 'dealer', ['underwriting'], [('Eventus Capital', False)]),
    ('Sprott Capital Partners', 'dealer', ['underwriting'], [('Sprott Capital Partners', False)]),
    ('SCP Resource Finance', 'dealer', ['underwriting'], [('SCP Resource Finance', False)]),
    ('Hampton Securities', 'dealer', ['underwriting', 'retail-brokerage'], [('Hampton Securities', False)]),
    ('Desjardins Capital Markets', 'dealer', ['underwriting'], [('Desjardins Capital Markets', False)]),
    ('National Bank Financial', 'dealer', ['underwriting', 'retail-brokerage'],
     [('National Bank Financial', False)]),
    ('Echelon Capital Markets', 'dealer', ['underwriting'],
     [('Echelon Capital Markets', False), ('Echelon Wealth Partners', False)]),
    ('Leede Financial', 'dealer', ['underwriting', 'retail-brokerage'],
     [('Leede Financial', False), ('Leede Jones Gable', False)]),
    ('A.G.P. Canada Investments', 'dealer', ['underwriting'],
     [('A.G.P. Canada Investments', False), ('A.G.P./Alliance Global Partners', False)]),
]
