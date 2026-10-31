"""
Kitco Metals Price Scraper
Scrapes current precious metals spot prices from Kitco.com
Supports Gold, Silver, Platinum, and Palladium
"""

import re
import requests
from bs4 import BeautifulSoup, Tag
from decimal import Decimal
from datetime import datetime
from typing import Dict, List, Optional, Tuple
import logging

logger = logging.getLogger(__name__)

# One Kitco grid row (``BidAskGrid_gridifier``) is a flat run of cells:
#     <span>{Metal}</span> <span>{Date}</span> <span>{Time}</span>
#     <span>{Bid}</span> <span>{Ask}</span>
#     <div BidAskGrid_changeRow>
#         <div BidAskGrid_change><div changeUp|changeDown|changeNeutral>{Change}</div></div>
#         <div BidAskGrid_change><div changeUp|changeDown|changeNeutral>{Pct}%</div></div>
#     </div>
#     <span>{Low}</span> <span>{High}</span>
# Each value is its own element, so the cells are read from the DOM; the
# earlier read of the row's concatenated text was re-broken by four format
# changes (silver without a thousands comma, rhodium with no change cell,
# direction as a CSS class only, a signed change cell). Direction was once
# only the CSS class on the change cells; since 2026-10-30 a down day's
# Change and Pct also carry their sign in the text. A sign may be ASCII, the
# typographic minus (U+2212) or an en dash.
SIGN_RE = r'[+\-−–]?'
PRICE_RE = re.compile(r'\d{1,3}(?:,\d{3})*\.\d{2}')
NUMBER_RE = re.compile(SIGN_RE + r'\d{1,3}(?:,\d{3})*(?:\.\d+)?|' + SIGN_RE + r'\d+(?:\.\d+)?')

# A spot metal does not move this much in a day. A larger value is a parse
# error (on 2026-10-30 the dollar change landed in the percent column and
# the homepage showed gold down 143%).
MAX_DAY_PERCENT = Decimal('30')
# Change and percent must agree: change / (bid - change) is the percent
# Kitco prints, to rounding. A wider gap means a field was misread.
PERCENT_TOLERANCE = Decimal('0.5')

_NUMBER_TRANSLATION = str.maketrans({'−': '-', '–': '-', '+': '', ',': ''})


def _dec(s: str) -> Decimal:
    """Decimal from Kitco's text: thousands commas, any sign character."""
    return Decimal(s.translate(_NUMBER_TRANSLATION))


def _apply_direction(amount: Decimal, percent: Decimal, is_down: bool) -> Tuple[Decimal, Decimal]:
    """
    Flip unsigned magnitudes negative on a 'down' row. A value that already
    carries its sign in the text is left alone, so it is never negated twice.
    """
    if is_down:
        if amount > 0:
            amount = -amount
        if percent > 0:
            percent = -percent
    return amount, percent


def _sane_change(amount: Decimal, percent: Decimal, bid: Optional[Decimal],
                 label: str, cells=None) -> Optional[Tuple[Decimal, Decimal]]:
    """
    Return (amount, percent) if they describe a plausible day's move for a
    spot price at `bid`, else None with a warning naming the raw `cells`.
    None drops the metal from the run so the task reports the break; it is
    never stored as 0 / 0, which is the reading a metal gets when Kitco
    prints no change for it.
    """
    detail = f" (row cells {cells!r})" if cells is not None else ""
    if abs(percent) > MAX_DAY_PERCENT or (bid and abs(amount) >= bid):
        logger.warning(f"{label}: implausible change {amount} ({percent}%) at bid {bid}{detail}; metal dropped")
        return None
    if amount and bid:
        previous = bid - amount
        if previous > 0:
            implied = amount / previous * 100
            if abs(implied - percent) > PERCENT_TOLERANCE:
                logger.warning(
                    f"{label}: change {amount} at bid {bid} implies {implied:.2f}%, "
                    f"page says {percent}%{detail}; metal dropped"
                )
                return None
    return amount, percent


def _cell_text(cell: Tag) -> str:
    return cell.get_text().strip()


def _parse_change_cell(text: str) -> Optional[Decimal]:
    """A change cell's number, or None when the cell holds anything else."""
    if NUMBER_RE.fullmatch(text):
        return _dec(text)
    return None


class KitcoScraper:
    """
    Scrapes precious metals prices from Kitco.com

    Usage:
        scraper = KitcoScraper()
        prices = scraper.scrape_all_prices()
        scraper.save_to_database(prices)
    """

    BASE_URL = "https://www.kitco.com/price/precious-metals"

    METAL_MAPPING = {
        'gold': 'XAU',
        'silver': 'XAG',
        'platinum': 'XPT',
        'palladium': 'XPD',
    }

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5',
        })

    def _parse_price(self, price_str: str) -> Optional[Decimal]:
        """Parse price string to Decimal, handling commas and currency symbols"""
        if not price_str:
            return None
        try:
            # Remove currency symbols, commas, and whitespace
            cleaned = re.sub(r'[,$\s]', '', price_str)
            return Decimal(cleaned)
        except Exception as e:
            logger.warning(f"Failed to parse price '{price_str}': {e}")
            return None

    def scrape_all_prices(self) -> List[Dict]:
        """
        Scrape current prices for all precious metals from Kitco

        Returns:
            List of dicts with keys: metal, bid_price, ask_price, change_amount, change_percent
        """
        try:
            response = self.session.get(self.BASE_URL, timeout=30)
            response.raise_for_status()

            soup = BeautifulSoup(response.text, 'html.parser')
            prices = []

            for metal_name, symbol in self.METAL_MAPPING.items():
                try:
                    price_data = self._extract_metal_price(soup, metal_name, symbol)
                    if price_data:
                        prices.append(price_data)
                except Exception as e:
                    logger.error(f"Error extracting {metal_name} price: {e}")

            return prices

        except requests.RequestException as e:
            logger.error(f"Failed to fetch Kitco page: {e}")
            return []

    @staticmethod
    def _find_row(soup: BeautifulSoup, metal_name: str) -> Optional[Tag]:
        """The ``BidAskGrid_gridifier`` row whose first cell names the metal."""
        for row in soup.find_all('div', class_=lambda c: c and 'BidAskGrid_gridifier' in str(c)):
            first = row.find(recursive=False)
            if first is not None and _cell_text(first).lower() == metal_name.lower():
                return row
        return None

    def _extract_metal_price(self, soup: BeautifulSoup, metal_name: str, symbol: str) -> Optional[Dict]:
        """
        Read one metal's row cell by cell (shape at module level).

        Returns the price dict, or None when the row is absent or any cell
        cannot be reconciled: a dropped metal is reported by the caller,
        never stored as a zero.
        """
        row = self._find_row(soup, metal_name)
        if row is None:
            logger.warning(f"{metal_name}: no BidAskGrid row on the page; metal dropped")
            return None

        # Bid and ask are the row's own <span> cells holding a two-decimal
        # price before the change-row <div>; low and high the ones after it.
        # The name, date and time spans do not match the price shape.
        before, after, change_cells = [], [], []
        for child in row.find_all(recursive=False):
            if child.name == 'div':
                change_cells = [
                    _cell_text(cell)
                    for cell in child.find_all('div', class_=lambda c: c and 'BidAskGrid_change__' in str(c))
                ]
                continue
            text = _cell_text(child)
            if PRICE_RE.fullmatch(text):
                (after if change_cells or child.find_previous_sibling('div') else before).append(text)
        raw = {'bid_ask': before, 'change': change_cells, 'low_high': after}

        if len(before) != 2:
            logger.warning(f"{metal_name}: bid/ask cells not found, row cells {raw!r}; metal dropped")
            return None
        if len(change_cells) != 2:
            logger.warning(f"{metal_name}: expected 2 change cells, row cells {raw!r}; metal dropped")
            return None

        bid, ask = _dec(before[0]), _dec(before[1])
        low = _dec(after[0]) if len(after) >= 2 else None
        high = _dec(after[1]) if len(after) >= 2 else None

        # The percent cell is the one ending in '%'; the other is the dollar
        # change. An empty cell is Kitco printing no change (rhodium's dollar
        # cell every day), and reads as 0.
        amount_text, percent_text = change_cells
        if amount_text.endswith('%') and not percent_text.endswith('%'):
            amount_text, percent_text = percent_text, amount_text
        if amount_text.endswith('%') or (percent_text and not percent_text.endswith('%')):
            logger.warning(f"{metal_name}: unrecognised change cells {change_cells!r}; metal dropped")
            return None
        amount = Decimal('0') if not amount_text else _parse_change_cell(amount_text)
        percent = Decimal('0') if not percent_text else _parse_change_cell(percent_text[:-1].strip())
        if amount is None or percent is None:
            logger.warning(f"{metal_name}: unrecognised change cells {change_cells!r}; metal dropped")
            return None

        # The changeDown class is the only sign on a pre-2026-10-30 row.
        # Substring-match the rendered HTML: the class appears only on this
        # metal's change cells, and it sidesteps BS4's version-dependent
        # class_ filter behaviour.
        amount, percent = _apply_direction(amount, percent, 'changeDown' in str(row))
        change = _sane_change(amount, percent, bid, metal_name, raw)
        if change is None:
            return None

        if bid <= 0:
            logger.warning(f"{metal_name}: bid {bid} is not a price, row cells {raw!r}; metal dropped")
            return None

        return {
            'metal': symbol,
            'metal_name': metal_name.capitalize(),
            'bid_price': bid,
            'ask_price': ask,
            'change_amount': change[0],
            'change_percent': change[1],
            'high_price': high,
            'low_price': low,
        }

    def scrape_with_fallback(self) -> List[Dict]:
        """
        Scrape prices; a partial result is kept and logged.

        One metal's row changing shape must not take the other three with
        it. There is no second source: the "alternative" this used to call
        fetched the same page again (another 30 s) and always returned [].
        """
        prices = self.scrape_all_prices() or []
        missing = self.missing_metals(prices)
        if missing:
            logger.warning(
                f"Kitco scrape incomplete: {len(prices)}/{len(self.METAL_MAPPING)} metals parsed, "
                f"missing {', '.join(missing)}"
            )
        return prices

    @classmethod
    def missing_metals(cls, prices: List[Dict]) -> List[str]:
        """Symbols of METAL_MAPPING with no parsed row in `prices`."""
        found = {p.get('metal') for p in prices}
        return [symbol for symbol in cls.METAL_MAPPING.values() if symbol not in found]

    def save_to_database(self, prices: List[Dict]) -> int:
        """
        Save scraped prices to the database

        Args:
            prices: List of price dicts from scrape_all_prices()

        Returns:
            Number of records saved
        """
        from core.models import MetalPrice

        saved_count = 0
        for price_data in prices:
            try:
                # Save ALL extracted data including high/low prices
                MetalPrice.objects.create(
                    metal=price_data['metal'],
                    bid_price=price_data['bid_price'],
                    ask_price=price_data['ask_price'],
                    change_amount=price_data.get('change_amount', Decimal('0')),
                    change_percent=price_data.get('change_percent', Decimal('0')),
                    high_price=price_data.get('high_price'),
                    low_price=price_data.get('low_price'),
                    source='Kitco'
                )
                saved_count += 1
                logger.info(f"Saved {price_data['metal_name']} price: ${price_data['bid_price']} (Low: {price_data.get('low_price')}, High: {price_data.get('high_price')})")
            except Exception as e:
                logger.error(f"Failed to save {price_data.get('metal', 'unknown')} price: {e}")

        return saved_count


def scrape_and_save_metals_prices() -> Dict:
    """
    Main function to scrape Kitco and save prices to database.
    Call this from scheduled task or management command.

    Returns:
        Dict with scrape results. `missing` lists the symbols whose row was
        absent or could not be reconciled (dropped, not stored as zero).
    """
    scraper = KitcoScraper()
    prices = scraper.scrape_with_fallback()
    missing = scraper.missing_metals(prices)

    if prices:
        saved = scraper.save_to_database(prices)
        return {
            'success': True,
            'scraped': len(prices),
            'saved': saved,
            'timestamp': datetime.now().isoformat(),
            'metals': [p['metal'] for p in prices],
            'missing': missing,
        }
    else:
        return {
            'success': False,
            'error': 'No prices scraped',
            'timestamp': datetime.now().isoformat(),
            'missing': missing,
        }
